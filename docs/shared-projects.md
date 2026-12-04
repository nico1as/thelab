# Project folders on your computer

Docker Compose shares `./projects` with THELAB on macOS, Windows and Linux. Each
project has a folder named after its ID, visible in the project URL and **Project
settings → Project folder**. Open it directly in VS Code, Finder or Explorer.

```text
thelab/
  compose.yaml
  projects/
    <project-id>/
      OBJECTIVE.md
      STATE.md
      src/
      ...
```

This is a writable [Docker bind mount](https://docs.docker.com/engine/storage/bind-mounts/),
not two copies reconciled by a background process. Edits, new files, renames and
deletions on either side affect the same workspace. No additional sync service,
host Python installation or paid Docker synchronized-file-share feature is needed.
Docker Desktop must be running for agents to work; host files remain usable when it stops.

Only the selected project is exposed to its agents. The rest of your machine, the
controller database and its credentials are not mounted into their containers.

## Choose the host folder

The default is `projects/` relative to `compose.yaml`. It is ignored by this repo's
Git and excluded from image builds. For another location, add one line to `.env`:

```dotenv
# macOS example
LAB_PROJECTS_DIR=/Users/yourname/Documents/thelab-projects
# Windows alternative — use forward slashes
# LAB_PROJECTS_DIR=C:/Users/yourname/Documents/thelab-projects
```

Docker Desktop must have access to that folder. Paths with spaces are supported
by Compose's structured bind mount. Use a local disk folder rather than a cloud
sync folder. Keep the path stable once agents are running. To move it later, stop
all project work and the controller, move the **whole existing directory**, change
the setting and remove only the stopped `labio-<PROJECT_ID>` containers belonging
to those projects. They are recreated on use with the new mounts. CPU/RAM/GPU
settings remain in the database. A stale mount is refused, never reused silently.

## Existing installations

Previous Compose versions stored project files only in the Docker data volume.
New installations need no migration. For an existing installation:

1. In the **old running interface**, pause every project and stop any remaining
   terminal sessions. Commands will not be restarted by migration.
2. Stop the controller and make a backup before updating:

   ```bash
   docker compose stop thelab
   docker compose cp thelab:/data ./thelab-before-shared-folders
   ```

3. Retrieve the new version and rebuild, retaining any corporate configuration:

   ```bash
   git pull --ff-only
   docker compose --profile build build
   ```

4. Set `LAB_PROJECTS_DIR` if desired, then run the one-time transfer:

   ```bash
   docker compose --profile tools run --rm migrate-projects
   docker compose up -d thelab
   ```

These commands work in PowerShell and macOS/Linux terminals. Resume projects
explicitly from the interface when ready.

The migration checks that the controller is stopped and projects are paused with
no supervised commands running. It copies into staging directories before
publishing, preserves code, Git history and symlinks, and moves the *copy* of each
managed Linux environment into private runtime storage. It removes only the idle
project containers whose mounts match the old workspace. The next command creates
their replacements. Original project directories stay in the data volume as a
pre-migration backup; they are no longer used or synchronized after migration.

An existing destination directory is **never merged or overwritten**. If the tool
reports one, move that local copy aside and rerun. A completed migration can be
rerun without overwriting subsequent local edits. Interrupted publication is
tracked in private migration receipts. Unsupported filenames, case collisions or
symlinks fail the copy rather than silently dropping files; the originals remain.

If the upgraded controller reports a missing shared folder, do not create an empty
project directory to silence it. Run the migration, or restore the existing shared
directory if you changed its path. The controller also refuses old sandbox mounts.

## Editing and running code

- THELAB's editor detects changes made since a file was opened and asks you to
  reload before saving a stale draft. An external editor or agent shell can still
  overwrite another concurrent write: coordinate edits in chat and use project Git
  for checkpoints. Sharing is not an automatic merge system or a backup.
- Deleting a project in THELAB deletes its active host folder too. Deleting a file
  in Finder/Explorer makes it disappear for agents. Pre-migration volume backups
  and separately created backups are not erased by project deletion.
- The agents' managed `.thelab/venv`, HOME and temporary files remain on the Linux
  volume, mounted at the same sandbox paths as before. A `.thelab` mount-point
  directory may appear on the host; it does not contain the Linux environment.
  To run code natively, ask the Director for a setup/run script and use a separate
  host environment. A Linux venv is not a macOS/Windows venv.
- Code, project notes, datasets and outputs are shared. Attachments uploaded to
  chat remain in private controller asset storage unless published into the
  workspace. Other environments explicitly created inside the project, such as
  `.venv` or `node_modules`, are shared too and may contain platform-specific files.
- Host filesystem rules apply: avoid names differing only in case, Windows reserved
  names and nonportable symlinks. Large numbers of small files may be slower on
  Desktop shares than in a Linux volume; the default agent environment avoids this
  overhead. See Docker's [file-sharing documentation](https://docs.docker.com/desktop/features/synchronized-file-sharing/).

Native Linux installations keep their existing `data/projects/` layout; this change
does not relocate their files or restart their running projects.

## Validation

`tests/acceptance/check_shared_projects.py` exercises a real containerized
controller, host bind mount and sibling sandbox: legacy migration, refusal while
the controller runs, refusal of an unmigrated upgrade, bidirectional edits/renames/
deletions, stale editor writes, a real pip install, restart persistence, new projects
and project deletion. No model calls or simulated containers are used. Filesystem
tests cover destination collisions and recovery after interrupted publication.

These checks run on Linux/Podman. Physical macOS/Windows Docker Desktop testing is
still required, especially for native file-sharing permissions, case sensitivity
and symlinks. A Linux test does not certify every Desktop filesystem behavior.
