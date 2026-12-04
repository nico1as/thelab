"""One-time volume-to-host migration. Normal operation shares files, never copies them."""

import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path

from . import files

MIGRATION_COMMAND = 'docker compose --profile tools run --rm migrate-projects'


def project_records(root):
    database = root / 'control.sqlite'
    if not database.exists():
        return []
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind='project'")]


def check_shared_projects(settings):
    if not settings.shared_projects:
        return
    root = settings.data_dir.resolve()
    projects = project_records(root)
    for project in projects:
        directory = root / 'projects' / project['id']
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError(f"Shared folder for project {project['name']!r} is missing. "
                             'Existing volume files have NOT been deleted. Before upgrading, stop all '
                             'projects and the controller, then run: ' + MIGRATION_COMMAND +
                             '. If you changed LAB_PROJECTS_DIR, restore its existing project folders first.')
    if settings.containerized and projects:
        from .execution import Sandbox

        sandbox = Sandbox(settings)
        try:
            for project in projects:
                pid = project['id']
                container = sandbox.container(pid)
                if container and not sandbox.workspace_matches(container, pid, root / 'projects' / pid):
                    raise ValueError(f'Project {project["name"]!r} still has a sandbox bound to old storage. '
                                     'Stop project work and run: ' + MIGRATION_COMMAND)
        finally:
            if sandbox._client is not None:
                sandbox.client.close()


def copy_unique(source, destination):
    # Exclusive creation also detects A.py/a.py collisions on insensitive host filesystems.
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as src:
        if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
            raise ValueError(f'Unsupported special file in project: {source}')
        with open(destination, 'xb') as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
    shutil.copystat(source, destination)
    return destination


def publish_tree(source, destination, *, exclude_internal=False):
    """Copy to a private staging directory; never merge with an existing destination."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.thelab-migrate-', dir=destination.parent))
    try:
        def ignore(directory, names):
            return ['.thelab'] if exclude_internal and Path(directory) == source else []

        # A separate child lets copytree reject directory name collisions too.
        shutil.copytree(source, stage / 'files', symlinks=True, copy_function=copy_unique, ignore=ignore)
        files.operate(destination.parent, 'move', str(stage.relative_to(destination.parent) / 'files'),
                      destination.name)
    finally:
        shutil.rmtree(stage)


def migrate_files(source, destination, environment, receipt):
    """Restartable publication, with the original volume copy retained as a backup."""
    if source.is_symlink() or destination.is_symlink():
        raise ValueError('Project migration does not follow project-root symlinks')
    if (source / '.thelab').is_symlink() or environment.is_symlink():
        raise ValueError('Project migration does not follow internal environment symlinks')
    receipt.parent.mkdir(parents=True, exist_ok=True)
    if receipt.exists():
        record = json.loads(receipt.read_text())
        if record['destination'] != str(destination):
            raise ValueError('Migration destination changed; restore the configured project folder first')
        if record['phase'] == 'done':
            if not destination.is_dir():
                raise ValueError('Previously migrated project is missing; restore it from your backup')
            return
        stage = destination.parent / record['stage']
    else:
        if destination.exists():
            raise ValueError(f'{destination} already exists. Move it aside before migration; no files were overwritten.')
        stage = Path(tempfile.mkdtemp(prefix='.thelab-migrate-', dir=destination.parent))
        stage.rmdir()
        try:
            publish_tree(source, stage, exclude_internal=True)
            if (source / '.thelab').is_dir() and not environment.exists():
                publish_tree(source / '.thelab', environment)
        except BaseException:
            if stage.exists():
                shutil.rmtree(stage)
            raise
        record = {'destination': str(destination), 'stage': stage.name, 'phase': 'prepared'}
        files.write(receipt.parent, receipt.name, json.dumps(record))
    if stage.exists():
        files.operate(destination.parent, 'move', stage.name, destination.name)
    elif not destination.is_dir():
        raise ValueError('Incomplete migration: both staged and published project folders are missing')
    # If interrupted after rename, the prepared receipt permits finishing without recopying.
    files.write(receipt.parent, receipt.name, json.dumps({**record, 'phase': 'done'}))


def migrate(settings, destination=Path('/host-projects')):
    from .execution import Sandbox

    root = settings.data_dir.resolve()
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    sandbox = Sandbox(settings)
    try:
        if settings.containerized:
            # A paused project is insufficient if a second controller can still edit it.
            own = sandbox.client.containers.get(socket.gethostname())
            source = sandbox.mount_source(root)
            for other in sandbox.client.containers.list():
                if other.id != own.id and any(m['Source'] == source and m.get('RW') and
                    m['Destination'] == str(root) for m in other.attrs.get('Mounts', [])):
                    raise ValueError('Stop the controller before migrating its shared data volume.')
        pending = []
        for project in project_records(root):
            pid = project['id']
            if not re.fullmatch(r'[a-f0-9]{16}', pid):
                raise ValueError('Invalid project identifier in migration')
            source, target = root / 'projects' / pid, destination / pid
            receipt = root / 'workspace-migrations' / f'{pid}.json'
            container = sandbox.container(pid)
            old_container = container and any(m['Destination'] == '/project' and
                m['Source'] == sandbox.mount_source(source) for m in container.attrs['Mounts'])
            if receipt.exists() and json.loads(receipt.read_text())['phase'] == 'done' and not old_container:
                if not target.is_dir():
                    raise ValueError(f'Migrated folder {target} is missing; restore it before continuing')
                continue
            if not source.is_dir():
                if target.is_dir():  # New projects created directly in the shared folder.
                    continue
                raise ValueError(f'No workspace found for {project["name"]!r}')
            if not project.get('paused') or sandbox.running_commands(pid):
                raise ValueError(f'Stop project {project["name"]!r}, including terminals, before migration. '
                                 'No command was interrupted. Stop the controller too.')
            if container and not old_container:
                raise ValueError(f'{container.name} uses another workspace. Inspect its mounts before migration.')
            if container and container.labels.get('the-lab-io.project') != pid:
                raise ValueError('Refusing to remove a container not owned by this project')
            pending.append((project, source, target, receipt, container))
        for project, source, target, receipt, container in pending:
            migrate_files(source, target, sandbox.environment(project['id']), receipt)
            if container:
                container.remove(force=True)  # Paused, no running commands; recreated on explicit resume.
            print(f'Migrated {project["name"]}: {target.name}', flush=True)
        print('Project folders are shared in both directions. Original volume copies retained. '
              'Start the controller, then resume projects explicitly.', flush=True)
    finally:
        if sandbox._client is not None:
            sandbox.client.close()


if __name__ == '__main__':
    from .config import Settings

    migrate(Settings())
