"""Real persisted messages/history: UI inventories must not consume the LLM window."""

import json

import pytest

from the_lab import message_context
from the_lab.config import Settings
from the_lab.runtime import Runtime, content
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True  # No model work: exercise real storage/intake/tools only.
    project = runtime.project("Inventory regression", "")
    peer = runtime.agent(project["id"], "Engineer", "Implement and test", project["director"])
    observer = runtime.agent(project["id"], "Reviewer", "Review", project["director"])
    yield runtime, project, peer, observer
    runtime.store.close()


def result_message(runtime, project, peer, channel="room"):
    message = runtime.message(
        project["id"], peer["id"], "41 tests passed. Keep the held-out failure in mind.",
        targets=[project["director"]] if channel == "room" else [],
        channel=channel, kind="result", dispatch=False,
    )
    # The size is deliberate: reproduce dependency trees without relying on a name filter.
    changes = {
        "created": [f"any_environment/site-packages/library_{i}/module.py" for i in range(30000)],
        "modified": ["src/main.py"], "deleted": [],
        "added_lines": 180000, "removed_lines": 3,
        "scope": "project during this work interval; concurrent changes may be included",
    }
    return runtime.store.patch(
        message["id"], changes=changes, validation="reported",
        evidence_jobs=["job-test"], evidence_receipts=[{"job_id": "job-test", "state": "passed"}],
    )


@pytest.mark.asyncio
async def test_direct_ambient_and_read_room_keep_complete_speech_and_evidence(team):
    r, p, peer, observer = team
    original = result_message(r, p, peer)
    r.store.deliver(original["id"], [p["director"]])
    for aid, prefix in ((p["director"], message_context.INCOMING),
                        (observer["id"], message_context.AMBIENT)):
        assert r.intake(aid)
        text = r.store.get(aid)["history"][-1]["parts"][0]["text"]
        assert text.startswith(prefix) and len(text) < 3000
        projected = json.loads(text[len(prefix):])[0]
        assert projected["changes"]["created_files"] == 30000
        assert {k: v for k, v in projected.items() if k != "changes"} == {
            k: v for k, v in original.items() if k != "changes"
        }
    page = await r.tool(p["director"], "read_room", {}, uid())
    assert len(json.dumps(page)) < 3000
    assert page["messages"][0]["text"] == original["text"]
    assert r.store.get(original["id"]) == original
    assert r.store.conversation(p["id"])["messages"][0]["changes"] == original["changes"]


def test_full_inventory_is_paged_and_obeys_private_and_project_boundaries(team):
    r, p, peer, observer = team
    message = result_message(r, p, peer, channel=peer["id"])
    source = "message_changes:" + message["id"]
    chunks, offset = [], 0
    while True:
        page = r.memory.read(p["id"], source, aid=peer["id"], offset=offset, limit=24000)
        chunks.append(page["content"])
        offset = page["next_offset"]
        if offset is None:
            break
    assert len(chunks) > 1
    assert json.loads("".join(chunks)) == message["changes"]
    assert r.memory.read(p["id"], source)["content"] == chunks[0][:16000]
    assert r.memory.links(p["id"], source, aid=peer["id"]) == [{"source": source, "kind": "message_changes"}]
    for aid in (observer["id"], p["director"]):
        with pytest.raises(KeyError):
            r.memory.read(p["id"], source, aid=aid)
        assert r.memory.links(p["id"], source, aid=aid) == []
    other = r.project("Other project", "")
    with pytest.raises(KeyError):
        r.memory.read(other["id"], source)


def test_legacy_repair_archives_exact_history_preserves_work_and_is_idempotent(team):
    r, p, peer, observer = team
    m = result_message(r, p, peer)
    original = [
        content("Long mission " * 5000),
        {"role": "model", "parts": [{"function_call": {"name": "files", "args": {"path": "proof.txt"}},
                                    "thought_signature": "unchanged-signature"}]},
        {"role": "user", "parts": [{"function_response": {"name": "files", "response": {
            "text": "Latest exact evidence " * 5000,
        }}}]},
        content(message_context.INCOMING + json.dumps([m], ensure_ascii=False)),
        content("The human's latest correction stays exactly here."),
    ]
    aid = p["director"]
    r.store.patch(aid, history=original, context_usage={"input_tokens": 1179336}, pending=[])
    repaired = r.normalize_message_history(aid)
    assert repaired["history"][:3] == original[:3]
    assert repaired["history"][-1] == original[-1]
    assert repaired["pending"] == [] and repaired["compactions"] == 0
    assert repaired["context_usage"] is None
    assert len(repaired["history"][3]["parts"][0]["text"]) < 3000
    archives = list((r.root / "history" / aid).glob("*.json"))
    assert len(archives) == 1 and json.loads(archives[0].read_text()) == original
    assert r.normalize_message_history(aid) == repaired
    assert list((r.root / "history" / aid).glob("*.json")) == archives
    source = f"archive:{aid}:{archives[0].stem}"
    assert "Long mission" in r.memory.read(p["id"], source, aid=aid)["content"]
    with pytest.raises(KeyError):
        r.memory.read(p["id"], source, aid=observer["id"])
    # A model turn or a lookalike envelope with changed speech is not rewritten.
    forged = {**m, "text": "Not the original message"}
    no_change = [
        {"role": "model", "parts": [{"text": message_context.INCOMING + json.dumps([m])}]},
        content(message_context.INCOMING + json.dumps([forged])),
        content(message_context.AMBIENT + "this is not JSON"),
    ]
    r.store.patch(aid, history=no_change)
    assert r.normalize_message_history(aid)["history"] == no_change
