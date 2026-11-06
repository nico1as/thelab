import asyncio
import json
import socket

import httpx
import pytest

from the_lab.api import create_app
from the_lab.config import Settings


@pytest.mark.asyncio
async def test_picker_switch_waits_for_tool_boundary_and_resumes_without_project_pause(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    r = app.state.runtime
    p = r.project("Keep working", "")
    aid = p["director"]
    release_tool = asyncio.Event()
    observed = []

    async def active_work():
        await release_tool.wait()  # Real async operation; no model or tool output fabricated.
        observed.append(r.s.model)
        await r.inference_boundary(aid)
        observed.append(r.s.model)

    task = r.tasks[aid] = asyncio.create_task(active_work())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
            selection = {"preset": "gemini-2.5-pro", "thinking": "high"}
            assert (await c.post("/api/inference/select", json=selection)).status_code == 202
            await asyncio.sleep(0)
            assert r.s.model == "gemini-3.7-flash"
            assert (await c.get('/api/health')).json()['model_switch']['status'] == 'pending'
            assert (await c.post("/api/inference/select", json=selection)).status_code == 409
            release_tool.set()
            await asyncio.wait_for(task, 3)
            assert observed == ["gemini-3.7-flash", "gemini-2.5-pro"]
            assert r.s.thinking_level == "high"
            assert not r.store.get(p["id"])["paused"]
            assert json.loads((tmp_path / "inference.json").read_text())["thinking_level"] == "high"
            assert not r.store.list("message", p["id"])
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_picker_rejects_unsupported_modes_without_modifying_config(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
            for preset, thinking in [('qwen3-coder', 'high'), ('gemini-3.7-flash', 'off'), ('unknown', 'auto')]:
                assert (await c.post('/api/inference/select', json={'preset': preset, 'thinking': thinking})).status_code == 400
            assert not (tmp_path / 'inference.json').exists()
    finally:
        await app.state.runtime.close()


@pytest.mark.asyncio
async def test_cancel_pending_switch_releases_agents_and_keeps_current_model(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    r = app.state.runtime
    busy = r.tasks['long-action'] = asyncio.create_task(asyncio.Event().wait())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
            assert (await c.post('/api/inference/select', json={'preset': 'gemini-2.5-pro'})).status_code == 202
            assert (await c.delete('/api/inference/select')).status_code == 200
            assert not busy.done()  # Cancelling a switch never cancels an agent or job.
            assert r.inference_gate.is_set()
            assert r.s.model == 'gemini-3.7-flash'
            assert not (tmp_path / 'inference.json').exists()
    finally:
        await r.close()


@pytest.mark.asyncio
async def test_occupied_local_port_preserves_provider_settings_and_releases_agents(tmp_path):
    # A real listening socket causes startup failure before any executable or model is run.
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        root = tmp_path / 'local-inference'
        root.mkdir()
        weights = root / 'configuration-only.gguf'
        weights.write_bytes(b'not loaded: the port is already occupied')
        (root / 'installed.json').write_text(json.dumps({'models': [{
            'id': 'qwen3-coder', 'path': str(weights), 'size': weights.stat().st_size,
        }]}))
        app = create_app(Settings(_env_file=None, data_dir=tmp_path,
                                  local_server_port=listener.getsockname()[1]))
        r = app.state.runtime
        original_provider = r.model
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as c:
                before = (await c.get('/api/inference')).json()
                response = await c.post('/api/inference/select', json={'preset': 'qwen3-coder', 'thinking': 'off'})
                assert response.status_code == 202
                await asyncio.wait_for(r.inference_switch_task, 3)
                switch = (await c.get('/api/health')).json()['model_switch']
                assert switch['status'] == 'failed'
                assert 'LAB_LOCAL_SERVER_PORT' in switch['error']
                assert r.inference_gate.is_set()
                assert r.model is original_provider
                assert (await c.get('/api/inference')).json() == before
                assert not (tmp_path / 'inference.json').exists()
                with socket.create_connection(listener.getsockname(), timeout=1):
                    pass
        finally:
            await r.close()
