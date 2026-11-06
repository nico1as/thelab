import asyncio

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def team(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    project = runtime.project("Stop control", "")
    child = runtime.agent(project["id"], "Maya", "Inspect", project["director"])
    grandchild = runtime.agent(project["id"], "Noé", "Explore", child["id"])
    sibling = runtime.agent(project["id"], "Alex", "Analyze", project["director"])
    yield runtime, project, child, grandchild, sibling
    runtime.store.close()


@pytest.mark.asyncio
async def test_budget_pause_explains_cause_once_and_clears_on_explicit_resume(team):
    r, p, *_ = team
    r.store.patch(p["id"], disk_used=6_314_375_723)
    assert await r.pause_for_budget(p["id"])
    state = r.store.get(p["id"])
    assert state["paused"] and state["pause_cause"] == "budget"
    assert "6.31 GB" in state["pause_reason"] and "5.00 GB" in state["pause_reason"]
    assert all("automatically" in a["activity"] for a in r.store.list("agent", p["id"]))
    messages = r.store.list("message", p["id"])
    assert [m["kind"] for m in messages] == ["question", "control"]
    assert not await r.pause_for_budget(p["id"])
    assert len(r.store.list("message", p["id"])) == 2
    with pytest.raises(ValueError, match="storage limit"):
        await r.project_action(p["id"], "resume")
    # Limits remain user-controlled; increasing one does not itself resume the project.
    r.store.patch(p["id"], disk_bytes=10_000_000_000)
    assert r.store.get(p["id"])["paused"]
    # Closing suppresses scheduling while exercising the real resume transition.
    r.closing = True
    await r.project_action(p["id"], "resume")
    assert not r.store.get(p["id"])["paused"]
    assert r.store.get(p["id"])["pause_reason"] is None
    assert r.store.get(p["id"])["pause_cause"] is None


@pytest.mark.asyncio
async def test_stop_cancels_entire_team_and_survives_restart(team):
    r, p, *_ = team
    history = [{"role": "user", "parts": [{"text": "Original objective"}]}]
    r.store.patch(p["director"], history=history, error="Earlier Gemini failure")
    for a in r.store.list("agent", p["id"]):
        r.update_agent(a["id"], status="working")
        r.tasks[a["id"]] = asyncio.create_task(asyncio.Event().wait())
    await asyncio.sleep(0)
    await r.project_action(p["id"], "pause")
    assert r.store.get(p["id"])["paused"]
    assert all(t.cancelled() for t in r.tasks.values())
    assert all(a["status"] == "paused" and a["error"] is None for a in r.store.list("agent", p["id"]))
    assert not any(r.store.inbox(a["id"]) for a in r.store.list("agent", p["id"]))
    assert r.store.get(p["director"])["history"] == history
    restored = Store(r.root / "control.sqlite")
    assert restored.get(p["id"])["paused"]
    restored.close()
    # Late command completion or new chat must not restart paused agents.
    r.message(p["id"], "system", "Command completed", targets=[p["director"]])
    r.tasks.clear()
    await r.start()
    assert not r.tasks
    await r.close()


@pytest.mark.asyncio
async def test_targeted_stop_includes_descendants_but_preserves_other_agents(team):
    r, p, child, grandchild, sibling = team
    await r.agent_action(child["id"], "pause")
    assert r.store.get(child["id"])["status"] == "paused"
    assert r.store.get(grandchild["id"])["status"] == "paused"
    assert r.store.get(sibling["id"])["status"] == "idle"
    assert r.store.get(p["director"])["status"] == "idle"
    assert not r.store.get(p["id"])["paused"]
    assert not r.tasks


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text", ["STOP", "/stop", "Ne stoppe pas", "Que signifie STOP ?", "`STOP`", "print('STOP')"]
)
async def test_stop_in_discussion_or_code_is_not_a_control(team, text):
    r, p, *_ = team
    r.store.patch(p["id"], paused=True)
    result = r.message(p["id"], "human", text)
    assert result["kind"] == "message"
    assert r.store.get(p["director"])["status"] == "idle"
    assert r.store.inbox(p["director"])[0]["id"] == result["id"]


def test_stop_api_routes_to_controller_without_model_call(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "Stop API"}).json()
        url = "/api/projects/" + p["id"]
        app.state.runtime.store.patch(p["id"], paused=True)
        response = client.post(url + "/messages", json={"text": "STOP"})
        assert response.status_code == 201
        assert response.json()["kind"] == "message"
        assert app.state.runtime.store.get(p["director"])["status"] == "idle"
        assert client.post(url + "/pause").status_code == 200
        state = client.get(url).json()
        assert state["project"]["paused"]
        assert all(a["status"] == "paused" for a in state["agents"])
        assert not app.state.runtime.tasks


@pytest.mark.asyncio
async def test_answer_after_stop_does_not_resume_agent(team):
    r, p, child, *_ = team
    question = await r.tool(
        child["id"], "ask_human", {"question": "Quel format ?", "blocking": True}, uid()
    )
    await r.agent_action(child["id"], "pause")
    await r.answer(question["question_id"], "JSON")
    assert r.store.get(child["id"])["status"] == "paused"
    assert not r.tasks


@pytest.mark.asyncio
async def test_agent_resume_releases_global_stop_and_schedules_team(team):
    r, p, *_ = team
    await r.project_action(p["id"], "pause")
    # Reproduce enco: an earlier resume left the director idle under a global pause.
    r.store.patch(p["director"], status="idle")
    r.message(p["id"], "human", "Reprends", targets=[p["director"]])
    await r.agent_action(p["director"], "resume")
    try:
        assert not r.store.get(p["id"])["paused"]
        assert set(r.tasks) == {a["id"] for a in r.store.list("agent", p["id"])}
        assert all(not task.done() for task in r.tasks.values())
        assert all(a["status"] == "idle" for a in r.store.list("agent", p["id"]))
    finally:
        # Cancel before the scheduled loops execute: no synthetic or paid model call.
        await r.project_action(p["id"], "pause")


@pytest.mark.asyncio
async def test_scoped_resume_restarts_descendants_once_and_preserves_siblings(team):
    r, p, child, grandchild, sibling = team
    await r.agent_action(child["id"], "pause")
    await r.agent_action(child["id"], "resume")
    try:
        assert set(r.tasks) == {child["id"], grandchild["id"]}
        assert len(r.store.inbox(child["id"])) == 1
        assert len(r.store.inbox(grandchild["id"])) == 1
        assert not r.store.inbox(sibling["id"])
    finally:
        await r.project_action(p["id"], "pause")


@pytest.mark.asyncio
async def test_project_resume_does_not_duplicate_descendant_resume_messages(team):
    r, p, *_ = team
    await r.project_action(p["id"], "pause")
    await r.project_action(p["id"], "resume")
    try:
        assert all(len(r.store.inbox(a["id"])) == 1 for a in r.store.list("agent", p["id"]))
    finally:
        await r.project_action(p["id"], "pause")


@pytest.mark.asyncio
async def test_resume_budget_error_keeps_project_paused(team):
    r, p, *_ = team
    await r.project_action(p["id"], "pause")
    r.store.patch(p["id"], disk_used=6_000_000_000)
    with pytest.raises(ValueError):
        await r.agent_action(p["director"], "resume")
    assert r.store.get(p["id"])["paused"]
    assert not r.tasks
