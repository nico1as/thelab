"""Real files, SQLite and tool execution; no simulated model/provider responses."""

import json

import pytest

from the_lab.communication import validate_tool_arguments
from the_lab.config import Settings
from the_lab.model import TOOLS
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project('Efficient collaboration', '')
    a = r.agent(p['id'], 'Data', 'Implement data API', p['director'])
    b = r.agent(p['id'], 'UI', 'Implement UI', p['director'])
    yield r, p, a, b
    r.store.close()


@pytest.mark.asyncio
async def test_peer_negotiation_does_not_finish_parent_wait_even_after_restart(team):
    r, p, a, b = team
    await r.tool(p['director'], 'wait_for', {'agents': [a['id'], b['id']], 'reason': 'Deliverables'}, uid())
    waiting = r.store.get(p['director'])['waiting_for']
    question = r.message(p['id'], b['id'], 'Will this payload work?', targets=[a['id']], delivery='inform')
    r.message(p['id'], a['id'], 'Yes; use missing_cells.', targets=[b['id']], reply_to=question['id'])
    assert not r.store.inbox(p['director'])
    assert r.store.get(p['director'])['waiting_for'] == waiting
    restored = Runtime(r.s)
    restored.closing = True
    try:
        restored.reconcile_wait(restored.store.get(p['director']))
        assert not restored.store.inbox(p['director'])
        # No lost conversation: it is available at the next useful work boundary.
        restored.intake(p['director'])
        assert 'missing_cells' in json.dumps(restored.store.get(p['director'])['history'])
        await restored.finish(a['id'], 'idle', 'Complete', 'Data API implemented and checked.')
        assert restored.store.get(p['director'])['waiting_for'] is None
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_room_observation_and_direct_request_remain_responsive(team):
    r, p, a, b = team
    await r.tool(p['director'], 'wait_for', {'agents': [a['id']], 'reason': 'Data ready'}, uid())
    news = r.message(p['id'], b['id'], 'The input uses decimal commas.')
    assert r.store.inbox(p['director'])  # General news may wake reflection.
    assert r.store.get(p['director'])['waiting_for']
    r.intake(p['director'])
    assert news['text'] in json.dumps(r.store.get(p['director'])['history'])
    direct = r.message(p['id'], 'human', 'What are we waiting for?')
    assert direct['id'] in {m['id'] for m in r.store.inbox(p['director'])}


@pytest.mark.asyncio
async def test_exact_reply_and_result_handoff_still_resolve_wait(team):
    r, p, a, b = team
    question = r.message(p['id'], p['director'], 'Which field?', targets=[a['id']])
    await r.tool(p['director'], 'wait_for', {'replies': [question['id']], 'reason': 'API answer'}, uid())
    r.message(p['id'], a['id'], 'missing_cells', reply_to=question['id'], delivery='inform')
    assert r.store.get(p['director'])['waiting_for'] is None
    r.intake(p['director'])
    await r.tool(p['director'], 'wait_for', {'agents': [b['id']], 'reason': 'UI handoff'}, uid())
    await r.tool(b['id'], 'yield_work', {'summary': 'Ready for review.', 'waiting': True}, uid())
    assert r.store.get(p['director'])['waiting_for'] is None


@pytest.mark.asyncio
async def test_batched_edits_are_one_real_native_action_and_preserve_unseen_content(team):
    r, p, a, _ = team
    root = r.workspace(p['id'])
    source = 'const first = oldName;\n' + ('// unrelated\n' * 2500) + 'const last = oldKey;\n'
    (root / 'app.js').write_text(source)
    args = {'path': 'app.js', 'edits': [
        {'old': 'first = oldName', 'new': 'first = newName'},
        {'old': 'last = oldKey', 'new': 'last = newKey'}],
        'communication': {'channel': 'room', 'natural_speech': '',
                          'strategy': 'Align the two fields with the agreed API.', 'share': []}}
    key = uid()
    validate_tool_arguments([{'function_call': {'name': 'edit_file', 'args': args}}], TOOLS)
    r.store.patch(a['id'], pending=[{'key': key, 'name': 'edit_file', 'args': args}])
    await r.execute_pending(a['id'])
    assert r.store.get(key)['result']['edits_applied'] == 2
    assert (root / 'app.js').read_text() == source.replace('oldName', 'newName').replace('oldKey', 'newKey')
    assert 'app.js' not in r.store.get(a['id']).get('source_reads', {})  # No fabricated complete read.
    r.store.patch(a['id'], pending=[{'key': key, 'name': 'edit_file', 'args': args}])
    await r.execute_pending(a['id'])  # Journal replay must not repeat the replacements.
    assert r.store.get(key)['result']['edits_applied'] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('edits', [
    [{'old': 'first', 'new': 'changed'}, {'old': 'missing', 'new': 'x'}],
    [{'old': 'first', 'new': 'changed'}, {'old': 'repeat', 'new': 'x'}],
    [{'old': '', 'new': 'x'}], [],
])
async def test_bad_batch_never_partially_changes_file(team, edits):
    r, p, a, _ = team
    path = r.workspace(p['id']) / 'file.txt'
    path.write_text('first repeat repeat last')
    with pytest.raises(ValueError):
        await r.tool(a['id'], 'edit_file', {'path': 'file.txt', 'edits': edits}, uid())
    assert path.read_text() == 'first repeat repeat last'


@pytest.mark.asyncio
async def test_file_knowledge_survives_restart_aliases_and_rejects_peer_changes(team):
    r, p, a, b = team
    path = r.workspace(p['id']) / 'file.txt'
    path.write_text('first\nlast\n')
    read = await r.tool(a['id'], 'files', {'operation': 'read', 'path': '/project/file.txt'}, uid())
    restored = Runtime(r.s)
    restored.closing = True
    try:
        saved = await restored.tool(a['id'], 'write_file', {
            'path': 'file.txt', 'content': 'replacement\n', 'expected_revision': read['revision']}, uid())
        # A successful write is itself knowledge of the resulting complete content.
        await restored.tool(a['id'], 'write_file', {
            'path': './file.txt', 'content': 'replacement two\n', 'expected_revision': saved['revision']}, uid())
        await restored.tool(b['id'], 'append_file', {'path': 'file.txt', 'content': 'peer evidence\n'}, uid())
        for name, args in [
            ('write_file', {'content': 'would lose peer evidence'}),
            ('edit_file', {'edits': [{'old': 'replacement', 'new': 'changed'}]}),
        ]:
            with pytest.raises(ValueError):
                await restored.tool(a['id'], name, {'path': 'file.txt', 'expected_revision': saved['revision'], **args}, uid())
        assert 'peer evidence' in path.read_text()
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_partial_read_remains_partial_after_restart(team):
    r, p, a, _ = team
    (r.workspace(p['id']) / 'file.txt').write_text('first\nlast\n')
    first = await r.tool(a['id'], 'files', {'operation': 'read', 'path': 'file.txt', 'limit': 6}, uid())
    restored = Runtime(r.s)
    restored.closing = True
    try:
        with pytest.raises(ValueError, match='complete current read'):
            await restored.tool(a['id'], 'write_file', {
                'path': 'file.txt', 'content': 'truncated', 'expected_revision': first['revision']}, uid())
        await restored.tool(a['id'], 'files', {'operation': 'read', 'path': 'file.txt', 'offset': 6}, uid())
        await restored.tool(a['id'], 'write_file', {
            'path': 'file.txt', 'content': 'complete replacement', 'expected_revision': first['revision']}, uid())
    finally:
        restored.store.close()
