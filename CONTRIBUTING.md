# Development

Use the [installation guide](docs/installation.md) to prepare a local checkout. Install development dependencies with:

```bash
uv sync --locked --extra dev
```

## Repository layout

```text
src/the_lab/       Controller, model adapters, execution and browser assets
tests/            Automated regression tests
  acceptance/     Explicit browser, container and real-provider checks
scripts/          Installation, diagnostics, startup and optional local inference
docs/             User, deployment and architecture documentation
Dockerfile.sandbox
Dockerfile        Containerized controller
compose.yaml      Docker Desktop / Engine deployment
pyproject.toml
uv.lock
```

`.env`, `.venv`, project data, downloads, logs and generated validation artifacts are ignored by Git. Runtime dependencies are locked in `uv.lock`; do not replace a locked install with unbounded dependency upgrades.

Historical incident reports, project-specific diagnostics and the retired VS Code prototype are not part of the current tree. Earlier versions remain in Git history. Browser libraries under `src/the_lab/static/vendor/` are runtime dependencies: keep their licenses and provenance manifests when updating them.

## Checks

From the repository root:

```bash
uv run --locked --extra dev ruff check src tests scripts/setup_install.py scripts/doctor.py
uv run --locked --extra dev pytest -q -m 'not integration and not live'
bash -n scripts/setup.sh scripts/start.sh
```

The automated suite tests storage, routing, context handling, tool contracts and application behavior. It does not establish model quality or prove a long autonomous research run succeeds.

Real container tests require the configured socket and sandbox image:

```bash
LAB_CONTAINER_TESTS=1 uv run --locked --extra dev pytest tests/test_sandbox.py -q
```

Browser and provider acceptance scripts are explicit opt-in checks; see [their guide](tests/acceptance/README.md). Do not run every script as a batch: some make paid calls, download data or use a running controller.

## Scope changes carefully

Preserve human stop/resume controls, private-channel boundaries, durable delivery and visible tool failures. Keep provider/network failures distinguishable from successful work. Changes to the execution layer should be checked with real processes; changes to rendering should be exercised in a real browser.

For installation changes, validate a separate fresh checkout. Check that setup preserves `.env` and data, and that the diagnostic removes its own temporary container. Never use production projects as disposable fixtures.

## Documentation

The README introduces the product and the shortest installation path. Detailed procedures belong in `docs/`; test outputs and screenshots belong in ignored `artifacts/`. Update relative links when moving files. Avoid machine-specific absolute paths, credentials, project IDs and dated incident narratives in user-facing guides.
