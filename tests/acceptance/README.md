# Acceptance checks

These scripts exercise real browser, provider or container integrations beyond the automated pytest suite. They are **not required to install or run THELAB**, and are not collected by pytest because their names start with `check_`.

Run commands from the repository root after `uv sync --locked --extra dev`. Read the selected script's docstring and arguments first. Several browser checks expect Google Chrome at `/usr/bin/google-chrome`; container checks require the configured engine socket and sandbox image.

## Browser checks without model generation

Examples using isolated application instances and temporary projects:

```bash
uv run --locked --extra dev python tests/acceptance/check_file_editor_browser.py
uv run --locked --extra dev python tests/acceptance/check_workbench_browser.py
```

The first covers source editing, tabs, previews and conflicts. The second covers inline deliverables, history/graph and agent model controls. Other browser checks cover specific chat, memory and collaboration behaviors. Generated screenshots and reports go to `artifacts/`.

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
