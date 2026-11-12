"""Provider-independent bounded validation, recovery and work-handoff loop."""

import json

from pydantic import ValidationError

from .communication import (
    ToolArgumentsError,
    validate_communication,
    validate_tool_arguments,
    validation_issues,
)
from .model import TOOLS, ModelResponseError, recovery_contents, transient_provider_error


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


class ToolModel:
    label = "Model"

    async def generate(self, history, context, on_response=None, recovering=False, output_capacity=None,
                       attempts_remaining=None):
        total = {"input": 0, "output": 0}
        issues = None
        limit = min(self.output_tokens, output_capacity) if output_capacity is not None else self.output_tokens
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
                if reply.get('_provider_state'):
                    response['parts'].append({'_provider_state': reply['_provider_state']})
                return response, total
        diagnostic["usage"] = total
        raise ModelResponseError(
            f"{self.label}: unusable response; history preserved; no tools executed", diagnostic
        )

    async def summarize(self, history, human_reference=None, mission_reference=None, output_limit=None):
        # Text-only transcript lets summaries include partial archived rounds safely.
        cleaned = [
            {
                "role": t.get("role"),
                "parts": [
                    {k: v for k, v in p.items() if k not in {"thought_signature", "_provider_state"}}
                    for p in t.get("parts", [])
                    if not p.get("thought") and "_provider_state" not in p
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
        limit = min(self.output_tokens, output_limit or 2500)
        reply = await self.request(messages, limit=limit)
        response, diagnostic = decode_reply(reply, 1, limit, text_only=True)
        texts = [p["text"] for p in response["parts"] if "text" in p]
        if not diagnostic["accepted"] or not texts or diagnostic["function_calls"]:
            raise ModelResponseError(f"{self.label}: unusable summary; history preserved", diagnostic)
        return "\n".join(texts), diagnostic["usage"]
