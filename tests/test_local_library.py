"""Local I/O and HTTP contracts. These fixtures are not model quality tests."""

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.assets import capability, history_parts
from the_lab.config import Settings
from the_lab.local_auth import headers, save
from the_lab.local_install import Installer
from the_lab.local_model import LocalModel, chat_history


@pytest.fixture
def artifact_server():
    payload = b'HTTP transfer fixture; not model weights.\n' * 500
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            offset = int(self.headers.get('Range', 'bytes=0-').split('=')[1].split('-')[0])
            requests.append(offset)
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {offset}-{len(payload)-1}/{len(payload)}')
            self.send_header('Content-Length', str(len(payload)-offset))
            self.end_headers()
            self.wfile.write(payload[offset:])
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/fixture', payload, requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_download_resumes_and_verifies_before_exposing_file(tmp_path, artifact_server):
    url, payload, requests = artifact_server
    target = tmp_path / 'artifact.gguf'
    target.with_suffix('.gguf.part').write_bytes(payload[:123])
    installer = Installer(tmp_path)
    installer.fetch(url, target, hashlib.sha256(payload).hexdigest(), len(payload))
    assert requests == [123] and target.read_bytes() == payload
    assert not target.with_suffix('.gguf.part').exists()
    installer.fetch(url, target, hashlib.sha256(payload).hexdigest(), len(payload))
    assert requests == [123]  # Verified existing files require no network.


def test_corrupt_download_is_never_published(tmp_path, artifact_server):
    url, payload, _ = artifact_server
    target = tmp_path / 'artifact.gguf'
    with pytest.raises(ValueError, match='SHA256'):
        Installer(tmp_path).fetch(url, target, '0'*64, len(payload))
    assert not target.exists() and not target.with_suffix('.gguf.part').exists()


def test_library_keeps_downloads_explicit_and_rejects_arbitrary_models_and_urls(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, containerized=True))
    with TestClient(app) as client:
        info = client.get('/api/inference/library').json()
        assert not info['native']['supported'] and info['job'] == {}
        assert {'gemma4-31b', 'gemma4-26b-a4b', 'gemma4-e4b'} <= {x['id'] for x in info['models']}
        assert not any(x['installed'] for x in info['models'])
        for model in ['../../escape', 'https://evil.test/model', 'gemma4-31b']:
            response = client.post('/api/inference/library/download', json={'engine':'managed', 'model':model})
            assert response.status_code == 400
        response = client.post('/api/inference/library/connect', json={'url':'https://public.test/v1', 'token':'not-a-real-token'})
        assert response.status_code == 400
        assert not (tmp_path / 'credentials/local-api-keys.json').exists()
        assert not (tmp_path / 'local-inference/models').exists()


def test_tokens_are_private_and_scoped_to_exact_endpoint(tmp_path):
    save(tmp_path, 'http://127.0.0.1:1234/v1', 'storage-fixture')
    assert headers(tmp_path, 'http://127.0.0.1:1234/v1')['Authorization'] == 'Bearer storage-fixture'
    assert not headers(tmp_path, 'http://127.0.0.1:18080/v1')
    assert not headers(tmp_path, 'http://host.docker.internal:1234/v1')
    assert (tmp_path / 'credentials/local-api-keys.json').stat().st_mode & 0o077 == 0


def test_local_vision_hydrates_verified_assets_only_and_preserves_history(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, provider='local', local_vision=True))
    runtime = app.state.runtime
    with TestClient(app):
        project = runtime.project('Image contract', '')
        png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6vS8AAAAASUVORK5CYII=')
        temporary = tmp_path / 'pixel.png'
        temporary.write_bytes(png)
        asset = runtime.assets.commit(project['id'], temporary, 'pixel.png')
        history = history_parts(runtime, [{'project_id':project['id'], 'attachments':[asset['id']]}], runtime.s)
        before = json.dumps(history)
        messages = chat_history(history, runtime.s)
        assert messages[0]['content'][-1]['image_url']['url'] == 'data:image/png;base64,' + base64.b64encode(png).decode()
        assert json.dumps(history) == before and 'base64' not in before
        assert isinstance(chat_history(history, runtime.s.reconfigured({'local_vision':False}))[0]['content'], str)
        assert not capability({**asset, 'mime_type':'video/mp4'}, runtime.s)['supported']
        assert not capability({**asset, 'size':11*1024**2}, runtime.s)['supported']
        path = runtime.assets.root / project['id'] / asset['id'] / 'blob'
        path.write_bytes(b'changed')
        with pytest.raises(ValueError, match='integrity'):
            chat_history(history, runtime.s)
        ref = history[0]['parts'][0]['_asset']
        ref['project_id'] = '../escape'
        with pytest.raises(ValueError, match='reference'):
            chat_history(history, runtime.s)


@pytest.mark.asyncio
async def test_image_context_estimate_never_counts_base64_as_text(tmp_path):
    # Unreachable endpoint intentionally exercises the documented conservative fallback.
    model = LocalModel(Settings(_env_file=None, data_dir=tmp_path, provider='local', local_vision=True,
                                local_base_url='http://127.0.0.1:1/v1'))
    reference = {'id':'a'*16, 'project_id':'b'*16, 'size':1000000, 'sha256':'c'*64, 'mime_type':'image/png'}
    try:
        usage = await model.context_usage([{'role':'user','parts':[{'text':'Inspect image', '_asset':reference}]}], '')
        assert '8192-token allowance per image' in usage.counting
        # No image was read or sent during measurement, and there is no 1MB base64 payload.
        assert usage.fits
        assert 'estimated text tokens' in usage.counting
    finally:
        await model.close()


@pytest.mark.asyncio
async def test_active_agent_prevents_engine_load_and_credential_changes(tmp_path):
    import asyncio
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    runtime = app.state.runtime
    task = asyncio.create_task(asyncio.Event().wait())
    runtime.tasks['active'] = task
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            assert (await client.post('/api/inference/library/load', json={'engine':'managed','model':'gemma4-31b'})).status_code == 409
            assert (await client.post('/api/inference/library/connect', json={'url':'http://localhost:1234/v1'})).status_code == 409
    finally:
        await runtime.close()


@pytest.fixture
def management_server():
    """Documented LM Studio management protocol only; no simulated inference."""
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            raw = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            body = json.loads(raw) if raw else None
            calls.append((self.command, self.path, body, self.headers.get('Authorization')))
            if self.path == '/api/v1/models':
                result = {'models':[{'type':'llm', 'key':'google/gemma-4-e4b', 'display_name':'Gemma E4B',
                                     'size_bytes':4590807392, 'capabilities':{'vision':True}}]}
            elif self.path == '/api/v1/models/download':
                result = {'job_id':'contract-job', 'status':'downloading', 'total_size_bytes':100}
            elif self.path == '/api/v1/models/download/status/contract-job':
                result = {'job_id':'contract-job', 'status':'completed', 'downloaded_bytes':100, 'total_size_bytes':100}
            elif self.path == '/api/v1/models/load':
                result = {'status':'loaded', 'instance_id':'instance-exact-id', 'load_config':{'context_length':16384}}
            else:
                self.send_error(404)
                return
            payload = json.dumps(result).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        do_GET = do_POST = handle_request
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/v1', calls
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def test_management_download_restart_poll_and_exact_loaded_instance(tmp_path, management_server):
    url, calls = management_server
    settings = Settings(_env_file=None, data_dir=tmp_path, containerized=True)
    with TestClient(create_app(settings)) as client:
        result = client.post('/api/inference/library/connect', json={'url':url, 'token':'private-contract-token'})
        assert result.status_code == 200 and 'private-contract-token' not in result.text
        result = client.post('/api/inference/library/download', json={'engine':'lmstudio', 'model':'gemma4-e4b'})
        assert result.status_code == 202 and result.json()['status'] == 'running'
    # A download belongs to LM Studio, so restarting THELAB must not lose its job ID.
    with TestClient(create_app(settings)) as client:
        info = client.get('/api/inference/library').json()
        assert info['job']['status'] == 'completed'
        result = client.post('/api/inference/library/load', json={'engine':'lmstudio', 'model':'google/gemma-4-e4b', 'context':16384})
        assert result.status_code == 200, result.text
        selected = result.json()['settings']
        assert selected['local_model'] == 'instance-exact-id'
        assert selected['local_vision'] and selected['local_context_tokens'] == 16384
        assert selected['local_base_url'] == url
        # Load & select prepares a form; it must not silently switch agent/default models.
        assert client.get('/api/inference').json()['provider'] == 'gemini'
    download = next(body for method,path,body,auth in calls if path == '/api/v1/models/download')
    assert download == {'model':'https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF', 'quantization':'Q4_0'}
    assert all(auth == 'Bearer private-contract-token' for _,_,_,auth in calls)
