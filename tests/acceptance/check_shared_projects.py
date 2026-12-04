"""Real host <-> controller <-> sandbox writes, migration and restart; no model calls.

Build the current controller image first. Uses isolated containers, volume and host
directory; never opens the developer's production database. Linux validates the
mount contract; run on Docker Desktop too to validate its native filesystem bridge.
"""

import argparse
import json
import socket
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import docker
import httpx

from the_lab.config import Settings

RUN_JOB = '''
import asyncio,json
from the_lab.config import Settings
from the_lab.execution import Sandbox
async def main():
 b=Sandbox(Settings()); p=PROJECT_ID; j=JOB_ID
 await b.start(p,b.root/'projects'/p,j,'set -eu; '+COMMAND,timeout=60)
 for _ in range(600):
  state=await b.inspect(p,j)
  if state['status']!='running':break
  await asyncio.sleep(.1)
 assert state['exit_code']==0,b.output(p,j)
 print(json.dumps({'exit_code':state['exit_code'],'output':b.output(p,j)['text']}))
asyncio.run(main())
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default='thelab-controller:local')
    args = parser.parse_args()
    settings = Settings()
    client = docker.DockerClient(base_url=settings.docker_host, timeout=120)
    nonce = uuid.uuid4().hex[:12]
    artifacts = Path('artifacts/shared-projects')
    artifacts.mkdir(parents=True, exist_ok=True)
    volume = client.volumes.create(name='thelab-shared-test-' + nonce)
    engine_socket = urlsplit(settings.docker_host).path
    containers, pids = [], []
    host = tempfile.TemporaryDirectory(prefix='shared-host-', dir=artifacts.resolve())
    shared = Path(host.name)
    mode = 'rw,z' if settings.selinux else 'rw'
    base_volumes = {volume.name: {'bind': '/data', 'mode': mode},
                    engine_socket: {'bind': '/var/run/docker.sock', 'mode': 'rw'}}
    base_env = {'LAB_CONTAINERIZED': 'true', 'LAB_DATA_DIR': '/data',
                'LAB_SELINUX': str(settings.selinux).lower(), 'LAB_CPUS': '1', 'LAB_MEMORY_MB': '512',
                'LAB_SANDBOX_IMAGE': settings.sandbox_image}
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    origin = f'http://127.0.0.1:{port}'

    def run(*, shared_mode=False, migration=False):
        mounts = dict(base_volumes)
        if shared_mode or migration:
            mounts[str(shared)] = {'bind': '/host-projects' if migration else '/data/projects', 'mode': mode}
        container = client.containers.run(args.image, detach=True, volumes=mounts,
            environment={**base_env, 'LAB_SHARED_PROJECTS': str(shared_mode or migration).lower()},
            command=['python', '-m', 'the_lab.workspace_storage'] if migration else None,
            ports={} if migration else {'8001/tcp': ('127.0.0.1', port)},
            security_opt=['label=disable'] if settings.selinux else [],
            labels={'thelab.acceptance': nonce})
        containers.append(container)
        return container

    def ready(container):
        for _ in range(200):
            try:
                response = httpx.get(origin + '/api/health', trust_env=False, timeout=1)
                response.raise_for_status()
                assert response.json()['status'] == 'ok', response.json()
                return
            except httpx.HTTPError:
                time.sleep(.1)
        raise RuntimeError(container.logs().decode())

    def job(controller, pid, command):
        code = RUN_JOB.replace('PROJECT_ID', repr(pid)).replace('JOB_ID', repr(uuid.uuid4().hex[:16]))
        code = code.replace('COMMAND', repr(command))
        result = controller.exec_run(['python', '-c', code])
        assert result.exit_code == 0, result.output.decode()
        return json.loads(result.output)

    try:
        legacy = run()
        ready(legacy)
        with httpx.Client(base_url=origin, trust_env=False, timeout=30) as api:
            response = api.post('/api/projects', json={'name': 'Host sharing acceptance', 'objective': ''})
            response.raise_for_status()
            pid = response.json()['id']
            pids.append(pid)
            api.post(f'/api/projects/{pid}/pause').raise_for_status()
        job(legacy, pid, "printf original > result.txt; printf preserved > .thelab/venv/acceptance-marker")
        worker = client.containers.get('labio-' + pid)
        old_worker = worker.id
        refused = run(migration=True)
        assert refused.wait(timeout=30)['StatusCode'] != 0
        assert b'Stop the controller' in refused.logs()
        legacy.stop(timeout=10)

        # A normal upgrade must not silently hide existing volume projects.
        blocked = run(shared_mode=True)
        assert blocked.wait(timeout=30)['StatusCode'] != 0
        assert b'migrate-projects' in blocked.logs()
        blocked.remove()
        containers.remove(blocked)

        migrated = run(migration=True)
        assert migrated.wait(timeout=120)['StatusCode'] == 0, migrated.logs().decode()
        assert (shared / pid / 'result.txt').read_text() == 'original'
        assert not (shared / pid / '.thelab').exists()
        # Repeat is harmless, including a host edit made since migration.
        (shared / pid / 'result.txt').write_text('edited on host')
        repeated = run(migration=True)
        assert repeated.wait(timeout=30)['StatusCode'] == 0, repeated.logs().decode()
        assert (shared / pid / 'result.txt').read_text() == 'edited on host'
        controller = run(shared_mode=True)
        ready(controller)
        result = job(controller, pid, "test \"$(cat result.txt)\" = 'edited on host'; "
                     "test \"$(cat .thelab/venv/acceptance-marker)\" = preserved; "
                     "printf 'written in sandbox' > result.txt; "
                     "mv result.txt renamed.txt; printf temp > /tmp/acceptance-temp; "
                     "python -m pip install --no-cache-dir six==1.17.0")
        assert result['exit_code'] == 0
        assert not (shared / pid / 'result.txt').exists()
        assert (shared / pid / 'renamed.txt').read_text() == 'written in sandbox'
        assert not (shared / pid / '.thelab/venv').exists()
        worker = client.containers.get('labio-' + pid)
        assert worker.id != old_worker
        mounts = {m['Destination']: m['Source'] for m in worker.attrs['Mounts']}
        assert mounts['/project'] == str(shared / pid)
        assert mounts['/project/.thelab'].startswith(volume.attrs['Mountpoint'] + '/runtime/')
        assert mounts['/tmp'].startswith(mounts['/project/.thelab'])
        assert set(mounts) == {'/project', '/project/.thelab', '/runtime', '/tmp', '/opt/lab-supervisor.py'}
        with httpx.Client(base_url=origin, trust_env=False, timeout=30) as api:
            project = api.get(f'/api/projects/{pid}').json()['project']
            assert project['paused'] and project['host_path'] == './projects/' + pid
            assert api.get(f'/api/projects/{pid}/file', params={'path': 'renamed.txt'}).json()['content'] == 'written in sandbox'
            # Existing optimistic editor conflict checks cover external writes too.
            (shared / pid / 'renamed.txt').write_text('newer host edit')
            conflict = api.put(f'/api/projects/{pid}/file', json={
                'path': 'renamed.txt', 'previous': 'written in sandbox', 'content': 'stale editor'})
            assert conflict.status_code == 409
            api.put(f'/api/projects/{pid}/file', json={
                'path': 'renamed.txt', 'previous': 'newer host edit', 'content': 'saved in UI'}).raise_for_status()
            assert (shared / pid / 'renamed.txt').read_text() == 'saved in UI'
            controller.restart(timeout=10)
            ready(controller)
            result = job(controller, pid, "python -c 'import six; print(six.__version__)'; rm renamed.txt")
            assert '1.17.0' in result['output']
            assert not (shared / pid / 'renamed.txt').exists()
            # New projects are created on the host without any migration step.
            fresh = api.post('/api/projects', json={'name': 'Fresh shared project', 'objective': ''}).json()
            pids.append(fresh['id'])
            assert (shared / fresh['id'] / 'OBJECTIVE.md').is_file()
            api.delete(f'/api/projects/{fresh["id"]}', params={'confirm': fresh['name']}).raise_for_status()
            assert not (shared / fresh['id']).exists()
        report = {'migration': True, 'refuses_live_controller': True, 'guards_unmigrated_upgrade': True,
                  'bidirectional_files': True, 'editor_conflict': True, 'private_linux_venv': True,
                  'restart_persistence': True, 'new_projects_and_deletion': True, 'model_calls': 0}
        (artifacts / 'result.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
    finally:
        for container in reversed(containers):
            (artifacts / (container.short_id + '.log')).write_bytes(container.logs())
            container.remove(force=True)
        for pid in pids:
            try:
                client.containers.get('labio-' + pid).remove(force=True)
            except docker.errors.NotFound:
                pass
        volume.remove()
        host.cleanup()
        client.close()


if __name__ == '__main__':
    main()
