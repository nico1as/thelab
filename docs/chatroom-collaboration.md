# Collaboration in the existing room

## Decision — 2026-10-21

Research discussion belongs in the existing project conversation, with the same
composer, replies and mentions. The separate “Explore this idea” interface and
routing were withdrawn. Existing message records, reply links and archives remain
intact; their old exploration metadata is inert. Private boundaries are retained.

## Execution and conversation

Each agent still has one inference/execution loop and one durable history. Sandbox
commands run independently. There is no second conversational agent, classifier,
new discussion mode, periodic model wakeup, or separate memory to reconcile.

- Ordinary human messages and colleague requests do not invalidate queued tools.
  The agent consumes them at a complete tool-round boundary and interprets their
  meaning in context. Current batches finish; new batches can change direction.
- Initial command observation and `job wait` return early when an addressed message
  arrives. The command keeps running under the same job ID. Results include this
  distinction so the agent can reply, then continue or wait on the existing job.
- Input arriving during context preparation is included before generation. Input
  arriving during generation waits for the next round; there is no concurrent
  generation against the same agent state. Short tool batches are encouraged.
- Explicit interrupt flags still invalidate unexecuted actions. Pause/Stop controls
  still cancel the agent loop immediately through the existing control path.
  Natural-language “stop” is a message interpreted by the model, not a keyword
  control: it may take until the current batch finishes. Use the control for an
  immediate halt. Previously recorded interrupt flags retain their meaning.
- A standalone answer with active owned commands automatically returns to an
  event subscription, instead of showing a completed turn. Existing waits for
  colleagues/questions are preserved. Explicit `yield_work` can still declare a
  handoff or completed task; the controller does not invent unfinished objectives.
- The model is instructed to answer intermediate questions with chat and continue
  authorized independent work. Suggestions can be challenged or developed before
  becoming tasks. Useful questions belong in the room, not mandatory approval forms.

## Activity in the room and agent cards

Narrative activity appears chronologically in the main room, with the agent avatar,
a compact italic preview and expandable details. Consecutive updates from the same
agent are grouped; human messages and other contributions separate those groups.
The global progress toggle expands/collapses the details. Private activity stays in
its private channel. This is display-only and does not add progress to model context.

Cards retain the current execution status and controls, without the narrative
progress block. They show running commands independently of the model's activity. Unread
conversation counts come from durable deliveries and disappear when consumed.
These are receipt indicators, not claims that the message was answered. The API
includes all active jobs even if they are older than its recent-job history page.
No extra chat panel or interaction mode is introduced.

## Validation

- Full Python suite: 214 passed, 14 optional integration tests skipped.
- Real-container targeted checks: 4 passed, including human/peer requests releasing
  waits without stopping a command, no duplicate execution, and durable wait state.
- Chrome desktop/mobile: ordinary replies, retained older messages, private
  boundaries, queued/read indicators and a real running-command indicator passed.
- Real Gemini 3.7 Flash + sandbox, isolated acceptance project: the model replied
  to the human's question about reliability while the measurement process remained
  running (9.06 seconds to reply). It then collected stdout and the output file and
  reported completion. Exactly one measurement execution; configured cost $0.093.
  Evidence: `artifacts/chatroom-live-1792576538011990908/result.json`.

This demonstrates concurrent conversation and execution in a bounded scenario,
not a guarantee of instant replies or consistently concise research dialogue.
Provider latency and the model's conversational judgment remain relevant. The
live answer was longer than ideal; no hard length filter was added to hide evidence.

## Collaborative research posture — 2026-10-21

The common instructions are reorganized around working with the human and peers:
surface a consequential observation, distinguish evidence from a provisional
interpretation, invite relevant expertise, and adapt the next action when new
information changes the view. Short examples demonstrate this posture without
requiring agents to manufacture a dialogue. Routine independent work may be quiet;
an unanswered optional invitation does not stop authorized independent work or
authorize a dependent action.

The existing `mission_reference` now distinguishes the Director's responsibility
for shared understanding from a delegated contribution. The Director connects
discoveries and discusses consequential uncertainties while they can still affect
the work. Children remain general-purpose peers; a conceptual critique or brainstorm
can be a valid contribution. Factual claims need evidence; ideas remain provisional.
This applies by parent relationship, including existing agents after controller
restart. No stored assignment or project history is rewritten.

Delegation instructions encourage purpose, inputs, relevant uncertainty, peers and
expected evidence in ordinary task text. `share` and `chat` explicitly accept useful
tentative interpretations and objections, not only finished findings. Routine progress
stays folded and is not automatically delivered to peers. Intermediate answers use
the same chat, then work continues. Task handoffs stay brief unless a report is needed.

There is no new bus, agent type, timer, message quota, model call, output field,
mandatory memory structure or alternative chat area. The existing intake, reply links,
private boundaries, background jobs, waits, sleep and compaction mechanisms are kept.
The supplemental context has not been expanded with additional discussion summaries:
first test the instructions against actual behavior, then change retrieval if the
evidence shows a missing conversation rather than a conversational choice.

`scripts/check_research_dialogue_live.py --run --baseline <saved-model.py> --compact`
performs an opt-in real Gemini probe with isolated SQLite, files and message routing.
It compares old/new SYSTEM instructions with current tool descriptions and context
held constant. Calls and estimated cost are bounded. Full public exchanges, receipts
and handoffs are saved for inspection. This is a qualitative prompt comparison,
not a statistical gain claim or an end-to-end concurrency test. Judge whether a
contribution affects a decision or next action, not the number of messages.

### Observations from the isolated Gemini probe

The first paired sample (`artifacts/research-dialogue-20261021`) encountered empty
STOP responses under both prompts, so it does not establish a comparative gain.
A bounded continuation using normal provider recovery showed that agents still
favored notebooks and formal reports. The prompt was clarified accordingly: deliver
consequential findings in chat while useful; when the evidence already answers a
person's question, answer them before updating the notebook or implementing the answer.

In `artifacts/research-dialogue-20261021-revised-current`, an explicit human correction
changed both agents' interpretation. Analyst posted an attributed reply in the room;
the actual Gemini handoff retained the correction, lack of training approval, failed
file replacement, exact revision and unfinished work. Routine file creation succeeded
without an unnecessary human question. The conversation remained too formal, and some
interpretations went beyond the aggregate evidence: a faithful summary can preserve
a model's overconfident assertion. These observations do not validate spontaneous
rich peer dialogue or scientific correctness. The deterministic regression suite
separately passed 115 tests; 2 optional live/container tests were skipped.

The final focused probe (`artifacts/research-dialogue-20261021-pending-answer/result.json`)
continued the Director's preserved history without repeating the human message. Despite
the explicit answer-first guidance, it again chose a file replacement before replying.
The replacement was rejected because reopening the diagnostic Runtime lost an in-memory
read receipt; that explains its subsequent reread, not the file-first choice itself.
This is a negative result for conversational ordering. Total configured-price estimate
across the probes: $0.4171. All used Gemini 3.7 Flash with low thinking and a small
file-review task: no randomized comparison or general model-quality conclusion follows.

The instructions are deployed, but the desired spontaneous conversational behavior is
not yet demonstrated. A next iteration should investigate how active discussions and
unanswered contributions are represented in the agent context, using the existing
message sources and reply links. It should not add periodic reminders or require every
agent to speak. Provider empty responses remain a separate observed limitation.

### Public attention versus assignment (2026-10-21)

Production project `rl` showed a concrete routing defect: the human's public request
was addressed to the Director, but waiting colleagues received its full contents in
a system wake notification under the incoming-request envelope. The Director also
received that wrapper alongside the real request. Two agents independently inspected
the same simulation file; the third waited. Their peer context omitted current public
actions and silently cut assignments at 300 characters, hiding the relevant file scope.

The existing event bus now keeps scheduling and assignment separate:

- Direct recipients receive the original request once. Observer wake notifications
  keep the dependency pending; intake projects the original author, targets and text
  as ambient room information. Legacy queued wrappers use the same projection.
- Ordinary room requests still go to the Director by default. Explicit mentions,
  parent requests, nested delegation and `@all` retain their addressed delivery.
  Waiting observers can discuss relevant information and adapt their own work.
- Peer context includes complete initial assignments and a compact, timestamped
  last-public-action receipt: tool, path/operation, execution state and optional job ID.
  Private tool activity is excluded. A returned action is not successful validation;
  its launched job may still be running. Receipts are not ownership locks.
- Instructions distinguish checking from implementing. The Director may do either
  itself or delegate it. Taking shared implementation responsibility should be
  announced in existing team chat/share, with overlapping work coordinated directly.
  Progress fields alone do not deliver this announcement to colleagues.

No additional model loop, message server, fixed specialist permissions, automatic
ownership assignment or mandatory approval step was added. Announcements and sound
division of work remain model behavior to observe in real projects; routing correctness
does not prove the model will always coordinate well.

Validation uses real SQLite/files and the normal native-tool execution path, without
substituted model responses. The regression suite covers the three-agent reproduction,
nested parent/human requests, explicit broadcast, duplicate legacy notifications,
restart, backlog, private visibility, public action receipts, existing conversation
and lifecycle behavior. No paid inference was used for this iteration.

### Fewer redundant turns and targeted edits (2026-10-22)

Project `talk` completed the CSV app with actual API negotiation and 23 passing
Python tests, but used 76 provider responses. Six Director wait registrations,
whole-file rewrites and API field mismatches exposed avoidable work. This is a
single production observation, not a performance benchmark.

- Waiting for agents now resolves on a result handoff, message explicitly addressed
  to the waiter, or relevant lifecycle event. Their conversations with other peers
  remain in the archive and enter the next work boundary without resolving that
  dependency. Generic room broadcasts still allow reflection while retaining the
  wait. Explicit reply subscriptions, human messages and crash replay remain supported.
- `edit_file` accepts either the existing `old`/`new` pair or an ordered `edits`
  array. Every replacement must match once; the whole batch is calculated before
  writing. A missing/ambiguous edit fails the batch without partial modifications.
  Optional `expected_revision` detects changed files. Existing journal replay remains
  idempotent. No file-ownership locks or automatic rewriting were introduced.
- File knowledge uses the existing durable source receipts, replacing the separate
  transient read tracker. Complete reads and complete authored content permit a
  revision-checked replacement after restart. Partial reads remain partial; another
  agent's changes invalidate the revision. Paths use canonical project-relative keys.
- Recent job context shows the declared check and its historical status. `job inspect`
  additionally assesses current declared file revisions. This helps reuse evidence
  without rerunning unchanged tests. A file list is not proof of coverage; commands
  are never automatically skipped or replaced with cached successes.
- Instructions favor concrete API input/output examples, small batches of independent
  actions, targeted edits and concise handoffs. They distinguish API tests from browser
  behavior and ask agents to state validation limits. These are model instructions,
  not a deterministic guarantee of good collaboration or adequate test coverage.

Validation: 235 non-live/non-integration tests passed, plus a real Docker regression
checking failure recovery, successful checks and stale evidence after code changes.
The opt-in `scripts/check_efficient_edits_live.py` ran Gemini 3.7 Flash with real tool
execution on an isolated adapter fixture. It made one read, one batched edit (two
replacement snippets correcting three API fields), then yielded: three generations,
no tool errors, exact expected content, estimated cost $0.039701475. Evidence:
`artifacts/efficient-edits-20261022-141206/result.json`.
This validates the native edit path, not a reduction from 76 turns on the full CSV
task. A new complete run is needed to measure that outcome.
