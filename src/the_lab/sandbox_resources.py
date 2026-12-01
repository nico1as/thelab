"""Human-owned project compute limits. Never grants a host shell or host mounts."""

import asyncio
import json
from typing import Literal
from uuid import uuid4

import docker
from docker.errors import DockerException, NotFound
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class SandboxLimits(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cpus: float = Field(ge=0.1, allow_inf_nan=False)
    memory_mb: int = Field(ge=256)
    gpu: Literal['off', 'nvidia'] = 'off'


class SandboxBusy(ValueError):
    pass


class SandboxResources:
    def limits(self, pid):
        saved = self.store.get(pid, 'project').get('sandbox', {}) if self.store else {}
        return {'cpus': self.s.cpus, 'memory_mb': self.s.memory_mb, 'gpu': 'off', **saved}

    def engine(self):
        version = self.client.version()
        return 'podman' if any('podman' in c.get('Name', '').lower()
                               for c in version.get('Components', [])) else 'docker'

    def gpu_config(self, gpu):
        if gpu == 'off':
            return {}
        if self.engine() == 'podman':
            # CDI is configured by the host administrator. No manual /dev mounts,
            # privileged mode, extra capabilities or SELinux disabling.
            return {'device_requests': [docker.types.DeviceRequest(
                driver='cdi', device_ids=['nvidia.com/gpu=all'])]}
        return {'device_requests': [docker.types.DeviceRequest(
            driver='nvidia', count=-1, capabilities=[['gpu']])]}

    @staticmethod
    def actual(container):
        config = container.attrs['HostConfig']
        cpus = config.get('NanoCpus', 0) / 1e9
        if not cpus and config.get('CpuQuota', 0) > 0:
            cpus = config['CpuQuota'] / (config.get('CpuPeriod') or 100000)
        gpu = (container.attrs.get('Config', {}).get('Labels', {}) or {}).get('the-lab-io.gpu') == 'nvidia'
        gpu = gpu or bool(config.get('DeviceRequests')) or any(
            'nvidia.com/gpu=' in str(d) for d in config.get('Devices', []) or [])
        return {'cpus': cpus or None,
                'memory_mb': (config.get('Memory', 0) // (1024 * 1024)) or None,
                'gpu': 'nvidia' if gpu else 'off'}

    def container(self, pid):
        try:
            return self.client.containers.get('labio-' + pid)
        except NotFound:
            return None

    def resource_status(self, pid):
        with self.lock:
            configured = self.limits(pid)
            info = self.client.info()
            container = self.container(pid)
            return {'configured': configured,
                    'effective': self.actual(container) if container else None,
                    'container_status': container.status if container else 'not_created',
                    'engine': self.engine(),
                    'capacity': {'cpus': info.get('NCPU'),
                                 'memory_mb': (info.get('MemTotal') or 0) // (1024 * 1024)},
                    'gpu_notice': 'NVIDIA Container Toolkit must be configured on the container host. '
                                  'Podman requires NVIDIA CDI. GPU memory is shared, not reserved. '
                                  'SELinux and container isolation remain enabled.'}

    def running_commands(self, pid):
        # Read supervisor-owned state, including launches not yet reconciled to SQLite.
        for path in self.control(pid).glob('*/state.json'):
            from . import files
            state = json.loads(files.read_text(self.control(pid), path.relative_to(self.control(pid)), internal=True))
            if state.get('status') == 'running':
                return True
        return False

    def configure(self, pid, workspace, requested):
        limits = SandboxLimits.model_validate(requested).model_dump()
        with self.lock:
            self.store.get(pid, 'project')
            info = self.client.info()
            if limits['cpus'] > info['NCPU'] or limits['memory_mb'] * 1024 * 1024 > info['MemTotal']:
                raise ValueError('Requested limits exceed the resources available to the container engine.')
            container = self.container(pid)
            actual = self.actual(container) if container else None
            gpu_change = container is not None and actual['gpu'] != limits['gpu']
            decreases = container is not None and (
                actual['cpus'] is None or limits['cpus'] < actual['cpus'] or
                actual['memory_mb'] is None or limits['memory_mb'] < actual['memory_mb'])
            if (gpu_change or decreases) and self.running_commands(pid):
                raise SandboxBusy('Commands are running. Wait for them to finish before reducing limits '
                                  'or changing GPU access. Nothing was interrupted or saved.')
            if container and not gpu_change:
                # Increasing limits does not interrupt commands or discard dependencies.
                api = self.client.api
                # docker-py update_container omits NanoCpus, supported by the Engine API.
                response = api._result(api._post_json(
                    api._url('/containers/{0}/update', container.id),
                    data={**({'CpuPeriod': 100000, 'CpuQuota': round(limits['cpus'] * 100000)}
                             if self.engine() == 'podman' else {'NanoCpus': int(limits['cpus'] * 1e9)}),
                          'Memory': limits['memory_mb'] * 1024 * 1024,
                          'MemorySwap': limits['memory_mb'] * 1024 * 1024}), json=True)
                if response.get('Warnings'):
                    raise ValueError('Container engine reported: ' + '; '.join(response['Warnings']))
                container.reload()
                effective = self.actual(container)
                if effective != limits:
                    raise ValueError('Container engine did not apply all limits. Refresh to see effective values.')
            elif container:
                self.replace_idle(pid, workspace, container, limits)
            else:
                # Validate startup now, including GPU runtime availability; never save
                # a GPU-enabled setting that the engine cannot start.
                candidate = None
                try:
                    candidate = self.create_container(pid, workspace, limits, 'labio-' + pid)
                    candidate.start()
                    self.wait_ready(pid, candidate)
                    self.verify_gpu(candidate, limits)
                except Exception:
                    if candidate:
                        candidate.remove(force=True)
                    raise
            self.store.patch(pid, sandbox=limits)
            self.store.event(pid, 'sandbox.updated', limits)
            return self.resource_status(pid)

    @staticmethod
    def verify_gpu(container, limits):
        if limits['gpu'] == 'off':
            return
        probe = (
            "import ctypes,signal; signal.alarm(15); "
            "cuda=ctypes.CDLL('libcuda.so.1'); "
            "code=cuda.cuInit(0); assert code == 0, f'CUDA initialization failed: {code}'; "
            "count=ctypes.c_int(); code=cuda.cuDeviceGetCount(ctypes.byref(count)); "
            "assert code == 0 and count.value > 0, 'No CUDA device accessible'; print(count.value)"
        )
        result = container.exec_run(['python', '-c', probe])
        if result.exit_code:
            raise ValueError('GPU is not usable inside the sandbox. Configure NVIDIA Container Toolkit/CDI '
                             'and device permissions on the host. Existing sandbox restored. ' +
                             result.output.decode(errors='replace')[-2000:])

    def replace_idle(self, pid, workspace, previous, limits):
        name = 'labio-' + pid
        candidate = None
        was_running = previous.status == 'running'
        try:
            candidate = self.create_container(pid, workspace, limits, name + '-new-' + uuid4().hex[:8])
            if was_running:
                previous.stop(timeout=5)
            candidate.start()
            self.wait_ready(pid, candidate)
            self.verify_gpu(candidate, limits)
            # Keep the old container until the replacement is healthy. All writable
            # project data (including its venv) is in the existing workspace mount.
            previous.rename(name + '-old-' + uuid4().hex[:8])
            candidate.rename(name)
        except Exception:
            if candidate:
                candidate.remove(force=True)
            previous.reload()
            if previous.name != name:
                previous.rename(name)
            if was_running:
                previous.start()
                self.wait_ready(pid, previous)
            raise
        try:
            previous.remove()
        except DockerException as exc:
            self.store.event(pid, 'sandbox.cleanup_warning',
                             {'container': previous.id, 'error': str(exc)})


def install_sandbox_resources(app, runtime):
    @app.get('/api/projects/{pid}/sandbox')
    async def status(pid: str):
        runtime.store.get(pid, 'project')
        try:
            return await asyncio.to_thread(runtime.sandbox.resource_status, pid)
        except DockerException as exc:
            raise HTTPException(503, 'Container engine unavailable: ' + str(exc)) from exc

    @app.put('/api/projects/{pid}/sandbox')
    async def configure(pid: str, body: SandboxLimits):
        workspace = runtime.workspace(pid)
        # Finish transactions even if the browser disconnects during a GPU restart.
        task = asyncio.create_task(asyncio.to_thread(runtime.sandbox.configure, pid, workspace, body.model_dump()))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise
        except SandboxBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except DockerException as exc:
            raise HTTPException(400, 'Sandbox configuration failed. Check NVIDIA Container Toolkit/CDI '
                                'when enabling GPU; isolation was not relaxed. Engine: ' + str(exc)) from exc
