"""OpenAI Responses and Anthropic Messages adapters for THELAB's tool loop.

Provider reasoning state stays opaque and is replayed unchanged, never published
as chat. The controller executes every tool; provider-hosted agents are not used.
"""

import json

import httpx

from .context_window import ContextUsage
from .credentials import api_key
from .local_model import local_tools
from .model import SYSTEM, recovery_contents
from .provider_loop import ToolModel

ENDPOINTS = {'openai': 'https://api.openai.com/v1', 'anthropic': 'https://api.anthropic.com/v1'}


def replay(history, provider, model):
    """Replay exact accepted provider turns and match results by call ID."""
    result, pending = [], []
    for turn in history:
        parts = turn.get('parts', [])
        state = next((p['_provider_state'] for p in parts if '_provider_state' in p), None)
        if turn.get('role') == 'model':
            if state:
                if state['provider'] != provider or state['model'] != model:
                    raise ValueError('Provider state needs a model handoff before replay')
                result.extend(state['items'] if provider == 'openai' else [
                    {'role': 'assistant', 'content': state['items']}])
            else:
                text = '\n'.join(p['text'] for p in parts if p.get('text') and not p.get('thought'))
                if any('function_call' in p for p in parts):
                    raise ValueError('Tool history lacks native provider state; preserve it and hand off first')
                if text:
                    result.append({'role': 'assistant', 'content': text})
            pending.extend(p['function_call'] for p in parts if 'function_call' in p)
            continue
        content = []
        for part in parts:
            if response := part.get('function_response'):
                index = next((i for i, call in enumerate(pending)
                              if (call.get('id') == response['id'] if response.get('id')
                                  else call['name'] == response['name'])), None)
                if index is None:
                    raise ValueError('Orphan tool result in preserved history')
                call = pending.pop(index)
                value = json.dumps(response.get('response', {}))
                if provider == 'openai':
                    result.append({'type': 'function_call_output', 'call_id': call['id'], 'output': value})
                else:
                    content.append({'type': 'tool_result', 'tool_use_id': call['id'], 'content': value})
            if part.get('text') and not part.get('thought'):
                content.append({'type': 'input_text' if provider == 'openai' else 'text', 'text': part['text']})
            if part.get('_asset'):
                content.append({'type': 'input_text' if provider == 'openai' else 'text',
                    'text': 'This adapter currently provides attachment references, not media bytes. '
                            'Read text files using tools. Do not claim to have seen images, PDF, audio or video.'})
        if content:
            result.append({'role': 'user', 'content': content})
    if pending:
        raise ValueError('Pending tools must finish before another model request')
    return result


def normalize_reply(reply, provider, model):
    # A malformed payload must follow the same bounded recovery as an empty
    # model response, not crash parsing or release part of a tool batch.
    try:
        return _normalize_reply(reply, provider, model)
    except (AttributeError, TypeError, ValueError):
        return {'choices': [{'finish_reason': 'invalid', 'message': {}}]}


def _normalize_reply(reply, provider, model):
    """Project public text/tool calls without changing the replay payload."""
    text, calls = [], []
    usage = reply.get('usage') or {}
    if provider == 'openai':
        items = reply.get('output') or []
        for item in items:
            if item.get('type') == 'message':
                text.extend(p.get('text') or p.get('refusal', '') for p in item.get('content', [])
                            if p.get('type') in {'output_text', 'refusal'})
            elif item.get('type') == 'function_call':
                calls.append({'id': item.get('call_id'), 'type': 'function', 'function': {
                    'name': item.get('name'), 'arguments': item.get('arguments')}})
        finish = 'stop' if reply.get('status') == 'completed' else (
            'length' if (reply.get('incomplete_details') or {}).get('reason') == 'max_output_tokens' else 'invalid')
    else:
        items = reply.get('content') or []
        for item in items:
            if item.get('type') == 'text':
                text.append(item.get('text', ''))
            elif item.get('type') == 'tool_use':
                calls.append({'id': item.get('id'), 'type': 'function', 'function': {
                    'name': item.get('name'), 'arguments': json.dumps(item.get('input'))}})
        finish = {'end_turn': 'stop', 'tool_use': 'tool_calls', 'max_tokens': 'length',
                  'stop_sequence': 'stop', 'refusal': 'stop'}.get(reply.get('stop_reason'), 'invalid')
    return {'id': reply.get('id'), 'model': reply.get('model', model),
            'usage': {'prompt_tokens': sum(usage.get(k, 0) or 0 for k in (
                'input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')),
                      'completion_tokens': usage.get('output_tokens', 0)} if usage else {},
            'choices': [{'finish_reason': finish, 'message': {'content': '\n'.join(text), 'tool_calls': calls}}],
            '_provider_state': {'provider': provider, 'model': model, 'items': items}}


class RemoteModel(ToolModel):
    def __init__(self, settings):
        self.s = settings
        self.label = 'OpenAI' if settings.provider == 'openai' else 'Claude'
        self.base_url = ENDPOINTS[settings.provider]
        self._client = None

    @property
    def output_tokens(self):
        return self.s.model_output_tokens

    @property
    def client(self):
        if self._client is None:
            headers = {'Authorization': 'Bearer ' + api_key(self.s)}
            if self.s.provider == 'anthropic':
                headers['anthropic-version'] = '2026-10-21'
            self._client = httpx.AsyncClient(base_url=self.base_url, headers=headers, timeout=180)
        return self._client

    def messages(self, history, context):
        return {'history': history, 'system': SYSTEM + '\nCurrent project state:\n' + context
            + '\nThis adapter has no native search_web or media analysis tool. '
              'Use terminal/network tools to retrieve sources; never invent search or visual evidence.'}

    def request_body(self, messages, *, tools=False, limit=None):
        if isinstance(messages, dict):
            system = messages['system']
            turns = replay(messages['history'], self.s.provider, self.s.model)
        else:
            system = '\n'.join(m['content'] for m in messages if m['role'] == 'system')
            turns = [m for m in messages if m['role'] != 'system']
        declared = [t['function'] for t in local_tools()]
        if self.s.provider == 'openai':
            body = {'model': self.s.model, 'instructions': system, 'input': turns,
                    'store': False, 'include': ['reasoning.encrypted_content'],
                    'max_output_tokens': limit or self.output_tokens}
            if tools:
                body['tools'] = [{'type': 'function', **t, 'strict': False} for t in declared]
            if self.s.thinking_level != 'auto':
                if not self.s.model.startswith(('gpt-5', 'gpt-6', 'o1', 'o3', 'o4')):
                    raise ValueError('Choose Auto thinking for an undeclared OpenAI model')
                body['reasoning'] = {'effort': self.s.thinking_level}
        else:
            body = {'model': self.s.model, 'system': system, 'messages': turns,
                    'max_tokens': limit or self.output_tokens}
            if tools:
                body['tools'] = [{'name': t['name'], 'description': t['description'],
                                  'input_schema': t['parameters']} for t in declared]
            if self.s.thinking_level != 'auto':
                if not any(v in self.s.model for v in ('-4-6', '-4.6', '-4-7', '-4.7', '-5')):
                    raise ValueError('Choose Auto thinking for an undeclared Claude model')
                body.update(thinking={'type': 'adaptive'}, output_config={'effort': self.s.thinking_level})
        return body

    async def request(self, messages, *, tools=False, limit=None):
        body = self.request_body(messages, tools=tools, limit=limit)
        path = '/responses' if self.s.provider == 'openai' else '/messages'
        response = await self.post(path, body)
        if response.is_error:
            try:
                message = response.json().get('error', {}).get('message', '')
                secret = response.request.headers.get('Authorization', '').removeprefix('Bearer ')
                message = str(message).replace(secret, '[redacted]')[:1000] if secret else str(message)[:1000]
            except (ValueError, AttributeError):
                message = ''
            raise httpx.HTTPStatusError(f'{self.label} HTTP {response.status_code}: {message or "Request rejected"}',
                                       request=response.request, response=response)
        try:
            reply = response.json()
        except ValueError:
            reply = {}
        return normalize_reply(reply, self.s.provider, self.s.model)

    async def post(self, path, body):
        return await self.client.post(self.base_url + path, json=body)

    async def context_usage(self, history, context):
        body = self.request_body(self.messages(recovery_contents(history), context), tools=True)
        if self.s.provider == 'openai':
            payload = {k: v for k, v in body.items() if k not in {'max_output_tokens', 'store', 'include'}}
            path = '/responses/input_tokens'
        else:
            payload = {k: v for k, v in body.items() if k not in {'max_tokens', 'output_config'}}
            path = '/messages/count_tokens'
        try:
            response = await self.post(path, payload)
            response.raise_for_status()
            count = int(response.json()['input_tokens'])
            method = self.label + ' input token count (instructions, tools, history)'
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            count = len(json.dumps(body, ensure_ascii=False).encode()) + 1024
            method = 'Conservative UTF-8 estimate; provider token count unavailable'
        return ContextUsage(count, self.s.context_window_tokens, self.output_tokens, method)

    async def search(self, query):
        raise ValueError('Native web search is not available for this adapter. Use terminal/network tools.')

    async def close(self):
        if self._client:
            await self._client.aclose()
