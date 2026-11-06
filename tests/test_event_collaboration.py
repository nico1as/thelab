"""Durable event/room contracts exercised with real SQLite, without fake model outputs."""
import json

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store, uid


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project('Shared research', '')
    alice = r.agent(p['id'], 'Alice', 'Investigate', p['director'])
    bob = r.agent(p['id'], 'Bob', 'Check evidence', p['director'])
    yield r, p, alice, bob
    r.store.close()


@pytest.mark.asyncio
async def test_information_enters_next_turn_without_waking_or_interrupting(team):
    r, p, a, b = team
    m = await r.tool(a['id'], 'chat', {'text': '@Bob Measured failure; no action needed.', 'delivery': 'inform'}, uid())
    assert not r.store.inbox(b['id']) and not r.tasks
    assert not r.has_interrupt(b['id'])
    r.intake(b['id'])
    state = r.store.get(b['id'])
    assert m['message_id'] in json.dumps(state['history'])
    assert state.get('reply_channel', 'room') == 'room'
    assert not r.store.inbox(p['director'])
    previous = state['history']
    r.intake(b['id'])
    assert r.store.get(b['id'])['history'] == previous


def test_passive_room_receipt_survives_restart_without_replay_or_truncation(team):
    r, p, a, b = team
    text = 'Measured conclusion ' + 'x' * 31000
    m = r.message(p['id'], a['id'], text)
    r.intake(b['id'])
    history = r.store.get(b['id'])['history']
    assert text in history[-1]['parts'][0]['text']
    reopened = Store(r.root / 'control.sqlite')
    try:
        state = reopened.get(b['id'])
        assert state['history'] == history
        assert not reopened.room_delta(state)['messages']
        assert m['id'] in json.dumps(history)
    finally:
        reopened.close()


def test_backlog_pages_are_complete_and_direct_requests_are_not_duplicated(team):
    r, p, a, b = team
    messages = [r.message(p['id'], a['id'], f'Observation {n}') for n in range(47)]
    direct = r.message(p['id'], a['id'], '@Bob Please check', targets=[b['id']])
    for _ in range(4):
        r.intake(b['id'])
    text = json.dumps(r.store.get(b['id'])['history'])
    assert all(text.count(m['id']) == 2 for m in messages)  # id and thread_id, one full message each
    assert text.count(direct['id']) == 2
    assert not r.store.get(b['id'])['room_has_more']


def test_room_observations_never_reveal_private_messages_or_change_reply_channel(team):
    r, p, a, b = team
    r.message(p['id'], 'human', 'Private Alice fact', channel=a['id'])
    r.message(p['id'], 'human', 'Private Bob question', channel=b['id'])
    r.intake(b['id'])
    r.message(p['id'], a['id'], 'A public discovery')
    r.intake(b['id'])
    state = r.store.get(b['id'])
    assert 'Private Alice fact' not in json.dumps(state['history'])
    assert 'A public discovery' in json.dumps(state['history'])
    assert state['reply_channel'] == b['id']


@pytest.mark.asyncio
async def test_peer_request_reply_resumes_exact_waiter_without_parent_relay(team):
    r, p, a, b = team
    sent = await r.tool(a['id'], 'chat', {'text': '@Bob Which measurement?', 'delivery': 'request'}, uid())
    r.intake(a['id'])
    result = await r.tool(a['id'], 'wait_for', {'replies': [sent['message_id']], 'reason': 'Bob measurement'}, uid())
    assert result['yield'] and r.store.get(a['id'])['waiting_for']
    unrelated = r.message(p['id'], p['director'], 'An unrelated finding', targets=[b['id']])
    assert r.store.get(a['id'])['waiting_for']
    await r.tool(b['id'], 'chat', {'text': 'Measured 23.', 'reply_to': sent['message_id'], 'delivery': 'inform'}, uid())
    assert r.store.get(a['id'])['waiting_for'] is None
    assert r.store.get(a['id'])['wait_outcome']['type'] == 'message'
    assert len(r.store.inbox(a['id'])) == 1
    assert not r.store.inbox(p['director'])
    assert unrelated['id'] not in json.dumps(r.store.inbox(a['id']))
    assert not any(m['kind']=='event' for m in r.store.chat_messages(p['id']))


@pytest.mark.asyncio
async def test_response_arriving_before_wait_registration_is_not_lost(team):
    r, p, a, b = team
    question = r.message(p['id'], a['id'], '@Bob Result?', targets=[b['id']])
    r.intake(a['id'])  # Last observed event boundary before the response arrives.
    r.message(p['id'], b['id'], 'Ready', reply_to=question['id'], delivery='inform')
    await r.tool(a['id'], 'wait_for', {'replies': [question['id']], 'reason': 'Measurement'}, uid())
    assert r.store.get(a['id'])['waiting_for'] is None
    assert r.store.inbox(a['id'])


@pytest.mark.asyncio
async def test_persisted_subscription_reconciles_event_after_controller_crash(team):
    r, p, a, b = team
    await r.tool(a['id'], 'wait_for', {'agents': ['Bob'], 'reason': 'Independent review'}, uid())
    r.store.event(p['id'], 'collaboration.signal', {'type':'agent','resource':b['id'],'status':'failed'})
    restored = Runtime(Settings(_env_file=None, data_dir=r.root))
    restored.closing = True
    try:
        restored.reconcile_wait(restored.store.get(a['id']))
        restored.reconcile_wait(restored.store.get(a['id']))
        assert len(restored.store.inbox(a['id'])) == 1
        assert restored.store.get(a['id'])['waiting_for'] is None
    finally:
        await restored.close()


@pytest.mark.asyncio
async def test_restart_recovers_message_committed_before_signal_dispatch(team):
    r, p, a, b = team
    await r.tool(a['id'], 'wait_for', {'agents':['Bob'], 'reason':'Review'}, uid())
    # Durable publication exists but dispatch did not run, as at a crash boundary.
    message = r.message(p['id'], b['id'], 'The evidence contradicts our idea.', kind='result', dispatch=False)
    r.reconcile_wait(r.store.get(a['id']))
    assert r.store.get(a['id'])['wait_outcome']['resource'] == message['id']
    assert r.store.inbox(a['id'])


@pytest.mark.asyncio
async def test_human_answer_resolves_explicit_question_wait(team):
    r, p, a, b = team
    q = await r.tool(a['id'], 'ask_human', {'question':'Which source?', 'blocking':False}, uid())
    r.intake(a['id'])
    await r.tool(a['id'], 'wait_for', {'questions':[q['question_id']], 'reason':'Your source choice'}, uid())
    await r.answer(q['question_id'], 'Use the held-out data.')
    assert r.store.get(a['id'])['waiting_for'] is None
    assert r.store.get(a['id'])['wait_outcome']['type'] == 'question'
    assert any(m['text']=='Use the held-out data.' for m in r.store.inbox(a['id']))


@pytest.mark.asyncio
async def test_wait_for_completed_job_returns_event_without_model_polling(team):
    r, p, a, b = team
    j = r.store.put('job', p['id'], {'agent_id': b['id'], 'status':'completed', 'exit_code':0})
    await r.tool(a['id'], 'wait_for', {'jobs':[j['id']], 'reason':'Benchmark completion'}, uid())
    assert r.store.get(a['id'])['wait_outcome']['resource'] == j['id']
    assert not r.tasks


@pytest.mark.asyncio
async def test_paused_waiter_gets_event_but_remains_paused(team):
    r, p, a, b = team
    await r.tool(a['id'], 'wait_for', {'agents':['Bob'], 'reason':'Review'}, uid())
    r.update_agent(a['id'], status='paused')
    r.signal(p['id'], 'agent', b['id'], status='failed')
    assert r.store.get(a['id'])['status'] == 'paused'
    assert r.store.inbox(a['id']) and not r.tasks


@pytest.mark.asyncio
async def test_wait_rejects_other_project_and_private_conversation(team):
    r, p, a, b = team
    private = r.message(p['id'], 'human', 'Secret', channel=b['id'])
    other = r.project('Other', '')
    job = r.store.put('job', other['id'], {'status':'running'})
    for args in ({'replies':[private['id']]}, {'jobs':[job['id']]}, {'agents':[a['id']]}, {}):
        with pytest.raises(ValueError):
            await r.tool(a['id'], 'wait_for', {**args, 'reason':'Invalid'}, uid())


def test_thread_api_includes_nested_replies_and_rejects_other_channels(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as c:
        r = app.state.runtime
        p = r.project('Discussion', '')
        r.store.patch(p['id'], paused=True)
        root = r.message(p['id'], 'human', 'A hypothesis')
        first = r.message(p['id'], p['director'], 'A counterexample', reply_to=root['id'])
        second = r.message(p['id'], 'human', 'Let us check', reply_to=first['id'])
        r.message(p['id'], 'human', 'Unrelated')
        page = c.get(f"/api/projects/{p['id']}/conversation", params={'thread':second['id']}).json()
        assert [m['id'] for m in page['messages']] == [root['id'], first['id'], second['id']]
        private = r.message(p['id'], 'human', 'Private', channel=p['director'])
        assert c.get(f"/api/projects/{p['id']}/conversation", params={'thread':private['id']}).status_code == 400


@pytest.mark.asyncio
async def test_waiting_agent_can_consider_general_news_without_losing_dependency(team):
    r, p, a, b = team
    j = r.store.put('job', p['id'], {'agent_id':b['id'], 'status':'running'})
    await r.tool(a['id'], 'wait_for', {'jobs':[j['id']], 'reason':'Long measurement'}, uid())
    news = r.message(p['id'], b['id'], 'The input format changed; you may need to adapt your parser.')
    assert r.store.get(a['id'])['waiting_for']['jobs'] == [j['id']]
    assert r.store.inbox(a['id']) and not r.store.inbox(p['director'])
    r.intake(a['id'])
    history = json.dumps(r.store.get(a['id'])['history'])
    assert news['text'] in history
    assert 'STILL pending' in history
    # The agent may choose not to reply; returning restores the original subscription.
    await r.finish(a['id'], 'idle', 'Available', '')
    assert r.store.get(a['id'])['status'] == 'waiting_team'
    assert r.store.get(a['id'])['waiting_for']['jobs'] == [j['id']]
    assert not r.store.inbox(a['id'])
    r.reconcile_wait(r.store.get(a['id']))
    assert not r.store.inbox(a['id'])  # No repeat wakeups for the same room update.
    r.signal(p['id'], 'job', j['id'], status='completed')
    assert r.store.get(a['id'])['waiting_for'] is None


@pytest.mark.asyncio
async def test_unaddressed_human_message_reaches_waiter_and_wait_can_be_cancelled(team):
    r, p, a, b = team
    await r.tool(a['id'], 'wait_for', {'agents':['Bob'], 'reason':'Peer input'}, uid())
    r.message(p['id'], 'human', 'General idea: check the timestamps first.')
    assert r.store.inbox(a['id']) and r.store.get(a['id'])['waiting_for']
    result = await r.tool(a['id'], 'wait_for', {'cancel':True, 'reason':'I can verify timestamps independently.'}, uid())
    assert not result['yield'] and r.store.get(a['id'])['waiting_for'] is None


@pytest.mark.asyncio
async def test_wait_announcements_and_intentions_do_not_create_room_wakeup_loops(team):
    r, p, a, b = team
    j = r.store.put('job', p['id'], {'agent_id':b['id'], 'status':'running'})
    await r.tool(a['id'], 'wait_for', {'jobs':[j['id']], 'reason':'Measurement'}, uid())
    await r.tool(b['id'], 'yield_work', {'waiting':True, 'summary':'I am waiting.'}, uid())
    r.message(p['id'], b['id'], 'I will inspect later.', kind='update')
    assert not r.store.inbox(a['id'])
    assert r.store.get(a['id'])['waiting_for']


@pytest.mark.asyncio
async def test_reply_wait_is_released_if_addressee_fails(team):
    r, p, a, b = team
    q = r.message(p['id'], a['id'], '@Bob Can you measure?', targets=[b['id']])
    r.intake(a['id'])
    await r.tool(a['id'], 'wait_for', {'replies':[q['id']], 'reason':'Bob reply'}, uid())
    r.update_agent(b['id'], status='failed')
    assert r.store.get(a['id'])['waiting_for'] is None
    assert r.store.get(a['id'])['wait_outcome']['status'] == 'failed'


@pytest.mark.asyncio
async def test_general_information_does_not_answer_a_pending_human_decision(team):
    r, p, a, b = team
    question = await r.tool(a['id'], 'ask_human', {'question':'Approve the data source?', 'blocking':True}, uid())
    r.message(p['id'], b['id'], 'General observation: the parser needs a unit conversion.')
    assert r.store.inbox(a['id'])
    r.intake(a['id'])
    await r.finish(a['id'], 'idle', 'Available', '')
    assert r.store.get(a['id'])['status'] == 'waiting_human'
    assert r.store.get(a['id'])['waiting_for']['questions'] == [question['question_id']]
    assert r.store.get(question['question_id'])['status'] == 'open'


@pytest.mark.asyncio
async def test_parent_room_news_is_not_promoted_to_a_mission_instruction(team):
    r, p, a, b = team
    await r.tool(a['id'], 'wait_for', {'agents':['Bob'], 'reason':'Peer input'}, uid())
    news = r.message(p['id'], p['director'], 'General finding: timestamps are milliseconds.')
    r.intake(a['id'])
    state = r.store.get(a['id'])
    assert news['text'] in json.dumps(state['history'])
    assert state['task'] == a['task'] and state['waiting_for']
    assert not r.mission_reference(state)['parent_instructions']['messages']
    instruction = r.message(p['id'], p['director'], 'Please validate timestamps.', targets=[a['id']])
    r.intake(a['id'])
    sources = r.mission_reference(r.store.get(a['id']))['parent_instructions']['messages']
    assert [m['source'] for m in sources] == ['message:' + instruction['id']]


@pytest.mark.asyncio
async def test_reply_wait_detects_recipient_already_unavailable(team):
    r, p, a, b = team
    r.update_agent(b['id'], status='failed')
    q = r.message(p['id'], a['id'], '@Bob Please measure.', targets=[b['id']])
    r.intake(a['id'])
    await r.tool(a['id'], 'wait_for', {'replies':[q['id']], 'reason':'Peer input'}, uid())
    assert r.store.get(a['id'])['waiting_for'] is None
    assert r.store.get(a['id'])['wait_outcome']['status'] == 'failed'
