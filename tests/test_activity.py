import asyncio

import pytest

from the_lab.config import Settings
from the_lab.runtime import Runtime


@pytest.fixture
def runtime(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.project("Activity", "")
    yield r
    r.store.close()


def test_command_notices_do_not_displace_chat_but_remain_delivered(runtime):
    r = runtime
    r.closing = True
    p = r.store.list("project")[0]
    message = r.message(p["id"], "human", "Keep working on the objective.")
    for i in range(205):
        r.message(p["id"], "system", f"Command {i} completed", kind="job", targets=[p["director"]])
    assert [m["id"] for m in r.store.chat_messages(p["id"])] == [message["id"]]
    assert len([m for m in r.store.inbox(p["director"]) if m["kind"] == "job"]) == 205


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_provider_activity_clears_after_success_or_error(runtime, fail):
    r = runtime
    aid = r.store.list("agent")[0]["id"]
    try:
        async with r.model_activity(aid, "generation", "Waiting for Gemini response"):
            assert r.public_agent(r.store.get(aid))["model_request"]["started"] > 0
            if fail:
                raise ValueError("Diagnostic failure")
    except ValueError:
        assert fail
    assert r.store.get(aid)["model_request"] is None


@pytest.mark.asyncio
async def test_stop_clears_request_without_overwriting_pause(runtime):
    r = runtime
    a = r.store.list("agent")[0]
    entered = asyncio.Event()

    async def waiting():
        async with r.model_activity(a["id"], "compaction", "Compacting context"):
            entered.set()
            await asyncio.Event().wait()

    r.update_agent(a["id"], status="working")
    task = r.tasks[a["id"]] = asyncio.create_task(waiting())
    await entered.wait()
    await r.agent_action(a["id"], "pause")
    assert task.cancelled()
    state = r.store.get(a["id"])
    assert state["model_request"] is None
    assert state["status"] == "paused"
    assert state["activity"] == "Paused at your request"


@pytest.mark.asyncio
async def test_finished_turn_can_be_explicitly_continued(runtime):
    r = runtime
    a = r.store.list("agent")[0]
    result = await r.tool(a["id"], "yield_work", {"summary": "A finding to discuss."}, "yield")
    assert result["yield"]
    state = r.store.get(a["id"])
    assert state["activity"] == "Turn ended"
    assert state["last_turn_ended_at"] > 0
    # Exercise real persistence and routing, without scheduling a paid generation.
    r.closing = True
    await r.agent_action(a["id"], "resume")
    assert r.store.inbox(a["id"])[-1]["text"].startswith("Resume your task")
    assert r.store.get(a["id"])["activity"] == "Resume requested"


@pytest.mark.asyncio
async def test_restart_discards_stale_provider_indicator(runtime):
    r = runtime
    a = r.store.list("agent")[0]
    r.store.patch(a["id"], status="paused", model_request={"phase": "search", "started": 1})
    await r.start()
    assert r.store.get(a["id"])["model_request"] is None
    assert not r.tasks
    r.closing = True
    r.monitor_task.cancel()
    await asyncio.gather(r.monitor_task, return_exceptions=True)
    await r.model.close()
