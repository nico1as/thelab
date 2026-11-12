# THELAB

A shared research and coding workspace for humans and AI agents. Work in one chat room: bring ideas, ask questions, delegate, review code and discuss results with the team while it works.

Agents can create subagents, use a terminal, edit shared files, run tests and publish images, audio, video or interactive HTML in the conversation. Projects keep their messages, memory, files and action history across controller restarts. Each agent can use a different supported model, chosen by the human.

## How it runs

```text
Browser → THELAB controller on your Linux machine → Gemini / local model
                       │
                       ├── SQLite, messages, memory and attachments
                       └── One persistent Docker/Podman container per project
                                      │
                              Shared project files
```

**The controller runs on the host; containers run agent commands.** Starting Docker alone does not start THELAB. There is no frontend build step, Node.js requirement, separate database server or cloud deployment to configure. No GPU is needed when using Gemini.

## Requirements

- **Linux**, with Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). Setup installs Python 3.13 if there is no existing virtual environment; the application supports Python 3.11+.
- A running **[Docker Engine](https://docs.docker.com/engine/install/)** or **[Podman](https://podman.io/docs/installation)**, accessible by your normal user through a local Unix socket.
- For Gemini: a Google Cloud project with billing, Vertex AI access, an allowed model/region and Application Default Credentials (ADC).
- For local inference instead: an installed model server. The bundled installer targets Linux x86-64 with NVIDIA CUDA; see [local models](docs/local-models.md).
- Internet access for initial installation and image downloads, and for Gemini or network tools during use. Allow disk space for the Python environment, container image and your project data; local model weights need tens of GB more.

The supported deployment is a native Linux controller with a local container engine. macOS/Windows, Docker Desktop and remote container engines are **not validated**: the supervisor depends on Linux `/proc` and Unix sockets shared between host and container. Use a Linux machine or VM and an SSH tunnel from other operating systems.

## Install from a fresh clone

### 1. Prepare your container engine

For Docker, verify that `docker info` succeeds **without sudo**. Follow the Docker installation instructions for your distribution if necessary.

For rootless Podman on a systemd distribution:

```bash
systemctl --user enable --now podman.socket
podman info
```

THELAB uses Podman's [Docker-compatible API socket](https://docs.podman.io/en/latest/markdown/podman-system-service.1.html). Setup detects the socket, rootless user mapping and SELinux. It does not change system policy or install a container engine.

### 2. Clone and install

```bash
git clone https://github.com/nico1as/thelab.git
cd thelab
./scripts/setup.sh
```

If both engines are installed, select one with `./scripts/setup.sh --engine podman` or `--engine docker`. For an existing `.env`, its configured socket always takes precedence.

For a nonstandard local socket on first installation, use `LAB_DOCKER_HOST=unix:///absolute/path/engine.sock ./scripts/setup.sh`; that address is saved in the new `.env`.

Setup installs the dependencies locked in `uv.lock`, creates a private `.env` and builds `the-lab-sandbox:local`. It **preserves existing `.env` and project data**, uses the container build cache on subsequent runs and makes no model calls. The first image build can take several minutes. It never copies your credentials or project data into the image.

### 3. Configure your model

For Gemini, [create ADC](https://docs.cloud.google.com/docs/authentication/set-up-adc-local-dev-environment) with the Google Cloud CLI:

```bash
gcloud auth application-default login
```

Edit `.env` and set your own values:

```dotenv
LAB_PROVIDER=gemini
LAB_GOOGLE_PROJECT=your-google-cloud-project
LAB_GOOGLE_LOCATION=your-allowed-region
LAB_MODEL=your-allowed-gemini-model-id
```

Use an exact model ID and region that your project permits. The presets are conveniences, not a guarantee of access. If your organization supplied an existing ADC file, skip login and set its **absolute path** in `.env`:

```dotenv
GOOGLE_APPLICATION_CREDENTIALS=/absolute/path/application_default_credentials.json
```

Otherwise leave that variable unset: the Google SDK finds your normal ADC. Credentials stay on the controller and are not mounted in project containers. `.env` is ignored by Git; do not paste credentials into project chat.

Set `LAB_INPUT_USD_PER_MILLION` and `LAB_OUTPUT_USD_PER_MILLION` to your applicable model prices if you want estimated cost limits. Zero means **unknown**, not free. The initial project budget is USD 30, unlimited tokens and 5 GB of project storage; the UI lets you change these limits. Cost estimates do not replace your provider's billing controls.

**Local-only alternative:** after setup, install one model:

```bash
.venv/bin/python scripts/install_local_models.py --model qwen3-coder
```

Then set `LAB_PROVIDER=local` and `LAB_LOCAL_MODEL=qwen3-coder` in `.env`. Gemini credentials are unnecessary for local-only use. This optional download is large; [the local-model guide](docs/local-models.md) covers hardware, other presets and limitations. There is no automatic cloud fallback.

### 4. Check and start

```bash
.venv/bin/python scripts/doctor.py --sandbox --network
./scripts/start.sh
```

Open **http://127.0.0.1:8001**. Keep this terminal open; `Ctrl-C` stops the controller. For another port: `./scripts/start.sh --port 8002`. The launcher always uses this checkout's configuration and environment, even when called from another directory.

The diagnostic checks configuration, data-directory access, the image, a real sandbox command, shared files, Python/pip and HTTPS access to PyPI. It removes its temporary container and files. It makes **no model request** and does not prove that Vertex will permit your selected model. Without `--network`, the sandbox check does not contact PyPI; without `--sandbox`, no test container is started.

In the UI, open the model settings and use **Test connection** before starting your first project. This makes a small real inference request; cloud providers may bill it. Then create a project and give the director your objective.

## Everyday use

- Write in the room to talk to the director. Use `@Name` for a specific agent, `@all` for the team, or click an agent for a direct conversation.
- Choose each agent's model and thinking level on its card. Children inherit the parent's model. Gemini agents can work alongside one local model type per team.
- Use **Activity** for command output, **Memory** for notes and archives, and **Decision graph / Timeline** to trace recorded exchanges, actions and results.
- Attach files or ask agents to publish their results directly in chat. The explorer edits the actual project files.
- To run generated code yourself, ask the director for an environment/install/launch script and execute it in your own terminal. There is no integrated host terminal.
- Use **Stop / Resume** to pause and resume work explicitly. Typing “stop” is a message for the agent to interpret.

See [the detailed user guide](docs/usage.md) for routing, collaboration, memory, execution and limits. The interface is in English; agents can converse in your language.

## Data, updates and background operation

Everything persistent lives under `data/` by default (`LAB_DATA_DIR` can set another path):

| Location | Contents |
| --- | --- |
| `data/projects/<id>/` | Actual workspace, bind-mounted into the project container as `/project` |
| `data/control.sqlite` | Messages, agents, events, state and memory index |
| `data/history/`, `data/assets/`, `data/runtime/` | Context archives, original attachments and command logs |
| `data/inference.json` | Saved model defaults, which override the corresponding `.env` values |
| `data/local-inference/` | Optional model weights, engine and GPU server logs |
| `data/backups/` | Backups made by storage migrations |

Project deletion removes its operational data and files. SQLite returns free space progressively while the controller is idle. Separately retained backups still contain their historical copies.

**Update:** pause active projects, stop the controller, back up `.env` and `data/`, then:

```bash
git pull --ff-only
./scripts/setup.sh
.venv/bin/python scripts/doctor.py --sandbox
./scripts/start.sh
```

Rebuilding the image does not replace containers already used by existing projects; new projects use the rebuilt image. Do not delete old containers during active work.

For background startup, backups, moving to another machine, SSH access and troubleshooting, see [Operations](docs/operations.md). The web server is intentionally loopback-only and has no multiuser authentication; use an SSH tunnel for remote access.

## Development and validation

```bash
uv sync --locked --extra dev
uv run --locked --extra dev ruff check src tests scripts/setup_install.py scripts/doctor.py
uv run --locked --extra dev pytest -q -m 'not integration and not live'
# Optional real-container suite, after configuring .env and building the image:
LAB_CONTAINER_TESTS=1 uv run --locked --extra dev pytest tests/test_sandbox.py -q
```

Live-provider scripts under `scripts/check_*live*.py` make real inference requests and may incur costs; they are not part of installation. No provider success is simulated by the installer or diagnostic.

Further reading: [architecture](docs/architecture.md), [memory](docs/memory.md), [collaboration events](docs/event-collaboration.md), [local inference](docs/local-models.md), [validation history](docs/validation.md). The VS Code extension is an experimental prototype, not required for the web application.
