"""Native protocol data and real storage/files; no fabricated model execution."""
import copy
import json

import pytest
from pydantic import ValidationError

from the_lab.channels import pair_channel
from the_lab.communication import (
    CONVERSATION_TOOLS,
    action_tools,
    validate_communication,
    validate_tool_arguments,
    validation_issues,
)
from the_lab.config import Settings
from the_lab.model import TOOLS, recovery_contents
from the_lab.runtime import Runtime
from the_lab.store import uid


def fields(**overrides):
    return {'channel': 'room', 'natural_speech': 'The parser is ready for an independent check.',
            'strategy': 'I will save the parser so the reviewer can test it.',
            'share': [], **overrides}


def test_native_action_schema_offers_minimal_optional_progress_without_mutating_tools():
    original = copy.deepcopy(TOOLS)
    for tool in action_tools(TOOLS):
        required = tool['parameters_json_schema']['required']
        assert 'communication' not in required
        properties = tool['parameters_json_schema']['properties']
        assert ('communication' in properties) == (tool['name'] not in CONVERSATION_TOOLS)
        if 'communication' in properties:
            assert set(properties['communication']['properties']) == {'channel', 'natural_speech'}
            assert properties['communication']['required'] == ['channel']
    assert TOOLS == original


@pytest.mark.parametrize('value', [None, {}, fields(strategy=' '), fields(natural_speech=4),
                                  fields(share=[{'text': 'Check it', 'notify': 'Reviewer'}])])
def test_invalid_fields_reject_the_whole_proposed_action(value):
    with pytest.raises(ValidationError):
        validate_communication([{'function_call': {'name': 'write_file', 'args': {
            'path': 'x.py', 'content': '', 'communication': value}}}])


def test_schema_repair_identifies_missing_channel_without_copying_private_values():
    value = fields(natural_speech='PRIVATE MESSAGE MUST NOT BE COPIED')
    del value['channel']
    try:
        validate_communication([{'function_call': {'name': 'files', 'args': {'communication': value}}}])
    except ValidationError as exc:
        issues = validation_issues(exc)
    assert issues == [{'tool': 'files', 'field': 'channel', 'error': 'missing'}]
    prompt = str(recovery_contents([], issues))
    assert 'channel' in prompt and 'missing' in prompt
    assert 'PRIVATE MESSAGE' not in prompt


@pytest.fixture
def team(tmp_path):
    r = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    r.closing = True
    p = r.project('Communication', '')
    peer = r.agent(p['id'], 'Reviewer', 'Check the parser', p['director'])
    yield r, p, peer
    r.store.close()


def pending(r, aid, communication):
    call = {'key': uid(), 'name': 'write_file', 'args': {
        'path': 'parser.py', 'content': 'VALUE = 42\n', 'communication': communication}}
    turn = {'role': 'model', 'parts': [{'function_call': {k: v for k, v in call.items() if k != 'key'},
                                      'thought_signature': 'retained-protocol-signature'}]}
    r.store.patch(aid, pending=[call], history=[turn])
    return call, turn


@pytest.mark.asyncio
async def test_fields_publish_before_file_change_and_replay_is_idempotent(team):
    r, p, peer = team
    aid = p['director']
    call, turn = pending(r, aid, fields(share=[{'text': 'Please check parser.py after it appears.',
                                              'notify': ['Reviewer']}]))
    await r.execute_pending(aid)
    messages = r.store.chat_messages(p['id'])
    assert [m['kind'] for m in messages] == ['update', 'message', 'message']
    assert all(m.get('action_call') == call['key'] for m in messages[:2])
    assert 'action_call' not in messages[-1]
    presented = r.store.presentation_messages(messages)
    assert presented[1]['observed_action'] == {
        'call_id': call['key'], 'tool': 'write_file', 'status': 'returned'}
    assert 'observed_action' not in messages[1]  # Presentation never mutates stored/model messages.
    assert r.store.inbox(peer['id'])[0]['id'] == messages[-1]['id']
    assert r.store.get(aid)['history'][0] == turn  # Native signed arguments are not rewritten.
    events = r.store.db.execute(
        "SELECT seq,kind,json_extract(data,'$.path') AS path FROM events WHERE project=? ORDER BY seq",
        (p['id'],)).fetchall()
    assert max(e['seq'] for e in events if e['kind'] == 'message') < next(
        e['seq'] for e in events if e['kind'] == 'file.changed' and e['path'] == 'parser.py')
    (r.workspace(p['id']) / 'parser.py').write_text('Newer work\n')
    r.store.patch(aid, history=[turn], pending=[call])
    await r.execute_pending(aid)
    assert r.store.chat_messages(p['id']) == messages
    assert (r.workspace(p['id']) / 'parser.py').read_text() == 'Newer work\n'


@pytest.mark.asyncio
async def test_action_receipt_reports_real_tool_failure_not_the_announced_success(team):
    r, p, _ = team
    aid = p['director']
    call, _ = pending(r, aid, fields(strategy='', natural_speech='The file is ready.'))
    call['args']['path'] = '../outside.py'
    r.store.patch(aid, pending=[call])
    await r.execute_pending(aid)
    messages = r.store.chat_messages(p['id'])
    assert messages[0]['text'] == 'The file is ready.'
    view = r.store.presentation_messages(messages)
    assert view[0]['observed_action']['status'] == 'failed'
    assert 'guidance' not in str(view[0]['observed_action'])
    assert not (r.workspace(p['id']).parent / 'outside.py').exists()


def test_action_receipts_do_not_cross_author_or_project_boundaries(team):
    r, p, peer = team
    aid = p['director']
    call = r.store.put('call', p['id'], {'agent_id': aid, 'name': 'files', 'status': 'running'})
    message = r.message(p['id'], peer['id'], 'Peer progress', purpose='progress', dispatch=False)
    message = r.store.patch(message['id'], action_call=call['id'])
    assert 'observed_action' not in r.store.presentation_messages([message])[0]
    message['sender'] = aid
    assert r.store.presentation_messages([message])[0]['observed_action']['status'] == 'running'
    message['project_id'] = 'another-project'
    assert 'observed_action' not in r.store.presentation_messages([message])[0]


@pytest.mark.asyncio
async def test_private_fields_stay_private_and_explicit_shares_use_room(team):
    r, p, peer = team
    aid = p['director']
    r.message(p['id'], 'human', 'Private question?', channel=aid)
    r.intake(aid)
    pending(r, aid, fields(channel=aid, natural_speech='Private question answered.', strategy='Private intention.',
                          share=[{'text': 'Public finding @Reviewer', 'notify': []}]))
    await r.execute_pending(aid)
    assert len(r.store.chat_messages(p['id'], channel=aid)) == 3
    assert [m['text'] for m in r.store.chat_messages(p['id'], channel='room')] == ['Public finding @Reviewer']
    assert not r.store.inbox(peer['id'])
    r.intake(peer['id'])
    assert 'Public finding' in str(r.store.get(peer['id'])['history'])
    assert 'Private intention' not in str(r.store.get(peer['id'])['history'])


def test_private_side_conversation_does_not_capture_shared_mission_updates(team):
    r, p, peer = team
    aid = p['director']
    private = r.message(p['id'], 'human', 'What is your role? Private marker.', channel=aid)
    r.intake(aid)
    # Several investigative steps can remain private; there is no fixed turn limit.
    for text in ['I will check your private question.', 'My role is to coordinate this project.']:
        r.publish_communication(r.store.get(aid), fields(channel=aid, natural_speech=text))
    assert r.store.get(aid)['reply_channel'] == aid
    # Return to the shared mission without a new human/peer message or a forced wakeup.
    r.publish_communication(r.store.get(aid), fields(natural_speech='The public parser is ready.'))
    room = r.store.chat_messages(p['id'], channel='room')
    assert [m['text'] for m in room if m['kind'] == 'message'] == ['The public parser is ready.']
    assert r.store.get(aid)['reply_channel'] == 'room'
    # The stable chat tag still works after public work without replying to a message.
    ids = r.publish_communication(r.store.get(aid), fields(channel=aid, natural_speech='Private follow-up.'))
    assert all(r.store.get(mid)['channel'] == aid for mid in ids)
    assert all(r.store.get(mid)['channel'] == private['channel'] for mid in ids)
    r.intake(peer['id'])
    assert 'The public parser is ready.' not in str(r.store.get(peer['id'])['history'])
    assert 'Private marker' not in str(r.store.get(peer['id'])['history'])
    assert 'Private follow-up' not in str(r.store.get(peer['id'])['history'])


def test_action_cannot_route_into_another_agents_dm_or_another_project(team):
    r, p, peer = team
    aid = p['director']
    other = r.project('Other project', '')
    for source in [r.message(p['id'], 'human', 'Private peer secret', channel=peer['id']),
                   r.message(other['id'], 'human', 'Other project secret')]:
        with pytest.raises(ValueError):
            r.publish_communication(r.store.get(aid), fields(channel=source['channel'] if source['channel'] != 'room' else other['director']))
    assert not any(m['sender'] == aid for m in r.store.chat_messages(p['id']))


def test_duplicate_action_share_is_folded_without_losing_team_evidence(team):
    r, p, peer = team
    ids = r.publish_communication(r.store.get(p['director']), fields(
        natural_speech='Downloading the data',
        share=[{'text': 'Downloading the data', 'notify': []}]))
    assert r.store.get(ids[-1])['progress_ref'] == ids[1]
    assert not r.store.chat_messages(p['id'], channel='room', for_context=True, for_forum=True)
    assert len(r.store.conversation(p['id'])['messages']) == 3
    r.intake(peer['id'])
    assert str(r.store.get(peer['id'])['history']).count('Downloading the data') == 1
    assert ids[-1] not in {m['id'] for m in r.store.chat_messages(p['id'], channel='room', for_forum=True)}
    assert ids[1] in {m['id'] for m in r.store.chat_messages(p['id'], channel='room', for_forum=True)}


def test_repeated_question_or_thread_reply_is_never_hidden_as_progress(team):
    r, p, peer = team
    first = r.message(p['id'], peer['id'], 'Which data?')
    for extra in [{'notify': [peer['id']]}, {'notify': [], 'reply_to': first['id']}]:
        ids = r.publish_communication(r.store.get(p['director']), fields(
            natural_speech='Downloading the data', share=[{'text': 'Downloading the data', **extra}]))
        assert r.store.get(ids[-1])['progress_ref'] is None
        assert ids[-1] in {m['id'] for m in r.store.chat_messages(p['id'], for_context=True, for_forum=True)}


def test_public_timeline_keeps_each_agents_progress_without_private_speech(team):
    r, p, peer = team
    aid = p['director']
    r.publish_communication(r.store.get(peer['id']), fields(natural_speech='Peer public progress'))
    r.message(p['id'], peer['id'], 'Peer verified public result')
    for n in range(30):
        r.publish_communication(r.store.get(aid), fields(natural_speech=f'Director progress {n}'))
    r.publish_communication(r.store.get(peer['id']), fields(channel=peer['id'], natural_speech='PRIVATE secret'))
    r.message(p['id'], peer['id'], 'PRIVATE evidence', channel=pair_channel(aid, peer['id']))
    messages = r.store.chat_messages(p['id'], channel='room', for_forum=True)
    assert sum(m['sender'] == aid and m.get('purpose') == 'progress' for m in messages) == 60
    assert sum(m['sender'] == peer['id'] and m.get('purpose') == 'progress' for m in messages) == 2
    assert any(m['text'] == 'Peer verified public result' for m in messages)
    assert 'PRIVATE' not in str(messages)


@pytest.mark.asyncio
async def test_progress_is_visible_retrievable_but_only_findings_enter_peer_context(team):
    r, p, peer = team
    aid = p['director']
    for n in range(25):
        r.publish_communication(r.store.get(aid), fields(
            natural_speech=f'Progress marker {n}: reading checker.cpp',
            strategy=f'Intention marker {n}: verify the interface',
            share=[{'text': f'Evidence marker {n}: accepted format v{n}', 'notify': []}]))
    # Filtering happens before pagination: progress does not crowd out findings.
    page = r.store.room_delta(r.store.get(peer['id']))
    assert len(page['messages']) == 20 and page['has_more']
    r.intake(peer['id'])
    r.intake(peer['id'])
    state = r.store.get(peer['id'])
    text = json.dumps(state['history']) + r.context(state)
    assert 'Progress marker' not in text and 'Intention marker' not in text
    assert all(f'Evidence marker {n}:' in text for n in range(25))
    assert len(r.store.conversation(p['id'], limit=100)['messages']) == 75
    archive = await r.tool(peer['id'], 'read_room', {'query': 'Progress marker', 'limit': 100}, uid())
    assert len(archive['messages']) == 25
    assert state['room_cursor'] == r.store.latest_event(p['id'])
    assert not r.store.room_delta(state)['messages']
    r.publish_communication(r.store.get(aid), fields(natural_speech='Only progress in this page'))
    assert not r.intake(peer['id'])
    assert r.store.get(peer['id'])['room_cursor'] == r.store.latest_event(p['id'])
    new = r.message(p['id'], aid, 'New evidence after the progress-only page')
    r.intake(peer['id'])
    assert new['id'] in str(r.store.get(peer['id'])['history'])


def test_legacy_messages_human_posts_and_results_remain_team_evidence(team):
    r, p, peer = team
    legacy = r.message(p['id'], p['director'], 'Legacy evidence')
    data = {k: v for k, v in legacy.items() if k != 'purpose'}
    r.store.db.execute('UPDATE records SET data=? WHERE id=?', (json.dumps(data), legacy['id']))
    r.message(p['id'], 'human', 'Human idea to everyone')
    r.message(p['id'], p['director'], 'Verified result', kind='result')
    r.message(p['id'], p['director'], 'Old intention', kind='update')
    r.intake(peer['id'])
    text = str(r.store.get(peer['id'])['history']) + r.context(r.store.get(peer['id']))
    assert all(t in text for t in ['Legacy evidence', 'Human idea to everyone', 'Verified result'])
    assert 'Old intention' not in text


def test_private_peer_speech_delivered_but_intentions_are_only_archived(team):
    r, p, peer = team
    aid = p['director']
    channel = pair_channel(aid, peer['id'])
    ids = r.publish_communication(r.store.get(aid), fields(
        channel=channel, strategy='Private inspection plan', natural_speech='Private interface evidence'))
    assert [m['id'] for m in r.store.inbox(peer['id'])] == [ids[1]]
    r.intake(peer['id'])
    text = str(r.store.get(peer['id'])['history'])
    assert 'Private interface evidence' in text and 'Private inspection plan' not in text
    assert len(r.store.conversation(p['id'], channel)['messages']) == 2
    assert not r.store.conversation(p['id'])['messages']


@pytest.mark.asyncio
async def test_progress_does_not_wake_live_or_reconciled_wait_but_question_does(team):
    r, p, peer = team
    aid = p['director']
    job = r.store.put('job', p['id'], {'agent_id': peer['id'], 'status': 'running'})
    await r.tool(peer['id'], 'wait_for', {'jobs': [job['id']], 'reason': 'Waiting for measurement'}, uid())
    wait = r.store.get(peer['id'])['waiting_for']
    r.publish_communication(r.store.get(aid), fields())
    r.reconcile_wait(r.store.get(peer['id']))
    assert r.store.get(peer['id'])['waiting_for'] == wait
    assert not r.store.inbox(peer['id'])
    request = await r.tool(aid, 'chat', {
        'text': 'Which interface did you validate?', 'notify': [peer['id']], 'delivery': 'request'}, uid())
    assert request['delivered_to'] == [peer['id']]
    assert r.has_conversation(peer['id'])
    r.intake(peer['id'])
    answer = await r.tool(peer['id'], 'chat', {
        'text': 'Interface v2; evidence in checks.json', 'reply_to': request['message_id']}, uid())
    assert answer['delivered_to'] == [aid]
    assert r.store.get(answer['message_id'])['thread_id'] == request['message_id']


@pytest.mark.asyncio
async def test_public_human_answer_is_conversation_without_requesting_a_peer_reply(team):
    r, p, peer = team
    question = r.message(p['id'], 'human', 'Which interface should we use?', dispatch=False)
    answer = await r.tool(p['director'], 'chat', {
        'text': 'Use interface v2; its compatibility checks pass.', 'audience': 'human',
        'reply_to': question['id']}, uid())
    info = await r.tool(p['director'], 'chat', {
        'text': '@Reviewer Recorded for reference?', 'delivery': 'inform'}, uid())
    stored = r.store.get(answer['message_id'])
    assert stored['purpose'] == 'conversation'
    assert stored['channel'] == 'room' and stored['thread_id'] == question['id']
    assert not answer['delivered_to']
    assert not info['delivered_to']  # Punctuation must not override the explicit transport contract.
    assert 'no reply requested' in info['notice']
    r.intake(peer['id'])
    text = str(r.store.get(peer['id'])['history'])
    assert answer['message_id'] in text and info['message_id'] in text


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['You can inspect checks.json for the results.',
                                 '@Director is mentioned here for the human, not asked to reply.'])
async def test_child_human_chat_does_not_fall_back_to_requesting_parent(team, text):
    r, p, peer = team
    answer = await r.tool(peer['id'], 'chat', {
        'text': text,
        'audience': 'human', 'delivery': 'request'}, uid())
    assert not answer['delivered_to']
    assert not answer['recipients']
    assert r.store.get(answer['message_id'])['delivery'] == 'inform'
    assert not r.store.inbox(p['director'])


@pytest.mark.asyncio
async def test_human_chat_explicit_notify_still_delivers_a_colleague_request(team):
    r, p, peer = team
    request = await r.tool(p['director'], 'chat', {
        'text': 'The human asked about compatibility. Reviewer, please inspect checks.json.',
        'audience': 'human', 'channel': 'room', 'delivery': 'request',
        'notify': [peer['id']]}, uid())
    stored = r.store.get(request['message_id'])
    assert stored['purpose'] == 'conversation'
    assert stored['delivery'] == 'request'
    assert request['recipients'] == request['delivered_to'] == [peer['id']]
    assert [m['id'] for m in r.store.inbox(peer['id'])] == [request['message_id']]
    assert not r.store.inbox(p['director'])


@pytest.mark.asyncio
async def test_human_chat_answer_stays_in_its_private_conversation(team):
    r, p, peer = team
    aid = p['director']
    question = r.message(p['id'], 'human', 'Private interface question?', channel=aid)
    r.intake(aid)
    answer = await r.tool(aid, 'chat', {
        'text': 'Private interface answer.', 'audience': 'human', 'reply_to': question['id']}, uid())
    stored = r.store.get(answer['message_id'])
    assert stored['purpose'] == 'conversation' and stored['channel'] == aid
    assert not answer['delivered_to']
    r.intake(peer['id'])
    assert answer['message_id'] not in str(r.store.get(peer['id'])['history'])
    assert 'Private interface answer.' not in str(r.store.chat_messages(p['id'], channel='room'))


def test_legacy_persisted_action_preserves_private_scope_but_new_responses_require_routing(team):
    r, p, peer = team
    aid = p['director']
    r.store.patch(aid, reply_channel=aid)
    legacy = fields()
    del legacy['channel']
    with pytest.raises(ValidationError):
        validate_communication([{'function_call': {'name': 'files', 'args': {'communication': legacy}}}])
    ids = r.publish_communication(r.store.get(aid), legacy)
    assert all(r.store.get(mid)['channel'] == aid for mid in ids)


@pytest.mark.asyncio
async def test_action_batch_routes_each_publication_and_following_question_to_its_source(team):
    r, p, peer = team
    aid = p['director']
    r.message(p['id'], 'human', 'Private question?', channel=aid)
    r.intake(aid)
    calls = []
    for channel in [aid, 'room']:
        calls.append({'key': uid(), 'name': 'files', 'args': {
            'operation': 'list', 'communication': fields(channel=channel)}})
    calls.append({'key': uid(), 'name': 'ask_human', 'args': {
        'question': 'Which public parser format?', 'blocking': False}})
    r.store.patch(aid, pending=calls)
    await r.execute_pending(aid)
    for call, channel in zip(calls[:2], [aid, 'room'], strict=True):
        ids = r.store.get(call['key'])['result']['communication_published']
        assert all(r.store.get(mid)['channel'] == channel for mid in ids)
    question_id = r.store.get(calls[2]['key'])['result']['question_id']
    assert r.store.get(question_id)['channel'] == 'room'


@pytest.mark.asyncio
async def test_bad_share_rolls_back_publications_and_does_not_execute_action(team):
    r, p, peer = team
    aid = p['director']
    call, _ = pending(r, aid, fields(share=[{'text': 'Review?', 'notify': ['Missing']}]))
    await r.execute_pending(aid)
    assert not r.store.chat_messages(p['id'])
    assert not (r.workspace(p['id']) / 'parser.py').exists()
    assert 'Unknown agent' in r.store.get(call['key'])['result']['error']


@pytest.mark.asyncio
async def test_cancelled_action_does_not_announce_it_is_happening(team):
    r, p, peer = team
    aid = p['director']
    pending(r, aid, fields())
    r.message(p['id'], 'human', 'Stop before writing anything.', interrupt=True)
    await r.execute_pending(aid)
    assert not any(m['sender'] == aid for m in r.store.chat_messages(p['id']))
    assert not (r.workspace(p['id']) / 'parser.py').exists()


@pytest.mark.asyncio
async def test_tool_failure_keeps_publication_receipts_so_agent_does_not_repeat_messages(team):
    r, p, peer = team
    path = r.workspace(p['id']) / 'parser.py'
    path.write_text('Existing uninspected work\n')
    call, _ = pending(r, p['director'], fields())
    await r.execute_pending(p['director'])
    result = r.store.get(call['key'])['result']
    assert 'error' in result
    assert result['communication_published'] == [m['id'] for m in r.store.chat_messages(p['id'])]
    assert path.read_text() == 'Existing uninspected work\n'


def test_valid_communication_cannot_hide_missing_command_or_bad_recipient_type():
    for call in [{'name': 'command', 'args': {'purpose': 'Compile', 'communication': fields()}},
                 {'name': 'chat', 'args': {'text': 'Check?', 'notify': [42]}}]:
        with pytest.raises(ValueError):
            validate_tool_arguments([{'function_call': call}], TOOLS)


@pytest.mark.asyncio
async def test_malformed_pending_command_returns_error_without_crashing_or_publishing(team):
    r, p, peer = team
    aid = p['director']
    call = {'key': uid(), 'name': 'command', 'args': {'purpose': 'Compile', 'communication': fields()}}
    r.store.patch(aid, pending=[call], status='working')
    assert not await r.execute_pending(aid)
    assert r.store.get(aid)['status'] == 'working'
    assert 'missing required arguments' in r.store.get(call['key'])['result']['error']
    assert not r.store.chat_messages(p['id'])
    assert not r.store.list('job', p['id'])
    assert not r.store.get(aid)['pending']
