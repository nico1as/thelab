"""Local inference over llama.cpp's chat-completions protocol.

No Google client, credentials, web grounding, or cloud fallback is used here.
The persisted history format remains shared with the existing tool loop.
"""

import asyncio
import base64
import copy
import ipaddress
import json
from urllib.parse import urlsplit

import httpx

from . import local_auth
from .assets import attachment_bytes, capability
from .communication import action_tools
from .context_window import ContextUsage
from .model import SYSTEM, TOOLS, recovery_contents
from .provider_loop import ToolModel
from .provider_loop import decode_reply as decode_reply


def local_url(value):
    url = urlsplit(value)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
        raise ValueError("Local inference requires an http(s) URL without embedded credentials")
    if url.query or url.fragment:
        raise ValueError("Local inference base URL cannot contain a query or fragment")
    host = url.hostname
    try:
        address = ipaddress.ip_address(host)
        allowed = address.is_loopback or address.is_private
    except ValueError:
        allowed = host in {"localhost", "host.docker.internal"}
    if not allowed:
        raise ValueError("Local inference must use localhost, host.docker.internal or an explicit private LAN IP")
    return value.rstrip("/")


def chat_history(history, settings=None, *, hydrate_images=True):
    """Project complete tool rounds; signatures stay in storage, never in local prompts."""
    messages, pending = [], []
    sequence = 0
    for turn in history:
        parts = turn.get("parts", [])
        texts = [p["text"] for p in parts if p.get("text") and not p.get("thought")]
        images = []
        for part in parts:
            reference = part.get('_asset')
            if not reference:
                continue
            cap = capability(reference, settings) if settings else {'supported': False, 'notice': 'The local adapter accepts text only until image input is enabled.'}
            if cap['supported'] and cap.get('mode') == 'native' and turn.get('role') != 'model':
                if hydrate_images:
                    raw = attachment_bytes(reference, settings)
                    # Recheck the real size, not only saved metadata.
                    if not capability({**reference, 'size': len(raw)}, settings)['supported']:
                        raise ValueError('Local image attachment exceeds the input limit')
                    url = 'data:' + reference['mime_type'] + ';base64,' + base64.b64encode(raw).decode('ascii')
                else:
                    url = 'local-image-placeholder'  # Token estimation only; never sent for inference.
                images.append({'type': 'image_url', 'image_url': {'url': url}})
            else:
                texts.append(f"Attachment {reference['id']}: {cap['notice']} Its media bytes were not provided; do not claim native analysis.")
        if turn.get("role") == "model":
            calls = []
            for p in parts:
                if "function_call" not in p:
                    continue
                call = p["function_call"]
                sequence += 1
                ident = f"call_{sequence}"
                pending.append((call["name"], ident))
                calls.append(
                    {
                        "id": ident,
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call.get("args", {})),
                        },
                    }
                )
            message = {"role": "assistant", "content": "\n".join(texts) or None}
            if calls:
                message["tool_calls"] = calls
            if calls or texts:
                messages.append(message)
        else:
            for p in parts:
                if "function_response" not in p:
                    continue
                response = p["function_response"]
                match = next(
                    (i for i, (name, _) in enumerate(pending) if name == response["name"]), None
                )
                if match is None:
                    raise ValueError(
                        "History contains an orphan tool response; inspect preserved history"
                    )
                _, ident = pending.pop(match)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": ident,
                        "content": json.dumps(response.get("response", {})),
                    }
                )
            if texts or images:
                content = '\n'.join(texts)
                if images:
                    content = [{'type': 'text', 'text': content or 'Attached image'}, *images]
                messages.append({'role': 'user', 'content': content})
    if pending:
        raise ValueError("Pending tools must finish before local inference")
    return messages


def local_tools():
    def schema(value):
        if isinstance(value, dict):
            return {
                k: (v.lower() if k == "type" and isinstance(v, str) else schema(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [schema(v) for v in value]
        return value

    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": schema(copy.deepcopy(t["parameters_json_schema"])),
            },
        }
        for t in action_tools(TOOLS)
        if t["name"] != "search_web"
    ]




class LocalModel(ToolModel):
    label = "Local model"

    @property
    def output_tokens(self):
        return self.s.local_output_tokens

    def __init__(self, settings):
        self.s = settings
        self.base_url = local_url(settings.local_base_url)
        self._client = None
        self.slots = asyncio.Semaphore(settings.local_parallel_requests)
        self._window = None

    @property
    def client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.s.local_timeout_seconds, trust_env=False,
                                             headers=local_auth.headers(self.s.data_dir, self.base_url))
        self._client.headers.pop('Authorization', None)
        self._client.headers.update(local_auth.headers(self.s.data_dir, self.base_url))
        return self._client

    def request_body(self, messages, *, tools=False, limit=None):
        body = {
            "model": self.s.local_model,
            "messages": messages,
            "max_tokens": limit or self.s.local_output_tokens,
            "temperature": 0.7,
            "top_p": 0.8,
            "stream": False,
        }
        body["chat_template_kwargs"] = {"enable_thinking": self.s.local_thinking if tools else False}
        if tools:
            body.update(tools=local_tools(), tool_choice="auto", parallel_tool_calls=False)
        return body

    def messages(self, history, context, *, hydrate_images=True):
        return [{"role": "system", "content": SYSTEM
                 + "\nInference is local. No cloud/web-search fallback is available.\n"
                 "Current project state:\n" + context}, *chat_history(history, self.s, hydrate_images=hydrate_images)]

    async def effective_window(self):
        if self._window is None:
            root = self.base_url.removesuffix('/v1')
            props = await self.client.get(root + '/props', params={'model': self.s.local_model})
            if props.status_code == 404:
                # LM Studio exposes the *loaded* context separately from the model maximum.
                models = await self.client.get(root + '/api/v1/models')
                models.raise_for_status()
                instance = next((i for m in models.json()['models'] for i in m.get('loaded_instances', [])
                                if i['id'] == self.s.local_model), None)
                if instance is None:
                    raise ValueError('Loaded model context is unavailable')
                self._window = int(instance['config']['context_length'])
            else:
                props.raise_for_status()
                self._window = int(props.json()['default_generation_settings']['n_ctx'])
        return min(self.s.local_context_tokens, self._window)

    async def context_usage(self, history, context):
        # Tokenize the actual rendered prompt, including tools and thinking template.
        body = self.request_body(self.messages(recovery_contents(history), context, hydrate_images=False), tools=True)
        root = self.base_url.removesuffix('/v1')
        window = self.s.local_context_tokens
        images = 0
        # Do not count base64 as text tokens or send fake image URLs to a tokenizer.
        for message in body['messages']:
            if isinstance(message.get('content'), list):
                images += sum(part.get('type') == 'image_url' for part in message['content'])
                message['content'] = '\n'.join(part['text'] for part in message['content'] if part.get('type') == 'text')
        try:
            window = await self.effective_window()
            rendered = await self.client.post(root + '/apply-template', json=body)
            rendered.raise_for_status()
            tokenized = await self.client.post(root + '/tokenize', json={
                'model': self.s.local_model, 'content': rendered.json()['prompt'],
                'add_special': True, 'parse_special': True,
            })
            tokenized.raise_for_status()
            count = len(tokenized.json()['tokens'])
            method = 'llama.cpp tokenizer (rendered prompt)'
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            # Other compatible servers may not expose llama.cpp's tokenizer.
            # This is an estimate, not an upper bound. One token per byte made
            # the tool schema alone exceed a 32K window on external engines.
            count = (len(json.dumps(body, ensure_ascii=False).encode()) + 1) // 2 + 1024
            method = 'estimated text tokens (UTF-8 / 2 + margin); tokenizer unavailable'
        if images:
            count += images * 8192
            method += '; conservative 8192-token allowance per image (not an exact multimodal count)'
        return ContextUsage(count, window, self.s.local_output_tokens, method)

    async def request(self, messages, *, tools=False, limit=None):
        body = self.request_body(messages, tools=tools, limit=limit)
        async with self.slots:
            response = await self.client.post(self.base_url + "/chat/completions", json=body)
            response.raise_for_status()
            try:
                return response.json()
            except ValueError:
                return {}  # Invalid JSON uses the same bounded recovery as empty replies.

    async def search(self, query):
        raise ValueError(
            "Cloud search is disabled for local inference. Use provided sources or ask the human."
        )

    async def close(self):
        if self._client:
            await self._client.aclose()
