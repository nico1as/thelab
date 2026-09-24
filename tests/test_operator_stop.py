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
async def test_stop_cancels_entire_team_and_survives_restart(team):
    r, p, *_ = team
    history = [{"role": "user", "parts": [{"text": "Original objective"}]}]
    r.store.patch(p["director"], history=history, error="Earlier Gemini failure")
    for a in r.store.list("agent", p["id"]):
        r.update_agent(a["id"], status="working")
        r.tasks[a["id"]] = asyncio.create_task(asyncio.Event().wait())
    await asyncio.sleep(0)
    result = await r.human_message(p["id"], "STOP!")
    assert result["kind"] == "control"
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
@pytest.mark.parametrize("direct", [False, True])
async def test_targeted_stop_includes_descendants_but_preserves_other_agents(team, direct):
    r, p, child, grandchild, sibling = team
    if direct:
        await r.human_message(p["id"], "/stop", channel=child["id"])
    else:
        await r.human_message(p["id"], "@Maya STOP")
    assert r.store.get(child["id"])["status"] == "paused"
    assert r.store.get(grandchild["id"])["status"] == "paused"
    assert r.store.get(sibling["id"])["status"] == "idle"
    assert r.store.get(p["director"])["status"] == "idle"
    assert not r.store.get(p["id"])["paused"]
    assert not r.tasks


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Ne stoppe pas", "Que signifie STOP ?", "`STOP`", "print('STOP')"])
async def test_stop_in_discussion_or_code_is_not_a_control(team, text):
    r, p, *_ = team
    r.store.patch(p["id"], paused=True)
    result = await r.human_message(p["id"], text)
    assert result["kind"] == "message"
    assert r.store.get(p["director"])["status"] == "idle"
    assert r.store.inbox(p["director"])[0]["id"] == result["id"]


def test_stop_api_routes_to_controller_without_model_call(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "Stop API"}).json()
        url = "/api/projects/" + p["id"]
        response = client.post(url + "/messages", json={"text": "STOP"})
        assert response.status_code == 201
        assert response.json()["kind"] == "control"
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
    await r.human_message(p["id"], "STOP", channel=child["id"])
    await r.answer(question["question_id"], "JSON")
    assert r.store.get(child["id"])["status"] == "paused"
    assert not r.tasks
