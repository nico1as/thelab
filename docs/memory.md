# Memory and context

THELAB separates durable project knowledge from the limited context sent to a model. Saving a conversation does not mean every agent receives the entire conversation on every request.

## Where information lives

| Layer | Location / purpose |
| --- | --- |
| Shared project state | `OBJECTIVE.md`, `STATE.md`, `DECISIONS.md` in the workspace |
| Shared working library | Free-form Markdown under `notes/`, including reusable procedures |
| Agent notebooks | `notes/agents/<id>/perspective.md` and `working.md` |
| Messages and actions | SQLite records with author, channel, delivery and event information |
| Context archives | Original model histories saved under `data/history/<agent>/` before compaction |
| Search and versions | SQLite full-text index and observed note revisions |

Notebooks are shared project files, even when associated with an individual agent. Direct messages retain their channel restrictions. Archived model histories are controller-side and available to their agent and the human operator. Search excludes private provider thought text and signatures.

Notes can express uncertain hypotheses, failed approaches, decisions, references and working procedures in ordinary prose. They are revisable evidence, not instructions that override human decisions or fresh observations. The human can inspect and edit notes and ask an agent what it knows.

## Active context

Each request combines relevant mission/state information, selected notes, delivered messages and recent tool history. Agent progress updates serve the human interface; they are not all broadcast as new work for peers. Search and source pagination let an agent retrieve older evidence without inserting entire libraries or long logs into its prompt.

Context occupancy accounts for reserved output space. Hosted token counting and local tokenizer support depend on the adapter; conservative estimates are used where necessary. The model's supported context, server allocation and THELAB's configured limit all matter. A large spending budget does not increase context capacity.

## Compaction

When context pressure requires it, the harness asks the model for a factual summary and saves the original history. Recent complete tool exchanges, human instructions and durable project state are handled separately so a summary is not the only record of the mission. A model switch can require a text handoff and smaller summary fragments.

Compaction is lossy. The archive and retrievable notes preserve sources, but no summary can guarantee perfect recall. If usable context still cannot be constructed, the agent exposes a capacity problem rather than silently dropping the latest evidence. Inspect oversized tool output and source selection before increasing limits.

Use **Memory** to search notes and archives, and agent **Notes** to inspect working documents and prior versions. The timeline and decision graph link recorded actions; they do not expose private chain-of-thought or establish scientific validity by themselves.
