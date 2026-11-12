<p align="center">
  <img src="docs/assets/logo.svg" width="440" alt="THELAB — collaborative AI workspace">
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
- **Mixed models.** Choose Gemini or a supported local model per agent, including its thinking settings. Children inherit their parent's selection.
- **Visible results.** Explore code, trace recorded actions in the decision graph and view images, audio, video and self-contained HTML directly in chat.

## Installation

**Requirements:** a native Linux host, Git, [uv](https://docs.astral.sh/uv/getting-started/installation/), and a running Docker Engine or Podman API socket accessible to your user. Gemini requires a Vertex AI project and credentials; local models are optional and have separate hardware requirements.

```bash
git clone https://github.com/nico1as/thelab.git
cd thelab
./scripts/setup.sh
```

Setup installs the locked Python dependencies, creates `.env` and builds the project sandbox image. Existing configuration and data are preserved.

For Gemini, authenticate with `gcloud auth application-default login`, or set the path to your existing ADC file in `.env`. Configure your own project, permitted region and model:

```dotenv
LAB_PROVIDER=gemini
LAB_GOOGLE_PROJECT=your-google-cloud-project
LAB_GOOGLE_LOCATION=your-allowed-region
LAB_MODEL=your-allowed-gemini-model-id
```

Then check the installation and start THELAB:

```bash
.venv/bin/python scripts/doctor.py --sandbox --network
./scripts/start.sh
```

Open **http://127.0.0.1:8001**, test the model connection in settings, and create a project. Setup and diagnostics make no inference requests; the UI connection test uses the actual provider.

For Podman, SELinux, custom sockets, credentials and local-only setup, follow the **[installation guide](docs/installation.md)**.

## Deployment

The web controller runs on your Linux host. Agent commands run in one persistent container per project, with project files bind-mounted from `data/projects/`. SQLite stores operational state; no separate database server or frontend build is required. A GPU is unnecessary when using Gemini.

THELAB is a single-operator application. It listens on loopback and has no multiuser authentication: use an SSH tunnel for remote access. Agents share their workspace and must coordinate edits; container isolation does not make arbitrary generated code trustworthy. Provider costs and project resource use remain your responsibility.

## Documentation

| Guide | Contents |
| --- | --- |
| [Installation](docs/installation.md) | Prerequisites, Docker/Podman, Gemini credentials and first launch |
| [Using THELAB](docs/usage.md) | Chat, agents, files, attachments and project controls |
| [Local models](docs/local-models.md) | Optional model installation, selection and GPU operation |
| [Memory](docs/memory.md) | Shared notes, agent notebooks, history and context compression |
| [Operations](docs/operations.md) | Background service, backups, updates and troubleshooting |
| [Architecture](docs/architecture.md) | Controller, execution, persistence and model boundaries |
| [Development](CONTRIBUTING.md) | Repository layout, checks and acceptance tests |
