"""Context reduction with real SQLite, archives, file receipts and chat routing.

No model/provider outputs are substituted. Compaction tests exercise storage and
source preservation directly; they make no claim about generated summary quality.
"""

import json

import pytest

from the_lab.channels import pair_channel
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True
    project = runtime.project("Minimal working context", "")
    child = runtime.agent(
        project["id"], "Builder", "Implement the reversible transformation and verify its inverse.",
        project["director"],
    )
    colleague = runtime.agent(project["id"], "Reviewer", "Review edge cases", project["director"])
    yield runtime, project, child, colleague
    runtime.store.close()


@pytest.mark.asyncio
async def test_assignment_and_source_receipts_have_one_canonical_context_location(team):
    r, p, child, colleague = team
    written = await r.tool(child["id"], "write_file", {
        "path": "transform.py", "content": "def transform(x): return -x\n",
    }, uid())
    context = json.loads(r.context(r.store.get(child["id"])))
    assert context["mission_reference"]["assignment_at_creation"] == child["task"]
    assert json.dumps(context).count(child["task"]) == 1
    assert "task" not in context["you"]
    assert "agent_assignment" not in context["human_reference"]
    assert "retrieved_sources" not in context["mission_reference"]
    assert context["retrieved_sources"]["files"]["transform.py"]["revision"] == written["revision"]
    assert {a["id"] for a in context["team"]} == {p["director"], colleague["id"]}
    assert "recent_room" not in context


def test_parent_revision_and_original_mission_survive_compaction_and_restart(team):
    r, p, child, _ = team
    original = r.message(p["id"], p["director"], "Implement the encoder and decoder, then verify round trips.",
                         targets=[child["id"]], kind="assignment")
    revision = r.message(p["id"], p["director"], "Keep the decoder. Only replace the encoder's input format.",
                         targets=[child["id"]])
    r.intake(child["id"])
    prior = r.store.get(child["id"])["history"]
    r.save_compaction(r.store.get(child["id"]), "Storage-only test handoff; verification is unfinished.", [])
    restored = Runtime(r.s)
    restored.closing = True
    try:
        context = json.loads(restored.context(restored.store.get(child["id"])))
        mission = context["mission_reference"]
        assert mission["assignment_at_creation"] == child["task"]
        instructions = mission["parent_instructions"]["messages"]
        assert [(m["source"], m["text"]) for m in instructions] == [
            ("message:" + original["id"], original["text"]),
            ("message:" + revision["id"], revision["text"]),
        ]
        archived = restored.memory.read(
            p["id"], f"archive:{child['id']}:0000", aid=child["id"], limit=16000)
        assert original["text"] in archived["content"]
        assert revision["text"] in archived["content"]
        assert json.loads((restored.root / "history" / child["id"] / "0000.json").read_text()) == prior
        # The compact context retains authoritative sources without treating the
        # storage-test handoff as a replacement assignment.
        assert restored.store.get(child["id"])["task"] == child["task"]
        assert not restored.store.inbox(child["id"])
    finally:
        restored.store.close()


def test_room_observation_enters_history_once_without_context_reinjection(team):
    r, p, child, colleague = team
    news = r.message(p["id"], colleague["id"], "CASE-17 contradicts the expected result; inspect its fixture.",
                     delivery="inform")
    r.intake(child["id"])
    first = r.store.get(child["id"])["history"]
    assert json.dumps(first).count(news["text"]) == 1
    for _ in range(3):
        context = json.loads(r.context(r.store.get(child["id"])))
        assert "recent_room" not in context
        assert news["text"] not in json.dumps(context)
        r.intake(child["id"])
        assert r.store.get(child["id"])["history"] == first
    restored = Runtime(r.s)
    restored.closing = True
    try:
        restored.intake(child["id"])
        assert restored.store.get(child["id"])["history"] == first
        recalled = restored.memory.read(p["id"], "message:" + news["id"], aid=child["id"])
        assert news["text"] in recalled["content"]
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_explicit_private_channels_remain_private_and_do_not_redirect_team_chat(team):
    r, p, child, colleague = team
    private = pair_channel(child["id"], colleague["id"])
    result = await r.tool(child["id"], "chat", {
        "channel": private, "text": "Private candidate: inspect boundary case K9.",
        "notify": [colleague["id"]], "delivery": "request",
    }, uid())
    private_message = r.store.get(result["message_id"])
    assert private_message["channel"] == private
    assert set(private_message["targets"]) == {colleague["id"]}
    assert private_message["id"] not in {m["id"] for m in r.store.inbox(p["director"])}
    r.intake(colleague["id"])
    r.intake(p["director"])
    assert private_message["text"] in json.dumps(r.store.get(colleague["id"])["history"])
    assert private_message["text"] not in json.dumps(r.store.get(p["director"])["history"])
    assert private_message["text"] not in r.context(r.store.get(p["director"]))
    public = await r.tool(child["id"], "chat", {
        "channel": "room", "text": "Public conclusion: the input contract is unchanged.",
        "delivery": "inform",
    }, uid())
    r.intake(p["director"])
    assert r.store.get(public["message_id"])["channel"] == "room"
    assert "Public conclusion" in json.dumps(r.store.get(p["director"])["history"])
    human = r.message(p["id"], "human", "Where is your implementation?", channel=child["id"])
    assert human["targets"] == [child["id"]]
    assert human["id"] not in {m["id"] for m in r.store.inbox(colleague["id"])}
