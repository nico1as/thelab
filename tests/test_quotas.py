"""Quota decisions use real storage/API, with no model requests or command stubs."""

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime


@pytest.fixture
def team(tmp_path):
    r = Runtime(
        Settings(_env_file=None, data_dir=tmp_path, input_usd_per_million=1, output_usd_per_million=1)
    )
    p = r.project("Quota decisions", "")
    # Suppress model scheduling; keep the actual state machine, tools and storage.
    r.closing = True
    yield r, p
    r.store.close()


@pytest.mark.asyncio
async def test_multiple_budget_questions_require_explicit_approval_for_each(team):
    r, p = team
    r.store.patch(p["id"], disk_used=6_000_000_000, usage={"input": 31_000_000, "output": 0})
    await r.pause_for_budget(p["id"])
    questions = {q["quota_key"]: q for q in r.store.list("question", p["id"])}
    assert set(questions) == {"disk_bytes", "budget_usd"}
    assert all(q["agent_id"] == p["director"] for q in questions.values())
    assert not r.tasks
    disk = questions["disk_bytes"]["id"]
    with pytest.raises(ValueError, match="current usage"):
        await r.decide_quota(disk, "increase", 5_500_000_000)
    assert r.store.get(disk)["status"] == "open"
    result = await r.decide_quota(disk, "increase", 8_000_000_000)
    assert result["paused"]  # Cost still prevents resuming.
    result = await r.decide_quota(questions["budget_usd"]["id"], "increase", 50)
    assert not result["paused"]
    assert r.store.get(p["id"])["budget_usd"] == 50
    with pytest.raises(ValueError, match="no longer open"):
        await r.decide_quota(disk, "increase", 20_000_000_000)
    assert r.store.get(p["id"])["disk_bytes"] == 8_000_000_000


@pytest.mark.asyncio
async def test_declined_agent_quota_is_not_requested_repeatedly_or_globally_paused(team):
    r, p = team
    r.store.patch(p["id"], max_agents=2)
    child = r.agent(p["id"], "Maya", "Investigate", p["director"])
    with pytest.raises(ValueError, match="capacity reached"):
        r.agent(p["id"], "Noe", "Investigate", child["id"])
    q = r.store.list("question", p["id"])[0]
    assert q["requesters"] == [child["id"]] and not q["blocking"]
    assert not r.store.get(p["id"])["paused"]
    await r.decide_quota(q["id"], "keep")
    for _ in range(3):
        with pytest.raises(ValueError):
            r.agent(p["id"], "Noe", "Investigate", child["id"])
    assert len(r.store.list("question", p["id"])) == 1
    assert r.store.get(p["id"])["max_agents"] == 2
    assert not r.store.get(p["id"])["paused"]
    assert r.store.inbox(child["id"])[0]["kind"] == "answer"


@pytest.mark.asyncio
async def test_capacity_approval_is_project_local_and_subagents_inherit_it(team):
    r, p = team
    r.store.patch(p["id"], max_agents=1)
    with pytest.raises(ValueError):
        r.agent(p["id"], "Maya", "Investigate", p["director"])
    q = r.store.list("question", p["id"])[0]
    await r.decide_quota(q["id"], "increase", 3)
    child = r.agent(p["id"], "Maya", "Investigate", p["director"])
    r.agent(p["id"], "Noe", "Investigate", child["id"])
    assert len(r.store.list("agent", p["id"])) == 3
    other = r.project("Another project", "")
    assert r.limit(other["id"], "max_agents") == r.s.max_agents


@pytest.mark.asyncio
async def test_manual_pause_is_preserved_and_old_question_is_resolved_by_available_capacity(team):
    r, p = team
    r.store.patch(p["id"], disk_used=6_000_000_000)
    await r.pause_for_budget(p["id"])
    q = r.store.list("question", p["id"])[0]
    await r.project_action(p["id"], "pause")  # Explicit operator stop after the automatic one.
    assert (await r.decide_quota(q["id"], "increase", 8_000_000_000))["paused"]
    r.store.patch(p["id"], max_agents=1)
    with pytest.raises(ValueError):
        r.agent(p["id"], "Maya", "Investigate", p["director"])
    capacity = r.store.list("question", p["id"])[-1]
    r.store.patch(p["id"], max_agents=3)
    r.resolve_satisfied_quotas(p["id"])
    assert r.store.get(capacity["id"])["status"] == "resolved"


@pytest.mark.asyncio
async def test_quota_decision_survives_restart_and_requires_exact_controls(team):
    r, p = team
    r.store.patch(p["id"], disk_used=6_000_000_000)
    await r.pause_for_budget(p["id"])
    q = r.store.list("question", p["id"])[0]
    restored = Runtime(r.s)
    restored.closing = True
    try:
        assert not await restored.pause_for_budget(p["id"])
        assert len(restored.store.list("question", p["id"])) == 1
        with pytest.raises(ValueError, match="quota decision"):
            await restored.answer(q["id"], "yes")
        await restored.decide_quota(q["id"], "keep")
        assert restored.store.get(p["id"])["paused"]
        assert not await restored.pause_for_budget(p["id"])
        assert len(restored.store.list("question", p["id"])) == 1
    finally:
        await restored.close()


def test_api_limits_and_decision_validation(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, max_agents=1))
    with TestClient(app) as c:
        p = c.post("/api/projects", json={"name": "Quota API"}).json()
        r = app.state.runtime
        r.store.patch(p["id"], paused=True, pause_cause="human")
        base = "/api/projects/" + p["id"]
        assert c.post(base + "/agents", json={"name": "Maya", "task": "Inspect"}).status_code == 400
        q = c.get(base).json()["questions"][0]
        assert (
            c.post(
                f"/api/questions/{q['id']}/quota", json={"decision": "increase", "value": 33}
            ).status_code
            == 400
        )
        assert (
            c.post(
                f"/api/questions/{q['id']}/quota", json={"decision": "increase", "value": 2}
            ).status_code
            == 200
        )
        assert c.get(base).json()["project"]["paused"]
        updated = c.put(
            base + "/budget",
            json={"budget_usd": 40, "disk_bytes": 5_000_000_000, "max_agents": 4, "max_jobs": 2},
        )
        assert updated.status_code == 200 and updated.json()["max_jobs"] == 2
        assert (
            c.put(
                base + "/budget", json={"budget_usd": 40, "disk_bytes": 5_000_000_000, "max_jobs": 0}
            ).status_code
            == 422
        )
