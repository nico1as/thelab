"""Shared resource announcements and advisory claims, backed by existing records.

No filesystem locks, inferred dataset semantics or background discovery. Presence
is observed; readiness is explicitly published. Claims coordinate willing peers.
"""

import hashlib
import json
import os
import time
from email.parser import BytesHeaderParser
from pathlib import Path

from . import files

ACTIVE_JOBS = {'starting', 'running'}
SHARED_PYTHON = '.thelab/venv'


class Resources:
    def __init__(self, store, root, *, shared_projects=False):
        self.store, self.root = store, root
        self.shared_projects = shared_projects

    def workspace(self, pid):
        self.store.get(pid, 'project')
        return self.root / 'projects' / pid

    def path(self, pid, name):
        root = self.workspace(pid).resolve()
        name = str(Path(name).relative_to('/project')) if Path(name).is_relative_to('/project') else name
        # Only the advertised shared Python environment is exposed from internal storage.
        if name.rstrip('/') == SHARED_PYTHON:
            if self.shared_projects:
                internal = self.root / 'runtime' / pid / 'environment'
                target = internal / 'venv'
                if internal.is_symlink() or target.is_symlink() or not target.resolve().is_relative_to(internal.resolve()):
                    raise ValueError('Shared environment must stay inside project runtime storage')
                return SHARED_PYTHON, target
            target = root / SHARED_PYTHON
            if not target.resolve().is_relative_to(root) or target.is_symlink():
                raise ValueError('Shared environment must stay inside the project')
        else:
            target = files.safe_path(root, name)
        return str(target.relative_to(root)), target

    @staticmethod
    def key(pid, path):
        return hashlib.sha256(('resource:' + pid + ':' + path).encode()).hexdigest()[:16]

    def records(self, pid):
        # Resource rows contain no large histories. Pagination happens after optional path filtering.
        with self.store.lock:
            rows = self.store.db.execute("SELECT data FROM records WHERE kind='resource' AND project=? ORDER BY created",
                                         (pid,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def current_claim(self, record):
        claim = record.get('claim')
        if not claim:
            return None
        if claim.get('job_id'):
            job = self.store.get(claim['job_id'], 'job')
            if job['status'] not in ACTIVE_JOBS:
                return None
            return claim  # A closed/failed owner can still have a process shutting down.
        if claim['owner'] != 'human':
            owner = self.store.get(claim['owner'], 'agent', metadata_only=True)
            if owner['status'] in {'closed', 'failed'}:
                return None
        return claim

    def observe(self, pid, path):
        try:
            _, target = self.path(pid, path)
            stat = target.stat()
            return {'exists': True, 'type': 'directory' if target.is_dir() else 'file',
                    'bytes': stat.st_size if target.is_file() else None, 'modified': stat.st_mtime}
        except FileNotFoundError:
            return {'exists': False}
        except (OSError, ValueError) as exc:
            return {'exists': False, 'error': str(exc)}

    def present(self, record):
        observation = self.observe(record['project_id'], record['path'])
        claim = self.current_claim(record)
        last_job = self.store.get(record['last_job'], 'job') if record.get('last_job') else None
        return {**record, 'active_claim': claim, 'observed': observation,
                'status': 'in_use' if claim else 'missing' if not observation['exists'] else
                    'published' if record.get('published') else 'unverified',
                'job': {k: last_job.get(k) for k in ('id', 'agent_id', 'status', 'exit_code', 'error')}
                       if last_job else None}

    @staticmethod
    def overlaps(first, second):
        a, b = Path(first), Path(second)
        return a.is_relative_to(b) or b.is_relative_to(a)

    def update(self, pid, actor, operation, path, *, label='', note='', source='', revision=None):
        if operation not in {'claim', 'publish', 'release'}:
            raise ValueError('Unknown resource operation')
        if not path or len(path) > 1000 or len(label) > 120 or len(note) > 4000 or len(source) > 2000:
            raise ValueError('Provide a path; label, note and source must fit their documented limits')
        if actor != 'human' and self.store.get(actor, 'agent', metadata_only=True)['project_id'] != pid:
            raise ValueError('Agent belongs to another project')
        path, _ = self.path(pid, path)
        if operation == 'claim' and not note.strip():
            raise ValueError('Describe the shared work you intend to do in note')
        with self.store.transaction():
            records = self.records(pid)
            old = next((r for r in records if r['path'] == path), None)
            if revision is not None and (not old or old['revision'] != revision):
                raise ValueError('Resource changed; refresh it before updating')
            held = self.current_claim(old) if old else None
            if operation == 'claim':
                conflicts = [r for r in records if (c := self.current_claim(r)) and c['owner'] != actor
                             and (self.overlaps(r['path'], path) or source and source == r.get('source'))]
                if conflicts:
                    return {'acquired': False, 'conflicts': [self.present(r) for r in conflicts],
                            'notice': 'A colleague already announced this work. Inspect their job or message them. '
                                      'Claims do not lock the filesystem or prohibit an agreed collaboration.'}
                if held and held.get('job_id'):
                    raise ValueError('A command still uses this resource; inspect or wait for it first')
            elif held and held['owner'] != actor and actor != 'human':
                raise ValueError('Only its current owner or the human can update a claimed resource')
            if operation in {'publish', 'release'} and held and held.get('job_id'):
                raise ValueError('The linked command is still active. Wait for it or stop it before releasing/publishing')
            if operation == 'release' and old is None:
                raise ValueError('Unknown resource')
            if operation == 'publish' and not self.observe(pid, path)['exists']:
                raise ValueError('Path is missing or inaccessible; presence is required to publish it')
            data = {**(old or {}), 'path': path, 'label': label or (old or {}).get('label') or path,
                    'note': note or (old or {}).get('note', ''), 'source': source or (old or {}).get('source', ''),
                    'updated': time.time(), 'updated_by': actor, 'revision': (old or {}).get('revision', 0) + 1}
            if operation == 'claim':
                data.update(claim={'owner': actor, 'note': note, 'since': time.time()}, published=False)
            else:
                data['claim'] = None
                if operation == 'publish':
                    data.update(published=True, published_by=actor, published_at=time.time())
            record = self.store.patch(old['id'], **{k: v for k, v in data.items() if k != 'id'}) if old else self.store.put(
                'resource', pid, data, self.key(pid, path))
            self.store.event(pid, 'resource.updated', {'id': record['id'], 'path': path, 'operation': operation, 'by': actor})
        related = [self.present(r) for r in records if r['path'] != path and source and source == r.get('source')]
        return {'acquired': operation == 'claim', 'resource': self.present(record), 'same_source': related,
                'notice': 'Public project coordination. Publication is a declared result, not validation of the data.'}

    def bind(self, pid, aid, paths, job_id):
        """Called inside the same transaction that creates the job, before launch."""
        normalized = list(dict.fromkeys(self.path(pid, path)[0] for path in paths))
        with self.store.transaction():
            for path in normalized:
                try:
                    resource = self.store.get(self.key(pid, path), 'resource')
                except KeyError:
                    raise ValueError('Claim the resource before linking a command: ' + path) from None
                claim = self.current_claim(resource)
                if not claim or claim['owner'] != aid or claim.get('job_id'):
                    raise ValueError('Resource is not held by you or already has an active command: ' + path)
                self.store.patch(resource['id'], claim={**claim, 'job_id': job_id}, last_job=job_id,
                                 revision=resource['revision'] + 1, updated=time.time())
        return normalized

    def release_finished_turn(self, pid, aid):
        with self.store.transaction():
            for resource in self.records(pid):
                claim = resource.get('claim')
                if claim and claim['owner'] == aid and not claim.get('job_id'):
                    self.store.patch(resource['id'], claim=None, revision=resource['revision'] + 1, updated=time.time())
                    self.store.event(pid, 'resource.updated', {'id': resource['id'], 'operation': 'turn_ended', 'by': aid})

    def summary(self, pid, limit=12):
        records = sorted(self.records(pid), key=lambda r: r.get('updated', r['created']), reverse=True)
        active = [(r, c) for r in records if (c := self.current_claim(r))]
        chosen = [r for r, _ in active] + [r for r in records if not self.current_claim(r)]
        return {'total': len(records), 'active_claims': len(active), 'shown': min(limit, len(records)),
                'entries': [{'path': r['path'], 'label': r['label'],
                             'claim': {k: c[k] for k in ('owner', 'job_id') if k in c}
                                      if (c := self.current_claim(r)) else None,
                             'published': r.get('published', False)}
                            for r in chosen[:limit]],
                'read_more': 'resources operation=inspect for full notes, current path presence, jobs and remaining pages. '
                             'Claims are cooperative; agree with colleagues before changing shared data or dependencies.'}

    def inspect(self, pid, path='', offset=0, limit=30):
        scope = self.path(pid, path)[0] if path else None
        records = sorted(self.records(pid), key=lambda r: r.get('updated', r['created']), reverse=True)
        if scope is not None:
            records = [r for r in records if self.overlaps(scope, r['path'])]
        offset, limit = max(0, offset), min(100, max(1, limit))
        root = self.workspace(pid)
        # Shallow discovery only. Never recursively scan datasets or package trees at each turn.
        entries = []
        with os.scandir(root) as children:
            for entry in children:
                if entry.name in files.IGNORED or entry.is_symlink():
                    continue
                try:
                    entries.append({'path': entry.name, 'type': 'directory' if entry.is_dir() else 'file'})
                except OSError:
                    continue
        env_paths = [SHARED_PYTHON, '.venv', 'venv', 'env', *(r['path'] for r in records)]
        envs = []
        for env in dict.fromkeys(env_paths):
            try:
                _, directory = self.path(pid, env)
                cfg = directory / 'pyvenv.cfg'
                if cfg.is_file() and not cfg.is_symlink():
                    envs.append({'path': env, 'type': 'python_venv', 'shared_default': env == SHARED_PYTHON})
            except (OSError, ValueError):
                continue
        if not any(e['path'] == SHARED_PYTHON for e in envs):
            envs.insert(0, {'path': SHARED_PYTHON, 'type': 'python_venv', 'shared_default': True, 'not_created': True})
        return {'items': [self.present(r) for r in records[offset:offset+limit]], 'total': len(records),
                'offset': offset, 'has_more': offset + limit < len(records), 'environments': envs,
                'workspace_entries': sorted(entries, key=lambda e: e['path'])[offset:offset+limit],
                'workspace_total': len(entries), 'workspace_has_more': offset + limit < len(entries),
                'jobs': self.store.active_jobs(pid),
                'notice': 'Path presence is observed, readiness is declared. Directory sizes are not recursively computed. '
                          'Only supervised jobs are listed; this is not an OS-wide process monitor. '
                          'Use chat to agree on collaboration. Shared files are never locked by resource claims.'}

    def packages(self, pid, path=SHARED_PYTHON, offset=0, limit=100):
        path, directory = self.path(pid, path)
        cfg = directory / 'pyvenv.cfg'
        if not cfg.is_file() or cfg.is_symlink():
            raise ValueError('No Python virtual environment at this path yet')
        with cfg.open() as handle:
            inherited = any(line.strip().lower().replace(' ', '') == 'include-system-site-packages=true'
                            for line in handle.read(16000).splitlines())
        entries = []
        for metadata in directory.glob('lib/python*/site-packages/*.dist-info/METADATA'):
            if not metadata.resolve().is_relative_to(directory.resolve()) or metadata.is_symlink():
                continue
            try:
                with metadata.open('rb') as f:
                    headers = BytesHeaderParser().parsebytes(f.read(32768))
                if headers.get('Name') and headers.get('Version'):
                    entries.append({'name': str(headers['Name']), 'version': str(headers['Version'])})
            except OSError:
                continue  # An installation may be replacing this metadata concurrently.
        entries.sort(key=lambda e: (e['name'].lower(), e['version']))
        offset, limit = max(0, offset), max(1, min(200, limit))
        return {'path': path, 'packages': entries[offset:offset+limit], 'total': len(entries),
                'offset': offset, 'has_more': offset + limit < len(entries), 'observed_at': time.time(),
                'includes_system_site_packages': inherited, 'scope': 'venv-local distribution metadata',
                'notice': 'Only metadata stored in this venv is listed. Inherited system packages and PYTHONPATH '
                          'entries are not included; absence here does not mean a package is unavailable. '
                          'Use python -m pip list in the sandbox for the effective environment, and actual imports '
                          'for compatibility. This read imports nothing and does not start a container.'}
