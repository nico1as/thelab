"""Real SQLite/filesystem/API contracts. No substituted model or command runner."""

import json

import pytest
from fastapi.testclient import TestClient

from the_lab import files
from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime, content
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    p = r.project("Memory", "")
    r.store.patch(p["id"], paused=True)
    a = r.agent(p["id"], "Maya", "Investigate", p["director"])
    yield r, p, a
    r.store.close()


def test_search_recovers_old_conversation_with_sources_and_channel_boundaries(team):
    r, p, a = team
    old = r.message(p["id"], "human", "The zebracamera hypothesis is still open.", dispatch=False)
    direct = r.message(p["id"], "human", "zebracamera private detail", channel=a["id"], dispatch=False)
    for i in range(510):
        r.message(p["id"], "system", f"Later event {i}", dispatch=False)
    found = r.memory.search(p["id"], "zebracamera", aid=p["director"])
    assert [m["source"] for m in found] == ["message:" + old["id"]]
    assert len(r.memory.search(p["id"], "zebracamera", aid=a["id"])) == 2
    assert len(r.memory.search(p["id"], "zebracamera")) == 2
    with pytest.raises(KeyError):
        r.memory.read(p["id"], "message:" + direct["id"], aid=p["director"])
    result = r.memory.read(p["id"], "message:" + old["id"], aid=p["director"])
    assert all(m["channel"] == "room" for m in result["conversation"])
    other = r.project("Other", "")
    assert not r.memory.search(other["id"], "zebracamera")
    with pytest.raises(KeyError):
        r.memory.read(other["id"], "message:" + old["id"])


def test_file_is_authoritative_index_rebuild_shell_edits_versions_and_deletion(team):
    r, p, _ = team
    path = "notes/unusual-idea.md"
    target = r.workspace(p["id"]) / path
    target.write_text("First interpretation: zebracamera might matter.")
    assert r.memory.search(p["id"], "zebracamera")[0]["source"] == "file:" + path
    versions = r.memory.versions(p["id"], path)
    target.write_text("Different interpretation: papillon is worth trying.")
    assert not r.memory.search(p["id"], "zebracamera")
    assert r.memory.search(p["id"], "papillon")
    assert len(r.memory.versions(p["id"], path)) == 2
    assert "zebracamera" in r.memory.version(p["id"], path, versions[0]["revision"])["content"]
    with r.store.lock:
        r.store.db.execute("DELETE FROM memory_documents WHERE project=?", (p["id"],))
    assert r.memory.search(p["id"], "papillon")  # Rebuilt from the file.
    target.unlink()
    assert not r.memory.search(p["id"], "papillon")
    assert len(r.memory.versions(p["id"], path)) == 2  # Deletion does not erase snapshots.


@pytest.mark.asyncio
async def test_direct_reply_never_becomes_public_summary_or_shared_decision(team):
    r, p, a = team
    await r.finish(a["id"], "idle", "Available", "Public finding")
    r.message(
        p["id"], "human", "Private decision mentioning @Director", channel=a["id"], kind="decision"
    )
    assert [m["text"] for m in r.store.inbox(p["director"])] == ["Public finding"]
    assert "Private decision" not in (r.workspace(p["id"]) / "DECISIONS.md").read_text()
    r.intake(a["id"])
    await r.finish(a["id"], "idle", "Available", "Private answer zebracamera")
    context = r.context(r.store.get(p["director"]))
    assert "Private answer" not in context and "Private decision" not in context
    assert "Public finding" in context
    assert not r.memory.search(p["id"], "zebracamera", aid=p["director"])
    assert r.memory.search(p["id"], "zebracamera", aid=a["id"])
    with pytest.raises(ValueError):
        r.message(p["id"], "human", "No cross delivery", channel=a["id"], targets=[p["director"]])


def test_compaction_retains_complete_tool_round_and_retrievable_private_original(team):
    r, p, a = team
    history = [
        content("Human constraint: preserve the original dataset. " * 300),
        {"role": "model", "parts": [{"text": "Earlier finding"}]},
        content("New question"),
        {
            "role": "model",
            "parts": [
                {"thought": True, "text": "NOT_PUBLIC", "thought_signature": "signature"},
                {"function_call": {"name": "command", "args": {"command": "pytest"}}},
            ],
        },
        {
            "role": "user",
            "parts": [{"function_response": {"name": "command", "response": {"job": "j42"}}}],
        },
    ]
    r.store.patch(a["id"], history=history)
    prefix, recent = r.compaction_parts(history, 700)
    assert prefix + recent == history
    assert recent[0]["role"] == "model"
    assert recent[-1]["parts"][0]["function_response"]["response"]["job"] == "j42"
    # Exercise persistence with a human-authored handoff, not a fabricated model response.
    r.save_compaction(r.store.get(a["id"]), "Preserve the original dataset; job j42 is pending.", recent)
    source = f"archive:{a['id']}:0000"
    archived = r.memory.read(p["id"], source, aid=a["id"])
    assert "original dataset" in archived["content"]
    assert "NOT_PUBLIC" not in archived["content"] and "signature" not in archived["content"]
    with pytest.raises(KeyError):
        r.memory.read(p["id"], source, aid=p["director"])
    assert r.memory.read(p["id"], source)
    restored = r.store.get(a["id"])
    assert source in restored["history"][0]["parts"][0]["text"]
    assert restored["history"][1:] == recent
    assert restored["compactions"] == 1


def test_human_mission_survives_repeated_lossy_handoffs_and_changed_notes(team):
    r, p, _ = team
    aid = p["director"]
    mission = r.message(
        p["id"],
        "human",
        "Prepare the challenge, create five agents, and improve the score on all six datasets.",
    )
    correction = r.message(p["id"], "human", "Use the smaller archive for the download.")
    r.intake(aid)
    (r.workspace(p["id"]) / "OBJECTIVE.md").write_text("The download is finished.")
    # Deliberately incomplete, human-authored handoffs exercise the deterministic safeguard.
    for _ in range(3):
        r.save_compaction(r.store.get(aid), "Download complete. Nothing else recorded.", [])
        context = json.loads(r.context(r.store.get(aid)))
        sources = context["human_reference"]["messages"]
        assert [s["text"] for s in sources] == [mission["text"], correction["text"]]
        assert sources[0]["source"] == "message:" + mission["id"]
    restored = Runtime(r.s)
    try:
        assert restored.human_reference(restored.store.get(aid))["messages"] == sources
    finally:
        restored.store.close()


def test_human_reference_bounds_recent_sources_without_losing_cancellation_or_privacy(team):
    r, p, colleague = team
    aid = p["director"]
    original = r.message(p["id"], "human", "Explore the original objective.")
    for i in range(60):
        r.message(p["id"], "human", f"Shared observation {i}: " + "context " * 300)
    for i in range(220):
        r.message(p["id"], "system", f"Terminal event {i}", kind="job", dispatch=False)
    private = r.message(p["id"], "human", "PRIVATE-COLLEAGUE-DETAIL", channel=colleague["id"])
    cancellation = r.message(p["id"], "human", "Cancel the original objective. Stop work.")
    reference = r.human_reference(r.store.get(aid))
    sources = reference["messages"]
    assert sources[0]["text"] == original["text"]
    assert sources[-1]["text"] == cancellation["text"]
    assert reference["omitted_messages"] == 62 - len(sources)
    assert len(sources) < 40
    assert "PRIVATE-COLLEAGUE-DETAIL" not in json.dumps(reference)
    assert private["text"] in json.dumps(r.human_reference(r.store.get(colleague["id"])))


def test_project_creation_request_is_preserved_outside_editable_notes(team):
    r, _, _ = team
    r.closing = True
    p = r.project("An objective", "Build and validate the requested solver.")
    (r.workspace(p["id"]) / "OBJECTIVE.md").write_text("A mistaken progress report.")
    reference = r.human_reference(r.store.get(p["director"]))
    assert reference["project_request_at_creation"] == "Build and validate the requested solver."
    assert reference["messages"][0]["text"] == reference["project_request_at_creation"]


def test_long_human_sources_are_never_silently_cut_in_half(team):
    r, p, _ = team
    original = r.message(p["id"], "human", "Context " * 3000 + "Required final deliverable.")
    latest = r.message(p["id"], "human", "Details " * 3000 + "Cancel that deliverable.")
    sources = r.human_reference(r.store.get(p["director"]))["messages"]
    assert [s["text"] for s in sources] == [original["text"], latest["text"]]


@pytest.mark.asyncio
async def test_agent_tools_context_and_free_form_notes_survive_restart(team):
    r, p, a = team
    path, working = r.memory.paths(a["id"])
    read = await r.tool(a["id"], "files", {"operation": "read", "path": path}, uid())
    await r.tool(
        a["id"],
        "write_file",
        {
            "path": path,
            "content": "Two conflicting ideas coexist.",
            "expected_revision": read["revision"],
        },
        uid(),
    )
    read = await r.tool(a["id"], "files", {"operation": "read", "path": working}, uid())
    await r.tool(
        a["id"],
        "write_file",
        {
            "path": working,
            "content": "Debugging loader.py; run pytest -k loader.",
            "expected_revision": read["revision"],
        },
        uid(),
    )
    found = await r.tool(a["id"], "memory", {"operation": "search", "query": "loader"}, uid())
    assert found["results"][0]["source"] == "file:" + working
    context = json.loads(r.context(r.store.get(a["id"])))
    assert "conflicting" in context["knowledge_files"][path]
    assert "pytest" in context["knowledge_files"][working]
    restored = Runtime(r.s)
    try:
        await restored.start()
        assert (
            files.safe_path(restored.workspace(p["id"]), path).read_text()
            == "Two conflicting ideas coexist."
        )
        assert restored.memory.search(p["id"], "loader")
    finally:
        await restored.close()


def test_api_human_can_edit_search_recover_versions_and_read_direct_exchanges(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as c:
        p = c.post("/api/projects", json={"name": "Editor"}).json()
        r = app.state.runtime
        r.store.patch(p["id"], paused=True)
        base = "/api/projects/" + p["id"]
        path = r.memory.paths(p["director"])[0]
        before = c.get(base + "/file", params={"path": path}).json()
        assert (
            c.put(
                base + "/file",
                json={**before, "previous": before["content"], "content": "Reconsider zebracamera."},
            ).status_code
            == 200
        )
        assert not r.tasks  # Editing memory is not an instruction to start paid work.
        assert r.store.inbox(p["director"])[0]["kind"] == "memory"
        result = c.get(base + "/memory", params={"query": "zebracamera"}).json()
        assert result[0]["source"] == "file:" + path
        versions = c.get(base + "/memory/versions", params={"path": path}).json()
        assert len(versions) == 2
        old = c.get(
            base + "/memory/version", params={"path": path, "revision": versions[-1]["revision"]}
        ).json()
        assert old["content"] == before["content"]
        assert (
            c.put(
                base + "/file", json={**before, "previous": before["content"], "content": "stale"}
            ).status_code
            == 409
        )
        direct = c.post(
            base + "/messages",
            json={"text": "Human sees this private exchange", "channel": p["director"]},
        ).json()
        assert (
            c.get(base + "/memory/read", params={"source": "message:" + direct["id"]}).json()["content"]
            == direct["text"]
        )
        assert c.get(base + "/memory", params={"query": '" OR *'}).status_code == 200


def test_symlink_notes_cannot_index_files_outside_project(team, tmp_path):
    r, p, _ = team
    outside = tmp_path / "outside.md"
    outside.write_text("SECRET_ZEBRACAMERA")
    (r.workspace(p["id"]) / "notes/leak.md").symlink_to(outside)
    assert not r.memory.search(p["id"], "SECRET_ZEBRACAMERA")
