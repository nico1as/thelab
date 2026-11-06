"""Real storage, tool and API contracts: complete sources, not model simulations."""

import json

import pytest
from fastapi.testclient import TestClient

from the_lab import files
from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    p = r.project("Conversation", "")
    r.store.patch(p["id"], paused=True)
    a = r.agent(p["id"], "Ada", "Explore freely", p["director"])
    yield r, p, a
    r.store.close()


@pytest.mark.asyncio
async def test_old_room_messages_are_complete_searchable_and_paginated(team):
    r, p, a = team
    original = r.message(p["id"], a["id"], "zebracamera " + "x" * 45000, dispatch=False)
    for i in range(510):
        r.message(p["id"], "human", f"Later idea {i}", dispatch=False)
    result = await r.tool(a["id"], "read_room", {"query": "zebracamera"}, uid())
    assert result["messages"][0]["text"] == original["text"]
    assert result["messages"][0]["sender_name"] == "Ada"
    seen, before = [], None
    while True:
        page = r.store.conversation(p["id"], before=before, limit=70)
        seen += [m["id"] for m in page["messages"]]
        before = page["next_before"]
        if not before:
            break
    assert len(seen) == len(set(seen)) == 511
    assert original["id"] in seen
    forward = r.store.conversation(p["id"], after=original["id"], limit=1)
    assert forward["messages"][0]["text"] == "Later idea 0"


@pytest.mark.asyncio
async def test_chat_reply_and_explicit_silent_notify_preserve_authorship(team):
    r, p, a = team
    question = r.message(p["id"], p["director"], "Which evidence supports this?", dispatch=False)
    result = await r.tool(
        a["id"],
        "chat",
        {"text": "@Director Here is a competing idea.", "notify": [], "reply_to": question["id"]},
        uid(),
    )
    assert result["delivered_to"] == []
    reply = r.store.get(result["message_id"])
    assert reply["sender_name"] == "Ada" and reply["reply_to"] == question["id"]
    r.store.patch(a["id"], name="Renamed")
    assert r.store.conversation(p["id"])["messages"][-1]["sender_name"] == "Ada"
    secret = r.message(p["id"], "human", "Private question", channel=a["id"], dispatch=False)
    private_reply = await r.tool(
        a["id"],
        "chat",
        {"text": "Replying within our direct conversation", "reply_to": secret["id"]},
        uid(),
    )
    assert r.store.get(private_reply["message_id"])["channel"] == a["id"]
    with pytest.raises(ValueError):
        r.store.conversation(p["id"], before=secret["id"])
    assert not r.store.inbox(p["director"])


@pytest.mark.asyncio
async def test_partial_file_read_cannot_destroy_unseen_or_concurrent_work(team):
    r, p, a = team
    text = "one\n" * 11000 + "The idea at the end\n"
    files.write(r.workspace(p["id"]), "notes/long.md", text)
    first = await r.tool(a["id"], "files", {"operation": "read", "path": "notes/long.md"}, uid())
    assert first["truncated"] and first["next_offset"] == len(first["text"]) == 16000
    assert first["next_offset"] != first["total_chars"]
    args = {"path": "notes/long.md", "content": first["text"], "expected_revision": first["revision"]}
    with pytest.raises(ValueError, match="complete current read"):
        await r.tool(a["id"], "write_file", args, uid())
    parts = [first["text"]]
    page = first
    while page["next_offset"] is not None:
        page = await r.tool(
            a["id"],
            "files",
            {"operation": "read", "path": "notes/long.md", "offset": page["next_offset"]},
            uid(),
        )
        parts.append(page["text"])
    assert "".join(parts) == text
    await r.tool(a["id"], "write_file", {**args, "content": text + "New idea\n"}, uid())
    with pytest.raises(ValueError):
        await r.tool(a["id"], "write_file", args, uid())
    assert (r.workspace(p["id"]) / "notes/long.md").read_text().endswith("New idea\n")


@pytest.mark.asyncio
async def test_waiting_status_does_not_wake_parent_and_identical_summary_does_not_repeat(team):
    r, p, a = team
    await r.tool(
        a["id"], "yield_work", {"waiting": True, "summary": "Waiting for the measurement."}, uid()
    )
    assert not r.store.inbox(p["director"])
    await r.tool(
        a["id"], "yield_work", {"waiting": True, "summary": "Waiting for the measurement."}, uid()
    )
    assert len(r.store.chat_messages(p["id"])) == 1
    await r.tool(a["id"], "yield_work", {"summary": "Measurement delivered."}, uid())
    assert r.store.inbox(p["director"])[-1]["text"] == "Measurement delivered."


def test_payload_migration_preserves_history_and_metadata_updates_do_not_rewrite_it(tmp_path):
    path = tmp_path / "control.sqlite"
    store = Store(path)
    legacy = {
        "history": [{"role": "user", "parts": [{"text": "original" * 10000}]}],
        "pending": [{"name": "command", "key": "not-replayed"}],
        "baseline": {"f": ["hash", ["old"]]},
    }
    agent = store.put("agent", "project", {"name": "Ada", "status": "idle"})
    store.db.execute("DELETE FROM agent_payloads")
    store.db.execute(
        "UPDATE records SET data=? WHERE id=?", (json.dumps({**agent, **legacy}), agent["id"])
    )
    store.close()
    restored = Store(path)
    before = restored.db.execute("SELECT data FROM agent_payloads").fetchone()[0]
    assert all(restored.get(agent["id"])[k] == v for k, v in legacy.items())
    assert "history" not in restored.agents()[0]
    restored.patch(agent["id"], _metadata_only=True, status="working")
    assert restored.db.execute("SELECT data FROM agent_payloads").fetchone()[0] == before
    restored.patch(agent["id"], pending=[])
    assert restored.get(agent["id"])["history"] == legacy["history"]
    with restored.transaction():
        restored.db.execute("DELETE FROM records WHERE id=?", (agent["id"],))
    assert restored.db.execute("SELECT count(*) FROM agent_payloads").fetchone()[0] == 0
    restored.close()


def test_human_history_api_export_and_event_cursor(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "Room"}).json()
        r = app.state.runtime
        r.store.patch(p["id"], paused=True)
        full = "Long idea " + "abc" * 10000
        message = r.message(p["id"], "human", full, dispatch=False)
        r.message(p["id"], "human", "Private", channel=p["director"], dispatch=False)
        base = "/api/projects/" + p["id"]
        assert client.get(base).json()["event_cursor"] > 0
        page = client.get(base + "/conversation").json()
        assert page["messages"][0]["text"] == full
        exported = client.get(base + "/conversation/export")
        rows = [json.loads(line) for line in exported.text.splitlines()]
        assert [m["id"] for m in rows] == [message["id"]]
        assert rows[0]["text"] == full
        assert "attachment" in exported.headers["content-disposition"]


def test_transient_provider_errors_are_distinct_from_code_and_permission_errors():
    import httpx
    from google.genai import errors

    from the_lab.model import transient_provider_error

    assert transient_provider_error(httpx.ReadError(""))
    assert transient_provider_error(errors.ServerError(504, {"error": {"message": "deadline"}}))
    assert not transient_provider_error(errors.ClientError(403, {"error": {"message": "denied"}}))
    assert not transient_provider_error(ValueError("ReadError"))


def test_active_jobs_are_not_hidden_behind_history_page(team):
    r, p, a = team
    old = r.store.put("job", p["id"], {"agent_id": a["id"], "status": "running", "command": "service"})
    for i in range(510):
        r.store.put("job", p["id"], {"agent_id": a["id"], "status": "completed", "command": str(i)})
    assert [j["id"] for j in r.store.active_jobs(p["id"])] == [old["id"]]
