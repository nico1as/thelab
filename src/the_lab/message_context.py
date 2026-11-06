"""Conversation content for inference; file inventories remain durable, paged sources."""

import json

INCOMING = (
    "Incoming messages. Respond to direct questions; "
    "preserve your ongoing mission unless explicitly changed:\n"
)
AMBIENT = (
    "New shared-room information, complete messages in order. These are NOT requests "
    "for you to answer unless addressed to you. Use relevant findings, continue your "
    "own mission and join the discussion when you have something useful to contribute. "
    "Do not acknowledge each message.\n"
)


def for_model(message):
    """Keep speech, routing and evidence intact; reference the UI's file inventory."""
    changes = message.get("changes")
    if not isinstance(changes, dict) or not any(
        isinstance(changes.get(key), list) for key in ("created", "modified", "deleted")
    ):
        return message
    summary = {k: v for k, v in changes.items() if k not in {"created", "modified", "deleted"}}
    summary.update({
        key + "_files": len(changes[key])
        for key in ("created", "modified", "deleted") if isinstance(changes.get(key), list)
    })
    summary.update(
        source="message_changes:" + message["id"],
        notice="File inventory counts, not the full paths. Use memory.read with this source "
               "and next_offset for the original inventory. Message text and evidence are complete.",
    )
    return {**message, "changes": summary}


def normalize_history(history, authorize):
    """Repair only our legacy intake envelopes, never model turns or tool evidence.

    authorize verifies each stored message's identity/access before touching an
    envelope. The caller archives the original history before persisting this view.
    """
    result = []
    for turn in history:
        parts = []
        for part in turn.get("parts", []):
            text = part.get("text") or ""
            prefix = next((p for p in (INCOMING, AMBIENT) if text.startswith(p)), None)
            replacement = part
            if turn.get("role") == "user" and prefix and not part.get("thought"):
                try:
                    messages = json.loads(text[len(prefix):])
                except ValueError:
                    messages = None
                if (isinstance(messages, list) and messages
                        and all(isinstance(m, dict) and isinstance(m.get("id"), str) for m in messages)
                        and any(isinstance(m.get("changes"), dict) and any(
                            isinstance(m["changes"].get(k), list) for k in ("created", "modified", "deleted")
                        ) for m in messages)
                        and all(authorize(m) for m in messages)):
                    projected = [for_model(m) for m in messages]
                    if projected != messages:
                        replacement = {**part, "text": prefix + json.dumps(projected, ensure_ascii=False)}
            parts.append(replacement)
        result.append({**turn, "parts": parts} if parts != turn.get("parts", []) else turn)
    return result
