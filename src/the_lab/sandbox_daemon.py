"""Standard-library supervisor, runs only inside the project's container.

Each command owns a process group and PTY. No shell prompt parsing, eval protocol,
or controller-dependent process lifetime. Jobs and logs survive controller restarts.
"""

import json
import os
import pty
import select
import signal
import socketserver
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path("/runtime")
JOBS = {}
LOCK = threading.RLock()


def save(job):
    path = ROOT / job["id"]
    path.mkdir(exist_ok=True)
    temp = path / "state.tmp"
    temp.write_text(json.dumps(job))
    temp.replace(path / "state.json")


class Job:
    def __init__(self, data):
        cwd = (Path("/project") / data.get("cwd", ".")).resolve()
        if not cwd.is_relative_to("/project") or not cwd.is_dir():
            raise ValueError("cwd must be a project directory")
        self.master, slave = pty.openpty()
        env = {
            **os.environ,
            "HOME": "/project/.thelab/home",
            "TMPDIR": "/project/.thelab/tmp",
            "PATH": "/project/.thelab/venv/bin:/opt/build-tools/bin:" + os.environ["PATH"],
            "VIRTUAL_ENV": "/project/.thelab/venv",
            "PYTHONUNBUFFERED": "1",
            "PIP_NO_CACHE_DIR": "1",
            "TERM": "xterm-256color",
        }
        self.state = {
            **data,
            "status": "running",
            "started": time.time(),
            "exit_code": None,
            "error": None,
        }
        self.reason = None
        (ROOT / data["id"]).mkdir(exist_ok=True)
        self.process = subprocess.Popen(
            ["/bin/bash", "--noprofile", "--norc", "-c", data["command"]],
            cwd=cwd,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
        os.close(slave)
        self.state["pid"] = self.process.pid
        save(self.state)
        threading.Thread(target=self.watch, daemon=True).start()

    def stop(self, reason="Stopped by operator", immediate=False):
        # Descendants may still own the PTY after their original shell exits.
        if self.reason:
            return
        self.reason = reason
        try:
            os.killpg(self.process.pid, signal.SIGKILL if immediate else signal.SIGTERM)
        except ProcessLookupError:
            return

        def force():
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        threading.Thread(target=force, daemon=True).start()

    def watch(self):
        timeout = self.state.get("timeout", 600)
        limit = self.state.get("output_limit_bytes", 32_000_000)
        written = 0
        log = ROOT / self.state["id"] / "output.log"
        try:
            with log.open("ab", buffering=0) as output:
                while True:
                    if timeout and time.time() - self.state["started"] > timeout:
                        self.stop("Command timeout")
                    if select.select([self.master], [], [], 0.1)[0]:
                        try:
                            chunk = os.read(self.master, 65536)
                        except OSError:
                            break
                        if not chunk:
                            break
                        output.write(chunk)
                        written += len(chunk)
                        if limit and written >= limit and not self.reason:
                            # Stop generation at its source. Keep every byte read, including
                            # PTY output drained during termination; never silently crop a log.
                            self.stop("Command output limit reached; process stopped to protect project "
                                      "storage. Full captured output is preserved. Inspect the cause "
                                      "before retrying or increasing the configured limit.", immediate=True)
                    elif self.process.poll() is not None:
                        break
            code = self.process.wait()
            self.state.update(
                status="stopped" if self.reason else "completed" if code == 0 else "failed",
                exit_code=code,
                ended=time.time(),
                error=self.reason,
                output_bytes=written,
            )
        except Exception as exc:
            self.state.update(status="failed", error=str(exc), ended=time.time())
        finally:
            # Processes must be owned by a running job (including long-lived services).
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(self.master)
            with LOCK:
                save(self.state)
                JOBS.pop(self.state["id"], None)


def dispatch(data):
    op = data["op"]
    if op == "health":
        return {"ready": True, "supervisor_version": 4}
    key = data["id"]
    if not key.isalnum() or len(key) > 80:
        raise ValueError("Invalid job identifier")
    if op == "start":
        existing = ROOT / key / "state.json"
        if existing.exists():
            return json.loads(existing.read_text())  # idempotent launch after controller restart
        job = Job(data)
        JOBS[key] = job
        return job.state
    if op == "inspect":
        path = ROOT / key / "state.json"
        return json.loads(path.read_text()) if path.exists() else {"status": "missing"}
    job = JOBS.get(key)
    if not job:
        raise ValueError("Job is not running")
    if op == "stop":
        job.stop()
    elif op == "input":
        os.write(job.master, data["text"].encode())
    else:
        raise ValueError("Unknown operation")
    return {"ok": True}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            data = json.loads(self.rfile.readline(2_000_000))
            with LOCK:
                result = dispatch(data)
            response = {"result": result}
        except Exception as exc:
            response = {"error": str(exc)}
        self.wfile.write(json.dumps(response).encode() + b"\n")


if __name__ == "__main__":
    # A persistent container needs an init: reap orphaned grandchildren without
    # stealing Popen's direct-child wait statuses from the supervisor threads.
    if os.getpid() == 1:
        supervisor = os.fork()
        if supervisor:

            def forward(signum, _frame):
                try:
                    os.kill(supervisor, signum)
                except ProcessLookupError:
                    pass

            signal.signal(signal.SIGTERM, forward)
            signal.signal(signal.SIGINT, forward)
            while True:
                try:
                    pid, status = os.waitpid(-1, 0)
                except InterruptedError:
                    continue
                if pid == supervisor:
                    raise SystemExit(os.waitstatus_to_exitcode(status))
    ROOT.mkdir(exist_ok=True)
    for name in ("tmp", "home"):
        (Path("/project/.thelab") / name).mkdir(parents=True, exist_ok=True)
    if not Path("/project/.thelab/venv/bin/python").exists():
        subprocess.run(
            ["python", "-m", "venv", "--system-site-packages", "/project/.thelab/venv"], check=True
        )
    for path in ROOT.glob("*/state.json"):
        state = json.loads(path.read_text())
        if state["status"] == "running":
            state.update(
                status="interrupted",
                error="Sandbox restarted; command was not replayed",
                ended=time.time(),
            )
            save(state)
    socket = ROOT / "control.sock"
    socket.unlink(missing_ok=True)
    with socketserver.ThreadingUnixStreamServer(str(socket), Handler) as server:
        socket.chmod(0o600)
        server.serve_forever()
