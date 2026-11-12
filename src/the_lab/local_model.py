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

    async def search(self, query):
        raise ValueError(
            "Cloud search is disabled for local inference. Use provided sources or ask the human."
        )

    async def close(self):
        if self._client:
            await self._client.aclose()
