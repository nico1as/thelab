# Communication in action responses

## Direct questions and visual emphasis — 2 November 2026

In `grid`, the human's question about scientific words at 15:44:49 Europe/Paris was
followed by eight Director tool calls before its first chat reply at 15:45:52. Those
calls had command-purpose descriptions but no published action speech. The interface
could not show an answer or intention that was never sent.

The system prompt now explicitly asks agents to answer the actual human question from
recorded evidence before substantial follow-up work, or state that they need to check.
They can publish chat with `reply_to` before action calls in the same response. This is
prompt guidance, not a mandatory schema, canned acknowledgement or additional agent.
An isolated real Gemini check produced an answer first in both English and French;
the French response then proposed a file inspection in the same generation. No proposed
tools were executed, and no production conversation was replayed. Two cases do not
establish a guarantee for all future interactions. Evidence: `artifacts/direct-answer-live/result.json`.

Conversations now have a more readable Chat label and a soft green surface; Summary
uses a separate slate surface, while Progress retains its compact layout with a dotted
border. Classification still comes from the publication type, not an interpretation of
message prose. Browser coverage includes private routing, Markdown, live updates,
independent surfaces, real Docker failure receipts and mobile layout:
`artifacts/dialogue-emphasis-ui/result.json`.

## Current presentation — 2 November 2026

The shared and private chats distinguish conversation, **Progress**, **Action** and
**Summary**, using existing publication paths. No classifier, extra model call or
mandatory response envelope is involved. Ordinary chat, questions, decisions and ideas
remain directly readable. `yield_work` results regain a Summary label with existing
file counts and check receipts; a summary is an agent's report, not a correctness proof.

Agent progress (`purpose=progress` or legacy `kind=update`) uses smaller text. Only
consecutive messages from the same author and channel group together: the latest text
is always visible, and Details reveals earlier entries. A conversation or another
agent's update ends the group. Expansion survives live refreshes, and Show progress
details expands all groups without opening a separate chat.

New action publications carry the exact native call reference. The human API resolves
compact **Action** receipts from actual call/job records: tool running/returned/failed,
current command state, exit code and terminal link. Arguments and outputs are not
copied into the timeline. An agent claiming success cannot overwrite that observed
state. Unlinked historical messages retain their text and classification; the UI does
not guess an action association from wording or timestamps. Message delivery and
model-context filtering are unchanged, and receipts are presentation-only.

Validation: 272 harness tests passed; browser acceptance uses real Chrome, the API,
SQLite and an actual Docker command with an intentional nonzero exit. No model call
is needed for this presentation change. Browser evidence: `artifacts/chat-categories-ui/`.

## Previous contract — 22 October 2026

Action calls can run without communication metadata. The advertised optional object
contains an explicit `channel` and optional `natural_speech`; `strategy` and `share`
are no longer requested on every action. Existing signed calls carrying those fields
remain readable and replayable. Meaningful discussion uses `chat`, while optional
progress helps the human follow execution without feeding every step to the team.

The prompt asks for a short opening update before substantial work, then useful results,
obstacles and changes of plan while they can still inform the next step. Findings that
affect a colleague should reach that colleague during the work. There is no timer,
message quota, generated chatter or mandatory per-action narration.

`chat(audience="human")` is ordinary conversation addressed to the human, not an
automatic progress classification. Public answers remain available in colleagues'
context; private answers stay in their conversation. Without explicit `notify`, this
does not request a colleague reply or fall back to the agent's parent. Actual optional
`natural_speech` progress still stays out of automatic team context.

The conversation presents ordinary messages, including human-facing `natural_speech`
progress, and a single foldable **Working notes** group per agent and channel for
explicit intentions only (`kind=update`, from legacy `strategy` or `chat(audience=intention)`).
Summary/activity/shared-information badges no longer divide the chat into reporting
categories. Results remain messages with their file/check receipts. Public and private
speech stay visible even when tagged as progress; display does not change whether a
message is delivered to other agents. These notes are
explicit public explanations (approach, uncertainty, next check), not private model
reasoning. Execution status and real terminal output remain independently observable.
The human timeline reads the conversation directly, without the model-context filter
or a 20-update agent-card cache. Its recent page contains up to 200 messages; older
messages remain accessible through Conversation history.

An absent object is valid. A supplied object without a valid explicit destination is
not silently routed to the room. Actual tool arguments and private-channel membership
remain validated before effects. Argument corrections report tool, field and error
type without copying argument values into diagnostics or recovery prompts.

Provider recovery has a durable per-agent budget of six unsuccessful attempts across
empty responses, malformed calls and transport incidents, including summary failures.
An adapter makes at most three attempts per invocation, limited by the remaining budget.
Recovery then pauses only the affected agent; successful generation or explicit Resume
clears its incident. Original history and evidence remain available. This bounds the
application's retry loop; provider SDK HTTP retries are a separate transport detail.

The dated implementation and acceptance notes below preserve earlier behavior and
evidence. Mandatory per-action intentions described in historical deployments are not
the current output requirement. New contract coverage is in `test_provider_contract.py`
and the action/provider recovery tests; protocol tests do not establish model quality.

### Palin5 communication audit and correction

The completed fifth round (22 October, 18:30:10–18:34:38 Europe/Paris, events
93050–94435) contained 113 accepted model responses, 113 tools and 72 jobs, but only
six chat calls. There were no standalone public text responses, optional action
communication fields or model errors. Each child performed 19–24 actions before its
first chat message; none addressed another child. After the Director invited discussion,
110 seconds passed before a child spoke. The work was not hidden in private chats:
most intermediate speech was never produced. The competitive assignment also limits
what can be inferred about willingness to cooperate.

The prompt now asks for opening and meaningful intermediate updates. The transport
no longer classifies human-directed answers as mere progress, and the human snapshot
no longer reconstructs speech from a 20-item per-agent cache. Existing history is
unchanged. These are prompt and routing corrections, not a claim that spontaneous
debate can be guaranteed by a successful transport test.

Validation: 270 tests passed (14 opt-in tests deselected), with real SQLite, runtime
routing and API checks covering private answers, explicit recipients, suppressed
implicit mentions and older speech. Chrome checks cover the complete recent timeline,
folded explicit intentions, Markdown, live updates and mobile display. Deployed as
`2026-10-22-conversation-flow` after all production agents became idle or sleeping;
existing Docker servers remained running. Deployment receipt:
`artifacts/conversation-flow-deploy.json`.

Read-only Chrome inspection of deployed palin5 rendered all 117 recent messages,
including eight progress-tagged messages, with no JavaScript errors or private-room
mixing (`artifacts/conversation-flow-production/result.json`).

A separate real Gemini 3.7 Flash/Docker run confirmed opening speech from the Director
and both children during their first actions. It reached the diagnostic's 240-second
limit after 15 responses (estimated $0.14524). Both independent implementations passed
eight external cases each; only North had completed its own tests and no final comparison
was delivered before the limit. The full acceptance therefore did not pass. The scenario
explicitly requested sharing a contradictory example; it does not establish spontaneous
peer debate or sustained communication. Evidence:
`artifacts/harness-simplification-20261022-185014/result.json`.

## Progress inside agent cards (2026-10-01)

The two reported download announcements in `challdecoupqwen` were exact copies emitted
in both natural_speech and share by the same native command call. Prompt guidance alone
did not prevent that duplication. Matching unaddressed, unthreaded shares now reference
their same-action public progress via `progress_ref`. The forum folds that duplicate;
the original journal and explicit team information delivery remain intact. Addressed
requests, thread replies and distinct findings are never folded by this rule. There is
no prose classifier or time-based similarity heuristic. Routine narration is explicitly
discouraged in share; it belongs in progress.

The separate progress strip above the forum has been removed. Each sidebar agent card
now has Current activity, expandable Progress, and Last team message with a source link.
Public progress is selected per agent (20 recent entries), rather than a shared limit
that lets one busy agent evict the others. Full older history remains retrievable. Card
data never includes private conversations. On mobile, the Team drawer provides the same
cards and updates live. Expanded state and reading scroll survive refreshes.

Validation: 183 tests passed, 8 opt-in tests skipped; Ruff passed. Real Chrome checks
cover duplicate folding, retained discussion messages, card placement, individual/global
expansion, live mobile updates, private replies, Markdown/math and existing chat controls.

Deployed as `2026-10-01-agent-cards`, PID 778196, retaining local Qwen3.8-27B. After a
SQLite backup, 48 existing exact same-action duplicates received display-only references
from their stored publication receipts. Agent payload hashes were unchanged by these
annotations; original messages and delivery semantics remain intact. Receipt:
`artifacts/agent-cards-deploy-20261001-135627/result.json`. Read-only Chrome verification
confirmed both reported messages are absent from the forum and progress is in the cards:
`artifacts/forum-ui/actual-agent-cards.json`.

## Discussion-first display (2026-10-01)

The shared forum now shows conversations and results. A separate compact `Agent progress`
area groups recent intentions and progress by agent, collapsed by default. Per-agent
expansion survives live refreshes; global progress expansion is a separate saved preference
from private-chat intention expansion. Private human answers remain visible in their DM.
The model is explicitly instructed to answer public human questions through team chat or
a standalone response, rather than putting those answers into folded progress.

Room snapshots select discussion messages before limiting the page, so a flood of progress
does not evict discussions. The progress panel is a recent activity view; complete records
remain accessible through Conversation history. Untagged legacy ordinary messages remain
ordinary messages, since guessing from their prose could hide a meaningful finding.

The old three-substitution text renderer is replaced by locally bundled Marked, DOMPurify
and KaTeX. GFM tables, in-cell line breaks, lists, headings, code and TeX render without
external requests. Raw executable HTML and styles are stripped; math renders with trust
disabled. Tables and display equations scroll locally on narrow screens. The original
stored message is unchanged. Sources, versions, integrity hashes and licenses are in
`src/the_lab/static/vendor/`.

Chrome acceptance: real API/storage, 220 progress publications, preserved earlier forum
posts, two independent agent folds, SSE and keyboard interaction, private answers, table
and TeX rendering, literal code/dollar preservation, sanitization and mobile layout.
Evidence: `artifacts/forum-ui/result.json`, `desktop.png`, `mobile.png`.

Deployed as `2026-10-01-forum-view`, controller PID 771126. Backup:
`data/backups/pre-forum-view-20261001-132743.sqlite`. All project pause states, usage and
budgets were preserved; no jobs or model generations were active at restart. Receipt:
`artifacts/forum-view-deploy-20261001-132743/result.json`.

## Human progress and team context (2026-10-01)

The `challdecoup` audit found 631 intentions and 413 agent messages, many describing
routine file reads. The checker's progress narration appeared in other agents' actual
model histories. Suppressing wakeups alone did not prevent automatic context injection.

Publications now persist a simple `purpose`: `progress` or `conversation`, determined
by the existing emission path, not a text classifier or an additional model call.
Action intentions and room/human-DM `natural_speech` are progress. `share`, ordinary
team chat, results, and human messages remain conversation evidence. Speech in an
agent-pair DM remains delivered to its participant; its intentions are only archived.
Human-facing `chat audience=human` uses the same progress treatment outside pair DMs.

Both automatic room intake and the recent-room context snapshot exclude progress and
agent intentions before pagination. A progress-only page advances the durable cursor
without creating a model turn. Progress does not dispatch inbox messages or wake waiting
agents, including reconciliation after restart. Full UI history, `read_room`, memory
retrieval and existing model histories are preserved. Untagged legacy ordinary messages
remain eligible: we cannot safely infer whether their content is important evidence.

The model is told to publish consequential findings through `share` or team chat instead
of leaving them only in human progress. Questions, including status checks, use explicit
requests; factual information uses inform. An explicit inform is never converted into a
request based on punctuation or wording. Chat receipts explain delivery, and the UI shows
`Progress · for you`, `FYI to …`, or `Reply requested · …` with actual recipients.
There is no required message frequency, debate, extra agent or classification schema.

Validation: 180 tests passed, 8 opt-in tests skipped; Ruff passed. Chrome exercised the
new labels plus private conversations, mentions, SSE, context controls and mobile layout.
A real Gemini 3.7 Flash check delivered a child's findings to its parent, automatically
woke the parent and produced a human response without a follow-up: estimated $0.066705.
Receipt: `artifacts/coordination-live.json`. This validates transport, not a guarantee of
better discretionary collaboration on every task.

Deployed as `2026-10-01-team-context`, controller PID 753845. SQLite backup:
`data/backups/pre-team-context-20261001-125139.sqlite`. The current project remains paused
with identical budget and usage; no active sandbox commands were present. Deployment
receipt: `artifacts/team-context-deploy-20261001-125139/result.json`.

The previous conversational prompt restored an initial greeting but did not maintain
communication during the real `gemini-hash` task: 72 accepted generations contained one
chat call, no child agents, and roughly 17 minutes without a public update. The previous
small teamwork acceptance was not sufficient evidence of continued communication.

Action tools offer an optional `communication` object in their native provider schema:

```json
{
  "channel": "room",
  "natural_speech": "The baseline passes its checks; I am comparing the next candidate."
}
```

- `channel` is the stable conversation tag for this action: `room`, the agent's own ID
  for its human DM, or a canonical `dm:agentID:agentID` tag for a colleague DM. Tags are
  independent of message IDs. The model receives the accessible tags in its context.
- `natural_speech` is a human-facing answer or useful progress update. In the room,
  it is visible and archived, but not automatically injected into colleagues' contexts.
  In a colleague DM, it reaches that colleague. It may be empty during routine steps.
- Legacy `strategy` intentions and `share` messages remain supported for persisted
  responses. New declarations omit them; use `chat` for questions, findings and replies.

These fields accompany actions such as file reads, edits, commands, searches, delegation
and waits. `chat`, `ask_human` and `yield_work` already communicate directly and do not
require another envelope. Standalone text answers still work normally.

The model decides the content, recipients, hypotheses and delegation. The harness validates
the fields, then publishes them before executing the action. It does not invent messages,
create agents automatically, enforce a conversation frequency or run another LLM just to
produce updates. A long command can still run silently after its announced intention;
live terminal/status and human/peer requests remain available during the wait.

## Execution and persistence

Gemini and the local adapter use the same augmented tool schema and validation. Native
tool names, signed Gemini responses and call/response history remain intact. The controller
removes the communication field only from the arguments passed to the actual tool handler.
Token accounting includes the augmented declarations.

The entire proposed response is checked before execution. Missing communication is valid;
invalid supplied metadata or tool arguments use bounded provider recovery, and none of
that rejected response's actions run. Already
persisted old calls remain resumable without rewriting their signed histories.

Messages use the existing SQLite journal, channels, recipients, threads and event stream.
They are published atomically. Call receipts include their message IDs even if the following
tool fails. Replaying a persisted call neither repeats its messages nor reruns its action.
A human interruption before execution prevents both the action and its announcement.

Speech and intentions use the action's explicit conversation tag. A private question does
not move the ongoing project into that DM. Multi-step private work keeps the same tag;
shared mission work selects `room`. A completed standalone reply also releases its fallback
channel. Calls persisted before this change retain their original private scope on replay.
Team shares are explicit public messages; private questions are not copied into the room.
`chat`, `read_room` and `ask_human` accept these tags too. `reply_to` is optional threading,
not the identity of a conversation. Participant checks apply to sends, reads, recipients,
memory retrieval, human/parent source recall and wait subscriptions.
Private agent messages use the existing durable inbox. Information is available at the
next work boundary; requests wake the recipient. No polling or extra messaging service.
The human can inspect agent/agent chats using the conversation buttons in either
participant's private view. These exchanges are read-only for the human. The composer
always addresses only the selected agent in that agent's human DM, even while a colleague
exchange is being viewed. Other agents cannot read that message. The server rejects human
posts to agent-pair channels, including requests from old browser tabs and requests that
specify only one delivery target (the shared history would otherwise still expose them).
Answers to human questions originating in a pair chat are also private to the asking agent.
The interface reuses its existing intention folding and now previews the latest intention
while collapsed; the full text remains expandable and archived.

## Validation

Protocol tests use real SQLite and files: optional metadata, explicit routing, malformed fields, publication
before action, peer delivery, passive information, private isolation, atomic rejection,
replay, interruption and publication receipts after tool failure.

A real Gemini 3.7 Flash provider check passed a native tool round trip and history summary
with the augmented schema. Real Chrome checks passed private/public routing, live intentions,
mentions, concurrent sends, stale snapshots and mobile layout with no JavaScript errors.

The full runtime acceptance checks communication on every generated action, including
after failures, multiple director updates, actual child creation and room exchanges,
independent code validation, a private question and a public @mention. Its journal remains
under `artifacts/collaborative-runtime-*`. The first run uncovered missing publication
receipts in error results; this was corrected without suppressing the tool error.

Final Gemini 3.7 Flash/high acceptance passed in 122.79 seconds (estimated $0.61891):
25 generated actions with 25 published intentions, two room contributors, 15 director
messages, independent code verification, private reply and public @mention. Evidence:
`artifacts/collaborative-runtime-1790690216/result.json`. This is a bounded acceptance,
not a guarantee of research quality or optimal conversational frequency on every project.
The same output contract is installed in the local adapter; no live Qwen quality claim
is made from the Gemini test.

Final regression suite: 161 passed, 8 integration tests skipped by default; Ruff passed.

### Stable private-channel correction (2026-09-29)

Production `gemini-hash` confirmed that a human DM permanently selected `reply_channel`:
Agent_D and Agent_C_E continued posting mission progress privately after questions about
their role. Clicking an agent only changed the browser view; sending the DM caused the
sticky runtime routing. Explicit per-action channel tags now separate that side exchange
from the ongoing mission without requiring a reply to a particular message.

Validation after this correction: 172 tests passed, 8 opt-in integrations skipped; Ruff
passed. Real Chrome verified private agent-chat tabs, human participation, existing DMs,
room isolation, history, mentions, concurrent sends and mobile width without JS errors.
A real Gemini 3.7 Flash run passed human DM → agent DM → public mission result in 26.76 s
(estimated $0.07794), retaining its private marker exclusively in the human DM. Journal:
`artifacts/private-channels-1790692740/result.json`.

An existing long history initially repeated obsolete envelopes missing the new channel.
Provider recovery now includes validation field paths and error types, never private
argument values, plus the current envelope shape. Invalid responses still execute no tools.
This is a focused protocol acceptance, not a guarantee of autonomous research performance.

Controller deployed as `2026-09-29-private-channels-2`, PID 723017. Both active sandbox
commands retained their process IDs and start times across this restart. Backup:
`data/backups/pre-private-channels-20260929-164504.sqlite`; restart evidence:
`artifacts/private-channels-deploy-20260929-164504/result.json`. Existing DM history was
not moved into the room and no human message was fabricated to restart the agents.

### Human messages address only the selected agent

The private view separates the exchange being inspected from the composer destination.
Reading A–B from A's view keeps the composer addressed to A; reading the same exchange
from B's view addresses B. Sending opens the corresponding human DM so the sent message
and its reply are visible. Pair-exchange reply controls are absent, while history and
thread inspection remain available. Mentions in a human DM cannot add recipients.

Validation: 173 tests passed, 8 opt-in integrations skipped. Real Chrome exercised both
directions of the same pair, verified exact recipients and inbox isolation, and confirmed
that no human message was added to the agent-pair history. API tests reject pair posting
even with one explicit target; memory tests deny the other agent access to the human DM.
Human answers to questions originating in pair chats are delivered privately to the asker.
Deployed controller version: `2026-09-29-private-recipient`.

## Deployment and existing-session observation

Controller deployed on port 8001 as `2026-09-29-action-communication`, PID 698355.
Backup: `data/backups/pre-action-communication-20260929-160108.sqlite`.
The active sandbox process retained its identity and start time across the controller
restart. Deployment evidence: `artifacts/action-communication-restart-20260929-160108/result.json`.

The existing `gemini-hash` session immediately generated and published structured intentions
at 16:01:21, 16:01:27 and 16:01:40, through the new communication fields. Its first resumed
actions used empty natural_speech and share arrays: the action intention is guaranteed by
the validated contract, while richer speech, discoveries and delegation remain model
choices. No synthetic message was inserted into this user project to provoke communication.

This observation also exposed an existing native-argument validation gap: Gemini emitted
`command` with communication and purpose but no command string. Status rendering accessed
the missing argument before the tool error handler, interrupting the agent. The providers
now share required-argument/type/enum validation, and status rendering is inside the guarded
execution path. A malformed pending action returns a recoverable tool error without running
a command or publishing its intention. This failure path has its own regression tests.

Final deployment: `2026-09-29-action-communication-2`, PID 700316, with backup
`data/backups/pre-argument-validation-20260929-160742.sqlite`. The one interrupted agent
was resumed after verifying that its malformed call had never created a job. Its next
command had the required argument and ran successfully; the agent then waited on the job
with a valid structured intention. Recovery preserved its original history and did not
insert a fabricated human request. Deployment evidence:
`artifacts/action-communication-fix-20260929-160742/result.json`.
# Discussion tracking — 1 October 2026

The **Discussions** panel is an on-demand projection of existing messages in the
selected channel. It shows open/closed exchanges, explicit decisions, requests
without linked replies, and outstanding questions for the human. Routine progress
and its identical display aliases are excluded. A lone informational post remains
in the room/history rather than becoming an open issue.

Tracking uses `delivery=request`, explicit recipients and `reply_to` links. Each
recipient counts separately; a nested answer counts for its ancestor request.
A follow-up request is tracked independently. A delivery/read receipt, progress
update or unlinked post never counts as an answer. “Replies received” does **not**
mean the work is complete or its conclusion correct. Old unlinked answers remain
readable but cannot be reliably reconciled automatically.

The human can close/reopen a discussion. An agent can close/reopen only a thread it
started, using `chat(reply_to=..., discussion_state=resolved|open, text=...)`.
`kind=idea|decision` optionally labels an explicit contribution. Closure is a small
annotation on the original root message with author, timestamp and optional closing
message ID; events preserve its history. Original text and delivery records remain
unchanged. Closing a discussion does not stop an agent, cancel its mission, answer
a blocking human question or approve a quota. Those controls remain distinct.

Agents inspect the same projection with `read_room(view=discussions, status=...,
offset=..., limit=..., channel=...)`, then read the full thread with normal
`read_room(thread=...)`. Membership checks apply to private channels. The human
can inspect any project channel. No polling agent, automatic semantic classifier,
reminder timer or extra model generation was added. The UI refreshes an open panel
on existing controller events. These are reply-tracking aids, not an autonomous
project scheduler or proof that the team reached agreement.

Regression coverage: `tests/test_discussions_memory.py` (real SQLite, files and
runtime APIs) and `scripts/check_discussions_memory_browser.py` (real Chrome and
isolated controller, no provider calls). This verifies the protocol and interface;
long-running multiagent effectiveness still needs evaluation on actual projects.
