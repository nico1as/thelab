"""Human-facing local model downloads. Agents cannot install or switch engines."""

import asyncio
import json
import platform
import shutil
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr

from . import local_auth
from .credentials import private_write
from .local_artifacts import PROFILES, catalog
from .local_install import DownloadCancelled, Installer
from .local_model import local_url


class LocalChoice(BaseModel):
    engine: Literal['managed', 'lmstudio']
    model: str = Field(min_length=1, max_length=200)
    context: int = Field(default=32768, ge=8192, le=131072)


class EngineConnection(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    token: SecretStr | None = None


class LocalLibrary:
    def __init__(self, runtime):
        self.runtime = runtime
        self.root = runtime.root / 'local-inference'
        self.root.mkdir(parents=True, exist_ok=True)
        self.task = None
        self.installer = None
        self.lock = asyncio.Lock()
        self.job = self.read('download.json', {})
        if self.job.get('status') == 'running' and self.job.get('engine') == 'managed':
            self.job.update(status='paused', phase='interrupted', notice='Controller restarted. Resume keeps partial downloads.')
        self.connection = self.read('lmstudio.json', {})

    def read(self, name, fallback):
        path = self.root / name
        return json.loads(path.read_text()) if path.exists() else fallback

    def persist(self):
        private_write(self.root / 'download.json', self.job)

    def native_support(self):
        supported = (not self.runtime.s.containerized and not Path('/.dockerenv').exists()
                     and not Path('/run/.containerenv').exists() and platform.system() == 'Linux'
                     and platform.machine() in {'x86_64', 'AMD64'} and Path('/dev/nvidiactl').exists())
        return {'supported': supported, 'platform': platform.system(),
                'containerized': self.runtime.s.containerized or Path('/.dockerenv').exists() or Path('/run/.containerenv').exists(),
                'location': str(self.root), 'free_bytes': shutil.disk_usage(self.root).free,
                'notice': 'Managed CUDA engine on this Linux host.' if supported else
                'Use a native engine on the host. A Docker controller cannot install a macOS/Windows GPU engine on its host.'}

    async def lm_request(self, method, path, body=None, *, url=None, token=None, timeout=30):
        url = local_url(url or self.connection.get('url', ''))
        if not url.endswith('/v1'):
            raise ValueError('Use an OpenAI-compatible base URL ending in /v1')
        headers = ({'Authorization': 'Bearer ' + token} if token else local_auth.headers(self.runtime.root, url))
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False, headers=headers) as client:
                response = await client.request(method, url.removesuffix('/v1') + '/api/v1/' + path, json=body)
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    raise ValueError('Invalid LM Studio response')
                return result
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            if code in {401, 403}:
                raise ValueError('LM Studio rejected access. Check the API token and its model-management permissions.') from None
            if code == 404:
                raise ValueError('This engine does not expose the LM Studio v1 management API. Use LM Studio 0.4+ or connect it as a custom inference server.') from None
            raise ValueError(f'LM Studio request failed (HTTP {code}). Inspect its server log; the previous model selection is unchanged.') from None
        except httpx.HTTPError:
            raise ValueError('Cannot reach LM Studio. Start its server; in Docker use http://host.docker.internal:1234/v1 and enable access from the controller.') from None

    async def connect(self, body):
        async with self.lock:
            return await self._connect(body)

    async def _connect(self, body):
        self.pause_required()
        if self.busy():
            raise HTTPException(409, 'Wait for the current local model operation before changing engines.')
        url = local_url(body.url)
        token = body.token.get_secret_value() if body.token else None
        if token is not None and (len(token) > 8192 or any(c.isspace() for c in token)):
            raise ValueError('Invalid local engine token')
        result = await self.lm_request('GET', 'models', url=url, token=token)
        if not isinstance(result.get('models'), list):
            raise ValueError('This is not an LM Studio v1 model-management endpoint')
        self.pause_required()
        if token is not None:
            local_auth.save(self.runtime.root, url, token)
        self.connection = {'url': url}
        private_write(self.root / 'lmstudio.json', self.connection)
        return await self.snapshot()

    def busy(self):
        return (self.task is not None and not self.task.done()) or self.job.get('status') == 'running'

    def pause_required(self):
        if (not self.runtime.inference_gate.is_set() or self.runtime.local_inference_lock.locked()
                or any(not t.done() for t in self.runtime.tasks.values())):
            raise HTTPException(409, 'Pause working agents before loading a model. Downloads can continue while they work.')

    async def lm_models(self):
        response = await self.lm_request('GET', 'models', timeout=3)
        return [m for m in response.get('models', []) if m.get('type') == 'llm']

    async def refresh_job(self):
        if self.job.get('engine') != 'lmstudio' or self.job.get('status') not in {'running', 'paused'}:
            return
        ident = self.job.get('job_id')
        if not ident:
            return
        result = await self.lm_request('GET', 'models/download/status/' + quote(ident, safe=''), url=self.job['url'], timeout=3)
        status = result.get('status')
        self.job.update(phase=status, status={'completed': 'completed', 'failed': 'failed', 'paused': 'paused'}.get(status, 'running'),
                        downloaded=result.get('downloaded_bytes', 0), total=result.get('total_size_bytes', 0))
        self.persist()

    async def snapshot(self):
        error = ''
        models = []
        if self.connection:
            try:
                await self.refresh_job()
                models = await self.lm_models()
            except ValueError as exc:
                error = str(exc)
        installed = self.runtime.local_server.installed()
        return {'native': self.native_support(), 'models': [
            {**m, 'installed': m['id'] in installed, 'vision_installed': self.runtime.local_server.has_vision(m['id'])}
            for m in catalog()], 'job': dict(self.job), 'busy': self.busy() or self.lock.locked(),
            'lmstudio': {'url': self.connection.get('url', ''), 'models': models, 'error': error,
                         'token_configured': bool(local_auth.headers(self.runtime.root, self.connection.get('url', '')))}}

    async def download(self, body):
        async with self.lock:
            if self.busy():
                raise HTTPException(409, 'A local model operation is already running.')
            if body.model not in PROFILES:
                raise ValueError('Choose a model from the download catalog')
            self.job = dict(engine=body.engine, model=body.model, status='running', phase='starting', downloaded=0, total=0)
            if body.engine == 'managed':
                if not self.native_support()['supported']:
                    self.job = {}
                    raise ValueError(self.native_support()['notice'])
                self.persist()
                self.installer = Installer(self.root, lambda **values: self.job.update(values))
                async def install():
                    try:
                        await asyncio.to_thread(self.installer.install, body.model)
                        self.job.update(status='completed', phase='installed', notice='Weights and available image projector verified by SHA256.')
                    except DownloadCancelled as exc:
                        self.job.update(status='paused', phase='paused', notice=str(exc))
                    except Exception as exc:
                        # Do not leak URLs, proxy credentials or provider response bodies.
                        self.job.update(status='failed', phase='failed', notice=str(exc) if isinstance(exc, ValueError) else f'Installation failed ({type(exc).__name__}). Check disk access and network configuration, then retry.')
                    finally:
                        self.persist()
                self.task = asyncio.create_task(install(), name='local-model-install')
            else:
                item = next(x for x in catalog() if x['id'] == body.model)
                try:
                    result = await self.lm_request('POST', 'models/download', {
                        'model': 'https://huggingface.co/' + item['repository'], 'quantization': item['quantization'].removeprefix('UD-')})
                except Exception:
                    self.job.update(status='failed', phase='failed')
                    self.persist()
                    raise
                self.job.update(url=self.connection['url'], job_id=result.get('job_id'),
                                total=result.get('total_size_bytes', 0), phase=result.get('status'))
                self.job['status'] = {'already_downloaded': 'completed', 'completed': 'completed', 'failed': 'failed', 'paused': 'paused'}.get(result.get('status'), 'running')
                self.persist()
            return dict(self.job)

    async def pause(self):
        if self.job.get('engine') == 'lmstudio':
            raise ValueError('Pause or cancel this download in LM Studio. THELAB will show its updated status.')
        if self.installer:
            self.installer.cancelled.set()
        return {'notice': 'Pausing after the current network read; partial files are kept.'}

    async def load(self, body):
        async with self.lock:
            if self.busy():
                raise HTTPException(409, 'Wait for the current download to finish before loading a model.')
            self.pause_required()
            async with self.runtime.local_inference_lock:
                if body.engine == 'managed':
                    server = self.runtime.local_server
                    preset = next((p for p in server.catalog() if p['id'] == body.model and p['installed']), None)
                    if not preset:
                        raise ValueError('Download this model first.')
                    # Re-read the installed manifest (a newly added projector/model).
                    await server.close()
                    await server.ensure()
                    async with httpx.AsyncClient(timeout=300, trust_env=False) as client:
                        try:
                            result = await client.post(server.base_url + '/chat/completions', json={
                                'model': body.model, 'messages': [{'role': 'user', 'content': 'Reply only OK.'}],
                                'max_tokens': 32, 'chat_template_kwargs': {'enable_thinking': False}})
                            result.raise_for_status()
                            answer = result.json()['choices'][0]['message'].get('content')
                            if not answer:
                                raise ValueError('No text returned')
                        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                            raise server.failure('Model load or generation check failed.') from exc
                    return {'settings': preset['settings'], 'label': preset['label'], 'notice': 'Loaded and tested. Apply this selection to use it.'}
                models = await self.lm_models()
                model = next((m for m in models if m['key'] == body.model), None)
                if not model:
                    raise ValueError('Choose an installed model reported by LM Studio.')
                # Do not unload unrelated host applications' models. LM Studio owns eviction.
                result = await self.lm_request('POST', 'models/load', {'model': body.model,
                    'context_length': body.context, 'flash_attention': True, 'echo_load_config': True}, timeout=300)
                if result.get('status') != 'loaded' or not isinstance(result.get('instance_id'), str):
                    raise ValueError('LM Studio did not confirm a loaded model instance. Inspect its server log.')
                context = result.get('load_config', {}).get('context_length', body.context)
                return {'settings': dict(provider='local', local_model=result['instance_id'],
                    local_base_url=self.connection['url'], local_context_tokens=context,
                    local_output_tokens=min(4096, context // 4), local_thinking=False,
                    local_vision=bool(model.get('capabilities', {}).get('vision'))),
                    'label': model.get('display_name', body.model), 'notice': 'Loaded by LM Studio. Apply this selection to use it.'}

    async def close(self):
        if self.installer:
            self.installer.cancelled.set()
        if self.task and not self.task.done():
            # Thread cooperates; do not leave a manifest-writing worker behind.
            await self.task


def install_local_library(app, runtime):
    library = LocalLibrary(runtime)
    runtime.local_library = library

    @app.get('/api/inference/library')
    async def listing():
        return await library.snapshot()

    @app.post('/api/inference/library/connect')
    async def connect(body: EngineConnection):
        return await library.connect(body)

    @app.post('/api/inference/library/download', status_code=202)
    async def download(body: LocalChoice):
        return await library.download(body)

    @app.post('/api/inference/library/pause')
    async def pause():
        return await library.pause()

    @app.post('/api/inference/library/load')
    async def load(body: LocalChoice):
        return await library.load(body)
