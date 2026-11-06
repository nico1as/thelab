"""Token pressure and complete conversation boundaries, independent of providers."""

from dataclasses import asdict, dataclass


class ContextCapacityError(ValueError):
    """Current evidence cannot fit safely; the operator must choose how to continue."""


@dataclass(frozen=True)
class ContextUsage:
    input_tokens: int
    window_tokens: int
    output_reserve: int
    counting: str
    margin_tokens: int = 1024

    @property
    def input_limit(self):
        return max(0, self.window_tokens - self.output_reserve - self.margin_tokens)

    @property
    def output_capacity(self):
        return max(0, self.window_tokens - self.input_tokens - self.margin_tokens)

    @property
    def pressure(self):
        return self.input_tokens >= self.input_limit * .9

    @property
    def fits(self):
        return self.input_tokens <= self.input_limit

    @property
    def next_compaction_tokens(self):
        """Allow new work before another summary, even if the last one stayed under pressure.

        Overflow always bypasses this threshold in Runtime.compact. No source is
        discarded to meet a target reduction; a small but valid handoff can stay.
        """
        return min(self.input_limit, max(int(self.input_limit * .9),
                                        self.input_tokens + max(1024, int(self.input_limit * .05))))

    def public(self):
        return {**asdict(self), "input_limit": self.input_limit,
                "pressure": self.pressure, "fits": self.fits, "output_capacity": self.output_capacity}


def complete_suffix(history, target_chars):
    """Always protect the newest assistant round and all subsequent inputs.

    The size target only governs OLDER rounds. A large last tool result must not
    turn the entire working memory into a summary. Empty prefix means there is
    nothing old enough to summarize safely.
    """
    import json

    starts = [i for i, turn in enumerate(history) if turn.get("role") == "model"]
    if not starts:
        return [], history
    start = starts[-1]
    for i in reversed(starts[:-1]):
        if len(json.dumps(history[i:], ensure_ascii=False)) > target_chars:
            break
        start = i
    return history[:start], history[start:]
