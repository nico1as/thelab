# Installation

## Docker Compose: Windows, macOS and Linux

Install Git and a running container engine:

- **Windows:** [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) in **Linux containers** mode. Use PowerShell for the commands below. Docker manages its Linux backend; no separate Linux distribution or VM needs to be configured for THELAB.
- **macOS, Intel or Apple silicon:** [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/). Images build for the machine's architecture; no forced x86 emulation is configured.
- **Linux:** Docker Engine with the Compose plugin. Verify `docker info` and `docker compose version` work for your user.

Docker Desktop uses an internal Linux backend on Windows/macOS. This is part of Docker, not an additional VM installation. The controller and workers use the same Linux code and filesystem safeguards on every host. A host Python installation and `uv` are unnecessary for this installation route.

The containerized path has been exercised on Linux with a real engine, shared volumes, sandbox commands, restart recovery and Chrome previews. Physical Windows/macOS installations have not been executed in this development environment; see the validation notes at the end of this guide.

### 1. Clone, build and start

Use Docker Compose **2.24 or newer** (included in current Docker Desktop). These commands work in PowerShell and macOS/Linux terminals:

```bash
git clone https://github.com/nico1as/thelab.git
cd thelab
docker compose --profile build build
docker compose up -d thelab
```

Open **http://127.0.0.1:8001**. No `.env` file is required. The first build downloads Python dependencies and Linux packages.

Use a separate checkout if you already run a native Linux installation. Compose creates its own named data volume; it does not automatically import a native installation's `data/`.

### Models & connections

The first launch opens the connection screen. It remains available at the bottom of the left sidebar, even without a project.

| Connection | What you provide | Current adapter capabilities |
| --- | --- | --- |
| Gemini API | An AI Studio API key and model | Text, THELAB tools, supported native media and grounded search |
| OpenAI | An OpenAI API key and model | Text and THELAB tools through Responses API |
| Claude | An Anthropic API key and model | Text and THELAB tools through Messages API |
| Gemini · Vertex AI | An ADC JSON file, target Google project, allowed region and model | Text, THELAB tools, supported native media and grounded search |
| Claude · Vertex AI | The same Google ADC, target project and an allowed Claude model/endpoint | Text and THELAB tools; native media/search not yet enabled |
| Local | A reachable compatible server URL and served model alias | Existing local text/tool adapter; capabilities depend on the model |

Choose **Save connection**, or **Save & test** to make a small real inference request. Testing sends only a short probe, no project history, and executes no tools. An unconfigured provider does not prevent the controller from starting. No provider is used as an automatic fallback.

Listed model presets supply thinking and estimated token prices. Custom model IDs remain editable; set their contract prices in execution settings before relying on the USD ceiling. Zero means **unknown**, not free. The default operational context budget is 131,072 tokens, with up to 16,384 reserved for a cloud response. Adjust it to the selected model if needed. New projects start with USD 30, unlimited total tokens and 5 GB of storage. Estimates do not replace provider billing controls and may differ with caching, search charges or negotiated pricing.

API subscriptions for consumer chat applications are not API credentials. Use a key from the provider's developer console. Account permissions, billing, quotas and regional policies still apply. Source references: [Gemini API](https://aistudio.google.com/docs/get-started), [OpenAI Responses](https://developers.openai.com/api/docs/guides/migrate-to-responses), [Claude Messages](https://platform.claude.com/docs/en/api/messages/create).

**Vertex ADC:** the JSON file supplies authentication and may suggest a project (`project_id` or `quota_project_id`). A quota/billing project is not necessarily the target Vertex project. Review it in the UI; the region cannot be inferred from ADC. Use your organization's credentials procedure or [Google's ADC setup](https://docs.cloud.google.com/docs/authentication/set-up-adc-local-dev-environment). Authorized-user and service-account uploads are supported. Other ADC types can still use `GOOGLE_APPLICATION_CREDENTIALS` in advanced deployments.

**Local models:** in Docker Desktop use `http://host.docker.internal:18080/v1` for a server running on your host. On Linux, use a reachable private IP or configure the host gateway. The server must accept Docker connections. Compose does not install a native Metal or Windows GPU inference engine. See [Local models](local-models.md).

**Storage and existing installations:** public defaults live in `data/inference.json` (`/data/inference.json` in Compose); private keys and uploaded ADC live in `data/credentials/`. Keys are stored in files with owner-only permissions on Linux, never returned by the API or mounted into agent containers. This is filesystem protection, not encryption at rest. Protect your data volume and backups. Leave a key blank to keep it; enter a new key to replace it. Pause working agents before changing connections.

Existing `.env` values remain supported. Saved UI settings override only the public fields they contain, so old files without a Google project preserve the existing environment setting. Saved UI credentials take precedence over environment credentials. Old Compose installs can keep `.secrets/application_default_credentials.json`; uploads use the data volume instead. Google project/region values are preserved when selecting a different default provider. Existing agents retain their models; change an individual agent on its card.

### Claude on Vertex AI

Choose **Claude · Vertex AI** in **Models & connections**. Reuse the Google ADC already
configured for Gemini, or upload an ADC file; no Anthropic API key or Claude Code
installation/subscription is used. Confirm your target project and endpoint, then
choose `claude-sonnet-5-5` or `claude-opus-4-6` and use **Save & test**.

Both presets have a **1,000,000-token context budget**, with 16,384 tokens reserved
for the response within that budget. Thinking is Auto by default; Low, Medium and
High are also available. Select these presets on an agent's model picker to mix
Claude and Gemini in one team. Existing agents keep their previous selections.

The presets use the **eu multi-region endpoint** (`aiplatform.eu.rep.googleapis.com`).
Sonnet 5.5 supports `eu`, `us` and `global`, not single-region endpoints such as
`europe-west4`. Opus 4.6 can also use a supported single region. THELAB never retries
against another region or provider automatically. Standard EU input/output estimates
are $2.20/$11 per million tokens for Sonnet and $5.50/$27.50 for Opus; these are estimates,
not a billing guarantee. Review pricing if you change endpoints.

Google Cloud must enable the model for your project and grant the caller
`aiplatform.endpoints.predict`. Organization allowlists may need
`publishers/anthropic/models/claude-sonnet-5-5:predict`,
`publishers/anthropic/models/claude-opus-4-6:predict` and
`publishers/anthropic/models/count-tokens:predict`.
If token counting is unavailable, THELAB uses its existing conservative text estimate;
it does not silently drop history. A configured ADC file alone does not prove model access.

References: [Claude on Google Cloud](https://platform.claude.com/docs/en/build-with-claude/claude-models-on-google-cloud/google-managed),
[token counting and organization policy](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/partner-models/claude/count-tokens),
[Vertex list prices](https://assets.claude.com/a04aca860a54b7323e33f449706e9b43680e1346.pdf).

### Optional diagnostics and infrastructure settings

```bash
docker compose run --rm --no-deps thelab python scripts/doctor.py --sandbox --network
docker compose ps
docker compose logs -f thelab
```

The diagnostic creates and removes its own sandbox, tests shared files and HTTPS to PyPI, and checks configuration without generating model output. Pending model setup is informational; use **Save & test** to verify model access. New provider protocol and persistence tests run without paid calls; account-specific OpenAI/Claude/API-key Gemini access must be tested with your own key.

Only copy `.env.docker.example` to `.env` if you need infrastructure overrides such as ports or a local server address. Ordinary model setup is entirely in the browser.

Interactive HTML uses separate `*.localhost` origins on loopback port **8002**. Modern browsers resolve these addresses locally; they do not contact a public website. If a corporate proxy interferes, exempt localhost and its subdomains. `LAB_WEB_PORT` and `LAB_PREVIEW_PORT` change the published ports; restart Compose after changing them. Do not set both to the same port.

The controller has access to the Docker engine socket so it can create workers. Treat it as trusted software with engine-level authority. Workers do not receive that socket, the full data volume or your credentials. Docker Desktop security policies that prohibit engine-socket mounts must explicitly permit this deployment; THELAB does not bypass those policies.

### Data and lifecycle

Project workspaces live in **`./projects/<PROJECT_ID>/` on your machine**, shared in both directions with the controller at `/data/projects/` and with their sandbox at `/project`. SQLite, credentials, runtime logs and the managed Linux environments remain in the Compose **data volume**. Both survive controller recreation and `docker compose down`. Do not use `docker compose down -v` unless you intend to destroy the private data volume.

Use the UI explorer or open `projects/<PROJECT_ID>` directly in your local editor. To make an additional snapshot:

```bash
docker compose cp thelab:/data/projects/PROJECT_ID ./my-project
```

That command makes an additional copy; the `projects/` folder itself is already shared live. See [Shared project folders](shared-projects.md) for custom locations, concurrent edits and **migration from older installations**. Existing projects must be migrated before the upgraded controller starts. The native Linux alternative below continues to expose `data/projects/` directly on the host.

Use THELAB's **Stop** controls before shutting down if you want project commands stopped. Workers are managed by the controller and can survive stopping only the controller service. See [Operations](operations.md) for backups, updates and removal.

### Validation boundaries

The automated checks cover the actual containerized controller, isolated sibling mounts, files and SQLite surviving restart, command reconnection/stop, and HTML rendering through the published preview port. No model response is mocked or paid generation required for these checks. Tests ran on Linux/Podman's Docker-compatible API and Chrome. The official Compose CLI also started an isolated installation and ran the sandbox/PyPI diagnostic, with a test override for the host's Podman socket and SELinux configuration. Windows Docker Desktop, macOS Docker Desktop, Apple silicon builds and Safari/Edge still require acceptance on those platforms. Do not interpret an image build as a completed cross-platform hardware test.

---

## Native Linux alternative

- **Linux**, with Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). Setup installs Python 3.13 if there is no existing virtual environment; the application supports Python 3.11+.
- A running **[Docker Engine](https://docs.docker.com/engine/install/)** or **[Podman](https://podman.io/docs/installation)**, accessible by your normal user through a local Unix socket.
- For cloud inference: a provider API key, or Google ADC plus a permitted Vertex project/model.
- For local inference instead: an installed model server. The bundled installer targets Linux x86-64 with NVIDIA CUDA; see [local models](local-models.md).
- Internet access for initial installation and image downloads, and for Gemini or network tools during use. Allow disk space for the Python environment, container image and your project data; local model weights need tens of GB more.

This alternative runs the controller directly on Linux. Windows and macOS use the Docker Compose installation above; they do not run the Python controller natively.

### Install from a fresh clone

#### 1. Prepare your container engine

For Docker, verify that `docker info` succeeds **without sudo**. Follow the Docker installation instructions for your distribution if necessary.

For rootless Podman on a systemd distribution:

```bash
systemctl --user enable --now podman.socket
podman info
```

THELAB uses Podman's [Docker-compatible API socket](https://docs.podman.io/en/latest/markdown/podman-system-service.1.html). Setup detects the socket, rootless user mapping and SELinux. It does not change system policy or install a container engine.

#### 2. Clone and install

```bash
git clone https://github.com/nico1as/thelab.git
cd thelab
./scripts/setup.sh
```

If both engines are installed, select one with `./scripts/setup.sh --engine podman` or `--engine docker`. For an existing `.env`, its configured socket always takes precedence.

For a nonstandard local socket on first installation, use `LAB_DOCKER_HOST=unix:///absolute/path/engine.sock ./scripts/setup.sh`; that address is saved in the new `.env`.

Setup installs the dependencies locked in `uv.lock`, creates a private `.env` and builds `the-lab-sandbox:local`. It **preserves existing `.env` and project data**, uses the container build cache on subsequent runs and makes no model calls. The first image build can take several minutes. It never copies your credentials or project data into the image.

#### 3. Model setup

Configure **Models & connections** in the browser after starting the controller. No manual model settings are required in `.env`. Existing environment settings and Google ADC paths are preserved. All provider and credential rules above also apply to native installations.

For a local model on supported NVIDIA Linux machines, optionally install weights first:

```bash
.venv/bin/python scripts/install_local_models.py --model qwen3-coder
```

Then select the installed model from the UI. This is a large download; see [Local models](local-models.md). No cloud credentials are needed for local-only use.

#### 4. Check and start

```bash
.venv/bin/python scripts/doctor.py --sandbox --network
./scripts/start.sh
```

Open **http://127.0.0.1:8001**. Keep this terminal open; `Ctrl-C` stops the controller. For another port: `./scripts/start.sh --port 8010`. The launcher always uses this checkout's configuration and environment, even when called from another directory.

The diagnostic checks configuration, data-directory access, the image, a real sandbox command, shared files, Python/pip and HTTPS access to PyPI. It removes its temporary container and files. It makes **no model request** and does not prove that Vertex will permit your selected model. Without `--network`, the sandbox check does not contact PyPI; without `--sandbox`, no test container is started.

In the UI, open **Models & connections** and use **Save & test** before starting your first project. This makes a small real inference request; cloud providers may bill it. Then create a project and give the director your objective.

### Project compute resources

CPU and RAM limits, plus optional NVIDIA GPU access, are configured per project in
**Project settings → Sandbox compute**. See [sandbox compute](sandbox-compute.md)
for live updates, Docker/Podman GPU prerequisites and isolation details.
