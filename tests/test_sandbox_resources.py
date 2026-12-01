"""Compute controls checked against real containers, never a simulated GPU."""

import asyncio
import os

import httpx
import pytest
from pydantic import ValidationError

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.sandbox_resources import SandboxBusy, SandboxLimits
from the_lab.store import uid


def test_limits_reject_host_escape_and_invalid_values():
    for value in ({'cpus': float('nan'), 'memory_mb': 512},
                  {'cpus': 1, 'memory_mb': 0},
                  {'cpus': 1, 'memory_mb': 512, 'gpu': '/dev/sda'},
                  {'cpus': 1, 'memory_mb': 512, 'privileged': True},
                  {'cpus': 1, 'memory_mb': 512, 'volumes': {'/': '/host'}}):
        with pytest.raises(ValidationError):
            SandboxLimits.model_validate(value)


@pytest.mark.asyncio
async def test_resource_api_validates_project_and_input_before_engine(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    r = app.state.runtime
    r.closing = True
    p = r.project('Compute controls', '')
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            response = await client.put(f'/api/projects/{p["id"]}/sandbox', json={
                'cpus': 4, 'memory_mb': 4096, 'gpu': 'off', 'privileged': True})
            assert response.status_code == 422
            response = await client.put('/api/projects/missing/sandbox', json={
                'cpus': 4, 'memory_mb': 4096, 'gpu': 'off'})
            assert response.status_code == 404
        assert 'sandbox' not in r.store.get(p['id'])
    finally:
        await r.close()


@pytest.mark.integration
@pytest.mark.skipif(os.getenv('LAB_CONTAINER_TESTS') != '1', reason='Requires real container engine')
@pytest.mark.asyncio
async def test_real_resize_busy_protection_persistence_and_gpu_failure(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path))
    r.closing = True
    p = r.project('Resource acceptance', '')
    pid = p['id']
    s = r.sandbox
    workspace = r.workspace(pid)
    initial = {'cpus': 1.0, 'memory_mb': 512, 'gpu': 'off'}
    raised = {'cpus': 2.0, 'memory_mb': 1024, 'gpu': 'off'}
    try:
        result = await asyncio.to_thread(s.configure, pid, workspace, initial)
        assert result['effective'] == initial
        container = s.container(pid)
        config = container.attrs['HostConfig']
        assert config['ReadonlyRootfs'] and not config['Privileged']
        assert container.exec_run(['sh', '-c', "grep '^CapEff:' /proc/self/status"]).output.decode().strip().endswith('0000000000000000')
        mounts = container.attrs['Mounts']
        assert all(m['Destination'] in {'/project', '/runtime', '/tmp', '/opt/lab-supervisor.py'} for m in mounts)
        jid = uid()
        await s.start(pid, workspace, jid, 'echo preserved > evidence.txt; sleep 40', timeout=60)
        result = await asyncio.to_thread(s.configure, pid, workspace, raised)
        assert result['effective'] == raised
        assert (await s.inspect(pid, jid))['status'] == 'running'
        assert s.container(pid).id == container.id
        for requested in (initial, {**raised, 'gpu': 'nvidia'}):
            with pytest.raises(SandboxBusy):
                await asyncio.to_thread(s.configure, pid, workspace, requested)
        assert r.store.get(pid)['sandbox'] == raised
        await s.action(pid, jid, 'stop')
        for _ in range(50):
            if (await s.inspect(pid, jid))['status'] != 'running':
                break
            await asyncio.sleep(.1)
        await asyncio.to_thread(s.configure, pid, workspace, initial)
        restored = Runtime(r.s)
        try:
            assert restored.sandbox.limits(pid) == initial
        finally:
            await restored.close()
        # Exercise replacement/rollback with a real invalid GPU request on a host
        # without toolkit. GPU-equipped hosts verify successful CUDA startup instead.
        try:
            result = await asyncio.to_thread(s.configure, pid, workspace, {**initial, 'gpu': 'nvidia'})
        except Exception as exc:
            assert any(word in str(exc).lower() for word in ('nvidia', 'cdi', 'gpu', 'cuda')), str(exc)
            assert r.store.get(pid)['sandbox'] == initial
            assert s.container(pid).id == container.id
            assert s.rpc(pid, {'op': 'health'})['ready']
        else:
            assert result['effective']['gpu'] == 'nvidia'
            await asyncio.to_thread(s.configure, pid, workspace, initial)
        assert (workspace / 'evidence.txt').read_text().strip() == 'preserved'
        assert not [c for c in s.client.containers.list(all=True) if c.name.startswith('labio-'+pid+'-')]
    finally:
        await s.remove(pid)
        await r.close()
