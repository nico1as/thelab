"""Real durable routing and lifecycle transitions, without model calls or fake responses."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True  # Exercise real controller transitions without scheduling paid inference.
    p = r.project("Lifecycle", "")
    child = r.agent(p["id"], "Eval", "Validate the initial report", p["director"])
    peer = r.agent(p["id"], "Data", "Prepare data", p["director"])
    yield r, p, child, peer
    r.store.close()


@pytest.mark.asyncio
async def test_completed_team_sleeps_while_director_receives_new_html_request(team):
    r, p, child, peer = team
    for a in (child, peer):
        await r.tool(a["id"], "yield_work", {"summary": "Results ready", "waiting": True}, uid())
        await r.tool(p["director"], "manage_agent", {"id": a["name"], "action": "sleep"}, uid())
    m = r.message(p["id"], "human", "Build a results dashboard")
    assert m["targets"] == [p["director"]] and m["broadcast"]
    for a in (child, peer):
        assert r.store.get(a["id"])["status"] == "sleeping"
        assert r.store.get(a["id"])["waiting_for"] is None
        assert not r.store.inbox(a["id"])
    assert r.quota_usage(p["id"], "max_agents") == 1
    assert not r.tasks


@pytest.mark.asyncio
async def test_waiting_agents_still_receive_room_news_sleepers_do_not(team):
    r, p, child, peer = team
    await r.tool(child["id"], "wait_for", {"agents": [peer["id"]], "reason": "Dataset"}, uid())
    await r.manage_agent(peer["id"], "sleep")
    m = r.message(p["id"], "human", "@all New finding")
    assert child["id"] in m["targets"] and peer["id"] not in m["targets"]
    assert r.store.inbox(child["id"])
    assert not r.store.inbox(peer["id"])
    assert r.store.get(peer["id"])["status"] == "sleeping"


@pytest.mark.asyncio
@pytest.mark.parametrize("private", [False, True])
async def test_direct_question_wakes_only_named_agent_then_returns_to_sleep(team, private):
    r, p, child, peer = team
    original = [{"role": "user", "parts": [{"text": "Original evidence preserved"}]}]
    r.store.patch(child["id"], history=original)
    await r.manage_agent(child["id"], "sleep")
    await r.manage_agent(peer["id"], "sleep")
    message = r.message(p["id"], "human", "Where is the report?" if private else "@Eval Where is the report?",
                        channel=child["id"] if private else "room")
    assert r.store.get(child["id"])["return_to_sleep"]
    assert r.store.get(peer["id"])["status"] == "sleeping"
    r.intake(child["id"])
    assert original[0] == r.store.get(child["id"])["history"][0]
    assert message["id"] in json.dumps(r.store.get(child["id"])["history"])
    await r.finish(child["id"], "idle", "Available", "The report is reports/report.md")
    assert r.store.get(child["id"])["status"] == "sleeping"
    answer = next(m for m in r.store.list("message", p["id"]) if m["text"] == "The report is reports/report.md")
    assert answer["channel"] == (child["id"] if private else "room")
    assert not r.store.inbox(child["id"])


@pytest.mark.asyncio
async def test_peer_cannot_wake_but_parent_can_delegate_to_sleeping_child(team):
    r, p, child, peer = team
    await r.manage_agent(child["id"], "sleep")
    result = await r.tool(peer["id"], "chat", {"text": "@Eval A question", "delivery": "request"}, uid())
    assert result["sleeping_recipients"] == [child["id"]]
    assert r.store.get(child["id"])["status"] == "sleeping"
    with pytest.raises(ValueError, match="parent or human"):
        await r.tool(peer["id"], "manage_agent", {"id": child["id"], "action": "wake"}, uid())
    await r.tool(p["director"], "manage_agent",
                 {"id": "Eval", "action": "wake", "instruction": "You own reports/dashboard.html. Build and verify it."}, uid())
    state = r.store.get(child["id"])
    assert state["status"] == "idle" and not state["return_to_sleep"]
    assert any("You own" in m["text"] for m in r.store.inbox(child["id"]))
    assert state["task"] == child["task"]  # New instruction is durable; original mission is not erased.


@pytest.mark.asyncio
async def test_nested_team_sleeps_together_but_wakes_individually(team):
    r, p, child, peer = team
    nested = r.agent(p["id"], "Reviewer", "Check", child["id"])
    await r.manage_agent(child["id"], "sleep")
    assert r.store.get(nested["id"])["status"] == "sleeping"
    await r.manage_agent(child["id"], "wake", instruction="Review the feedback")
    assert r.store.get(nested["id"])["status"] == "sleeping"
    await r.tool(child["id"], "manage_agent", {"id": nested["id"], "action": "wake", "instruction": "Check the new report"}, uid())
    assert r.store.get(nested["id"])["status"] == "idle"


@pytest.mark.asyncio
async def test_wake_receipt_identifies_single_delivered_assignment_in_source_thread(team):
    r, p, child, peer = team
    await r.manage_agent(child["id"], "sleep")
    source = r.message(p["id"], "human", "Revise the report and ask before training")
    result = await r.tool(p["director"], "manage_agent", {
        "id": child["id"], "action": "wake", "instruction": "Prepare the reward proposal",
        "reply_to": source["id"],
    }, uid())
    delivered = r.store.inbox(child["id"])
    assert [m["id"] for m in delivered] == [result["message_id"]]
    assert result["delivered_to"] == [child["id"]]
    assert result["delivery"] == "request" and result["channel"] == "room"
    assert result["thread_id"] == source["thread_id"]
    assert delivered[0]["reply_to"] == source["id"]
    assert delivered[0]["text"] == "Prepare the reward proposal"
    assert "already sent" in result["notice"]
    r.intake(child["id"])
    assert not r.store.inbox(child["id"])
    assert not r.store.inbox(peer["id"])


@pytest.mark.asyncio
async def test_invalid_wake_thread_does_not_wake_or_leak_private_conversation(team):
    r, p, child, peer = team
    await r.manage_agent(child["id"], "sleep")
    private = r.message(p["id"], "human", "Private feedback", channel=p["director"])
    other = r.project("Other", "")
    foreign = r.message(other["id"], "human", "Unrelated")
    for source in (private, foreign):
        with pytest.raises(ValueError, match="destination conversation"):
            await r.tool(p["director"], "manage_agent", {
                "id": child["id"], "action": "wake", "instruction": "Check",
                "reply_to": source["id"],
            }, uid())
        assert r.store.get(child["id"])["status"] == "sleeping"
        assert not r.store.inbox(child["id"])


@pytest.mark.asyncio
async def test_replaying_completed_wake_returns_receipt_without_second_message(team):
    r, p, child, peer = team
    await r.manage_agent(child["id"], "sleep")
    key = uid()
    pending = [{"key": key, "name": "manage_agent", "args": {
        "id": child["id"], "action": "wake", "instruction": "Inspect the evidence",
    }}]
    for _ in range(2):
        r.store.patch(p["director"], pending=pending)
        await r.execute_pending(p["director"])
        result = r.store.get(key, "call")["result"]
        assert "error" not in result
        assert [m["id"] for m in r.store.inbox(child["id"])] == [result["message_id"]]


@pytest.mark.asyncio
async def test_sleep_refuses_live_work_in_subtree_without_stopping_it(team):
    r, p, child, peer = team
    nested = r.agent(p["id"], "Reviewer", "Check", child["id"])
    task = asyncio.create_task(asyncio.Event().wait())
    r.tasks[nested["id"]] = task
    try:
        for action in ("sleep", "archive"):
            with pytest.raises(ValueError, match="work in progress"):
                await r.manage_agent(child["id"], action)
        assert not task.cancelled()
        assert r.store.get(child["id"])["status"] == "idle"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_temporary_wake_with_new_dependency_does_not_sleep_early(team):
    r, p, child, peer = team
    await r.manage_agent(child["id"], "sleep")
    r.message(p["id"], "human", "@Eval Check this with Data")
    r.intake(child["id"])
    await r.tool(child["id"], "wait_for", {"agents": [peer["id"]], "reason": "New measurement"}, uid())
    assert r.store.get(child["id"])["status"] == "waiting_team"
    r.message(p["id"], peer["id"], "Measurement ready", targets=[child["id"]])
    r.intake(child["id"])
    await r.finish(child["id"], "idle", "Done", "Checked")
    assert r.store.get(child["id"])["status"] == "sleeping"


@pytest.mark.asyncio
async def test_sleep_survives_restart_and_project_pause_resume(team):
    r, p, child, peer = team
    await r.manage_agent(child["id"], "sleep")
    r.message(p["id"], peer["id"], "A queued peer question", targets=[child["id"]])
    await r.project_action(p["id"], "pause")
    await r.project_action(p["id"], "resume")
    assert r.store.get(child["id"])["status"] == "sleeping"
    reopened = Store(r.root / "control.sqlite")
    try:
        assert reopened.get(child["id"])["status"] == "sleeping"
    finally:
        reopened.close()
    # Run the real startup, leaving only a sleeper's queued inbox.
    for a in (p["director"], peer["id"]):
        r.store.consume(a, r.store.inbox(a))
    restored = Runtime(Settings(_env_file=None, data_dir=r.root))
    try:
        await restored.start()
        assert child["id"] not in restored.tasks
    finally:
        await restored.close()


@pytest.mark.asyncio
async def test_sleep_frees_capacity_but_explicit_wake_checks_it(team):
    r, p, child, peer = team
    r.store.patch(p["id"], max_agents=3)
    await r.manage_agent(child["id"], "sleep")
    extra = r.agent(p["id"], "Extra", "New work", p["director"])
    with pytest.raises(ValueError, match="capacity reached"):
        r.message(p["id"], "human", "@Eval Please answer")
    assert r.store.get(child["id"])["status"] == "sleeping"
    assert any(q.get("quota_key") == "max_agents" for q in r.store.list("question", p["id"]))
    await r.manage_agent(extra["id"], "sleep")
    r.message(p["id"], "human", "@Eval Please answer")
    assert r.store.get(child["id"])["status"] == "idle"


@pytest.mark.asyncio
async def test_archive_preserves_files_memory_and_history(team):
    r, p, child, peer = team
    path = r.workspace(p["id"]) / "report.txt"
    path.write_text("Evidence")
    r.store.patch(child["id"], history=[{"role": "user", "parts": [{"text": "Evidence"}]}])
    await r.manage_agent(child["id"], "archive")
    assert r.store.get(child["id"])["status"] == "closed"
    assert path.read_text() == "Evidence" and r.store.get(child["id"])["history"]
    with pytest.raises(ValueError, match="sleeping"):
        await r.manage_agent(child["id"], "wake")


def test_lifecycle_api_with_real_store(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "Lifecycle API"}).json()
        r = app.state.runtime
        child = r.agent(p["id"], "Eval", "Check", p["director"])
        assert client.post(f"/api/agents/{child['id']}/sleep").status_code == 200
        client.post(f"/api/projects/{p['id']}/pause").raise_for_status()
        response = client.post(f"/api/agents/{child['id']}/wake", json={"instruction": "Check the new HTML"})
        assert response.status_code == 200
        assert r.store.get(p["id"])["paused"]  # Explicit wake cannot override global stop.
        assert r.store.inbox(child["id"])[0]["text"] == "Check the new HTML"
        assert not r.tasks
