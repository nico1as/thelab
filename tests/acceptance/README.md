# Acceptance checks

These scripts exercise real browser, provider or container integrations beyond the automated pytest suite. They are **not required to install or run THELAB**, and are not collected by pytest because their names start with `check_`.

Run commands from the repository root after `uv sync --locked --extra dev`. Read the selected script's docstring and arguments first. Several browser checks expect Google Chrome at `/usr/bin/google-chrome`; container checks require the configured engine socket and sandbox image.

## Browser checks without model generation

Examples using isolated application instances and temporary projects:

```bash
uv run --locked --extra dev python tests/acceptance/check_file_editor_browser.py
uv run --locked --extra dev python tests/acceptance/check_workbench_browser.py
uv run --locked --extra dev python tests/acceptance/check_workbench_browser.py --shared-preview
uv run --locked --extra dev python tests/acceptance/check_connections_browser.py
```

The first covers source editing, tabs, previews and conflicts. The second covers inline deliverables, history/graph and agent model controls. Other browser checks cover specific chat, memory and collaboration behaviors. Generated screenshots and reports go to `artifacts/`.

`--shared-preview` verifies distinct `*.localhost` origins served on one port, as used by Compose.

The connection check covers fresh onboarding, private key persistence, ADC project suggestions and desktop/mobile display. Its deliberately nonfunctional test key exercises storage only; it does not test cloud inference or account access.

## Containerized installation

Build the controller image, then run this check on a Linux developer host with the engine and Chrome available:

```bash
docker compose --profile build build
uv run --locked --extra dev python tests/acceptance/check_docker_install.py
```

It creates an isolated controller, named volume and worker; verifies project mount isolation, SQLite/files and command reconnection after restart, command stop, and browser HTML rendering through a published port. It cleans its own containers and volume, uses no model calls and does not touch existing projects. `--image` selects another controller image tag. This checks the deployment mechanics, not Windows/macOS hardware compatibility; those platforms need their own fresh-clone acceptance.

## Real inference checks

Provider checks invoke an actual model. Cloud requests can be billed; local checks consume GPU resources. Availability of credentials or a running local engine is not permission to run all of them automatically.

```bash
# Local preset, with the inference server available:
uv run --locked --extra dev python tests/acceptance/check_provider_live.py --provider local --model qwen3-coder
# Local coding with an actual sandbox:
uv run --locked --extra dev python tests/acceptance/check_local_coding.py --model qwen3-coder --seconds 600
```

Scripts with `live` in their name use real model requests; some require `--run`. Inspect model, region, budget and cleanup behavior before invoking one. `check_live.py` uses a running controller and deliberately leaves its diagnostic project for inspection; `check_resume.py` checks process restart. Neither belongs in an unattended installation check.

Historical replay tools tied to particular local incidents have been removed. Useful behavior is covered by the generic tests and isolated acceptance scenarios; older tools remain recoverable from Git history.
