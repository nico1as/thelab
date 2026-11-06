import asyncio
import json
import os
import socket
import threading
import time
from pathlib import Path

import docker
from docker.errors import DockerException, NotFound


class Sandbox:
    def __init__(self, settings):
        self.s = settings
        self.root = settings.data_dir.resolve()
        self._client = None
        self.lock = threading.Lock()
        self.upgraded = set()

    @property
    def client(self):
        if self._client is None:
            self._client = docker.DockerClient(base_url=self.s.docker_host, timeout=30)
        return self._client

    def control(self, pid):
        return self.root / "runtime" / pid

    def rpc(self, pid, data):
        fd = os.open(self.control(pid), os.O_RDONLY | os.O_DIRECTORY)
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                conn.settimeout(15)
                conn.connect(f"/proc/self/fd/{fd}/control.sock")
                conn.sendall(json.dumps(data).encode() + b"\n")
                response = json.loads(conn.makefile("rb").readline(2_000_000))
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
                if container.status != "running":
                    container.start()
                try:
                    health = self.rpc(pid, {"op": "health"})
                except (OSError, ValueError):
                    # Starting containers may not have bound their socket yet.
                    health = {"supervisor_version": 4}
                if health.get("supervisor_version", 0) < 4:
                    states = [
                        json.loads(path.read_text()) for path in self.control(pid).glob("*/state.json")
                    ]
                    # Upgrade only at a safe boundary. No running command is stopped.
                    if not any(s.get("status") == "running" for s in states):
                        (self.control(pid) / "supervisor.py").write_bytes(
                            Path(__file__).with_name("sandbox_daemon.py").read_bytes()
                        )
                        container.restart(timeout=5)
            except NotFound:
                control = self.control(pid)
                control.mkdir(parents=True, exist_ok=True)
                program = control / "supervisor.py"
                program.write_bytes(Path(__file__).with_name("sandbox_daemon.py").read_bytes())
                suffix = ",z" if self.s.selinux else ""
                scratch = workspace / ".thelab" / "tmp"
                scratch.mkdir(parents=True, exist_ok=True)
                volumes = {
                    str(workspace): {"bind": "/project", "mode": "rw" + suffix},
                    str(control): {"bind": "/runtime", "mode": "rw" + suffix},
                    str(program): {"bind": "/opt/lab-supervisor.py", "mode": "ro" + suffix},
                    str(scratch): {"bind": "/tmp", "mode": "rw" + suffix},
                }
                config = self.client.api.create_host_config(
                    binds=volumes,
                    network_mode="bridge",
                    read_only=True,
                    cap_drop=["ALL"],
                    security_opt=["no-new-privileges:true"],
                    mem_limit=f"{self.s.memory_mb}m",
                    nano_cpus=int(self.s.cpus * 1e9),
                    pids_limit=512,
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
                    environment={"TMPDIR": "/project/.thelab/tmp"},
                    labels={"the-lab-io.project": pid},
                )
                container = self.client.containers.get(created["Id"])
                container.start()
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    return self.rpc(pid, {"op": "health"})
                except (OSError, ValueError):
                    time.sleep(0.1)
            raise RuntimeError("Sandbox not ready: " + container.logs(tail=20).decode(errors="replace"))

    async def start(self, pid, workspace, jid, command, cwd=".", timeout=600):
        await asyncio.to_thread(self.ensure, pid, workspace)
        launch = asyncio.create_task(
            asyncio.to_thread(
                self.rpc,
                pid,
                {"op": "start", "id": jid, "command": command, "cwd": cwd, "timeout": timeout,
                 "output_limit_bytes": self.s.job_output_bytes},
            )
        )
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
            if health.get("supervisor_version", 0) < 4:
                health = self.ensure(pid, self.root / "projects" / pid)
            if health.get("supervisor_version", 0) >= 4:
                self.upgraded.add(pid)

        try:
            await asyncio.to_thread(check)
        except (OSError, ValueError, DockerException):
            # An unavailable old sandbox must not stall budget/job monitoring for others.
            return

    async def inspect(self, pid, jid):
        path = self.control(pid) / jid / "state.json"
        if not path.exists():
            return {"status": "missing"}
        state = json.loads(path.read_text())
        if state["status"] == "running":
            try:
                await asyncio.to_thread(self.rpc, pid, {"op": "health"})
            except (OSError, ValueError):
                state.update(status="interrupted", error="Sandbox unavailable; inspect before retrying")
        return state

    def output(self, pid, jid, offset=0, limit=64000):
        path = self.control(pid) / jid / "output.log"
        if not path.exists():
            return {
                "text": "",
                "offset": 0,
                "start_offset": 0,
                "total_bytes": 0,
                "truncated": False,
                "next_offset": None,
            }
        with path.open("rb") as f:
            f.seek(max(0, offset if offset >= 0 else path.stat().st_size + offset))
            start = f.tell()
            data = f.read(limit)
            end, total = f.tell(), path.stat().st_size
            return {
                "text": data.decode(errors="replace"),
                "offset": end,
                "start_offset": start,
                "total_bytes": total,
                "truncated": start > 0 or end < total,
                "next_offset": end if end < total else None,
            }

    async def action(self, pid, jid, operation, **data):
        return await asyncio.to_thread(self.rpc, pid, {"op": operation, "id": jid, **data})

    async def remove(self, pid):
        def remove():
            try:
                self.client.containers.get("labio-" + pid).remove(force=True)
            except NotFound:
                pass

        await asyncio.to_thread(remove)
