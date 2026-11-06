# Gemini STOP responses — 2026-09-25

The read-only snapshot ending at event 16870 contains 180 provider attempts:
11 empty STOP responses, all recovered on attempt 2 within 3.74–7.80 seconds;
one separate MAX_TOKENS response from compaction. The rest were accepted.
The reproducible diagnostic snapshot is in `data/artifacts/gemini-stop-audit.json`.

For the empty STOP replies, diagnostics report zero output tokens, zero public text,
no function calls, one content part and no reported safety block. These are not
malformed tool calls. Their empty part's exact fields were not recorded by the old
logger, so the existing evidence cannot establish the exact upstream cause.

The seven current googlehash histories passed SDK schema validation, preserved all
135 stored signatures through JSON round trips, and contained no unmatched tool
results. This checks current histories, not every exact past request. The SDK's
Vertex converter retains function calls and thought signatures. These observations
support keeping the bounded generation retry; they do not prove that a provider or
SDK defect is the sole cause, or that it has been fixed.

Google defines STOP as a natural stopping point or a configured stop sequence; it
is not itself a failure or the operator's Stop action:
https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rest/v1/GenerateContentResponse#FinishReason
Signature handling was checked against:
https://ai.google.dev/gemini-api/docs/generate-content/thought-signatures

## Changes

- Diagnostics distinguish empty responses, blocked responses, invalid tools and
  exhausted output limits. Part field names are recorded without text, arguments
  or signature values, to help classify future empty replies.
- The live retry label identifies an empty response instead of displaying the
  ambiguous STOP reason as an error. It still shows the attempt number.
- A truncated summary keeps the full history and is retried by the existing durable
  recovery loop with a doubled output ceiling, bounded at 65,536 tokens. The ceiling
  survives restart and resets after a successful compaction. Project budgets remain
  enforced before recovery; they are never increased by this change.

The separate MAX_TOKENS incident had a 3,500-token ceiling, including 2,141 thinking
tokens and a truncated public summary. Previously the next recovery reused that same
ceiling. It eventually recovered (compaction event 17019), but recovery was needlessly
fragile. The tests now cover preserved history, ceiling growth, persistence, the upper
bound and reset after a complete checkpoint.

At event 16874 the project was automatically paused because its estimated budget was
$30.08 / $30.00. This was a budget stop, separate from the recovered STOP replies.
The project subsequently resumed; the diagnostic did not change its limits or controls.

Validation: 83 tests passed, 5 opt-in integration tests skipped. This audit made no
additional paid model calls and did not modify project histories or replay tools.
