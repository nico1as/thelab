import json

import pytest

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.mark.asyncio
async def test_line_reads_preserve_content_and_full_read_replacement_guard(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project("Line reads", "")
    aid = p["director"]
    text = "# café\n" + "value = 1\n" * 200 + "# end"
    try:
        # Unknown external content must be completely read before replacement.
        (r.workspace(p['id']) / 'code.py').write_text(text)
        first = await r.tool(aid, "files", {
            "operation": "read", "path": "code.py", "start_line": 1, "line_count": 100,
        }, uid())
        assert first["text"] == "".join(text.splitlines(keepends=True)[:100])
        assert first["next_line"] == 101 and first["total_lines"] == 202
        assert not r.store.get(aid)["source_reads"]["code.py"]["complete"]
        with pytest.raises(ValueError):
            await r.tool(aid, "write_file", {
                "path": "code.py", "content": "replacement", "expected_revision": first["revision"],
            }, uid())
        second = await r.tool(aid, "files", {
            "operation": "read", "path": "code.py", "start_line": first["next_line"],
        }, uid())
        assert first["text"] + second["text"] == text
        assert second["next_line"] is None and not second["truncated"]
        assert r.store.get(aid)["source_reads"]["code.py"]["complete"]
        await r.tool(aid, "write_file", {
            "path": "code.py", "content": "replacement", "expected_revision": second["revision"],
        }, uid())
        with pytest.raises(ValueError, match="not both"):
            await r.tool(aid, "files", {
                "operation": "read", "path": "code.py", "start_line": 1, "limit": 100,
            }, uid())
    finally:
        await r.close()


def test_line_pagination_long_lines_empty_files_and_eof():
    from the_lab import files

    text = "é" * 25000 + "\nlast"
    first = files.line_page(text, 1, 1)
    assert len(first["text"]) == 24000 and first["next_line"] is None
    assert "character offset=24000" in first["notice"]
    rest = files.page(text, first["next_offset"])
    assert first["text"] + rest["text"] == text
    assert files.line_page("", 1)["complete"]
    assert files.line_page("a\nb", 20)["text"] == ""
    assert files.line_page("a\nb", 20)["next_line"] is None
    with pytest.raises(ValueError):
        files.line_page("text", 0)


@pytest.mark.asyncio
async def test_source_receipts_survive_compaction_and_restart_and_append_preserves_text(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    p = r.project("Sources", "")
    aid = p["director"]
    try:
        await r.tool(aid, "write_file", {"path": "source.txt", "content": "Evidence\n"}, uid())
        read = await r.tool(aid, "files", {"operation": "read", "path": "source.txt"}, uid())
        a = r.store.get(aid)
        assert a["source_reads"]["source.txt"]["complete"]
        assert read["path"] == "source.txt"
        r.save_compaction(a, "Preserved reference source.txt", [])
        assert "source.txt" in json.loads(r.context(r.store.get(aid)))["retrieved_sources"]["files"]
        await r.tool(aid, "append_file", {"path": "source.txt", "content": "More\n"}, uid())
        assert (r.workspace(p["id"]) / "source.txt").read_text() == "Evidence\nMore\n"
        with pytest.raises(ValueError, match="not found|does not occur|No exact"):
            await r.tool(aid, "edit_file", {"path": "source.txt", "old": "absent", "new": "x"}, uid())
    finally:
        await r.close()
    reopened = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    try:
        assert reopened.store.get(aid)["source_reads"]["source.txt"]["complete"]
        assert (tmp_path / "history" / aid / "0000.json").exists()
    finally:
        await reopened.close()


@pytest.mark.asyncio
async def test_repeated_failure_is_visible_without_halting_or_losing_context(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    p = r.project('Recovery', '')
    aid = p['director']
    r.closing = True
    try:
        await r.tool(aid, 'write_file', {'path': 'x.txt', 'content': 'actual'}, uid())
        for attempt in range(2):
            key = uid()
            r.store.patch(aid, pending=[{'key': key, 'name': 'edit_file',
                         'args': {'path': 'x.txt', 'old': 'wrong', 'new': 'changed'}}])
            assert not await r.execute_pending(aid)
        result = r.store.get(key, 'call')['result']
        assert 'repeated 2 times' in result['recovery_notice']
        a = r.store.get(aid)
        assert a['last_tool_failure']['attempts'] == 2 and a['status'] != 'failed'
        r.save_compaction(a, 'Short handoff', [])
        assert json.loads(r.context(r.store.get(aid)))['last_tool_failure']['attempts'] == 2
        key = uid()
        r.store.patch(aid, pending=[{'key': key, 'name': 'edit_file',
                     'args': {'path': 'x.txt', 'old': 'actual', 'new': 'fixed'}}])
        await r.execute_pending(aid)
        assert r.store.get(aid)['last_tool_failure'] is None
        assert (r.workspace(p['id']) / 'x.txt').read_text() == 'fixed'
    finally:
        await r.close()


def test_sandbox_absolute_paths_map_to_workspace_without_allowing_escape(tmp_path):
    from the_lab import files

    root = tmp_path/'workspace'
    root.mkdir()
    assert files.safe_path(root, '/project') == root
    files.write(root, '/project/sub/example.py', 'value = 3\n')
    assert files.safe_path(root, 'sub/example.py').read_text() == 'value = 3\n'
    (root/'outside').symlink_to(tmp_path, target_is_directory=True)
    for path in ['/project/../escaped', '/project/outside/escaped', '/project/.thelab/secret',
                 '/project/.git/config', '/project-other/file', '/etc/passwd']:
        with pytest.raises(ValueError):
            files.safe_path(root, path)
