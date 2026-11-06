import json

import pytest
from fastapi.testclient import TestClient

from the_lab import files
from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def runtime(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    p = r.project("Collaboration", "")
    r.store.patch(p["id"], paused=True)
    yield r, r.store.get(p["id"])
    r.store.close()


def test_mentions_route_anywhere_without_waking_everyone(runtime):
    r, p = runtime
    maya = r.agent(p["id"], "Maya", "Inspect data", p["director"])
    noe = r.agent(p["id"], "Noé", "Check code", p["director"])
    m = r.message(p["id"], "human", "Une piste pour @Maya : regarde le décalage.", kind="idea")
    assert m["targets"] == [maya["id"]]
    assert r.store.inbox(maya["id"])[0]["id"] == m["id"]
    assert not r.store.inbox(noe["id"])
    assert not r.store.inbox(p["director"])


def test_default_room_routes_director_and_decision_is_a_file(runtime):
    r, p = runtime
    r.message(p["id"], "human", "On conserve le dataset original.", kind="decision")
    assert len(r.store.inbox(p["director"])) == 1
    assert "dataset original" in (r.workspace(p["id"]) / "DECISIONS.md").read_text()
    context = json.loads(r.context(r.store.get(p["director"])))
    assert "dataset original" in context["knowledge_files"]["DECISIONS.md"]


def test_direct_messages_do_not_leak_into_other_agents_context(runtime):
    r, p = runtime
    maya = r.agent(p["id"], "Maya", "Inspect data", p["director"])
    r.message(p["id"], "human", "Discussion particulière", targets=[maya["id"]], channel=maya["id"])
    assert "Discussion particulière" not in r.context(r.store.get(p["director"]))


def test_intake_ack_and_history_survive_reopen(runtime):
    r, p = runtime
    r.message(p["id"], "human", "Où est toto.py ?")
    r.intake(p["director"])
    other = Store(r.root / "control.sqlite")
    assert not other.inbox(p["director"])
    assert "toto.py" in json.dumps(other.get(p["director"])["history"])
    other.close()


@pytest.mark.asyncio
async def test_question_is_durable_and_only_answer_releases_wait(runtime):
    r, p = runtime
    result = await r.tool(
        p["director"], "ask_human", {"question": "Quel format ?", "blocking": True}, uid()
    )
    assert r.store.get(p["director"])["status"] == "waiting_human"
    r.message(p["id"], "human", "Information indépendante")
    assert r.store.get(p["director"])["status"] == "waiting_human"
    await r.answer(result["question_id"], "JSON")
    assert r.store.get(p["director"])["status"] == "idle"
    assert r.store.get(result["question_id"])["answer"] == "JSON"
    with pytest.raises(ValueError):
        await r.answer(result["question_id"], "CSV")


@pytest.mark.asyncio
async def test_resume_is_not_approval_and_closed_agent_cannot_be_revived_by_answer(runtime):
    r, p = runtime
    result = await r.tool(
        p["director"], "ask_human", {"question": "Décision ?", "blocking": True}, uid()
    )
    await r.agent_action(p["director"], "pause")
    await r.project_action(p["id"], "resume")
    assert r.store.get(p["director"])["status"] == "waiting_human"
    assert not r.tasks
    await r.agent_action(p["director"], "close")
    assert r.store.get(result["question_id"])["status"] == "cancelled"
    with pytest.raises(ValueError):
        await r.answer(result["question_id"], "Oui")


@pytest.mark.asyncio
async def test_exact_edit_rejects_stale_text_and_symlinks(runtime, tmp_path):
    r, p = runtime
    root = r.workspace(p["id"])
    files.write(root, "toto.py", "print('first')\n")
    await r.tool(p["director"], "edit_file", {"path": "toto.py", "old": "first", "new": "second"}, uid())
    with pytest.raises(ValueError):
        await r.tool(
            p["director"], "edit_file", {"path": "toto.py", "old": "first", "new": "third"}, uid()
        )
    (root / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        files.write(root, "escape/outside", "no")


@pytest.mark.asyncio
async def test_uncertain_action_is_not_replayed_after_restart(runtime):
    r, p = runtime
    key = uid()
    r.store.put("call", p["id"], {"status": "running"}, key)
    r.store.patch(
        p["director"],
        pending=[
            {
                "key": key,
                "name": "write_file",
                "args": {"path": "not-replayed.txt", "content": "do not replay"},
            }
        ],
    )
    await r.execute_pending(p["director"])
    assert not (r.workspace(p["id"]) / "not-replayed.txt").exists()
    a = r.store.get(p["director"])
    assert not a["pending"]
    assert "uncertain" in json.dumps(a["history"])


@pytest.mark.asyncio
async def test_explicit_invalidation_interrupts_remaining_tool_actions(runtime):
    r, p = runtime
    r.store.patch(
        p["director"],
        pending=[
            {
                "key": uid(),
                "name": "write_file",
                "args": {"path": "obsolete.txt", "content": "old direction"},
            }
        ],
    )
    r.message(p["id"], "human", "Stop cette piste", kind="decision", interrupt=True)
    await r.execute_pending(p["director"])
    assert not (r.workspace(p["id"]) / "obsolete.txt").exists()
    assert r.store.inbox(p["director"])


@pytest.mark.asyncio
async def test_summary_can_reference_closed_agents_without_failing_or_waking_them(runtime):
    r, p = runtime
    child = r.agent(p["id"], "NewEncoder", "Encode", p["director"])
    await r.agent_action(child["id"], "close")
    summary = "Le travail de @NewEncoder est terminé."
    await r.finish(p["director"], "idle", "Disponible", summary)
    assert r.store.get(p["director"])["status"] == "idle"
    assert r.store.list("message", p["id"])[-1]["text"] == summary
    assert not r.store.inbox(child["id"])
    assert r.store.get(child["id"])["status"] == "closed"
    # A human can discuss an archived colleague with the director as well.
    m = r.message(p["id"], "human", "Qu’a fait @NewEncoder ?")
    assert m["targets"] == [p["director"]]


@pytest.mark.asyncio
async def test_peer_progress_does_not_starve_file_write_but_priority_correction_interrupts(runtime):
    r, p = runtime
    peer = r.agent(p["id"], "Maya", "Inspect", p["director"])
    for urgent, path in ((False, "progress.txt"), (True, "obsolete.txt")):
        r.store.patch(
            p["director"],
            pending=[
                {
                    "key": uid(),
                    "name": "write_file",
                    "args": {"path": path, "content": "real file"},
                }
            ],
        )
        await r.tool(
            peer["id"],
            "chat",
            {
                "text": "Correction urgente" if urgent else "J’attends ton résultat",
                "notify": [p["director"]],
                "interrupt": urgent,
            },
            uid(),
        )
        await r.execute_pending(p["director"])
        assert (r.workspace(p["id"]) / path).exists() is not urgent
    assert len(r.store.inbox(p["director"])) == 2
    r.intake(p["director"])
    assert "J’attends ton résultat" in json.dumps(
        r.store.get(p["director"])["history"], ensure_ascii=False
    )


def test_narrative_mentions_do_not_wake_colleagues_but_chat_does(runtime):
    r, p = runtime
    peer = r.agent(p["id"], "Maya", "Inspect", p["director"])
    for kind in ("update", "result"):
        m = r.message(p["id"], p["director"], "Merci @Maya et @inconnu", kind=kind)
        assert m["targets"] == []
    m = r.message(p["id"], p["director"], "@Maya peux-tu vérifier le format ?")
    assert m["targets"] == [peer["id"]]


@pytest.mark.asyncio
async def test_quiet_yield_does_not_notify_parent(runtime):
    r, p = runtime
    peer = r.agent(p["id"], "Maya", "Inspect", p["director"])
    result = await r.tool(peer["id"], "yield_work", {"summary": "", "waiting": True}, uid())
    assert result["yield"]
    assert r.store.get(peer["id"])["status"] == "waiting_team"
    assert not r.store.inbox(p["director"])
    assert not r.store.list("message", p["id"])


def test_file_statistics_measure_actual_changes(tmp_path):
    files.write(tmp_path, "one.py", "a\nb\n")
    before = files.snapshot(tmp_path)
    files.write(tmp_path, "one.py", "a\nc\nd\n")
    files.write(tmp_path, "two.py", "new\n")
    diff = files.changes(before, files.snapshot(tmp_path))
    assert diff["created"] == ["two.py"]
    assert diff["modified"] == ["one.py"]
    assert (diff["added_lines"], diff["removed_lines"]) == (3, 1)


@pytest.mark.asyncio
async def test_direct_question_does_not_swallow_child_result(runtime):
    r, p = runtime
    child = r.agent(p["id"], "Maya", "Write the module", p["director"])
    r.message(p["id"], "human", "Où est le fichier ?", targets=[child["id"]], channel=child["id"])
    r.intake(child["id"])
    await r.finish(child["id"], "idle", "Disponible", "Dans normalize.py")
    assert not r.store.inbox(p["director"])
    await r.tool(child["id"], "yield_work", {"summary": "Le module est livré"}, uid())
    messages = r.store.inbox(p["director"])
    assert messages[-1]["channel"] == "room"
    assert messages[-1]["text"] == "Le module est livré"
    assert "changes" in messages[-1]
    original = messages[-1]["changes"]
    files.write(r.workspace(p["id"]), "later.txt", "A later change")
    await r.finish(child["id"], "idle", "Disponible", "Autre bilan")
    assert r.store.get(messages[-1]["id"])["changes"] == original


def test_api_editor_detects_concurrent_change_and_budgets_remain_editable(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as c:
        p = c.post("/api/projects", json={"name": "Editor"}).json()
        app.state.runtime.store.patch(p["id"], paused=True)
        path = "/api/projects/" + p["id"]
        read = c.get(path + "/file", params={"path": "STATE.md"}).json()
        assert (
            c.put(
                path + "/file", json={**read, "previous": read["content"], "content": "new"}
            ).status_code
            == 200
        )
        assert (
            c.put(
                path + "/file", json={**read, "previous": read["content"], "content": "stale"}
            ).status_code
            == 409
        )
        assert (
            c.put(path + "/budget", json={"budget_usd": 50, "disk_bytes": 10_000_000_000}).status_code
            == 200
        )
        assert c.get(path).json()["project"]["budget_usd"] == 50
        assert c.post(path + "/messages", json={"text": "@inconnu bonjour"}).status_code == 400
        assert (
            c.post(
                "/api/projects", json={"name": "csrf"}, headers={"Origin": "https://evil.test"}
            ).status_code
            == 403
        )
