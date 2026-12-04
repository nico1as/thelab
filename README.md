<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/the_lab/static/logo-inverse.svg">
    <img src="src/the_lab/static/logo.svg" width="440" alt="THELAB — collaborative AI workspace">
  </picture>
</p>

<h1 align="center">THELAB</h1>
<p align="center"><strong>A shared workspace for humans and AI agents.</strong></p>
<p align="center">
  <a href="#installation">Install</a> ·
  <a href="docs/usage.md">User guide</a> ·
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="CONTRIBUTING.md">Development</a>
</p>

THELAB brings a team of AI agents into one collaborative chat room. Give the team an objective, contribute an idea, question an approach or review a result while work continues. Agents can delegate, exchange findings, write code and run it in a shared project workspace.

## What it does

- **Collaborative conversations.** A shared room, direct messages, mentions and questions let you participate throughout the work.
- **Parallel agent teams.** Agents create subagents, coordinate tasks and share the same files. You can pause, resume or close their work.
- **Real code execution.** Persistent project containers provide a terminal, Python environment, network access and command logs.
- **Persistent project memory.** Conversations, editable notes, files and execution history survive controller restarts.
- **Mixed models.** Choose Gemini, OpenAI, Claude or a supported local model per agent, including its thinking settings. Children inherit their parent's selection.
- **Visible results.** Explore code, trace recorded actions in the decision graph and view images, audio, video and self-contained HTML directly in chat.

## Installation

**Requirements:** Git and Docker Desktop on **Windows or macOS**, or Docker Engine with Compose **2.24+** on **Linux**. Use Linux containers in Docker Desktop. No separate Linux VM, host Python installation or frontend build is needed.

```bash
git clone https://github.com/nico1as/thelab.git
cd thelab
```

Build and start — no `.env` file or host Python installation required:

```bash
docker compose --profile build build
docker compose up -d thelab
```

Open **http://127.0.0.1:8001**. In **Models & connections**, choose Gemini, OpenAI or Claude and enter your API key. Alternatively, upload Google ADC for Vertex AI or choose **Local → Browse & install local models**. The local library installs verified models on native Linux/NVIDIA or manages downloads through LM Studio on your Mac/Windows host; see [local setup](docs/local-models.md). Select a model, **Save & test**, then create a project.

Model, thinking, context and estimated pricing defaults are supplied by THELAB and remain editable in the UI. Credentials stay on the controller, outside agent workspaces. Saving a cloud connection makes no inference request; **Save & test** makes a small billable request. Existing Vertex `.env` configurations continue to work.

**Claude on Vertex AI:** Sonnet 5.5 and Opus 4.6 (1M context) can reuse your Google ADC alongside Gemini. Choose **Claude · Vertex AI**; access depends on your Google project and endpoint. No Claude Code installation is required. See [setup](docs/installation.md#claude-on-vertex-ai).

OpenAI and Claude adapters currently support text and THELAB tools; native media analysis and grounded search are available through Gemini. See [provider setup and limitations](docs/installation.md#models--connections).

For a container/network diagnostic without model generation:

```bash
docker compose run --rm --no-deps thelab python scripts/doctor.py --sandbox --network
```

View controller logs with `docker compose logs -f thelab`.

Docker Desktop manages its own internal Linux backend. There is no additional VM to create or administer. On Linux, the existing [native installation](docs/installation.md#native-linux-alternative) with `scripts/setup.sh` remains available.

## Deployment

Docker runs the controller and creates one persistent execution container per project. Project files live in `projects/<PROJECT_ID>/` beside this README, shared with the containers in both directions. Open that folder in Finder, Explorer or VS Code: your edits and the agents' edits affect the same files. A named Docker volume keeps the database, credentials, command logs and agents' Linux Python environments. Each agent container receives only its own project mounts. The browser interface and isolated previews are published on loopback ports 8001 and 8002. Gemini needs no GPU.

Files also remain accessible through THELAB's explorer. **Existing Docker installations:** follow the [one-time migration](docs/shared-projects.md#existing-installations) before starting this version. Set `LAB_PROJECTS_DIR` in `.env` to choose another host folder. See [Shared project folders](docs/shared-projects.md) for editing behavior and [Operations](docs/operations.md) for backup and shutdown.

THELAB is a single-operator application. It listens on loopback and has no multiuser authentication: use an SSH tunnel for remote access. Agents share their workspace and must coordinate edits; container isolation does not make arbitrary generated code trustworthy. Provider costs and project resource use remain your responsibility.

## Documentation

| Guide | Contents |
| --- | --- |
| [Installation](docs/installation.md) | Prerequisites, Docker/Podman, provider connections and first launch |
| [Using THELAB](docs/usage.md) | Chat, agents, files, attachments and project controls |
| [Local models](docs/local-models.md) | Optional model installation, selection and GPU operation |
| [Memory](docs/memory.md) | Shared notes, agent notebooks, history and context compression |
| [Operations](docs/operations.md) | Background service, backups, updates and troubleshooting |
| [Architecture](docs/architecture.md) | Controller, execution, persistence and model boundaries |
| [Development](CONTRIBUTING.md) | Repository layout, checks and acceptance tests |
