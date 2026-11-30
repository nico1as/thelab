"""Persistable, credential-free inference selections for individual agents."""

import json

from .local_model import local_url
from .model import thinking_config
from .vertex_claude import vertex_base_url

FIELDS = (
    "provider", "model", "thinking_level", "google_project", "google_location",
    "local_base_url", "local_model", "local_vision", "local_context_chars", "local_context_tokens",
    "context_window_tokens", "context_chars", "local_thinking", "local_output_tokens",
    "model_output_tokens", "local_timeout_seconds", "local_parallel_requests",
    "model_response_attempts", "input_usd_per_million", "output_usd_per_million",
)


def selection(settings):
    return {key: getattr(settings, key) for key in FIELDS}


def configured(defaults, values):
    unknown = set(values) - set(FIELDS)
    if unknown:
        raise ValueError("Unknown agent model settings: " + ", ".join(sorted(unknown)))
    # Retain controller credentials through their validation alias. They are
    # inherited in memory, never included in the persisted/public selection.
    settings = defaults.reconfigured(values)
    if settings.provider == "local":
        local_url(settings.local_base_url)
    elif settings.provider in {'gemini', 'gemini_api'}:
        thinking_config(settings)
    elif settings.provider == 'anthropic_vertex':
        vertex_base_url(settings)
    return settings


def identity(settings):
    return f"{settings.provider}:{settings.active_model}"


def summary_output_tokens(settings, agent):
    """Use a persisted recovery allowance within the user's response limit."""
    ceiling = settings.local_output_tokens if settings.provider == 'local' else settings.model_output_tokens
    return min(agent.get('summary_output_limit') or 2500, ceiling)


def cache_key(settings):
    return json.dumps(selection(settings), sort_keys=True)


def handoff_parts(history):
    """Keep unprocessed human input/media verbatim across a provider handoff.

    Completed old-provider rounds need a text handoff because their signatures
    are not portable. Later plain user turns have no such constraint, and may
    contain a correction or attachment the old provider never processed.
    """
    boundary = len(history)
    while boundary:
        turn = history[boundary - 1]
        if turn.get("role") != "user" or any("function_response" in p for p in turn.get("parts", [])):
            break
        boundary -= 1
    return history[:boundary], history[boundary:]


def summary_chunks(history, max_bytes):
    """Split transcript text without discarding large tool results or signed rounds.

    Each chunk is a *quoted transcript*, not replayable tool history. Byte bounds
    conservatively fit the destination tokenizer, including Unicode. The original
    history stays intact until every chunk and the final handoff are accepted.
    """
    if max_bytes < 1024:
        raise ValueError("Insufficient context capacity to summarize preserved history")
    pending, used = [], 0
    for turn in history:
        # Provider signatures and internal thought parts are not portable evidence.
        clean = {"role": turn.get("role"), "parts": [
            {key: value for key, value in part.items() if key not in {"thought_signature", "_provider_state"}}
            for part in turn.get("parts", []) if not part.get("thought") and '_provider_state' not in part
        ]}
        encoded = json.dumps(clean, ensure_ascii=True).encode("ascii")
        for offset in range(0, len(encoded), max_bytes):
            fragment = encoded[offset:offset + max_bytes].decode("ascii")
            if not fragment:
                raise ValueError("Cannot split transcript within the selected context capacity")
            size = len(fragment.encode("utf-8"))
            if pending and used + size > max_bytes:
                yield [{"role": "user", "parts": [{"text": "Preserved transcript excerpt:\n" + "\n".join(pending)}]}]
                pending, used = [], 0
            pending.append(fragment)
            used += size + 1
    if pending:
        yield [{"role": "user", "parts": [{"text": "Preserved transcript excerpt:\n" + "\n".join(pending)}]}]
