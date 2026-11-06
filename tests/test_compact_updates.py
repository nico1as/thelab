"""Real inventory storage and transport: large dependency trees stay off the wire."""

import json

import pytest
from fastapi.testclient import TestClient

from the_lab import files
from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store


def inventory(count=30000):
    return {
        "created": [f".venv_rlop/lib/python/site-packages/package_{i}/module.py" for i in range(count)],
        "modified": ["src/main.py"], "deleted": ["old.py"],
        "added_lines": 120000, "removed_lines": 7,
        "line_counts_partial": True,
        "scope": "project during this work interval; concurrent changes may be included",
    }


def test_named_python_environments_are_excluded_but_explicit_reads_work(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    for name in (".venv_rlop", "training-environment", "nested/env"):
        path = project / name
        path.mkdir(parents=True)
        (path / "pyvenv.cfg").write_text("home = /usr/bin\n")
        (path / "package.py").write_text("dependency = True\n")
    (project / "src").mkdir()
    (project / "src/main.py").write_text("print('project source')\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.py").write_text("not project evidence\n")
    (project / "linked-directory").symlink_to(outside, target_is_directory=True)
    (project / "src/pyvenv.cfg").symlink_to(project / "training-environment/pyvenv.cfg")
    assert files.listing(project) == [{"path": "src/main.py", "bytes": 24}]
    assert set(files.snapshot(project)) == {"src/main.py"}
    assert files.safe_path(project, "training-environment/package.py").read_text() == "dependency = True\n"
    with pytest.raises(ValueError):
        files.safe_path(project, "linked-directory/private.py")


def test_immutable_inventory_is_shared_and_cross_project_refs_are_rejected(tmp_path):
    store = Store(tmp_path / "control.sqlite")
    try:
        agent = store.put("agent", "project", {"name": "Builder"})
        changes = inventory()
        summary = store.save_changes("project", agent["id"], changes, channel=agent["id"])
        message = store.put("message", "project", {
            "sender": agent["id"], "channel": agent["id"], "text": "Done", "changes": summary,
        })
        store.patch(agent["id"], changes=summary)
        assert len(json.dumps(summary)) < 700
        assert summary["created_files"] == 30000
        assert summary["scope"] == changes["scope"]
        assert len(store.list("changes", "project")) == 1
        assert store.change_details("project", summary["source"])["changes"] == changes
        assert store.change_details("project", "message_changes:" + message["id"])["changes"] == changes
        assert store.change_details("project", "message_changes:" + message["id"])["channel"] == agent["id"]
        # A later interval never changes the original receipt.
        next_summary = store.save_changes("project", agent["id"], inventory(2))
        store.patch(agent["id"], changes=next_summary)
        assert store.change_details("project", summary["source"])["changes"] == changes
        assert store.change_details("project", "agent_changes:" + agent["id"])["changes"] == inventory(2)
        for source in (summary["source"], "message_changes:" + message["id"], "agent_changes:" + agent["id"]):
            with pytest.raises(KeyError):
                store.change_details("other-project", source)
        foreign = store.put("message", "other-project", {"changes": summary})
        with pytest.raises(KeyError):
            store.change_details("other-project", "message_changes:" + foreign["id"])
        for invalid in ("file:/etc/passwd", "../control.sqlite", "event_changes:1 OR 1=1"):
            with pytest.raises(KeyError):
                store.change_details("project", invalid)
    finally:
        store.close()


def test_legacy_event_projection_keeps_original_exact_and_reference_stable(tmp_path):
    store = Store(tmp_path / "control.sqlite")
    try:
        original = {"id": "builder", "status": "working", "changes": inventory(), "summary": "Evidence unchanged."}
        seq = store.event("project", "agent.updated", original)
        event = store.events("project", compact=True)[0]
        assert len(json.dumps(event)) < 1000
        assert event["data"]["changes"]["created_files"] == 30000
        assert event["data"]["changes"]["source"] == f"event_changes:{seq}"
        assert event["data"]["summary"] == original["summary"]
        assert store.events("project")[0]["data"] == original
        assert store.change_details("project", f"event_changes:{seq}")["changes"] == original["changes"]
        with pytest.raises(KeyError):
            store.change_details("other-project", f"event_changes:{seq}")
        store.event("project", "agent.updated", {**original, "changes": inventory(1)})
        assert store.change_details("project", f"event_changes:{seq}")["changes"] == original["changes"]
    finally:
        store.close()


def test_api_legacy_inventory_is_compact_paged_and_complete_on_demand(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "Legacy inventory"}).json()
        runtime = app.state.runtime
        runtime.store.patch(project["id"], paused=True)
        agent = runtime.store.get(project["director"], metadata_only=True)
        root = runtime.workspace(project['id'])
        environment = root / '.venv_rlop'
        (environment / 'lib').mkdir(parents=True)
        (environment / 'pyvenv.cfg').write_text('home = /usr/bin\n')
        (environment / 'lib/dependency.py').write_text('dependency = True\n')
        assert '.venv_rlop' not in {e['name'] for e in runtime.explorer.directory(project['id'])['entries']}
        for path in ('.venv_rlop', '.venv_rlop/lib'):
            with pytest.raises(ValueError):
                runtime.explorer.directory(project['id'], path)
        changes = inventory(1234)
        runtime.store.patch(agent["id"], changes=changes)
        original = runtime.store.put("message", project["id"], {
            "sender": agent["id"], "sender_name": "Builder", "channel": "room", "kind": "result",
            "text": "Actual evidence remains complete.", "changes": changes,
        })
        base = f"/api/projects/{project['id']}"
        snapshot = client.get(base, params={"channel": "room"}).json()
        assert snapshot["agents"][0]["changes"]["created_files"] == 1234
        assert snapshot["messages"][0]["text"] == original["text"]
        assert len(json.dumps(snapshot)) < 20000
        conversation = client.get(base + "/conversation").json()
        source = conversation["messages"][0]["changes"]["source"]
        entries, offset = [], 0
        while offset is not None:
            page = client.get(base + "/changes", params={"source": source, "offset": offset}).json()
            assert len(page["entries"]) <= 200
            entries.extend(page["entries"])
            offset = page["next_offset"]
        assert [e["path"] for e in entries if e["operation"] == "created"] == changes["created"]
        exported = client.get(base + "/changes/export", params={"source": source}).json()
        assert exported["changes"] == changes
        assert exported["agent_id"] == agent["id"]
        assert exported["changes"]["scope"] == changes["scope"]
        assert runtime.store.get(original["id"]) == original
        other = client.post("/api/projects", json={"name": "Other"}).json()
        assert client.get(f"/api/projects/{other['id']}/changes", params={"source": source}).status_code == 404


def test_memory_inventory_reference_respects_both_message_and_inventory_privacy(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    runtime = app.state.runtime
    try:
        project = runtime.project('Private evidence', '')
        owner = runtime.agent(project['id'], 'Owner', 'Build', project['director'])
        peer = runtime.agent(project['id'], 'Peer', 'Review', project['director'])
        changes = inventory(3)
        compact = runtime.store.save_changes(project['id'], owner['id'], changes, channel=owner['id'])
        message = runtime.store.put('message', project['id'], {
            'sender': owner['id'], 'channel': owner['id'], 'text': 'Private result', 'changes': compact,
        })
        for source in (compact['source'], 'message_changes:' + message['id']):
            page = runtime.memory.read(project['id'], source, aid=owner['id'])
            assert json.loads(page['content']) == changes
            assert runtime.memory.links(project['id'], source, aid=owner['id'])
            with pytest.raises(KeyError):
                runtime.memory.read(project['id'], source, aid=peer['id'])
            assert runtime.memory.links(project['id'], source, aid=peer['id']) == []
            assert json.loads(runtime.memory.read(project['id'], source)['content']) == changes
        # A public wrapper cannot make a private inventory accessible to peers.
        public = runtime.store.put('message', project['id'], {
            'sender': owner['id'], 'channel': 'room', 'text': 'Reference', 'changes': compact,
        })
        source = 'message_changes:' + public['id']
        with pytest.raises(KeyError):
            runtime.memory.read(project['id'], source, aid=peer['id'])
        assert runtime.memory.links(project['id'], source, aid=peer['id']) == []
    finally:
        runtime.store.close()


@pytest.mark.asyncio
async def test_finish_stores_full_inventory_once_and_status_events_remain_small(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True
    try:
        project = runtime.project('Real interval', '')
        aid = project['director']
        root = runtime.workspace(project['id'])
        runtime.store.patch(aid, baseline=files.snapshot(root))
        (root / 'src').mkdir()
        for i in range(501):
            (root / f'src/module_{i:03}.py').write_text(f'value = {i}\n')
        await runtime.finish(aid, 'idle', 'Available', 'Created source modules.')
        summaries = runtime.store.list('message', project['id'])
        result = next(m for m in summaries if m['kind'] == 'result')
        agent = runtime.store.get(aid, metadata_only=True)
        assert agent['changes'] == result['changes']
        assert agent['changes']['created_files'] == 501
        assert len(runtime.store.list('changes', project['id'])) == 1
        source = agent['changes']['source']
        full = runtime.store.change_details(project['id'], source)['changes']
        assert full['created'] == [f'src/module_{i:03}.py' for i in range(501)]
        before = runtime.store.latest_event(project['id'])
        for phase in ('Preparing', 'Measuring context', 'Calling model', 'Executing action'):
            runtime.update_agent(aid, activity=phase)
        events = runtime.store.events(project['id'], before)
        assert all(len(json.dumps(e)) < 5000 for e in events)
        assert len(runtime.store.list('changes', project['id'])) == 1
        assert all('src/module_' not in json.dumps(e) for e in events)
        assert runtime.store.change_details(project['id'], source)['changes'] == full
    finally:
        runtime.store.close()
