"""Explorer contracts exercised against actual files, edit tools and SQLite."""
import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def project(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project("Explorer", "")
    a = r.agent(p["id"], "Builder", "Build", p["director"])
    yield r, p, a
    r.store.close()


@pytest.mark.asyncio
async def test_creator_last_editor_and_untracked_changes_are_distinct(project):
    r, p, a = project
    await r.tool(p["director"], "write_file", {"path": "/project/src/demo.py", "content": "value = 1\n"}, uid())
    first = r.explorer.directory(p["id"], "src")["entries"][0]
    assert first["creator"]["id"] == p["director"] and first["recorded_version_current"]
    await r.tool(a["id"], "edit_file", {"path": "src/demo.py", "old": "1", "new": "2"}, uid())
    second = r.explorer.directory(p["id"], "src")["entries"][0]
    assert second["creator"]["id"] == p["director"]
    assert second["last_editor"]["id"] == a["id"] and second["recorded_version_current"]
    path = r.workspace(p["id"]) / "src/demo.py"
    path.write_text("external change\n")
    external = r.explorer.directory(p["id"], "src")["entries"][0]
    assert not external["recorded_version_current"]
    assert external["last_editor"]["id"] == a["id"]  # Historical evidence, not current authorship.
    await r.tool(a["id"], "append_file", {"path": "src/demo.py", "content": "# note\n"}, uid())
    final = r.explorer.directory(p["id"], "src")["entries"][0]
    assert final["creator"] is None and final["recorded_version_current"]
    restored = Runtime(Settings(_env_file=None, data_dir=r.root))
    try:
        assert restored.explorer.directory(p["id"], "src")["entries"][0]["last_editor"] == final["last_editor"]
    finally:
        await restored.close()


def test_lazy_tree_empty_folders_paging_and_containment(project, tmp_path):
    r, p, _ = project
    root = r.workspace(p["id"])
    (root / "empty").mkdir()
    (root / ".venv").mkdir()
    (root / "outside").symlink_to(tmp_path, target_is_directory=True)
    (root / "files").mkdir()
    for i in range(205):
        (root / "files" / f"{i:03}.txt").write_text(str(i))
    names = {x["name"] for x in r.explorer.directory(p["id"])["entries"]}
    assert "empty" in names and "files" in names
    assert ".venv" not in names and "outside" not in names
    assert not r.explorer.directory(p["id"], "empty")["entries"]
    first = r.explorer.directory(p["id"], "files")
    second = r.explorer.directory(p["id"], "files", offset=first["next_offset"])
    assert len(first["entries"]) == 200 and len(second["entries"]) == 5
    assert first["total"] == 205 and second["next_offset"] is None
    for invalid in ("../", "outside", ".venv", ".git", "/etc"):
        with pytest.raises(ValueError):
            r.explorer.directory(p["id"], invalid)


@pytest.mark.asyncio
async def test_resource_badges_are_announcements_not_inferred_writes(project):
    r, p, a = project
    await r.tool(a["id"], "write_file", {"path": "src/model.py", "content": "# original\n"}, uid())
    r.resources.update(p["id"], a["id"], "claim", "src", note="Updating the model")
    root = r.explorer.directory(p["id"])["entries"]
    folder = next(f for f in root if f["path"] == "src")
    file = r.explorer.directory(p["id"], "src")["entries"][0]
    assert folder["activity"][0]["id"] == a["id"]
    assert file["activity"][0]["kind"] == "claimed"
    await r.manage_agent(a["id"], "sleep")
    assert not r.explorer.directory(p["id"], "src")["entries"][0]["activity"]


def test_legacy_edits_do_not_invent_creator_or_current_owner(project):
    r, p, a = project
    (r.workspace(p["id"]) / "old.txt").write_text("Old project")
    r.store.event(p["id"], "file.changed", {"path": "/project/old.txt", "agent_id": a["id"]})
    file = next(f for f in r.explorer.directory(p["id"])["entries"] if f["path"] == "old.txt")
    assert file["creator"] is None
    assert file["last_editor"]["id"] == a["id"] and not file["recorded_version_current"]


def test_explorer_api_human_author_and_binary_view(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "Explorer API"}).json()
        base = f"/api/projects/{p['id']}"
        client.put(base + "/file", json={"path": "src/main.py", "previous": "", "content": "pass\n"}).raise_for_status()
        row = client.get(base + "/tree", params={"path": "src"}).json()["entries"][0]
        assert row["creator"]["name"] == "You" and row["recorded_version_current"]
        (app.state.runtime.workspace(p["id"]) / "sample.bin").write_bytes(b"\0\xffbinary")
        binary = client.get(base + "/file", params={"path": "sample.bin"}).json()
        assert binary["binary"] and "content" not in binary
        assert client.get(base + "/tree", params={"path": "../../"}).status_code == 400
