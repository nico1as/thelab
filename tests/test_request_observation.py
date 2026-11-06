"""Public attention is not assignment: real durable routing and file actions."""

import json

import pytest

from the_lab import message_context
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True  # Exercise real routing without starting paid inference.
    project = runtime.project('Coordination', '')
    child = runtime.agent(project['id'], 'Physics', 'Check geometry', project['director'])
    leaf = runtime.agent(project['id'], 'Reviewer', 'Verify measurements', child['id'])
    yield runtime, project, child, leaf
    runtime.store.close()


def envelopes(runtime, aid, prefix):
    return [message for turn in runtime.store.get(aid)['history']
            for part in turn.get('parts', []) if part.get('text', '').startswith(prefix)
            for message in json.loads(part['text'][len(prefix):])]


async def wait_team(runtime, project, *agents):
    job = runtime.store.put('job', project['id'], {'agent_id': project['director'], 'status': 'running'})
    for aid in agents:
        await runtime.tool(aid, 'wait_for', {'jobs': [job['id']], 'reason': 'Measurements'}, uid())
    return job


@pytest.mark.asyncio
async def test_public_human_request_is_direct_once_and_observed_by_waiting_children(team):
    r, p, child, leaf = team
    agents = [p['director'], child['id'], leaf['id']]
    job = await wait_team(r, p, *agents)
    request = r.message(p['id'], 'human', 'Please reposition the bins and check cameras.')
    assert request['targets'] == [p['director']] and request['broadcast']
    assert [m['id'] for m in r.store.inbox(p['director'])] == [request['id']]
    for aid in agents:
        r.intake(aid)
        direct = envelopes(r, aid, message_context.INCOMING)
        ambient = envelopes(r, aid, message_context.AMBIENT)
        assert [m['id'] for m in direct] == ([request['id']] if aid == p['director'] else [])
        assert [m['id'] for m in ambient] == ([] if aid == p['director'] else [request['id']])
        if ambient:
            assert ambient[0]['targets'] == [p['director']]
            assert ambient[0]['sender'] == 'human'  # Original attribution, not a system instruction.
        assert r.store.get(aid)['waiting_for']['jobs'] == [job['id']]
        history = r.store.get(aid)['history']
        r.intake(aid)
        assert r.store.get(aid)['history'] == history
    restored = Runtime(r.s)
    restored.closing = True
    try:
        for aid in agents:
            restored.reconcile_wait(restored.store.get(aid))
            assert not restored.store.inbox(aid)
            assert not restored.intake(aid)
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_explicit_nested_parent_and_human_requests_remain_requests(team):
    r, p, child, leaf = team
    await wait_team(r, p, child['id'], leaf['id'])
    check = r.message(p['id'], child['id'], 'Check camera transforms; report findings only.', targets=[leaf['id']])
    r.intake(leaf['id'])
    direct = envelopes(r, leaf['id'], message_context.INCOMING)
    assert [m['id'] for m in direct] == [check['id']]
    assert 'findings only' in direct[0]['text']
    fix = r.message(p['id'], 'human', '@Reviewer Please implement the checked correction.')
    r.intake(leaf['id'])
    assert [m['id'] for m in envelopes(r, leaf['id'], message_context.INCOMING)] == [check['id'], fix['id']]
    assert r.mission_reference(r.store.get(leaf['id']))['parent']['id'] == child['id']


@pytest.mark.asyncio
async def test_explicit_all_addresses_each_waiter_once(team):
    r, p, child, leaf = team
    await wait_team(r, p, p['director'], child['id'], leaf['id'])
    request = r.message(p['id'], 'human', '@all Report your current findings.')
    for aid in [p['director'], child['id'], leaf['id']]:
        r.intake(aid)
        assert [m['id'] for m in envelopes(r, aid, message_context.INCOMING)] == [request['id']]


def legacy_notice(r, p, aid, source):
    message = r.store.put('message', p['id'], {
        'sender': 'system', 'channel': 'room', 'kind': 'event', 'delivery': 'request',
        'targets': [aid], 'text': 'Legacy wrapper: ' + json.dumps(source),
        'observed_message_id': source['id'],
    })
    r.store.deliver(message['id'], [aid])


def test_legacy_wrappers_deduplicate_and_preserve_original_backlog(team):
    r, p, child, _ = team
    backlog = [r.message(p['id'], p['director'], f'Finding {i}') for i in range(45)]
    request = r.message(p['id'], 'human', 'Please investigate the geometry.')
    for aid in [p['director'], child['id']]:
        legacy_notice(r, p, aid, request)
        legacy_notice(r, p, aid, request)
        for _ in range(4):
            r.intake(aid)
        delivered = envelopes(r, aid, message_context.INCOMING) + envelopes(r, aid, message_context.AMBIENT)
        assert sum(m['id'] == request['id'] for m in delivered) == 1
        if aid == child['id']:
            assert {m['id'] for m in delivered} == {m['id'] for m in [*backlog, request]}
            history = r.store.get(aid)['history']
            legacy_notice(r, p, aid, request)
            r.intake(aid)
            assert r.store.get(aid)['history'] == history


def test_observation_cannot_promote_a_private_message_to_room_context(team):
    r, p, child, _ = team
    private = r.message(p['id'], 'human', 'Secret director question', channel=p['director'])
    legacy_notice(r, p, child['id'], private)
    r.intake(child['id'])
    assert 'Secret director question' not in json.dumps(r.store.get(child['id'])['history'])


@pytest.mark.asyncio
async def test_public_action_receipts_and_long_assignment_visible_but_private_action_is_not(team):
    r, p, child, leaf = team
    assignment = 'Analyze data. ' * 35 + 'You maintain src/sim/table_setup.py.'
    r.store.patch(child['id'], task=assignment)

    async def write(path, channel):
        call = {'key': uid(), 'name': 'write_file', 'args': {
            'path': path, 'content': 'VALUE = 42\n', 'communication': {
                'channel': channel, 'natural_speech': 'Saving my change.',
                'strategy': 'Save for validation.', 'share': [],
            }}}
        r.store.patch(child['id'], pending=[call])
        await r.execute_pending(child['id'])
        return call

    call = await write('public.py', 'room')
    context = json.loads(r.context(r.store.get(leaf['id'])))
    peer = next(a for a in context['team'] if a['id'] == child['id'])
    assert peer['task'] == assignment
    receipt = peer['last_public_action']
    assert receipt['path'] == 'public.py' and receipt['call_id'] == call['key']
    assert receipt['status'] == 'returned' and receipt['finished'] >= receipt['started']
    # The running receipt existed before the real file write, not just a final report.
    events = [dict(row) for row in r.store.db.execute(
        'SELECT seq,kind,data FROM events WHERE project=? ORDER BY seq', (p['id'],))]
    started = next(e['seq'] for e in events if e['kind'] == 'agent.updated'
                   and json.loads(e['data']).get('last_public_action', {}).get('status') == 'running')
    changed = next(e['seq'] for e in events if e['kind'] == 'file.changed'
                   and json.loads(e['data']).get('path') == 'public.py')
    assert started < changed
    await write('private-marker.py', child['id'])
    context = r.context(r.store.get(leaf['id']))
    assert 'private-marker' not in context
    assert next(a for a in json.loads(context)['team'] if a['id'] == child['id'])['last_public_action'] == receipt
