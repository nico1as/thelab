# Operating THELAB

Start with the [fresh-clone instructions](../README.md). Run commands from the repository root. Use the section matching your installation; do not run a second controller against the same data.

## Docker Compose (Windows, macOS and Linux)

Start Docker Desktop or Docker Engine, then:

```bash
docker compose up -d thelab
docker compose ps
docker compose logs -f thelab
```

Open `http://127.0.0.1:8001`. Closing the browser does not stop work. Use the project's **Stop** control before shutting down if its commands must stop too: sandbox containers are created independently of Compose and can outlive the controller. `docker compose stop thelab` stops the controller; `docker compose up -d thelab` starts it again.

Private data lives in the Compose named volume. Active project files are shared with `./projects` on the host (or `LAB_PROJECTS_DIR`). Moving the checkout changes a relative bind source; preserve the existing folders and replace stopped project containers as described in [Shared project folders](shared-projects.md). Moving under a different Compose project name also selects a different volume. Keep the project name stable and never use two controllers with the same volume.

### Backup, restore and update

For a consistent backup, stop all project work in the UI, stop the controller, and copy its data out. These commands also work in PowerShell:

```bash
docker compose stop thelab
docker compose cp thelab:/data ./thelab-data-backup
```

Use a new backup directory each time. Preserve `.env` and `.secrets` separately in protected storage. Verify that the backup's `projects/` contains the host-shared workspaces; back up `LAB_PROJECTS_DIR` separately as well if your backup tool excludes nested mounts. A backup of the named volume alone does **not** contain the current shared project files. The data copy includes the database, private environments, workspaces and any local weights; it is not a snapshot of running processes. To restore into a new installation, build its images, run `docker compose create thelab`, then, with that controller stopped, copy the contents back with `docker compose cp ./thelab-data-backup/. thelab:/data` and ensure the restored `projects/` contents are in the configured host folder. Configure credentials on the destination, run the installation diagnostic, then start the controller. Machine-specific Python environments may need rebuilding.

After backing up, update with:

```bash
git pull --ff-only
docker compose --profile build build
docker compose run --rm --no-deps thelab python scripts/doctor.py --sandbox --network
docker compose up -d thelab
```

Existing worker containers retain their original sandbox image. Validate changes with a new project before replacing workers that contain running processes. Never delete the data volume during an update.

**First upgrade from volume-only workspaces:** use the [one-time shared-folder migration](shared-projects.md#existing-installations) before starting the new controller. It retains the originals and preserves the agents' managed environments. Subsequent updates do not need that migration.

### Troubleshooting and removal

- Inspect `docker compose logs thelab` and rerun the diagnostic for startup or sandbox failures. Verify Docker Desktop uses Linux containers and permits the controller's engine socket mount.
- Check `.secrets/application_default_credentials.json` for Gemini credentials. The controller sees `/secrets/...`, not the original path on Windows/macOS.
- HTML previews need the separate loopback port `8002` and `*.localhost` resolution. Keep both ports free; see [installation settings](installation.md).
- The base Compose deployment uses an external host inference server for local models. Host GPU access is not automatically configured inside the controller.

To remove the installation, stop work and preserve backups first. Remove only its project containers (`labio-<project-id>`), then run `docker compose down`. That command retains the data volume; adding `--volumes` deliberately destroys it. Do not use broad engine cleanup commands. Stored backup copies and original Google Cloud credentials are not erased by removing THELAB.

## Native Linux operation

The remaining commands apply to the native Linux installation. Run them as the same user that owns the installation, without `sudo`.

### What needs to be running?

1. Docker Engine or the Podman API socket.
2. The THELAB controller (`./scripts/start.sh`).
3. A browser opened at `http://127.0.0.1:8001`.

The controller creates a persistent container when a project first needs a command. The browser is only a client: closing its tab does not stop the team. Stopping the controller stops its model work and managed local inference, but existing sandbox commands can survive while their containers stay alive. Use **Stop** on the project before shutdown when you want its commands stopped too.

A second controller must not use the same data directory. Keep the checkout and data at a stable path: existing containers bind absolute paths from the host.

### Optional background service (systemd user)

First complete setup, run the diagnostic and test foreground startup. Stop that foreground controller before starting the service.

Create `~/.config/systemd/user/thelab.service` with the following content, replacing both occurrences of `/absolute/path/thelab` with your checkout path:

```ini
[Unit]
Description=THELAB collaborative workspace

[Service]
Type=simple
WorkingDirectory=/absolute/path/thelab
ExecStart=/absolute/path/thelab/scripts/start.sh
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
UMask=0077

[Install]
WantedBy=default.target
```

The application reads the checkout's `.env` itself; do not add it as a systemd `EnvironmentFile` or source it in a shell. For credentials exported only in your interactive shell, put the absolute `GOOGLE_APPLICATION_CREDENTIALS` path in `.env` instead. Likewise, record the container socket in `.env`.

```bash
systemctl --user daemon-reload
systemctl --user enable --now thelab.service
systemctl --user status thelab.service
journalctl --user -u thelab.service -f
```

Manage it with `systemctl --user stop thelab`, `start thelab` or `restart thelab`. Do not also run `start.sh` manually against the same installation. With rootless Podman, keep `podman.socket` enabled in the same user session.

By default this is a user-session service. To run it after logout and at boot, enable lingering for that user (`loginctl enable-linger "$USER"`, subject to your host's administrator policy). Docker must also be configured to start at boot, or Podman's user socket must be enabled. THELAB's installer does not alter system services or login policy.

### Access from another computer

Keep the controller on loopback. On your laptop:

```bash
ssh -N -L 8001:127.0.0.1:8001 your-user@your-linux-host
```

Open `http://127.0.0.1:8001` locally. Use an available local port if needed. The application has no user authentication or tenant isolation; do not expose port 8001 directly to the Internet or a shared network.

### Backup and restore

For a consistent backup of **both database and files**:

1. Pause all projects in the UI so their commands stop writing files.
2. Stop the controller (Ctrl-C, or `systemctl --user stop thelab`).
3. Copy the entire data directory and `.env` to protected backup storage. Include SQLite `-wal` and `-shm` files if present; copying only `control.sqlite` from a running controller can miss committed data.
4. Restart the controller. Resume projects explicitly when ready.

For the default `data/` location, this creates a private archive outside the checkout:

```bash
umask 077
tar -czf "../thelab-backup-$(date +%Y%m%d-%H%M%S).tar.gz" .env data
```

Adapt the path if `LAB_DATA_DIR` is customized. The archive can be large because it includes local model weights. Protect it like your projects and credentials. ADC files located outside the checkout are not included; authenticate separately on the destination machine.

To restore, keep the controller stopped, extract into a fresh installation, update host-specific paths in `.env`, then run `scripts/doctor.py --sandbox` before starting. Containers are recreated on the new host. **Running processes are not migrated**; inspect interrupted work before resuming. Per-project Python environments may contain machine-specific packages or paths and may need rebuilding. A SQLite backup is not a snapshot of a running training job.

Storage migration backups in `data/backups/before-sqlite-compaction-*` cover the database only. They are verified before migration and never automatically deleted. They are not a replacement for the full backup above. Remove old backup directories manually only after deciding they are no longer needed; deleting a project does not erase it from those historic backups.

### Updating

Pause, stop and back up first. Then:

```bash
git pull --ff-only
./scripts/setup.sh
.venv/bin/python scripts/doctor.py --sandbox
```

Start the controller using your chosen method. Setup keeps `.env`, installed local weights and project data. It does not pull new model weights or overwrite model choices saved in `data/inference.json` or on individual agents. It synchronizes runtime Python dependencies from the committed lockfile; developers can reinstall extras with `uv sync --locked --extra dev`.

The sandbox build updates the image tag. Existing project containers still use their original image. Prefer a new project to validate a changed image; replacing an old project's container stops its processes and should be done only after pausing it and preserving its files. Container removal must never include deletion of its bind-mounted workspace.

### Troubleshooting

| Symptom | Check / action |
| --- | --- |
| Browser cannot connect | Start the controller, inspect its terminal or service log. Docker running alone is insufficient. Check `curl --fail http://127.0.0.1:8001/api/health`. |
| Port already in use | Check whether THELAB is already running. Use a different port only for an independent installation/data directory. |
| Container socket unavailable or permission denied | Run `docker info` as your normal user, or enable `systemctl --user enable --now podman.socket`. Check `LAB_DOCKER_HOST` in `.env`; the Python SDK does not automatically follow later Docker CLI context changes. |
| Rootless Podman cannot write mounted files | Use `LAB_USERNS=keep-id`. Setup detects rootless Podman on first configuration. Run the real sandbox diagnostic. |
| Fedora/SELinux mount permissions | Set `LAB_SELINUX=true` so project mounts are relabeled. Do not disable SELinux or generate a broad allow policy to hide a mount/configuration error. |
| Sandbox image not found | Rerun `./scripts/setup.sh`; confirm it uses the same socket and `LAB_SANDBOX_IMAGE` as the controller. |
| Sandbox cannot reach PyPI | Run `scripts/doctor.py --sandbox --network`; check container DNS, host firewall and outbound HTTPS. Host connectivity alone does not prove container connectivity. |
| ADC cannot load | Use an absolute accessible path, or `gcloud auth application-default login`. `gcloud auth login` alone is not ADC setup. Do not put credential files inside project workspaces. |
| Vertex returns 403 / model or endpoint denied | Confirm the project, region, exact model ID and organization policy with your cloud administrator. THELAB cannot grant model access. |
| Model setting in `.env` appears ignored | Saved defaults in `data/inference.json` take precedence. Use the UI to change defaults; existing agents have their own settings. |
| Local model fails to load or runs slowly | Inspect `data/local-inference/server.log`, `nvidia-smi`, available RAM/VRAM and context size. Installation verifies downloads, not throughput or reasoning quality. |
| Budget/context/storage waiting card | Inspect the specific limit in project/model settings. Token context capacity is separate from the cost budget. |
| Database size stays large immediately after deletion | Reclamation runs in bounded batches during idle periods. Inspect `storage_maintenance` in `/api/health`; backups and local model weights occupy separate space. |

`doctor.py` checks the checkout's effective configuration, including saved model defaults. It makes no model-generation request and does not change project records. The optional sandbox test creates only its own uniquely named container and temporary directory.

### Removing an installation

Pause projects and stop/disable the controller service first. Preserve any needed workspaces and backups. Remove only containers belonging to this installation's projects (container names start with `labio-<project-id>`); do not use broad `docker system prune` commands. After deciding what to retain, remove the checkout and its configured data directory. GPU model weights are under that data directory by default. ADC credentials belong to your Google Cloud setup and are not removed by THELAB.

### Model settings and credentials

The UI stores public defaults in `data/inference.json` and private credentials in `data/credentials/` (both under `/data` in Compose). Include both in a protected backup when moving an installation. These files are not mounted into agent containers or tracked by Git. UI credentials override matching environment credentials. Existing `.secrets` mounts and `.env` values remain supported, but a fresh installation needs neither for cloud setup. Deleting a project does not delete workspace-wide provider connections.
