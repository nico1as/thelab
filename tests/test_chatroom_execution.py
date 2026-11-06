"""Conversation scheduling contracts: real storage/files, no model substitutes."""
import asyncio
import json
import os

import pytest

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project('Conversation while working', '')
    peer = r.agent(p['id'], 'Peer', 'Review evidence', p['director'])
    yield r, p, peer
    r.store.close()


@pytest.mark.asyncio
async def test_human_question_preserves_current_batch_and_is_consumed_once(team):
    r, p, peer = team
    aid = p['director']
    call = {'key': uid(), 'name': 'write_file', 'args': {'path': 'result.py', 'content': 'value = 42\n'}}
    r.store.patch(aid, pending=[call])
    question = r.message(p['id'], 'human', 'Why this approach?')
    assert not question['interrupt'] and not r.has_interrupt(aid)
    assert r.has_conversation(aid)
    assert r.store.conversation_queue(p['id']) == {aid: 1}
    assert not await r.execute_pending(aid)
    assert (r.workspace(p['id']) / 'result.py').read_text() == 'value = 42\n'
    assert r.store.get(call['key'])['status'] == 'done'
    r.intake(aid)
    history = r.store.get(aid)['history']
    assert question['text'] in json.dumps(history)
    r.intake(aid)
    assert r.store.get(aid)['history'] == history
    assert r.store.conversation_queue(p['id']) == {}
    assert r.store.get(aid)['task'] == r.store.get(p['director'])['task']


def test_queue_counts_do_not_mix_private_recipients_or_job_notices(team):
    r, p, peer = team
    question = r.message(p['id'], 'human', 'A private question', channel=peer['id'])
    r.message(p['id'], 'system', 'Command done', targets=[p['director']], kind='job')
    assert r.store.conversation_queue(p['id']) == {peer['id']: 1}
    assert question['id'] not in {m['id'] for m in r.store.inbox(p['director'])}


@pytest.mark.integration
@pytest.mark.skipif(os.getenv('LAB_CONTAINER_TESTS') != '1', reason='Enable real containers explicitly')
@pytest.mark.asyncio
async def test_human_dialogue_keeps_real_job_and_mission_across_restart(tmp_path):
    r = Runtime(Settings(data_dir=tmp_path, command_wait_seconds=.1))
    r.closing = True
    p = r.project('Working conversation', '')
    pid, aid = p['id'], p['director']
    try:
        started = await r.tool(aid, 'command', {
            'command': "printf 'started\\n'; sleep 4; printf 'measurement=42\\n'", 'timeout': 20,
        }, uid())
        jid = started['job_id']
        wait = asyncio.create_task(r.tool(aid, 'job', {'id': jid, 'operation': 'wait'}, uid()))
        await asyncio.sleep(.1)
        assert not wait.done()
        q = r.message(pid, 'human', 'What is this measurement for?')
        result = await asyncio.wait_for(wait, 2)
        assert result['status'] == 'running' and not r.has_interrupt(aid)
        r.intake(aid)
        # Exercise the actual finish transition, without attributing a fabricated reply to a model.
        await r.finish(aid, 'idle', 'Available', '')
        state = r.store.get(aid)
        assert state['status'] == 'waiting_team'
        assert state['waiting_for']['jobs'] == [jid]
        assert state['waiting_for']['listen_room']
        assert q['text'] in json.dumps(state['history'])
        assert (await r.sandbox.inspect(pid, jid))['status'] == 'running'
        restored = Store(r.root / 'control.sqlite')
        try:
            assert restored.get(aid)['waiting_for'] == state['waiting_for']
            assert restored.get(aid)['task'] == state['task']
        finally:
            restored.close()
        result = await r.tool(aid, 'job', {'id': jid, 'operation': 'wait'}, uid())
        assert result['status'] == 'completed' and result['exit_code'] == 0
        assert 'measurement=42' in result['output']
        assert r.store.get(aid)['waiting_for'] is None
        assert r.store.inbox(aid)  # Completion is delivered for the next model turn.
        assert len(r.store.list('job', pid)) == 1
    finally:
        await r.sandbox.remove(pid)
        await r.close()
