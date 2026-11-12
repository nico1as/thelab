# Installation

## Docker Compose: Windows, macOS and Linux

Install Git and a running container engine:

- **Windows:** [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) in **Linux containers** mode. Use PowerShell for the commands below. Docker manages its Linux backend; no separate Linux distribution or VM needs to be configured for THELAB.
- **macOS, Intel or Apple silicon:** [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/). Images build for the machine's architecture; no forced x86 emulation is configured.
- **Linux:** Docker Engine with the Compose plugin. Verify `docker info` and `docker compose version` work for your user.

Docker Desktop uses an internal Linux backend on Windows/macOS. This is part of Docker, not an additional VM installation. The controller and workers use the same Linux code and filesystem safeguards on every host. A host Python installation and `uv` are unnecessary for this installation route.

The containerized path has been exercised on Linux with a real engine, shared volumes, sandbox commands, restart recovery and Chrome previews. Physical Windows/macOS installations have not been executed in this development environment; see the validation notes at the end of this guide.

### 1. Clone and configure

```bash
git clone https://github.com/nico1as/thelab.git
cd thelab
```

On **macOS/Linux**:

```bash
cp -n .env.docker.example .env
mkdir -p .secrets
```

On **Windows PowerShell**:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.docker.example .env }
New-Item -ItemType Directory -Force .secrets | Out-Null
```

Use a separate checkout if you already run a native Linux installation. Keep its `.env`, data directory and controller unchanged. Compose creates its own named data volume; it does not automatically import a native installation's `data/`.

Edit `.env` with your actual Vertex configuration:

```dotenv
LAB_PROVIDER=gemini
LAB_GOOGLE_PROJECT=your-google-cloud-project
LAB_GOOGLE_LOCATION=your-allowed-region
LAB_MODEL=your-allowed-gemini-model-id
```

Set the applicable input/output prices before relying on the estimated USD budget. The model and region must be permitted by your organization's policy.

### 2. Provide Gemini credentials, or select local inference

For Gemini, obtain an ADC file using your organization's procedure or [Google's ADC setup](https://docs.cloud.google.com/docs/authentication/set-up-adc-local-dev-environment). `gcloud auth application-default login` is the usual local login command. Copy the ADC file into the ignored `.secrets` directory; **do not paste the token into `.env` or chat**.

On **macOS/Linux**, substituting your actual ADC path:

```bash
cp /absolute/path/application_default_credentials.json .secrets/application_default_credentials.json
chmod 700 .secrets
chmod 600 .secrets/application_default_credentials.json
```

On **Windows PowerShell**, substituting your actual ADC path:

```powershell
Copy-Item 'C:\path\application_default_credentials.json' '.secrets\application_default_credentials.json'
```

The file is mounted read-only into the controller. It is excluded from Git and image builds, and never mounted into agent sandboxes. If you refresh/recreate the original ADC file later, replace this copy as well. Keep `.secrets` in your private user directory; on Windows use normal user-folder access controls.

For **local-only inference**, no ADC file is required. Keep the empty `.secrets` directory and configure an existing compatible server on your machine:

```dotenv
LAB_PROVIDER=local
LAB_LOCAL_BASE_URL=http://host.docker.internal:18080/v1
LAB_LOCAL_MODEL=your-served-model-alias
```

`host.docker.internal` is Docker Desktop's host address, not the controller container's loopback. The model server must accept connections from Docker. On Linux, use an explicit reachable private IP or configure the host gateway. See [Local models](local-models.md) for GPU and adapter limitations. The Compose installation does not automatically install a native Apple Metal or Windows GPU inference engine.

### 3. Build, check and start

These commands are the same in PowerShell and macOS/Linux terminals:

```bash
docker compose --profile build build
docker compose run --rm --no-deps thelab python scripts/doctor.py --sandbox --network
docker compose up -d thelab
```

The first build downloads Python dependencies and Linux packages. The diagnostic creates and removes its own sandbox, tests shared files and HTTPS to PyPI, and checks provider configuration without generating model output. It does not validate model permissions; use **Test connection** in the UI for that small real request.

Open **http://127.0.0.1:8001**. The controller runs in the background. Inspect it with:

```bash
docker compose ps
docker compose logs -f thelab
```

Interactive HTML uses separate `*.localhost` origins on loopback port **8002**. Modern browsers resolve these addresses locally; they do not contact a public website. If a corporate proxy interferes, exempt localhost and its subdomains. `LAB_WEB_PORT` and `LAB_PREVIEW_PORT` change the published ports; restart Compose after changing them. Do not set both to the same port.

The controller has access to the Docker engine socket so it can create workers. Treat it as trusted software with engine-level authority. Workers do not receive that socket, the full data volume or your credentials. Docker Desktop security policies that prohibit engine-socket mounts must explicitly permit this deployment; THELAB does not bypass those policies.

### Data and lifecycle

SQLite and workspaces live in the Compose **data volume** under `/data`. They survive controller recreation and `docker compose down`. Do not use `docker compose down -v` unless you intend to destroy the volume.

You can use the UI explorer or copy files out without installing anything in the container:

```bash
docker compose cp thelab:/data/projects/PROJECT_ID ./my-project
```

This is an explicit copy, not a live synchronization. The native Linux alternative below continues to expose `data/projects/` directly on the host.

Use THELAB's **Stop** controls before shutting down if you want project commands stopped. Workers are managed by the controller and can survive stopping only the controller service. See [Operations](operations.md) for backups, updates and removal.

### Validation boundaries

The automated checks cover the actual containerized controller, isolated sibling mounts, files and SQLite surviving restart, command reconnection/stop, and HTML rendering through the published preview port. No model response is mocked or paid generation required for these checks. Tests ran on Linux/Podman's Docker-compatible API and Chrome. The official Compose CLI also started an isolated installation and ran the sandbox/PyPI diagnostic, with a test override for the host's Podman socket and SELinux configuration. Windows Docker Desktop, macOS Docker Desktop, Apple silicon builds and Safari/Edge still require acceptance on those platforms. Do not interpret an image build as a completed cross-platform hardware test.

---

## Native Linux alternative

- **Linux**, with Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). Setup installs Python 3.13 if there is no existing virtual environment; the application supports Python 3.11+.
- A running **[Docker Engine](https://docs.docker.com/engine/install/)** or **[Podman](https://podman.io/docs/installation)**, accessible by your normal user through a local Unix socket.
- For Gemini: a Google Cloud project with billing, Vertex AI access, an allowed model/region and Application Default Credentials (ADC).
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

#### 3. Configure your model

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

Then set `LAB_PROVIDER=local` and `LAB_LOCAL_MODEL=qwen3-coder` in `.env`. Gemini credentials are unnecessary for local-only use. This optional download is large; [the local-model guide](local-models.md) covers hardware, other presets and limitations. There is no automatic cloud fallback.

#### 4. Check and start

```bash
.venv/bin/python scripts/doctor.py --sandbox --network
./scripts/start.sh
```

Open **http://127.0.0.1:8001**. Keep this terminal open; `Ctrl-C` stops the controller. For another port: `./scripts/start.sh --port 8002`. The launcher always uses this checkout's configuration and environment, even when called from another directory.

The diagnostic checks configuration, data-directory access, the image, a real sandbox command, shared files, Python/pip and HTTPS access to PyPI. It removes its temporary container and files. It makes **no model request** and does not prove that Vertex will permit your selected model. Without `--network`, the sandbox check does not contact PyPI; without `--sandbox`, no test container is started.

In the UI, open the model settings and use **Test connection** before starting your first project. This makes a small real inference request; cloud providers may bill it. Then create a project and give the director your objective.
