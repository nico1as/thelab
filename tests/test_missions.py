"""Persistent delegated scopes and actual routing; no substituted model or store."""

import json

import pytest

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True  # Exercise routing/tools without scheduling paid generations.
    p = r.project("Long-term mission", "Improve the solver across all datasets.")
    yield r, p
    r.store.close()


@pytest.mark.asyncio
async def test_parent_revisions_survive_compaction_without_reassigning_siblings(team):
    r, p = team
    director = p["director"]
    data = await r.tool(director, "spawn_agent", {"name": "Data", "task": "Acquire inputs."}, uid())
    code = await r.tool(director, "spawn_agent", {"name": "Code", "task": "Implement scoring."}, uid())
    aid, sibling = data["agent_id"], code["agent_id"]
    revision = r.message(
        p["id"], director, "The inputs are ready. Your new mission is a data audit.", targets=[aid]
    )
    r.message(p["id"], director, "Replace the scoring parser.", targets=[sibling])
    r.message(p["id"], "human", "Keep the solver objective; do not change the raw data.")
    r.intake(aid)
    for _ in range(3):
        r.save_compaction(r.store.get(aid), "Older diary says only download data.", [])
    for i in range(210):
        r.message(p["id"], "system", f"Later unrelated event {i}", dispatch=False)
    ref = json.loads(r.context(r.store.get(aid)))["mission_reference"]
    assert ref["scope"] == "delegated mission"
    assert ref["assignment_at_creation"] == "Acquire inputs."
    sources = ref["parent_instructions"]["messages"]
    assert sources[-1]["source"] == "message:" + revision["id"]
    assert "data audit" in sources[-1]["text"]
    assert "Replace the scoring parser" not in json.dumps(sources)
    assert ref["parent"]["id"] == director
    restored = Runtime(r.s)
    try:
        assert restored.mission_reference(restored.store.get(aid)) == ref
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_nested_assignment_handoff_wait_and_new_step_are_persistent(team):
    r, p = team
    director = p["director"]
    child = await r.tool(director, "spawn_agent", {"name": "Audit", "task": "Audit all inputs."}, uid())
    aid = child["agent_id"]
    nested = await r.tool(aid, "spawn_agent", {"name": "Headers", "task": "Check headers only."}, uid())
    leaf = nested["agent_id"]
    r.intake(aid)
    r.intake(director)
    await r.tool(
        aid,
        "yield_work",
        {
            "summary": "Waiting for header inspection.",
            "waiting": True,
            "next_action": "Combine header findings with the row-count audit.",
        },
        uid(),
    )
    await r.tool(
        leaf,
        "write_file",
        {"path": "header-audit.md", "content": "No input files yet; validation remains blocked."},
        uid(),
    )
    await r.tool(
        leaf,
        "yield_work",
        {"summary": "Header inspection needs input files. See header-audit.md."},
        uid(),
    )
    assert (r.workspace(p["id"]) / "header-audit.md").exists()
    assert any(m["sender"] == leaf for m in r.store.inbox(aid))
    assert not any(m["sender"] == leaf for m in r.store.inbox(director))
    assert r.store.get(aid)["status"] == "waiting_team"
    ref = r.mission_reference(r.store.get(aid))
    assert ref["last_work_interval"]["next_action"].startswith("Combine header findings")
    assert r.mission_reference(r.store.get(leaf))["parent"]["id"] == aid
    r.message(p["id"], aid, "Next, check the supplied input paths.", targets=[leaf])
    assert any("Next, check" in m["text"] for m in r.store.inbox(leaf))
    assert r.store.get(p["id"])["objective"] == "Improve the solver across all datasets."


@pytest.mark.asyncio
async def test_direct_parent_conversation_does_not_leak_to_child_reference(team):
    r, p = team
    director = p["director"]
    child = await r.tool(director, "spawn_agent", {"name": "Data", "task": "Inspect inputs."}, uid())
    r.message(p["id"], "human", "PRIVATE-PARENT-DETAIL", channel=director)
    ref = r.mission_reference(r.store.get(child["agent_id"]))
    assert "PRIVATE-PARENT-DETAIL" not in json.dumps(ref)
    assert "PRIVATE-PARENT-DETAIL" not in json.dumps(r.human_reference(r.store.get(child["agent_id"])))
