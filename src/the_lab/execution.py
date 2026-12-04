import asyncio
import json
import os
import socket
import threading
import time
from pathlib import Path

import docker
from docker.errors import DockerException, NotFound

from . import files
from .sandbox_resources import SandboxResources


class Sandbox(SandboxResources):
    def __init__(self, settings, store=None):
        self.s = settings
        self.store = store
        self.root = settings.data_dir.resolve()
        self._client = None
        self.lock = threading.RLock()
        self.upgraded = set()
        self._controller_mounts = None

    @property
    def client(self):
        if self._client is None:
            self._client = docker.DockerClient(base_url=self.s.docker_host, timeout=30)
        return self._client

    def control(self, pid):
        return self.root / "runtime" / pid

    def mount_source(self, path):
        """Resolve the most specific controller mount, including host project binds.

        Use the engine's source paths; never guess Docker Desktop's host paths.
        Only paths beneath this controller's data root can be given to a worker.
        """
        path = Path(path).resolve()
        if not self.s.containerized:
            return str(path)
        if not path.is_relative_to(self.root):
            raise ValueError('Sandbox mounts must stay inside the controller data directory')
        if self._controller_mounts is None:
            controller = self.client.containers.get(socket.gethostname())
            self._controller_mounts = controller.attrs.get('Mounts', [])
        mounts = [m for m in self._controller_mounts if path.is_relative_to(m['Destination'])]
        if not mounts:
            raise ValueError('No controller data mount contains this sandbox path')
        mount = max(mounts, key=lambda m: len(Path(m['Destination']).parts))
        if mount.get('Type') not in {'volume', 'bind'} or not mount.get('RW'):
            raise ValueError('Sandbox storage requires a writable volume or bind mount')
        return str(Path(mount['Source']) / path.relative_to(mount['Destination']))

    def environment(self, pid):
        # Keep the Linux venv, pip temporary files and HOME off macOS/Windows shares.
        return (self.control(pid) / 'environment' if self.s.shared_projects
                else self.root / 'projects' / pid / '.thelab')

    def workspace_matches(self, container, pid, workspace):
        expected = {'/project': self.mount_source(workspace)}
        if self.s.shared_projects:
            expected['/project/.thelab'] = self.mount_source(self.environment(pid))
        actual = {m['Destination']: m['Source'] for m in container.attrs.get('Mounts', [])}
        return all(actual.get(target) == source for target, source in expected.items())

    def rpc(self, pid, data):
        fd = os.open(self.control(pid), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                conn.settimeout(30 if data.get("op") == "http" else 15)
                conn.connect(f"/proc/self/fd/{fd}/control.sock")
                conn.sendall(json.dumps(data).encode() + b"\n")
                response = json.loads(conn.makefile("rb").readline(12_000_000))
                if "error" in response:
                    raise ValueError(response["error"])
                return response["result"]
        finally:
            os.close(fd)

    def ensure(self, pid, workspace):
        with self.lock:
            name = "labio-" + pid
            try:
                container = self.client.containers.get(name)
                if not self.workspace_matches(container, pid, workspace):
                    raise ValueError('Sandbox still uses a previous workspace location. Stop project work '
                                     'and run the documented project migration before resuming.')
                if container.status != "running":
                    container.start()
                try:
                    health = self.rpc(pid, {"op": "health"})
                except (OSError, ValueError):
                    # Starting containers may not have bound their socket yet.
                    health = {"supervisor_version": 5}
                if health.get("supervisor_version", 0) < 5:
                    states = [
                        json.loads(files.read_text(self.control(pid), path.relative_to(self.control(pid)),
                                                   internal=True))
                        for path in self.control(pid).glob("*/state.json")
                    ]
                    # Upgrade only at a safe boundary. No running command is stopped.
                    if not any(s.get("status") == "running" for s in states):
                        files.write_bytes(self.control(pid), "supervisor.py",
                                          Path(__file__).with_name("sandbox_daemon.py").read_bytes())
                        container.restart(timeout=5)
            except NotFound:
                container = self.create_container(pid, workspace, self.limits(pid), name)
                container.start()
            return self.wait_ready(pid, container)

    def create_container(self, pid, workspace, limits, name):
        control = self.control(pid)
        control.mkdir(parents=True, exist_ok=True)
        program = control / "supervisor.py"
        files.write_bytes(control, "supervisor.py", Path(__file__).with_name("sandbox_daemon.py").read_bytes())
        suffix = ",z" if self.s.selinux else ""
        environment = self.environment(pid) if self.s.shared_projects else workspace / '.thelab'
        scratch = environment / "tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        volumes = {
            self.mount_source(workspace): {"bind": "/project", "mode": "rw" + suffix},
            self.mount_source(control): {"bind": "/runtime", "mode": "rw" + suffix},
            self.mount_source(program): {"bind": "/opt/lab-supervisor.py", "mode": "ro" + suffix},
            self.mount_source(scratch): {"bind": "/tmp", "mode": "rw" + suffix},
        }
        if self.s.shared_projects:
            volumes[self.mount_source(environment)] = {"bind": "/project/.thelab", "mode": "rw" + suffix}
        config = self.client.api.create_host_config(
            binds=volumes,
            network_mode="bridge",
            read_only=True,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit=f"{limits['memory_mb']}m",
            nano_cpus=int(limits["cpus"] * 1e9),
            pids_limit=512,
            **self.gpu_config(limits["gpu"]),
        )
        if self.s.userns:
            if self.s.userns not in {"keep-id", "host"}:
                raise ValueError("Supported user namespaces: keep-id (Podman), host (Docker)")
            config["UsernsMode"] = self.s.userns
        image = self.client.images.get(self.s.sandbox_image)
        created = self.client.api.create_container(
            image=image.id,
            command=["python", "/opt/lab-supervisor.py"],
            name=name,
            user=f"{os.getuid()}:{os.getgid()}",
            working_dir="/project",
            host_config=config,
            environment={"TMPDIR": "/project/.thelab/tmp",
                         "NVIDIA_DRIVER_CAPABILITIES": "compute,utility"},
            labels={"the-lab-io.project": pid, "the-lab-io.gpu": limits["gpu"]},
        )
        container = self.client.containers.get(created["Id"])
        return container

    def wait_ready(self, pid, container):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                return self.rpc(pid, {"op": "health"})
            except (OSError, ValueError):
                time.sleep(0.1)
        raise ValueError("Sandbox not ready: " + container.logs(tail=20).decode(errors="replace"))

    def launch(self, pid, workspace, data):
        # Resource changes and command launches share one boundary. No command
        # can slip between an idle check and a container replacement.
        with self.lock:
            self.ensure(pid, workspace)
            return self.rpc(pid, data)

    async def start(self, pid, workspace, jid, command, cwd=".", timeout=600):
        launch = asyncio.create_task(asyncio.to_thread(
            self.launch, pid, workspace,
            {"op": "start", "id": jid, "command": command, "cwd": cwd, "timeout": timeout,
             "output_limit_bytes": self.s.job_output_bytes},
        ))
        try:
            return await asyncio.shield(launch)
        except asyncio.CancelledError:
            # Cancelling to_thread cannot cancel the RPC itself. Drain the launch
            # before the controller stops jobs, or a late launch can escape STOP.
            await asyncio.gather(launch, return_exceptions=True)
            raise

    async def upgrade_idle(self, pid):
        """Upgrade existing supervisors only after their running commands finish."""
        if pid in self.upgraded or not (self.control(pid) / "control.sock").exists():
            return

        def check():
            health = self.rpc(pid, {"op": "health"})
            if health.get("supervisor_version", 0) < 5:
                health = self.ensure(pid, self.root / "projects" / pid)
            if health.get("supervisor_version", 0) >= 5:
                self.upgraded.add(pid)

        try:
            await asyncio.to_thread(check)
        except (OSError, ValueError, DockerException):
            # An unavailable old sandbox must not stall budget/job monitoring for others.
            return

    async def inspect(self, pid, jid):
        try:
            state = json.loads(files.read_text(self.control(pid), f"{jid}/state.json", internal=True))
        except FileNotFoundError:
            return {"status": "missing"}
        if state["status"] == "running":
            try:
                await asyncio.to_thread(self.rpc, pid, {"op": "health"})
            except (OSError, ValueError):
                state.update(status="interrupted", error="Sandbox unavailable; inspect before retrying")
        return state

    def output(self, pid, jid, offset=0, limit=64000):
        try:
            stream = files.open_regular(self.control(pid), f"{jid}/output.log", internal=True)
            f = stream.__enter__()
        except FileNotFoundError:
            return {
                "text": "",
                "offset": 0,
                "start_offset": 0,
                "total_bytes": 0,
                "truncated": False,
                "next_offset": None,
            }
        try:
            total = os.fstat(f.fileno()).st_size
            f.seek(max(0, offset if offset >= 0 else total + offset))
            start = f.tell()
            data = f.read(min(2_000_000, max(1, limit)))
            end, total = f.tell(), os.fstat(f.fileno()).st_size
            return {
                "text": data.decode(errors="replace"),
                "offset": end,
                "start_offset": start,
                "total_bytes": total,
                "truncated": start > 0 or end < total,
                "next_offset": end if end < total else None,
            }
        finally:
            stream.__exit__(None, None, None)

    async def action(self, pid, jid, operation, **data):
        return await asyncio.to_thread(self.rpc, pid, {"op": operation, "id": jid, **data})

    async def remove(self, pid):
        def remove():
            try:
                self.client.containers.get("labio-" + pid).remove(force=True)
            except NotFound:
                pass

        await asyncio.to_thread(remove)
