"""Standard-library supervisor, runs only inside the project's container.

Each command owns a process group and PTY. No shell prompt parsing, eval protocol,
or controller-dependent process lifetime. Jobs and logs survive controller restarts.
"""

import base64
import fcntl
import http.client
import json
import os
import pty
import select
import signal
import socketserver
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

ROOT = Path("/runtime")
WORKSPACE = Path("/project")
HOST = False
JOBS = {}
LOCK = threading.RLock()
STOPPING = threading.Event()


def session_processes(session):
    """Include interactive shells' foreground/background process groups."""
    if not Path("/proc").is_dir():
        return
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            fields = (path / "stat").read_text().rsplit(")", 1)[1].split()
            if int(fields[3]) == session:
                yield int(path.name), int(fields[2])
        except (OSError, ValueError, IndexError):
            continue


def owns_listener(job, port):
    """A host preview can expose only sockets owned by its launched command session."""
    inodes = set()
    for protocol in ("tcp", "tcp6"):
        try:
            for line in Path(f"/proc/net/{protocol}").read_text().splitlines()[1:]:
                fields = line.split()
                if fields[3] == "0A" and int(fields[1].rsplit(":", 1)[1], 16) == port:
                    inodes.add(f"socket:[{fields[9]}]")
        except (OSError, ValueError, IndexError):
            continue
    if not inodes:
        return False
    for pid, _group in session_processes(job.process.pid):
        try:
            for descriptor in Path(f"/proc/{pid}/fd").iterdir():
                try:
                    if os.readlink(descriptor) in inodes:
                        return True
                except OSError:
                    continue
        except OSError:
            continue
    return False


def save(job):
    path = ROOT / job["id"]
    path.mkdir(exist_ok=True)
    temp = path / "state.tmp"
    temp.write_text(json.dumps(job))
    temp.replace(path / "state.json")


class Job:
    def __init__(self, data):
        cwd = (WORKSPACE / data.get("cwd", ".")).resolve()
        if not cwd.is_relative_to(WORKSPACE) or not cwd.is_dir():
            raise ValueError("cwd must be a project directory")
        self.master, slave = pty.openpty()
        env = dict(os.environ) if HOST else {
            **os.environ,
            "HOME": "/project/.thelab/home",
            "TMPDIR": "/project/.thelab/tmp",
            "PATH": "/project/.thelab/venv/bin:/opt/build-tools/bin:" + os.environ["PATH"],
            "VIRTUAL_ENV": "/project/.thelab/venv",
            "PYTHONUNBUFFERED": "1",
            "PIP_NO_CACHE_DIR": "1",
            "TERM": "xterm-256color",
        }
        env.update(TERM="xterm-256color", PYTHONUNBUFFERED="1")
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
            # Establish a controlling TTY in the child, without unsafe preexec_fn
            # callbacks in this threaded supervisor. Ctrl-C and shell job control work.
            [sys.executable, "-c",
             "import fcntl,os,sys,termios; fcntl.ioctl(0,termios.TIOCSCTTY,0); "
             "os.execv('/bin/bash',['bash','--noprofile','--norc','-c',sys.argv[1]])",
             data["command"]],
            cwd=cwd,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
        os.close(slave)
        self.resize(data.get("cols", 100), data.get("rows", 30))
        self.state["pid"] = self.process.pid
        save(self.state)
        threading.Thread(target=self.watch, daemon=True).start()

    def resize(self, cols, rows):
        cols, rows = max(20, min(400, int(cols))), max(5, min(200, int(rows)))
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def signal_session(self, signum):
        groups = {self.process.pid, *(group for _pid, group in session_processes(self.process.pid))}
        for group in groups:
            try:
                os.killpg(group, signum)
            except ProcessLookupError:
                pass

    def stop(self, reason="Stopped by operator", immediate=False):
        # Descendants may still own the PTY after their original shell exits.
        if self.reason:
            return
        self.reason = reason
        self.signal_session(signal.SIGKILL if immediate else signal.SIGTERM)

        def force():
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            self.signal_session(signal.SIGKILL)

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
            self.signal_session(signal.SIGKILL)
            os.close(self.master)
            with LOCK:
                save(self.state)
                JOBS.pop(self.state["id"], None)


def dispatch(data):
    op = data["op"]
    if op == "health":
        return {"ready": True, "supervisor_version": 5}
    if op == "shutdown":
        if not HOST:
            raise ValueError("Container lifecycle is managed by its owner")
        with LOCK:
            jobs = list(JOBS.values())
            if jobs and data.get("only_if_idle"):
                return {"stopped": False, "busy": True}
            STOPPING.set()
        for job in jobs:
            job.stop("Host terminal supervisor stopped")
        deadline = time.monotonic() + 5
        while JOBS and time.monotonic() < deadline:
            time.sleep(0.05)
        return {"stopped": not bool(JOBS)}
    if op == "http":
        # Only a caller-selected local service port; never an arbitrary URL/host.
        port = int(data["port"])
        path = data.get("path", "/")
        if not 1 <= port <= 65535 or not path.startswith("/") or path.startswith("//"):
            raise ValueError("Invalid service address")
        if HOST:
            with LOCK:
                job = JOBS.get(data.get("id"))
            if job is None or not owns_listener(job, port):
                raise ValueError("Host preview port is not owned by this running command. "
                                 "Start the web service in this session; unrelated machine services are inaccessible.")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            conn.request(data.get("method", "GET"), path,
                         body=base64.b64decode(data.get("body", "")), headers=data.get("headers", {}))
            response = conn.getresponse()
            body = response.read(8_000_001)
            if len(body) > 8_000_000:
                raise ValueError("Preview response exceeds 8 MB; serve a smaller asset")
            return {"status": response.status, "headers": list(response.getheaders()),
                    "body": base64.b64encode(body).decode()}
        finally:
            conn.close()
    key = data["id"]
    if not key.isalnum() or len(key) > 80:
        raise ValueError("Invalid job identifier")
    if op == "start":
        if STOPPING.is_set():
            raise ValueError("Supervisor is stopping; retry after it exits")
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
    elif op == "resize":
        job.resize(data["cols"], data["rows"])
    else:
        raise ValueError("Unknown operation")
    return {"ok": True}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        data = {}
        try:
            data = json.loads(self.rfile.readline(12_000_000))
            if data.get("op") in {"http", "shutdown"}:
                result = dispatch(data)
            else:
                with LOCK:
                    result = dispatch(data)
            response = {"result": result}
        except Exception as exc:
            response = {"error": str(exc)}
        self.wfile.write(json.dumps(response).encode() + b"\n")
        if data.get("op") == "shutdown" and HOST and response.get("result", {}).get("stopped"):
            threading.Thread(target=self.server.shutdown, daemon=True).start()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", action="store_true")
    parser.add_argument("--root", default="/runtime")
    parser.add_argument("--workspace", default="/project")
    arguments = parser.parse_args()
    HOST = arguments.host
    ROOT, WORKSPACE = Path(arguments.root).resolve(), Path(arguments.workspace).resolve()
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
        (WORKSPACE / ".thelab" / name).mkdir(parents=True, exist_ok=True)
    if not HOST and not Path("/project/.thelab/venv/bin/python").exists():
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
