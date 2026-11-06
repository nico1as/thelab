"""Human workbench: the existing container, an explicitly separate host, and isolated previews.

Host approvals authorize one immutable command invocation. They are ordinary durable
records, not a setting that silently grants subsequent agent commands host access.
"""
import asyncio
import base64
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import files
from .execution import Sandbox
from .store import uid


class HostTerminal(Sandbox):
    """Same PTY protocol, in a host supervisor not mounted into any agent container."""

    def control(self, pid):
        return self.root / "host-runtime" / pid

    def ensure(self, pid, workspace):
        with self.lock:
            directory = self.control(pid)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                return self.rpc(pid, {"op": "health"})
            except (OSError, ValueError):
                pass
            pidfile = directory / "supervisor.pid"
            if pidfile.exists():
                previous = int(files.read_text(directory, "supervisor.pid", internal=True))
                try:
                    command = Path(f"/proc/{previous}/cmdline").read_bytes()
                    if str(directory).encode() in command and b"sandbox_daemon.py" in command:
                        raise ValueError("Host supervisor is still starting or unavailable; retry shortly")
                except FileNotFoundError:
                    pass
            # Do not pass the controller's provider tokens into the terminal environment.
            environment = {k: v for k, v in os.environ.items() if k in {
                "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE",
                "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "SSH_AUTH_SOCK", "TERM", "COLORTERM", "TZ",
            }}
            program = Path(__file__).with_name("sandbox_daemon.py")
            with (directory / "supervisor.log").open("ab") as output:
                child = subprocess.Popen(
                    [sys.executable, "-u", str(program), "--host", "--root", str(directory),
                     "--workspace", str(workspace.resolve())],
                    cwd=workspace, env=environment, stdin=subprocess.DEVNULL,
                    stdout=output, stderr=output, start_new_session=True,
                )
            files.write(directory, "supervisor.pid", str(child.pid))
            # Reap this direct child even when project deletion happens much later.
            threading.Thread(target=child.wait, daemon=True).start()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise ValueError("Host terminal supervisor exited; inspect its supervisor.log")
                try:
                    return self.rpc(pid, {"op": "health"})
                except (OSError, ValueError):
                    time.sleep(0.05)
            raise ValueError("Host terminal supervisor did not become ready")

    async def remove(self, pid):
        directory = self.control(pid)
        try:
            state = await asyncio.to_thread(self.rpc, pid, {"op": "shutdown"})
            if not state.get("stopped"):
                raise RuntimeError("Host sessions have not stopped; preserve the runtime directory and retry")
        except (OSError, ValueError):
            try:
                previous = int(files.read_text(directory, "supervisor.pid", internal=True))
                command = Path(f"/proc/{previous}/cmdline").read_bytes()
                if str(directory).encode() in command and b"sandbox_daemon.py" in command:
                    raise RuntimeError("Host supervisor is unreachable but still running; project files were preserved")
            except FileNotFoundError:
                pass
        if directory.exists():
            # Shutdown drains PTYs and records the final state before returning.
            await asyncio.to_thread(shutil.rmtree, directory)

    async def retire_idle(self, pid):
        """Release an unused host supervisor while retaining every command receipt/log."""
        if not (self.control(pid) / "control.sock").exists():
            return
        try:
            await asyncio.to_thread(self.rpc, pid, {"op": "shutdown", "only_if_idle": True})
        except (OSError, ValueError):
            pass


class Preview:
    """A separate loopback origin. It cannot inherit THELAB's DOM, storage or cookies."""

    def __init__(self, source):
        self.source = source
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def handle_request(self):
                expected = f"127.0.0.1:{self.server.server_port}"
                if self.headers.get("Host") != expected:
                    self.send_error(403, "This preview only accepts its loopback host")
                    return
                if self.headers.get("Upgrade"):
                    self.send_error(501, "WebSocket previews are not supported yet; use a regular HTTP app")
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 8_000_000:
                    self.send_error(413)
                    return
                if not self.path.startswith("/") or self.path.startswith("//"):
                    self.send_error(400)
                    return
                try:
                    headers = {k: v for k, v in self.headers.items() if k.lower() in {
                        "accept", "accept-language", "content-type", "range", "if-none-match",
                    }}
                    status, response_headers, body = owner.source(
                        self.command, self.path, headers, self.rfile.read(length))
                except Exception as exc:
                    status, response_headers, body = 502, [], str(exc).encode()
                self.send_response(status)
                for key, value in response_headers:
                    if key.lower() in {"content-type", "etag", "last-modified", "content-range", "accept-ranges"}:
                        self.send_header(key, value)
                    elif key.lower() == "location":
                        # Redirects must stay within this preview origin.
                        parsed = urlsplit(value)
                        if not parsed.netloc and value.startswith("/") and not value.startswith("//"):
                            self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", (
                    f"sandbox allow-scripts allow-forms; default-src http://{expected} data: blob:; "
                    f"script-src http://{expected} 'unsafe-inline' 'unsafe-eval'; "
                    f"style-src http://{expected} 'unsafe-inline'; "
                    f"connect-src http://{expected}; form-action http://{expected}; "
                    "object-src 'none'; frame-src 'none'; base-uri 'self'"
                ))
                # Requests from a sandboxed document have an opaque origin. This gives
                # it access only to its own preview API, never the controller API.
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = handle_request

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.1), daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class Workbench:
    def __init__(self, runtime):
        self.runtime = runtime
        self.store = runtime.store
        self.host = HostTerminal(runtime.s)
        self.previews = {}
        self.lock = asyncio.Lock()
        self.launching = set()

    def records(self, kind, pid, *, active=False, pending=False, limit=500):
        query = "SELECT data FROM records WHERE kind=? AND project=?"
        if active:
            query += " AND json_extract(data,'$.status') IN ('starting','running')"
        if pending:
            query += " AND json_extract(data,'$.status')='pending'"
        query += " ORDER BY created DESC LIMIT ?"
        with self.store.lock:
            rows = self.store.db.execute(query, (kind, pid, limit)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def backend(self, run):
        return self.host if run["target"] == "host" else self.runtime.sandbox

    def validate(self, pid, command, cwd=".", target="container", kind="run", port=None):
        root = self.runtime.workspace(pid)
        if not isinstance(command, str) or not command.strip() or len(command) > 30000:
            raise ValueError("A command of 1–30,000 characters is required")
        if target not in {"container", "host"} or kind not in {"run", "test", "terminal", "service"}:
            raise ValueError("Invalid execution target or kind")
        path = files.safe_path(root, cwd)
        if not path.is_dir():
            raise ValueError("Working directory must be an existing project directory")
        if port is not None and (not isinstance(port, int) or not 1 <= port <= 65535):
            raise ValueError("Choose a service port between 1 and 65535")
        if port is not None and kind != "service":
            raise ValueError("A preview port belongs to a service run")
        return {"command": command, "cwd": path.relative_to(root).as_posix(),
                "target": target, "kind": kind, "port": port}

    def _key(self, pid, actor, request_id):
        return "w" + hashlib.sha256(f"{pid}:{actor}:{request_id}".encode()).hexdigest()[:30] if request_id else "w" + uid()

    def capacity(self, pid, actor):
        with self.store.lock:
            used = self.store.db.execute(
                "SELECT count(*) FROM records WHERE project=? AND kind IN ('job','workbench_run') "
                "AND json_extract(data,'$.status') IN ('starting','running')", (pid,),
            ).fetchone()[0]
        if used >= self.runtime.limit(pid, "max_jobs"):
            question = self.runtime.request_quota(pid, "max_jobs", None if actor == "human" else actor)
            raise ValueError(f"Concurrent command capacity reached. Existing sessions continue; "
                             f"adjust the project limit or stop a session. Question: {question['id']}")

    async def run(self, pid, command, cwd=".", target="container", kind="run", port=None,
                  request_id=None, label="", actor="human", approval_id=None):
        spec = self.validate(pid, command, cwd, target, kind, port)
        if actor != "human" and target == "host":
            raise ValueError("Agent host execution requires its exact pending approval to be accepted")
        key = self._key(pid, actor, request_id)
        await self.tick(pid)
        async with self.lock:
            try:
                old = self.store.get(key, "workbench_run")
                if any(old.get(field) != value for field, value in spec.items()):
                    raise ValueError("Request ID already belongs to a different command")
                return await self.sync(old)
            except KeyError:
                pass
            self.capacity(pid, actor)
            run = self.store.put("workbench_run", pid, {**spec, "actor": actor, "label": label[:120],
                                 "status": "starting", "approval_id": approval_id}, key=key)
            self.store.event(pid, "workbench.started", run)
            return await self._launch(run)

    async def _launch(self, run):
        self.launching.add(run["id"])
        try:
            state = await self.backend(run).start(
                run["project_id"], self.runtime.workspace(run["project_id"]), run["id"], run["command"],
                run["cwd"], timeout=0 if run["kind"] in {"terminal", "service"} else 3600,
            )
            run = self.store.patch(run["id"], **{k: v for k, v in state.items() if k in {
                "status", "started", "ended", "exit_code", "error", "output_bytes",
            }})
            terminal = run["status"] not in {"starting", "running"}
            self.store.event(run["project_id"], "workbench.finished" if terminal else "workbench.running", run)
            if terminal:
                self.runtime.signal(run["project_id"], "job", run["id"], status=run["status"])
        except Exception as exc:
            run = self.store.patch(run["id"], status="failed", error=str(exc), ended=time.time())
            self.store.event(run["project_id"], "workbench.finished", run)
            self.runtime.signal(run["project_id"], "job", run["id"], status=run["status"])
            return run
        finally:
            self.launching.discard(run["id"])
        return self.public(run)

    def public(self, run):
        result = dict(run)
        if run.get("port") and run["status"] == "running":
            preview = self.previews.get(run["id"])
            if preview is None:
                backend = self.backend(run)

                def source(method, path, headers, body):
                    result = backend.rpc(run["project_id"], {"op": "http", "port": run["port"],
                                         "id": run["id"],
                                         "method": method, "path": path, "headers": headers,
                                         "body": base64.b64encode(body).decode()})
                    return result["status"], result["headers"], base64.b64decode(result["body"])

                preview = self.previews[run["id"]] = Preview(source)
            result["preview_url"] = preview.url
            result["preview_notice"] = ("Live service; isolated browser origin. Bundle dependencies locally: external CDN "
                                        "resources are blocked. HTTP supported; WebSocket and streaming responses unavailable.")
        return result

    async def sync(self, run):
        if run["id"] in self.launching:
            return self.public(run)
        if run["status"] in {"starting", "running"}:
            try:
                state = await self.backend(run).inspect(run["project_id"], run["id"])
                if state["status"] == "missing":
                    state = {"status": "interrupted", "error": "No execution receipt exists. Not replayed automatically."}
                changes = {k: v for k, v in state.items() if k in {
                    "status", "exit_code", "error", "started", "ended", "output_bytes",
                }}
                with self.store.transaction():
                    previous = self.store.get(run["id"], "workbench_run")["status"]
                    run = self.store.patch(run["id"], **changes)
                    if previous != run["status"]:
                        terminal = run["status"] not in {"starting", "running"}
                        self.store.event(run["project_id"], "workbench.finished" if terminal else "workbench.running", run)
                        if terminal:
                            self.runtime.signal(run["project_id"], "job", run["id"], status=run["status"])
            except Exception as exc:
                run = {**run, "inspection_error": str(exc)}
        if run["status"] not in {"starting", "running"} and run["id"] in self.previews:
            await asyncio.to_thread(self.previews.pop(run["id"]).close)
        return self.public(run)

    async def tick(self, pid):
        """Refresh native command receipts; no model calls and no replay on restart."""
        records = self.records("workbench_run", pid, active=True)
        prefix = f"workbench:{pid}:"
        known = {prefix + run["id"] for run in records}
        for key in list(self.runtime.monitor_errors):
            if key.startswith(prefix) and key not in known:
                self.runtime.monitor_errors.pop(key, None)
        for run in records:
            key = prefix + run["id"]
            try:
                state = await self.sync(run)
                if state.get("inspection_error"):
                    raise ValueError(state["inspection_error"])
                self.runtime.monitor_errors.pop(key, None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self.runtime.monitor_errors.get(key) != str(exc):
                    logging.getLogger(__name__).warning("Cannot monitor workbench run %s: %s", run["id"], exc)
                self.runtime.monitor_errors[key] = str(exc)

    def get(self, pid, key, kind="workbench_run"):
        record = self.store.get(key, kind)
        if record["project_id"] != pid:
            raise KeyError(key)
        return record

    async def snapshot(self, pid):
        self.runtime.workspace(pid)
        records = self.records("workbench_run", pid, limit=100)
        runs = [await self.sync(run) for run in records]
        # Running sessions never disappear because many finished ones were created.
        known = {run["id"] for run in runs}
        runs.extend([await self.sync(run) for run in self.records("workbench_run", pid, active=True)
                     if run["id"] not in known])
        approvals = self.records("workbench_approval", pid, pending=True)
        seen = {approval["id"] for approval in approvals}
        approvals.extend(record for record in self.records("workbench_approval", pid, limit=100)
                         if record["id"] not in seen)
        return {"runs": runs, "approvals": approvals,
                "entrypoints": self.records("workbench_entrypoint", pid),
                "host_notice": "Host runs use this machine and its dependencies; container runs reuse the agents' environment."}

    def output(self, pid, key, offset=0):
        run = self.get(pid, key)
        return {**self.backend(run).output(pid, key, offset), "status": run["status"]}

    async def action(self, pid, key, action, text="", cols=100, rows=30, actor="human"):
        run = self.get(pid, key)
        if action == "restart":
            state = await self.sync(run)
            if state["status"] in {"running", "starting"}:
                raise ValueError("Stop this session before restarting it")
            if run.get("approval_id"):
                raise ValueError("An agent host command needs a new human approval for every execution")
            return await self.run(pid, run["command"], run["cwd"], run["target"], run["kind"],
                                  run.get("port"), label=run.get("label", ""))
        if action not in {"stop", "input", "resize"}:
            raise ValueError("Unknown terminal action")
        try:
            result = await self.backend(run).action(pid, key, action, text=text, cols=cols, rows=rows)
        except ValueError:
            # A terminal can exit between its last output and a browser resize/Stop.
            # Those operations are harmless; don't tear down the final output stream.
            state = await self.sync(run)
            if action in {"resize", "stop"} and state["status"] not in {"running", "starting"}:
                return {"ok": True, "closed": True}
            raise
        self.store.event(pid, "workbench.action", {"run_id": key, "action": action, "actor": actor})
        if action == "stop":
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = await self.sync(self.get(pid, key))
                if state["status"] not in {"running", "starting"}:
                    return {**result, "status": state["status"]}
                await asyncio.sleep(0.05)
            raise ValueError("Stop was requested but has not been confirmed; inspect the session before retrying")
        return result

    async def request_host(self, aid, command, cwd=".", request_id=None, kind="run", label=""):
        agent = self.store.get(aid, "agent")
        pid = agent["project_id"]
        spec = self.validate(pid, command, cwd, "host", kind)
        if kind == "terminal":
            raise ValueError("Agents request one exact host command, not an unrestricted interactive shell")
        key = "h" + self._key(pid, aid, request_id)[1:]
        try:
            old = self.get(pid, key, "workbench_approval")
            if any(old.get(field) != value for field, value in spec.items()):
                raise ValueError("An approval request cannot change its command or directory")
            return old
        except KeyError:
            pass
        record = self.store.put("workbench_approval", pid, {**spec, "agent_id": aid,
                                "label": label[:120], "status": "pending"}, key=key)
        self.store.event(pid, "host.approval_requested", record)
        return record

    async def decide(self, pid, key, approve):
        await self.tick(pid)
        async with self.lock:
            record = self.get(pid, key, "workbench_approval")
            if record["status"] != "pending":
                return record  # Lost HTTP responses may be retried; never run twice.
            if not approve:
                result = self.store.patch(key, status="declined", decided=time.time())
                self.store.event(pid, "host.approval_decided", result)
                self.notify_approval(result)
                return result
            self.capacity(pid, record["agent_id"])
            run_id = "w" + key[1:]
            with self.store.transaction():
                result = self.store.patch(key, status="approved", decided=time.time(), run_id=run_id)
                run = self.store.put("workbench_run", pid, {
                    **{k: record[k] for k in ("command", "cwd", "target", "kind", "port", "label")},
                    "actor": record["agent_id"], "approval_id": key, "status": "starting",
                }, key=run_id)
                self.store.event(pid, "host.approval_decided", result)
                self.store.event(pid, "workbench.started", run)
            await self._launch(run)
            self.notify_approval(result)
            return result

    def notify_approval(self, record):
        # This is a targeted system event, preserving the agent's mission and channel rules.
        if hasattr(self.runtime, "signal"):
            self.runtime.signal(record['project_id'], 'approval', record['id'], status=record['status'])
        if hasattr(self.runtime, "message"):
            text = f"Host command request {record['id']} was {record['status']} by the human."
            if record.get("run_id"):
                text += f" Execution: {record['run_id']}. Inspect its output and result before concluding."
            self.runtime.message(record["project_id"], "system", text,
                                 targets=[record["agent_id"]], kind="message")

    def entrypoint(self, pid, label, command, cwd=".", target="container", kind="run", port=None,
                   actor="human"):
        spec = self.validate(pid, command, cwd, target, kind, port)
        record = self.store.put("workbench_entrypoint", pid, {**spec, "label": label[:120], "actor": actor})
        self.store.event(pid, "workbench.entrypoint", record)
        return record

    def preview_file(self, key, path, media_type="text/html"):
        if key not in self.previews:
            path = Path(path)

            def source(method, request_path, _headers, _body):
                if method not in {"GET", "HEAD"} or urlsplit(request_path).path != "/":
                    return 404, [], b"Not found"
                body = files.read_bytes(path.parent, path.name, 8_000_000, internal=True)
                return 200, [("Content-Type", media_type)], body

            self.previews[key] = Preview(source)
        return self.previews[key].url

    async def delete_project(self, pid):
        for run in self.records("workbench_run", pid, active=True):
            try:
                await self.backend(run).action(pid, run["id"], "stop")
            except (OSError, ValueError):
                pass
        await self.host.remove(pid)
        for key in [r["id"] for r in self.records("workbench_run", pid)]:
            if key in self.previews:
                await asyncio.to_thread(self.previews.pop(key).close)
        for key in [key for key in self.previews if key.startswith(f"asset:{pid}:")]:
            await asyncio.to_thread(self.previews.pop(key).close)

    async def close(self):
        # Sessions survive controller restarts; preview origins are recreated on demand.
        for preview in list(self.previews.values()):
            await asyncio.to_thread(preview.close)
        self.previews.clear()
        for project in self.store.list("project", limit=10000):
            await self.host.retire_idle(project["id"])
