"""Local inference over llama.cpp's chat-completions protocol.

No Google client, credentials, web grounding, or cloud fallback is used here.
The persisted history format remains shared with the existing tool loop.
"""

import asyncio
import copy
import ipaddress
import json
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from .communication import (
    ToolArgumentsError,
    action_tools,
    validate_communication,
    validate_tool_arguments,
    validation_issues,
)
from .context_window import ContextUsage
from .model import SYSTEM, TOOLS, ModelResponseError, recovery_contents, transient_provider_error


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


def chat_history(history):
    """Project complete tool rounds; signatures stay in storage, never in local prompts."""
    messages, pending = [], []
    sequence = 0
    for turn in history:
        parts = turn.get("parts", [])
        texts = [p["text"] for p in parts if p.get("text") and not p.get("thought")]
        for part in parts:
            if part.get("_asset"):
                texts.append(
                    f"Attachment {part['_asset']['id']}: the current local adapter accepts text only. "
                    "Its image/audio/video/PDF bytes were not provided to this model. "
                    "Do not claim native analysis; the preserved file is still available."
                )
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
            if texts:
                messages.append({"role": "user", "content": "\n".join(texts)})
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


def decode_reply(reply, attempt, limit, *, text_only=False):
    reply = reply if isinstance(reply, dict) else {}
    usage = reply.get("usage") or {}
    usage = usage if isinstance(usage, dict) else {}
    choices = reply.get("choices") or []
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") or {}
    message = message if isinstance(message, dict) else {}
    finish = choice.get("finish_reason") or "NO_CANDIDATES"
    parts, error, issues = [], None, []
    text = message.get("content")
    if isinstance(text, str) and text.strip():
        parts.append({"text": text})
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list):
        calls, error = [], "invalid_tool_call"
        issues = [{'tool': '<unknown>', 'field': 'tool_calls', 'error': 'invalid_type'}]
    for call in calls:
        name = '<unknown>'
        try:
            fn = call["function"]
            if fn.get('name') in {t['name'] for t in TOOLS if t['name'] != 'search_web'}:
                name = fn['name']
            try:
                args = json.loads(fn["arguments"])
            except json.JSONDecodeError:
                raise ToolArgumentsError(name, 'arguments', 'invalid_json') from None
            validate_tool_arguments([{'function_call': {'name': fn['name'], 'args': args}}],
                                    [t for t in TOOLS if t['name'] != 'search_web'])
            if not isinstance(call["id"], str) or not call["id"]:
                raise ToolArgumentsError(name, 'id', 'missing_or_invalid_type')
            parts.append({"function_call": {"name": fn["name"], "args": args, "id": call["id"]}})
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            error = "invalid_tool_call"
            issues.extend(validation_issues(exc) if isinstance(exc, ToolArgumentsError)
                          else [{'tool': name, 'field': 'function_call', 'error': 'invalid_structure'}])
    if text_only and any('function_call' in p for p in parts):
        error = error or 'invalid_summary'
    accepted = bool(parts) and not error and finish in {"stop", "tool_calls"}
    diagnostic = {
        "attempt": attempt,
        "finish_reason": "MAX_TOKENS" if finish == "length" else finish,
        "block_reason": "UNSPECIFIED",
        "response_id": reply.get("id"),
        "model_version": reply.get("model"),
        "max_output_tokens": limit,
        "usage": {
            "input": usage.get("prompt_tokens") or 0,
            "output": usage.get("completion_tokens") or 0,
        },
        "usage_known": bool(usage),
        "accepted": accepted,
        "retryable": not accepted,
        "will_retry": False,
        "failure_kind": None
        if accepted
        else error or ("output_limit" if finish == "length" else "empty_response"),
        "function_calls": [p["function_call"]["name"] for p in parts if "function_call" in p],
        "text_chars": len(text) if isinstance(text, str) else 0,
    }
    if issues:
        diagnostic['validation_issues'] = issues
    return {"role": "model", "parts": parts}, diagnostic


class LocalModel:
    def __init__(self, settings):
        self.s = settings
        self.base_url = local_url(settings.local_base_url)
        self._client = None
        self.slots = asyncio.Semaphore(settings.local_parallel_requests)
        self._window = None

    @property
    def client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.s.local_timeout_seconds, trust_env=False)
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

    def messages(self, history, context):
        return [{"role": "system", "content": SYSTEM
                 + "\nInference is local. No cloud/web-search fallback is available.\n"
                 "Current project state:\n" + context}, *chat_history(history)]

    async def effective_window(self):
        if self._window is None:
            props = await self.client.get(self.base_url.removesuffix('/v1') + '/props',
                                          params={'model': self.s.local_model})
            props.raise_for_status()
            self._window = int(props.json()['default_generation_settings']['n_ctx'])
        return min(self.s.local_context_tokens, self._window)

    async def context_usage(self, history, context):
        # Tokenize the actual rendered prompt, including tools and thinking template.
        body = self.request_body(self.messages(recovery_contents(history), context), tools=True)
        root = self.base_url.removesuffix('/v1')
        window = self.s.local_context_tokens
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
            # Explicit conservative estimate, never mislabeled an exact count.
            count = len(json.dumps(body, ensure_ascii=False).encode()) + 1024
            method = 'conservative UTF-8 estimate; tokenizer unavailable'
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

    async def generate(self, history, context, on_response=None, recovering=False, output_capacity=None,
                       attempts_remaining=None):
        total = {"input": 0, "output": 0}
        issues = None
        limit = min(self.s.local_output_tokens, output_capacity) if output_capacity is not None else self.s.local_output_tokens
        if limit <= 0:
            raise ValueError('No room for a model response')
        attempts = min(self.s.model_response_attempts, attempts_remaining) if attempts_remaining is not None \
            else self.s.model_response_attempts
        if attempts <= 0:
            raise ValueError('No provider attempts remaining')
        for attempt in range(1, attempts + 1):
            current = recovery_contents(history, issues) if recovering or attempt > 1 else history
            messages = self.messages(current, context)
            try:
                reply = await self.request(messages, tools=True, limit=limit)
            except Exception as exc:
                if transient_provider_error(exc):
                    exc.provider_attempts = attempt
                raise
            response, diagnostic = decode_reply(reply, attempt, limit)
            issues = diagnostic.get('validation_issues')
            if diagnostic['accepted']:
                try:
                    validate_communication(response['parts'])
                except (ValidationError, ValueError, TypeError, KeyError) as exc:
                    issues = validation_issues(exc)
                    diagnostic.update(accepted=False, retryable=True, failure_kind='invalid_communication',
                                      validation_issues=issues)
            diagnostic["will_retry"] = (
                not diagnostic["accepted"] and attempt < attempts
            )
            for k in total:
                total[k] += diagnostic["usage"][k]
            if on_response:
                await on_response(diagnostic)
            if diagnostic["accepted"]:
                return response, total
        diagnostic["usage"] = total
        raise ModelResponseError(
            "Local model: unusable response; history preserved; no tools executed", diagnostic
        )

    async def summarize(self, history, human_reference=None, mission_reference=None, output_limit=None):
        # Text-only transcript lets summaries include partial archived rounds safely.
        cleaned = [
            {
                "role": t.get("role"),
                "parts": [
                    {k: v for k, v in p.items() if k != "thought_signature"}
                    for p in t.get("parts", [])
                    if not p.get("thought")
                ],
            }
            for t in history
        ]
        messages = [
            {
                "role": "system",
                "content": "Write a concise factual work handoff. Preserve the human goal, delegated mission, "
                "source paths, verified results, failed attempts and next action. Distinguish hypotheses "
                "from observations. A failed path does not invalidate an earlier successful source read. "
                "Never invent evidence or claim a task completed. No tool calls.",
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"human": human_reference, "mission": mission_reference, "history": cleaned}
                ),
            },
        ]
        limit = min(self.s.local_output_tokens, output_limit or 2500)
        reply = await self.request(messages, limit=limit)
        response, diagnostic = decode_reply(reply, 1, limit, text_only=True)
        texts = [p["text"] for p in response["parts"] if "text" in p]
        if not diagnostic["accepted"] or not texts or diagnostic["function_calls"]:
            raise ModelResponseError("Local model: unusable summary; history preserved", diagnostic)
        return "\n".join(texts), diagnostic["usage"]

    async def search(self, query):
        raise ValueError(
            "Cloud search is disabled for local inference. Use provided sources or ask the human."
        )

    async def close(self):
        if self._client:
            await self._client.aclose()
