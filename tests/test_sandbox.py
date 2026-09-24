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
        runtime.message(pid, child["id"], "Je suis disponible", targets=[aid])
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
        assert any(m["text"] == "Je suis disponible" for m in runtime.store.inbox(aid))
        assert not runtime.tasks
    finally:
        await runtime.sandbox.remove(pid)
        await runtime.close()
