# Architecture

THELAB is a single-user Python controller with a browser interface, a local SQLite database and a persistent execution container for each project. The controller runs either directly on Linux or in a Linux container managed by Docker Desktop/Engine on Windows, macOS or Linux.

```text
Browser: chat · team · files · history
                 │ HTTP / server-sent events
          FastAPI controller
          ├── Agent loops and durable message delivery
          ├── Model adapters → Vertex AI / local inference
          ├── SQLite → state, messages, events and search indexes
          └── Sandbox supervisor → project processes and shared files
```

## Controller and model boundary

`runtime.py` coordinates agents, messages, tool execution, limits and recovery. `providers.py` selects the Gemini (`model.py`), local (`local_model.py`) and OpenAI/Claude (`remote_model.py`) adapters; `provider_loop.py` shares bounded tool validation and recovery for the latter three; `agent_inference.py` preserves model-specific assignments and handoffs. Model responses are validated before their proposed tools execute. Public speech, progress updates and observed tool results remain distinguishable.

Agents have their own missions and context. A parent can delegate to a child, and children can delegate further. Message delivery and consumption are persisted so collaboration can continue after restart. Events, rather than repeated model polling, notify agents of relevant replies and completed commands. Lifecycle states, human pauses and explicit routing determine whether work resumes.

The harness provides tools and execution boundaries. It does not require an experiment object, fixed agent professions, separate worktrees or a predefined research pipeline.

## Execution

`execution.py` creates one container per project. `sandbox_daemon.py` supervises command processes, their PTYs, output and exit status. Commands get explicit working directories; shell-local `cd` and environment changes do not persist between invocations. Files and the project's Python environment do persist.

Project files are bind-mounted, not periodically synchronized. Compose binds a host `projects/` folder over `/data/projects`; a named volume keeps private state under `/data`. Container inspection resolves the **longest matching mount** for each source, so a worker receives only its own host project and private runtime subdirectory. Its managed `.thelab` environment and `/tmp` use nested mounts backed by the Linux volume; SQLite and supervisor sockets also remain on Linux. Resources inspection resolves the private environment while retaining its advertised `/project/.thelab/venv` path. Native Linux storage is unchanged. Exact text edits and editor revision checks catch some conflicts; arbitrary concurrent shell or external editor writes are not transactionally merged. Agents and the human must coordinate edits. See [shared folders and migration](shared-projects.md).

Containers use the host user's identity, dropped capabilities, a read-only root filesystem and writable project/runtime mounts. Project commands have network access. Credentials and the container-engine socket are not mounted into project workspaces. These controls do not make the application a multi-tenant security boundary: the controller is trusted and controls the local engine.

A running command can outlive a controller restart while its container remains alive. Unknown outcomes are inspected rather than automatically reexecuted. The immediate stop control requests termination of affected processes and pauses model work.

## Persistence

| Component | Role |
| --- | --- |
| `store.py` | Transactional records, event history, deliveries and agent payloads |
| `memory.py` | Searchable notes, versions and archived conversational evidence |
| `history.py` | Timeline and graph projections over recorded activity |
| `assets.py`, `artifact_bundle.py` | Immutable attachments and published deliverables |
| `storage.py` | Verified migration backups and idle SQLite space reclamation |

Markdown notes remain editable project files. SQLite stores operational state and indexes; it does not turn hypotheses or beliefs into a rigid ontology. See [Memory](memory.md).

## Interface

Static browser assets ship with the Python package. No Node.js build or external CDN is needed to use the application. The editor, Markdown parser, sanitizer and math renderer are vendored with their licenses and source manifests. HTTP APIs handle user actions; server-sent events carry updates.

The file explorer, chat deliverables and decision graph use the same project records and files. Native installations listen on loopback. Compose binds the server inside its container and publishes only loopback host ports. Both paths apply origin/host checks, but have no multiuser authentication. Compose previews share a published port while keeping separate random `*.localhost` hostnames and restrictive CSP policies for each preview. Remote use requires an SSH tunnel.

## Operational limits

Cost accounting uses configured prices and reported usage, not provider billing settlement. Context capacity is independent of the total token or spending budget. Disk usage is checked periodically. Local inference has one managed resident model and serialized requests, not a distributed GPU scheduler.

The controller is a single process for one local installation; running two controllers against the same data directory is unsupported. Durable state preserves work, but does not guarantee arbitrary long-running jobs survive host or container failure. See [Operations](operations.md) for shutdown, backup and recovery procedures.

Public defaults live in `inference.json`; `credentials.py` loads controller-only API keys and ADC independently. `connections.py` exposes first-run setup without returning secrets. OpenAI replays native Responses output including encrypted reasoning state; Claude replays its original Messages content and thinking signatures. These opaque provider states are not chat messages and are excluded from portable handoff summaries. Changing provider uses the existing durable text handoff.
