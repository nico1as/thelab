"""Real container contracts. No mocked command runner."""

import asyncio
import os

import pytest

from the_lab.config import Settings
from the_lab.execution import Sandbox
from the_lab.runtime import Runtime
from the_lab.store import uid

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("LAB_CONTAINER_TESTS") != "1", reason="Enable real container tests explicitly"
    ),
]

@pytest.mark.asyncio
async def test_sleep_and_archive_refuse_real_running_job(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path, command_wait_seconds=0))
    r.closing = True
    p = r.project("Lifecycle command ownership", "")
    a = r.agent(p["id"], "Builder", "Build", p["director"])
    try:
        result = await r.tool(a["id"], "command", {"command": "sleep 60", "timeout": 0}, uid())
        for action in ("sleep", "archive"):
            with pytest.raises(ValueError, match="Active commands"):
                await r.manage_agent(a["id"], action)
        assert (await r.sandbox.inspect(p["id"], result["job_id"]))["status"] == "running"
        await r.tool(a["id"], "job", {"id": result["job_id"], "operation": "stop"}, uid())
        await r.tool(a["id"], "job", {"id": result["job_id"], "operation": "wait"}, uid())
        await r.manage_agent(a["id"], "sleep")
        assert r.store.get(a["id"])["status"] == "sleeping"
        r.kick(a["id"])
        assert not r.tasks
    finally:
        await r.sandbox.remove(p["id"])
        await r.close()


@pytest.mark.asyncio
async def test_command_quota_question_does_not_stop_jobs_and_approval_opens_slot(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path))
    p = r.project("Command quota", "")
    r.closing = True  # Real commands, no model scheduling.
    aid = p["director"]
    r.store.patch(p["id"], max_jobs=1)
    try:
        first = await r.tool(aid, "command", {"command": "sleep 60", "timeout": 0}, uid())
        with pytest.raises(ValueError, match="capacity reached"):
            await r.tool(aid, "command", {"command": "echo second"}, uid())
        q = r.store.list("question", p["id"])[0]
        assert q["quota_key"] == "max_jobs" and not q["blocking"]
        assert (await r.sandbox.inspect(p["id"], first["job_id"]))["status"] == "running"
        assert not r.store.get(p["id"])["paused"]
        await r.decide_quota(q["id"], "increase", 2)
        second = await r.tool(aid, "command", {"command": "echo second"}, uid())
        for _ in range(100):
            job = await r.sync_job(r.store.get(second["job_id"]))
            if job["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert job["status"] == "completed" and job["exit_code"] == 0
        assert "second" in r.sandbox.output(p["id"], second["job_id"])["text"]
    finally:
        await r.sandbox.remove(p["id"])
        await r.close()


@pytest.mark.asyncio
async def test_budget_stop_keeps_actual_reason_for_real_process(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path))
    p = r.project("Budget stop", "")
    aid = p["director"]
    # Keep model scheduling off; commands and stop run through the real supervisor.
    await r.agent_action(aid, "pause")
    try:
        failed = await r.tool(aid, "command", {"command": "exit 8"}, uid())
        for _ in range(100):
            job = await r.sync_job(r.store.get(failed["job_id"]))
            if job["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert job["exit_code"] == 8
        assert not r.store.get(p["id"])["paused"]  # A command failure isn't a project stop.
        active = await r.tool(aid, "command", {"command": "sleep 60", "timeout": 0}, uid())
        total = sum(
            f.stat().st_size
            for f in r.workspace(p["id"]).rglob("*")
            if f.is_file() and not f.is_symlink()
        )
        r.store.patch(p["id"], disk_bytes=1, disk_used=total)
        assert await r.pause_for_budget(p["id"])
        for _ in range(100):
            job = await r.sync_job(r.store.get(active["job_id"]))
            if job["status"] == "stopped":
                break
            await asyncio.sleep(0.05)
        assert job["status"] == "stopped" and job["exit_code"] == -15
        assert "storage limit" in job["error"] and "automatically" in job["error"]
        assert "storage limit" in r.store.list("message", p["id"])[-1]["text"]
    finally:
        await r.sandbox.remove(p["id"])
        await r.close()


@pytest.mark.asyncio
async def test_real_commands_recovery_shared_environment_and_controller_restart(tmp_path):
    s = Settings(data_dir=tmp_path)
    runner = Sandbox(s)
    pid = uid()
    root = tmp_path / "projects" / pid
    root.mkdir(parents=True)

    async def wait(jid):
        for _ in range(200):
            result = await runner.inspect(pid, jid)
            if result["status"] != "running":
                return result
            await asyncio.sleep(0.1)
        raise AssertionError("command did not exit")

    try:
        bad = uid()
        await runner.start(pid, root, bad, "python -c 'import library_that_does_not_exist'", timeout=20)
        assert (await wait(bad))["exit_code"] != 0
        assert "ModuleNotFoundError" in runner.output(pid, bad)["text"]
        good = uid()
        await runner.start(
            pid,
            root,
            good,
            'python -c \'from pathlib import Path; Path("result.txt").write_text("real sandbox"); print(42)\'',
            timeout=20,
        )
        assert (await wait(good))["exit_code"] == 0
        assert (root / "result.txt").read_text() == "real sandbox"
        assert "42" in runner.output(pid, good)["text"]
        # Same job ID cannot execute a second time, even with a new controller instance.
        restored = Sandbox(s)
        await restored.start(pid, root, good, "touch must-not-exist")
        assert not (root / "must-not-exist").exists()
        slow = uid()
        await runner.start(
            pid, root, slow, "python -u -c 'import time; print(\"alive\"); time.sleep(30)'", timeout=0
        )
        assert (await restored.inspect(pid, slow))["status"] == "running"
        await restored.action(pid, slow, "stop")
        assert (await wait(slow))["status"] == "stopped"
        timed = uid()
        await runner.start(pid, root, timed, "sleep 30", timeout=1)
        assert (await wait(timed))["error"] == "Command timeout"
        network = uid()
        await runner.start(
            pid,
            root,
            network,
            "python -m pip install --no-cache-dir six==1.17.0 && "
            "curl -fsSL https://raw.githubusercontent.com/python/cpython/main/LICENSE -o /tmp/license.txt && "
            "mkdir -p assets && mv /tmp/license.txt assets/LICENSE && test -s assets/LICENSE",
            timeout=90,
        )
        assert (await wait(network))["exit_code"] == 0, runner.output(pid, network)
        imported = uid()
        await restored.start(
            pid, root, imported, "python -c 'import six; print(six.__version__)'", timeout=20
        )
        assert (await wait(imported))["exit_code"] == 0
        assert "1.17.0" in restored.output(pid, imported)["text"]
    finally:
        await runner.remove(pid)


@pytest.mark.asyncio
async def test_operator_stop_terminates_real_child_command(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    project = runtime.project("Real operator stop", "")
    pid = project["id"]
    child = runtime.agent(pid, "Worker", "Work", project["director"])
    try:
        result = await runtime.tool(
            child["id"],
            "command",
            {
                "command": "echo started; sleep 30; touch must-not-exist",
                "timeout": 0,
            },
            uid(),
        )
        jid = result["job_id"]
        runtime.tasks[child["id"]] = asyncio.create_task(asyncio.Event().wait())
        await asyncio.sleep(0)
        await runtime.project_action(pid, "pause")
        for _ in range(60):
            state = await runtime.sync_job(runtime.store.get(jid))
            if state["status"] == "stopped":
                break
            await asyncio.sleep(0.1)
        assert state["status"] == "stopped"
        assert runtime.tasks[child["id"]].cancelled()
        assert runtime.store.get(child["id"])["status"] == "paused"
        assert not (runtime.workspace(pid) / "must-not-exist").exists()
        assert not any(m["kind"] == "error" for m in runtime.store.list("message", pid))
    finally:
        await runtime.sandbox.remove(pid)
        await runtime.close()


@pytest.mark.asyncio
async def test_peer_message_does_not_interrupt_real_job_wait(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path))
    project = runtime.project("Peer notifications", "")
    pid, aid = project["id"], project["director"]
    runtime.store.patch(pid, paused=True)  # No model calls during this tool contract test.
    child = runtime.agent(pid, "Worker", "Inspect", aid)
    try:
        started = await runtime.tool(
            aid,
            "command",
            {
                "command": "sleep 1; echo completed",
                "timeout": 10,
            },
            uid(),
        )
        runtime.message(pid, child["id"], "Je suis disponible", targets=[aid], delivery="inform")
        result = await runtime.tool(
            aid,
            "job",
            {
                "id": started["job_id"],
                "operation": "wait",
            },
            uid(),
        )
        assert result["status"] == "completed"
        assert result["exit_code"] == 0
        assert "completed" in result["output"]
        runtime.intake(aid)
        assert "Je suis disponible" in str(runtime.store.get(aid)["history"])
        assert not runtime.tasks
    finally:
        await runtime.sandbox.remove(pid)
        await runtime.close()


@pytest.mark.asyncio
async def test_supervisor_reaps_orphans_and_long_wait_is_interruptible(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path))
    p = r.project("Reaping", "")
    r.closing = True  # No model calls; real processes and messages only.
    aid = p["director"]
    try:
        job = await r.tool(
            aid,
            "command",
            {
                "command": "python -c 'import os,time; [(os.fork() == 0 and os._exit(0)) for _ in range(30)]; time.sleep(0.2)'"
            },
            uid(),
        )
        result = await r.tool(aid, "job", {"id": job["job_id"], "operation": "wait"}, uid())
        assert result["status"] == "completed" and result["exit_code"] == 0
        container = r.sandbox.client.containers.get("labio-" + p["id"])
        for _ in range(30):
            processes = container.top(ps_args="-eo pid,ppid,stat,args")["Processes"]
            if not any(row[2].startswith("Z") for row in processes):
                break
            await asyncio.sleep(0.1)
        assert not any(row[2].startswith("Z") for row in processes)
        assert r.sandbox.rpc(p["id"], {"op": "health"})["supervisor_version"] == 4
        r.intake(aid)  # consume completion notification before waiting again
        long_job = await r.tool(aid, "command", {"command": "sleep 21; echo long-finished"}, uid())
        result = await r.tool(aid, "job", {"id": long_job["job_id"], "operation": "wait"}, uid())
        assert result["status"] == "completed" and "long-finished" in result["output"]
        r.intake(aid)
        active = await r.tool(aid, "command", {"command": "sleep 60"}, uid())
        wait = asyncio.create_task(
            r.tool(aid, "job", {"id": active["job_id"], "operation": "wait"}, uid())
        )
        await asyncio.sleep(0.2)
        assert not wait.done()
        r.message(p["id"], "human", "Tell me what is running.")
        assert (await asyncio.wait_for(wait, 3))["status"] == "running"
        assert r.store.inbox(aid)[-1]["text"] == "Tell me what is running."
        await r.sandbox.action(p["id"], active["job_id"], "stop")
    finally:
        await r.sandbox.remove(p["id"])
        await r.close()


@pytest.mark.asyncio
async def test_inline_output_runaway_limit_and_pdf_tools(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path, job_output_bytes=65536, command_wait_seconds=2))
    p = r.project('Output guard', '')
    r.closing = True
    aid = p['director']
    try:
        result = await r.tool(aid, 'command', {'command': 'printf ready; command -v pdftotext', 'cwd': '/project', 'timeout': 10}, uid())
        assert result['status'] == 'completed' and result['exit_code'] == 0
        assert 'ready' in result['output'] and '/usr/bin/pdftotext' in result['output']
        noisy = await r.tool(aid, 'command', {'command': 'yes excessive-output', 'timeout': 10}, uid())
        stopped = await r.tool(aid, 'job', {'id': noisy['job_id'], 'operation': 'wait'}, uid())
        assert stopped['status'] == 'stopped'
        assert 'output limit reached' in stopped['error']
        assert 65536 <= stopped['output_bytes'] < 200000
        captured = r.sandbox.output(p['id'], noisy['job_id'], 0, 200000)
        assert captured['total_bytes'] == stopped['output_bytes']
        assert not r.store.get(p['id'])['paused']
        orphan = await r.tool(aid, 'command', {
            'command': "python -c \"import subprocess; subprocess.Popen(['yes', 'orphan-output'])\"",
            'timeout': 10,
        }, uid())
        orphan_result = await r.tool(aid, 'job', {'id': orphan['job_id'], 'operation': 'wait'}, uid())
        assert 'output limit reached' in orphan_result['error']
        assert 65536 <= orphan_result['output_bytes'] < 200000
        healthy = await r.tool(aid, 'command', {'command': 'printf survived', 'timeout': 10}, uid())
        assert healthy['status'] == 'completed' and healthy['output'] == 'survived'
    finally:
        await r.sandbox.remove(p['id'])
        await r.close()
