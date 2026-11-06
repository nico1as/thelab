"""Real filesystem, PTY and local HTTP contracts; no simulated command/model outputs."""
import asyncio
import hashlib
import json
import os

import httpx
import pytest
from fastapi import FastAPI

from the_lab import files
from the_lab.config import Settings
from the_lab.execution import Sandbox
from the_lab.runtime import Runtime
from the_lab.workbench import Workbench
from the_lab.workbench_api import install_workbench


def test_workspace_write_ignores_attacker_temp_and_rejects_special_reads(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("preserved")
    (root / "main.py.thelab-write").symlink_to(outside)
    files.write(root, "main.py", "print(42)\n")
    assert outside.read_text() == "preserved"
    assert files.read_text(root, "main.py") == "print(42)\n"
    os.mkfifo(root / "fifo")
    with pytest.raises(ValueError, match="regular"):
        files.read_text(root, "fifo")
    assert {item["path"] for item in files.listing(root)} == {"main.py"}
    assert set(files.snapshot(root)) == {"main.py"}
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        files.write(root, "linked/outside", "overwritten")
    assert outside.read_text() == "preserved"


def test_job_output_and_state_cannot_read_host_links_or_block_on_fifo(tmp_path):
    sandbox = Sandbox(Settings(data_dir=tmp_path))
    control = sandbox.control("example")
    (control / "job").mkdir(parents=True)
    private = tmp_path / "private"
    private.write_text("must never be returned")
    (control / "job/output.log").symlink_to(private)
    with pytest.raises(OSError):
        sandbox.output("example", "job")
    (control / "job/output.log").unlink()
    os.mkfifo(control / "job/output.log")
    with pytest.raises(ValueError, match="regular"):
        sandbox.output("example", "job")
    (control / "job/output.log").unlink()
    (control / "job/output.log").write_text("some output")
    assert sandbox.output("example", "job", -6)["text"] == "output"


def test_explorer_operations_are_explicit_and_no_clobber(tmp_path):
    files.operate(tmp_path, "create_directory", "src")
    files.operate(tmp_path, "create_file", "src/app.py", content="print(42)\n")
    files.operate(tmp_path, "create_file", "src/exists.py", content="preserved")
    with pytest.raises(FileExistsError):
        files.operate(tmp_path, "move", "src/app.py", destination="src/exists.py")
    assert (tmp_path / "src/exists.py").read_text() == "preserved"
    files.operate(tmp_path, "move", "src/app.py", destination="moved.py")
    with pytest.raises(ValueError, match="changed"):
        files.operate(tmp_path, "delete", "moved.py", previous_hash=hashlib.sha256(b"outdated").hexdigest())
    files.operate(tmp_path, "delete", "moved.py")
    with pytest.raises(OSError):
        files.operate(tmp_path, "delete", "src")
    files.operate(tmp_path, "delete", "src", recursive=True)
    assert not (tmp_path / "src").exists()


async def finished(workbench, pid, key):
    for _ in range(100):
        state = await workbench.sync(workbench.get(pid, key))
        if state["status"] not in {"starting", "running"}:
            return state
        await asyncio.sleep(0.05)
    raise AssertionError("Real command did not finish")


@pytest.mark.asyncio
async def test_real_host_terminal_approval_and_restart_receipts(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Workbench", "")
    pid = project["id"]
    bench = Workbench(runtime)
    try:
        # Requesting does not execute, and changing an approved request is impossible.
        approval = await bench.request_host(project["director"], "printf 'once\\n' >> count.txt", request_id="approve-once")
        assert approval["status"] == "pending"
        assert not (runtime.workspace(pid) / "count.txt").exists()
        with pytest.raises(ValueError, match="cannot change"):
            await bench.request_host(project["director"], "printf hacked", request_id="approve-once")
        accepted = await bench.decide(pid, approval["id"], True)
        assert (await finished(bench, pid, accepted["run_id"]))["status"] == "completed"
        assert await bench.decide(pid, approval["id"], True) == accepted
        assert (runtime.workspace(pid) / "count.txt").read_text() == "once\n"
        with pytest.raises(ValueError, match="new human approval"):
            await bench.action(pid, accepted["run_id"], "restart")
        denied = await bench.request_host(project["director"], "touch prohibited", request_id="deny")
        await bench.decide(pid, denied["id"], False)
        assert not (runtime.workspace(pid) / "prohibited").exists()
        # Human terminal shares a PTY with input and resize, not a fabricated transcript.
        run = await bench.run(pid, "read -r value; printf 'answer:%s\\n' \"$value\"", target="host", kind="terminal")
        await bench.action(pid, run["id"], "resize", cols=110, rows=32)
        await bench.action(pid, run["id"], "input", text="forty-two\n")
        assert (await finished(bench, pid, run["id"]))["exit_code"] == 0
        assert "answer:forty-two" in bench.output(pid, run["id"])["text"]
        interactive = await bench.run(pid, "bash --noprofile --norc -i", target="host", kind="terminal")
        await bench.action(pid, interactive["id"], "input", text="sleep 60\n")
        await asyncio.sleep(0.2)
        await bench.action(pid, interactive["id"], "input", text="\x03")
        await bench.action(pid, interactive["id"], "input", text="printf 'interrupted-ok\\n'; exit\n")
        assert (await finished(bench, pid, interactive["id"]))["exit_code"] == 0
        assert "interrupted-ok" in bench.output(pid, interactive["id"])["text"]
        # A fresh controller object can inspect the actual durable daemon state.
        restored = Workbench(runtime)
        assert (await restored.sync(restored.get(pid, run["id"])))["status"] == "completed"
        repeat = await bench.run(pid, "printf saved", target="host", request_id="human-once")
        assert (await bench.run(pid, "printf saved", target="host", request_id="human-once"))["id"] == repeat["id"]
    finally:
        await bench.delete_project(pid)
        await bench.close()
        await runtime.close()


@pytest.mark.asyncio
async def test_real_service_preview_has_an_isolated_origin_and_stops(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Service preview", "")
    pid = project["id"]
    bench = Workbench(runtime)
    files.write(runtime.workspace(pid), "index.html", "<h1>Actual service</h1>")
    import socket
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    try:
        run = await bench.run(pid, f"{os.sys.executable} -m http.server {port} --bind 127.0.0.1", target="host", kind="service", port=port)
        assert run["preview_url"].startswith("http://127.0.0.1:")
        assert f":{port}/" not in run["preview_url"]
        async with httpx.AsyncClient() as client:
            for _ in range(50):
                response = await client.get(run["preview_url"])
                if response.status_code == 200:
                    break
                await asyncio.sleep(0.1)
            assert "Actual service" in response.text
            assert "sandbox allow-scripts allow-forms" in response.headers["content-security-policy"]
            assert "allow-same-origin" not in response.headers["content-security-policy"]
            denied = await client.get(run["preview_url"], headers={"Host": "attacker.example"})
            assert denied.status_code == 403
        await bench.action(pid, run["id"], "stop")
        assert (await finished(bench, pid, run["id"]))["status"] == "stopped"
        assert run["id"] not in bench.previews
    finally:
        await bench.delete_project(pid)
        await bench.close()
        await runtime.close()


@pytest.mark.asyncio
async def test_cancelled_approval_launch_never_silently_replays(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Interrupted host approval", "")
    pid = project["id"]
    bench = Workbench(runtime)
    try:
        approval = await bench.request_host(project["director"], "printf once >> marker", request_id="cancelled")
        task = asyncio.create_task(bench.decide(pid, approval["id"], True))
        while bench.get(pid, approval["id"], "workbench_approval")["status"] == "pending":
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        record = bench.get(pid, approval["id"], "workbench_approval")
        assert record["status"] == "approved"
        await bench.decide(pid, approval["id"], True)
        state = await bench.sync(bench.get(pid, record["run_id"]))
        assert state["status"] in {"interrupted", "running", "completed"}
        if state["status"] == "running":
            await finished(bench, pid, record["run_id"])
        marker = runtime.workspace(pid) / "marker"
        assert not marker.exists() or marker.read_text() == "once"
    finally:
        await bench.delete_project(pid)
        await bench.close()
        await runtime.close()


@pytest.mark.asyncio
async def test_host_approval_stays_pending_until_global_command_capacity_exists(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Shared workbench capacity", "")
    pid = project["id"]
    runtime.store.patch(pid, max_jobs=1)
    bench = Workbench(runtime)
    try:
        occupied = await bench.run(pid, "sleep 60", target="host", kind="terminal")
        request = await bench.request_host(project["director"], "printf granted", request_id="capacity")
        with pytest.raises(ValueError, match="capacity reached"):
            await bench.decide(pid, request["id"], True)
        assert bench.get(pid, request["id"], "workbench_approval")["status"] == "pending"
        await bench.action(pid, occupied["id"], "stop")
        await finished(bench, pid, occupied["id"])
        accepted = await bench.decide(pid, request["id"], True)
        await finished(bench, pid, accepted["run_id"])
        await bench.tick(pid)
        signals = [event for event in runtime.store.events(pid, 0) if event["kind"] == "collaboration.signal"
                   and event["data"].get("resource") == accepted["run_id"]]
        assert len(signals) == 1
    finally:
        await bench.delete_project(pid)
        await bench.close()
        await runtime.close()


@pytest.mark.asyncio
async def test_corrupt_workbench_receipt_does_not_block_peers_and_health_recovers(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Workbench receipt isolation", "")
    pid = project["id"]
    bench = Workbench(runtime)
    try:
        for key in ("wgood", "wbad"):
            runtime.store.put("workbench_run", pid, {
                "command": "prior command", "cwd": ".", "target": "host", "kind": "test", "status": "running",
            }, key=key)
            directory = bench.host.control(pid) / key
            directory.mkdir(parents=True)
            (directory / "state.json").write_text("invalid JSON" if key == "wbad" else json.dumps({"status": "completed", "exit_code": 0}))
        await bench.tick(pid)
        assert runtime.store.get("wgood")["status"] == "completed"
        assert f"workbench:{pid}:wbad" in runtime.monitor_errors
        (bench.host.control(pid) / "wbad/state.json").write_text(json.dumps({"status": "failed", "exit_code": 7}))
        await bench.tick(pid)
        assert not runtime.monitor_errors
        assert runtime.store.get("wbad")["exit_code"] == 7
    finally:
        await bench.close()
        await runtime.close()


@pytest.mark.asyncio
async def test_host_preview_cannot_proxy_unrelated_controller_or_machine_services(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    requests = []

    class Controller(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"privileged controller content")

        def log_message(self, *_):
            pass

    controller = ThreadingHTTPServer(("127.0.0.1", 0), Controller)
    thread = threading.Thread(target=controller.serve_forever, daemon=True)
    thread.start()
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Preview ownership", "")
    pid = project["id"]
    bench = Workbench(runtime)
    try:
        run = await bench.run(pid, "sleep 60", target="host", kind="service", port=controller.server_port)
        async with httpx.AsyncClient() as client:
            response = await client.get(run["preview_url"] + "api/secret")
        assert response.status_code == 502
        assert "not owned" in response.text
        assert not requests
        assert "privileged controller content" not in response.text
    finally:
        await bench.delete_project(pid)
        await bench.close()
        await runtime.close()
        await asyncio.to_thread(controller.shutdown)
        controller.server_close()
        thread.join()


@pytest.mark.asyncio
async def test_file_routes_keep_legacy_run_evidence_without_execution_controls(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Workbench API", "")
    pid = project["id"]
    app = FastAPI()
    bench = install_workbench(app, runtime)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        try:
            prefix = f"/api/projects/{pid}"
            response = await client.post(prefix + "/files/operation", json={"operation": "create_file", "path": "hello.py", "content": "print('hello')\n"})
            assert response.status_code == 200
            search = await client.get(prefix + "/files/search", params={"q": "hello"})
            assert search.json()["items"][0]["path"] == "hello.py"
            execution = await client.post(prefix + "/runs", json={"command": f"{os.sys.executable} hello.py", "target": "host"})
            assert execution.status_code in {404, 405}
            assert not bench.records('workbench_run', pid)
            # Older receipts stay readable; their launcher is no longer exposed.
            run = await bench.run(pid, f"{os.sys.executable} hello.py", target="host")
            assert (await finished(bench, pid, run["id"]))["status"] == "completed"
            output = await client.get(prefix + f"/runs/{run['id']}/output")
            assert "hello" in output.json()["text"]
        finally:
            await bench.delete_project(pid)
            await bench.close()
            await runtime.close()


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("LAB_CONTAINER_TESTS") != "1", reason="Enable real container tests explicitly")
@pytest.mark.asyncio
async def test_container_workbench_reuses_project_environment_and_previews_service(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Container workbench", "")
    pid = project["id"]
    bench = Workbench(runtime)
    try:
        await runtime.sandbox.start(pid, runtime.workspace(pid), "existingcommand",
                                    "printf 'shared environment' > existing.txt; python -c 'import sys;print(sys.prefix)'")
        for _ in range(100):
            if (await runtime.sandbox.inspect(pid, "existingcommand"))["status"] != "running":
                break
            await asyncio.sleep(0.05)
        run = await bench.run(pid, "cat existing.txt; python -c 'import sys; print(sys.prefix)'", target="container")
        assert (await finished(bench, pid, run["id"]))["exit_code"] == 0
        output = bench.output(pid, run["id"])["text"]
        assert "shared environment" in output
        assert "/project/.thelab/venv" in output
        service = await bench.run(pid, "python -m http.server 9143 --bind 127.0.0.1", kind="service", port=9143)
        async with httpx.AsyncClient() as client:
            for _ in range(30):
                response = await client.get(service["preview_url"] + "existing.txt")
                if response.status_code == 200:
                    break
                await asyncio.sleep(0.1)
            assert response.text == "shared environment"
        await bench.action(pid, service["id"], "stop")
        assert (await finished(bench, pid, service["id"]))["status"] == "stopped"
    finally:
        await bench.close()
        await runtime.sandbox.remove(pid)
        await runtime.close()


@pytest.mark.asyncio
async def test_agent_approval_wait_and_private_terminal_share_follow_real_events(tmp_path):
    from the_lab.store import uid

    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True
    p = runtime.project('Host event flow', '')
    pid, aid = p['id'], p['director']
    peer = runtime.agent(pid, 'Peer', 'Independent task', aid)
    try:
        approval = await runtime.workbench.request_host(aid, 'printf approved', request_id=uid())
        waiting = await runtime.tool(aid, 'wait_for', {
            'approvals': [approval['id']], 'reason': 'Waiting for exact-command approval'}, uid())
        assert waiting['yield']
        await runtime.workbench.decide(pid, approval['id'], False)
        assert not runtime.store.get(aid).get('waiting_for')
        assert runtime.store.inbox(aid)

        run = await runtime.workbench.run(pid, 'printf private-output', target='host')
        for _ in range(100):
            run = await runtime.workbench.sync(run)
            if run['status'] not in {'starting', 'running'}:
                break
            await asyncio.sleep(.02)
        with pytest.raises(ValueError, match='not been shared'):
            await runtime.tool(aid, 'job', {'operation': 'inspect', 'id': run['id']}, uid())
        runtime.message(pid, 'human', 'Inspect terminal ' + run['id'], channel=aid, dispatch=False)
        result = await runtime.tool(aid, 'job', {'operation': 'inspect', 'id': run['id']}, uid())
        assert 'private-output' in result['output']
        with pytest.raises(ValueError, match='not been shared'):
            await runtime.tool(peer['id'], 'job', {'operation': 'inspect', 'id': run['id']}, uid())
        with pytest.raises(ValueError, match='controlled by the human'):
            await runtime.tool(aid, 'job', {'operation': 'input', 'id': run['id'], 'text': 'whoami'}, uid())
    finally:
        await runtime.workbench.delete_project(pid)
        await runtime.close()


@pytest.mark.asyncio
async def test_stop_agent_stops_approved_host_command_but_keeps_human_terminal(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True
    p = runtime.project('Stop scope', '')
    pid, aid = p['id'], p['director']
    try:
        approval = await runtime.workbench.request_host(aid, 'sleep 60', request_id='owned-sleep')
        decision = await runtime.workbench.decide(pid, approval['id'], True)
        human = await runtime.workbench.run(pid, 'sleep 60', target='host')
        await runtime.stop_agents(pid, [aid], 'pause')
        owned = await runtime.workbench.sync(runtime.workbench.get(pid, decision['run_id']))
        human = await runtime.workbench.sync(human)
        assert owned['status'] == 'stopped'
        assert human['status'] == 'running'
    finally:
        await runtime.workbench.delete_project(pid)
        await runtime.close()
