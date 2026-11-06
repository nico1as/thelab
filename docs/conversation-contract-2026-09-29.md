# Conversation contract diagnostic — 2026-09-29

The `gemini-ghash` project (`1774dca08cca491e`) produced tool-only Gemini replies:
the provider diagnostics themselves contained `text_chars=0`, not text hidden by the UI.
There were no `chat` or `spawn_agent` calls in the first 47 recorded generations inspected.
The model was `gemini-3.7-flash`; the API did not force tool-only responses.

The conversational instructions allowed public text alongside tools but did not clearly
require an initial visible answer. Many repeated instructions discouraged unnecessary
messages. The updated shared prompt replaces the human/collaboration section with a
shorter conversational contract: answer a substantial human request through `chat`
before starting substantive work, then continue; answer direct questions in their
conversation; share findings and changes of direction rather than narrating every tool.
Requested teamwork means delegating useful independent work once its inputs are clear.
No message timer, agent quota, extra preflight model call, or private reasoning disclosure
was introduced.

`chat.reply_to` follows the source conversation, limited to the room or the agent's own
direct conversation. Human replies and intentions stay in the current conversation by
default. A direct intention is not broadcast to the team. `job.wait` may return on an
addressed request without stopping the process; ordinary information waits for the next
work boundary.

## Bounded provider evidence

Five real, isolated Gemini generations used this synthetic request:

> Build a small Python CSV validator in a new empty workspace. Organize a team: one
> colleague can independently design edge cases while you implement the parser. Explain
> your approach to me as we work. Do not claim tests passed until you ran them.

No proposed tool was executed. No existing project messages, files or model histories
were sent. All probes used the real tool declarations, automatic tool execution disabled,
and a 2,048-token response ceiling.

| Prompt variant | First response | Input tokens | Public output tokens | Thinking tokens |
| --- | --- | ---: | ---: | ---: |
| Previous shared prompt | `files.list` only | 3,890 | 20 | 221 |
| Previous prompt + request for a public response | `files.list` only | 4,010 | 20 | 153 |
| Previous prompt + explicit initial `chat` contract | human chat, intention, file listing | 4,040 | 167 | 182 |
| Minimal diagnostic prompt + explicit contract | human chat, file listing | 1,863 | 99 | 137 |
| Implemented shared prompt and tool descriptions | human chat, file listing | 3,639 | 161 | 135 |

Total provider usage: 17,442 input tokens, 467 public output tokens and 828 thinking
tokens. These are small behavioral probes, not a statistical guarantee or a full teamwork
acceptance test. The observed initial answer promised delegation; these probes do not
establish that delegation subsequently occurred. Runtime and browser tests must check
actual delivery, continued execution, child creation and direct-message isolation.

## Initial model handoff

The inspected agent was created with `inference_model=local:qwen3.8-27b`, then changed
to Gemini before its first action. Archive `0000.json` held only the original human
message, yet it was summarized as a provider handoff. That summary interpreted the
request as validation required before any team communication. Raw human references
remained available, but replacing the very first request unnecessarily added an
interpretation. A provider switch needs signed-tool-history conversion only when such
history exists; plain user messages can be kept intact.

The local adapter uses the same shared conversational prompt. Its protocol remains
automatic tool selection; these Gemini probes do not claim validation of local-model
behavior.

## Full runtime acceptance

`scripts/check_collaborative_runtime_live.py` ran the actual Gemini 3.7 Flash/high runtime
against a synthetic Markdown heading parser task, with its own project, database and
real sandbox. The human asked for a team in the initial task; no follow-up was needed
to obtain the first answer, delegation or the joint deliverable.

- Director posted a human answer before its first work tool, then spawned Reviewer.
- Both agents published in the room; Reviewer supplied an independent test suite and
  addressed its findings to Director. Director integrated the result and closed Reviewer.
- Ten generated tests passed. A separate acceptance assertion checked the actual
  `headings()` output in the sandbox and passed.
- A subsequent private question received a private response; its synthetic marker did
  not appear in the shared room. A subsequent public `@Director` question received a
  public response.
- The initial local-to-Gemini switch preserved the first request without any compaction.
- Joint task: 107.18 seconds. Full acceptance: 122.35 seconds, estimated $0.44485.

Journal/result: `artifacts/collaborative-runtime-1790687092/result.json`.
This verifies a bounded collaboration, not a guarantee that every long research session
will delegate well or communicate every useful finding. The harness transports messages;
the model still chooses their content and whether collaboration is useful.

Real browser acceptance (`scripts/check_collaboration_browser.py`) also passed: an old
DM after 205 room messages, live intentions, private questions, cursor/keyboard mentions,
duplicate-send prevention, draft preservation, and delayed stale HTTP snapshots. Mobile
layout had no overflow and Chrome reported no JavaScript errors.

Protocol regression suite: 148 passed, 8 integration tests skipped by default. Two targeted
real Docker tests additionally passed: an addressed peer request releases a job wait without
killing the process, and passive information does not interrupt that wait.

## Pipeline audit and corrections

| Observed weakness | Correction | Evidence |
| --- | --- | --- |
| Gemini silently chains tools; initial communication instruction ambiguous | Shorter explicit initial `chat` contract; useful updates at findings/decisions | Real provider probes and full runtime |
| Indefinite job wait ignores ordinary peer requests | A request releases the wait while the supervised process continues | Real Docker wait tests |
| Last peer request changes the default human response channel | Only human messages select the default; explicit replies follow their source | SQLite routing tests |
| Private intentions and questions published into room | Preserve conversation channel through intention, question and answer; exclude private questions from peer context | Routing tests and real browser |
| Last 200 messages across all channels can erase a DM from view | Filter selected channel before pagination | API and browser with 205 later room posts |
| Late snapshot overwrites newer UI after channel switches | Reject obsolete request identity, even for an A → B → A switch | Delayed genuine HTTP response in Chrome |
| Refresh/double Enter allows duplicate submission or clears new draft | Guard pending send; preserve changed draft | Real browser/API records |
| `@` completion only at draft end | Cursor-aware completion, keyboard navigation, `@all` | Real browser |
| Initial provider switch summarizes a never-started task | Preserve original user-only history | Real Gemini runtime, zero compactions |

There is no new message service, agent class, scheduler, message-frequency setting, agent
quota or separate model invocation to generate progress chatter. Existing SQLite delivery,
event subscriptions, tool loop and UI are retained. Passive updates still do not cancel
tools; addressed requests and corrections remain distinct. Provider-private reasoning is
not published; intentions are deliberately authored messages.

## Deployment

Controller restarted on port 8001 with version `2026-09-29-collaborative-chat`, PID 680806.
SQLite backup: `data/backups/pre-collaborative-chat-20260929-150927.sqlite`.
The active sandbox job `j015ec01b52f2401b` retained its process and start timestamp and was
still running after restart. No user-project message or challenge-code change was injected.
Deployment evidence: `artifacts/collaborative-chat-restart-20260929-150927/result.json`.
