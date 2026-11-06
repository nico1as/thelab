# Work visibility

Command completion notifications remain durable messages delivered to the owning agent, but are hidden in the conversation. Activity keeps the commands, exit codes, errors and terminal output.

The composer shows the actual controller state: a timed provider request (generation, retry, web search or compaction), tool activity, recovery, waiting, or an ended turn. Running commands are counted separately: an idle agent can still have a background process. Activity updates through the same live event stream and includes agents even before any command exists. A disconnected client marks activity as potentially stale.

Provider request timestamps are persisted and broadcast when a request begins. They are cleared on success, failure, cancellation and controller restart. These indicators expose execution state, not hidden model reasoning. Public intentions remain collapsible in the conversation.

An idle agent that has produced a result is shown as “Turn ended”, with a Continue button using the existing explicit resume action. This does not claim the whole objective is complete. `yield_work` and text-only responses both end a turn; `next_action` does not schedule another one. The instructions now state this explicitly and ask agents to continue with tools when the next authorized step is theirs, and explain why they stop when yielding.

## Observed googlehash incident

The director's response announcing “Now I will analyze…” also called `yield_work`, followed by a successful tool response with `yield: true`. No model request was running after that turn. The confusing state came from the model promising a next action while ending its loop, rather than an invisible long analysis. Continue is an explicit human control; the UI does not silently restart existing projects.
