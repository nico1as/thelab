import json
import socket

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.inference_catalog import LocalServer


def test_catalog_distinguishes_installed_files_and_keeps_custom_cloud_models(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as c:
        catalog = c.get('/api/inference/catalog').json()
        assert {p['id'] for p in catalog['presets']} >= {'qwen3-coder', 'qwen3.8-27b', 'gemini-2.5-pro', 'gemini-3.7-flash', 'gemma4-31b'}
        assert all(not p['installed'] for p in catalog['presets'] if p['settings']['provider'] == 'local')
        config = c.get('/api/inference').json()
        config.update(model='gemini-future-custom-id', google_location='eu')
        assert c.put('/api/inference', json=config).status_code == 200
        assert c.get('/api/health').json()['model'] == 'gemini-future-custom-id'
        result = c.post('/api/inference/local/start')
        assert result.status_code == 400  # No installed models; never adopt an external server.


def test_managed_router_uses_one_gpu_model_and_no_credentials(tmp_path):
    server = LocalServer(tmp_path, port=18081)
    model = server.root/'models'/'model.gguf'
    model.parent.mkdir(parents=True)
    model.write_bytes(b'configuration fixture, not weights')
    binary = server.root/'engine'/'llama-server'
    binary.parent.mkdir(parents=True)
    binary.write_text('configuration fixture, never executed')
    (server.root/'installed.json').write_text(json.dumps({
        'engine': {'binary': str(binary)},
        'models': [{'id': 'test-model', 'path': str(model), 'size': model.stat().st_size}],
    }))
    command, env = server.command()
    assert command[command.index('--models-max') + 1] == '1'
    assert command[command.index('--host') + 1] == '127.0.0.1'
    assert command[command.index('--port') + 1] == '18081'
    assert all(p['settings']['local_base_url'] == 'http://127.0.0.1:18081/v1'
               for p in server.catalog() if p['settings']['provider'] == 'local')
    preset = (server.root/'models.ini').read_text()
    assert 'n-gpu-layers = auto' in preset and 'fit = on' in preset
    assert 'ctx-size = 32768' in preset and 'load-on-startup = false' in preset
    assert 'GOOGLE_APPLICATION_CREDENTIALS' not in env
    model.unlink()
    assert not server.installed()


@pytest.mark.asyncio
async def test_managed_port_conflict_leaves_other_service_intact(tmp_path):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        server = LocalServer(tmp_path, port=listener.getsockname()[1])
        with pytest.raises(ValueError, match='LAB_LOCAL_SERVER_PORT'):
            await server.ensure()
        assert server.process is None
        await server.close()
        with socket.create_connection(listener.getsockname(), timeout=1):
            pass


def test_launch_failure_only_uses_current_log_segment(tmp_path):
    server = LocalServer(tmp_path)
    server.root.mkdir()
    log = server.root / 'server.log'
    log.write_text('Old launch: cudaMalloc failed: out of memory\n')
    server.log_offset = log.stat().st_size
    with log.open('a') as f:
        f.write("couldn't bind HTTP server socket\n")
    assert 'port 18080 is occupied' in str(server.failure('Exited'))
    server.log_offset = log.stat().st_size
    assert 'Exited' in str(server.failure('Exited'))


def test_managed_router_rejects_executable_outside_its_installation(tmp_path):
    server = LocalServer(tmp_path)
    server.root.mkdir(parents=True)
    (server.root/'installed.json').write_text(json.dumps({'engine': {'binary': '/usr/bin/true'}, 'models': []}))
    with pytest.raises(ValueError, match='missing'):
        server.command()


@pytest.mark.asyncio
async def test_working_agents_block_model_switch_and_probe(tmp_path):
    import asyncio

    import httpx

    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    r = app.state.runtime
    task = asyncio.create_task(asyncio.Event().wait())
    r.tasks['active-loop'] = task
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as c:
            config = (await c.get('/api/inference')).json()
            config.update(model='future-model')
            assert (await c.put('/api/inference', json=config)).status_code == 409
            assert (await c.post('/api/inference/check', json=config)).status_code == 409
            assert r.s.model != 'future-model'
            assert not (tmp_path/'inference.json').exists()
    finally:
        await r.close()
