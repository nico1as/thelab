"""Actual SQLite, messages, files and API; no generated model responses."""

import json

import httpx
import pytest

from the_lab import discussions
from the_lab.api import create_app
from the_lab.channels import pair_channel
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    r = app.state.runtime
    r.closing = True  # No model requests: test the real communication and storage contracts.
    p = r.project('Discussion contracts', '')
    a = r.agent(p['id'], 'Analyst', 'Investigate', p['director'])
    b = r.agent(p['id'], 'Reviewer', 'Review', p['director'])
    yield app, r, p, a, b
    r.store.close()


def test_replies_are_attributed_per_request_not_delivery_or_unrelated_chat(team):
    _, r, p, a, b = team
    root = r.message(p['id'], p['director'], 'Review the approach', targets=[a['id'], b['id']])
    r.store.consume(a['id'], [root])
    r.message(p['id'], a['id'], 'An unlinked observation')
    r.message(p['id'], b['id'], 'Reading it now', kind='update', reply_to=root['id'])
    row = discussions.listing(r.store, p['id'], status='pending')['items'][0]
    assert row['pending_count'] == 2 and row['message_count'] == 1
    first = r.message(p['id'], a['id'], 'I see a flaw', reply_to=root['id'], delivery='inform')
    r.message(p['id'], b['id'], 'I agree with Analyst', reply_to=first['id'], delivery='inform')
    assert not discussions.listing(r.store, p['id'], status='pending')['items']
    assert discussions.listing(r.store, p['id'])['items'][0]['state'] == 'open'
    follow = r.message(p['id'], a['id'], 'Can you check a counterexample?', targets=[b['id']], reply_to=first['id'])
    row = discussions.listing(r.store, p['id'], status='pending')['items'][0]
    assert row['pending'] == [{'message': follow['id'], 'target': b['id']}]
    r.message(p['id'], b['id'], 'Counterexample confirmed', reply_to=follow['id'], delivery='inform')
    assert not discussions.listing(r.store, p['id'], status='pending')['items']
    decision = r.message(p['id'], 'human', 'Test the revised approach', kind='decision', reply_to=root['id'])
    row = discussions.listing(r.store, p['id'], status='decisions')['items'][0]
    assert row['decisions'] == [decision['id']] and row['message']['text'] == root['text']


def test_retired_exploration_messages_remain_in_the_original_room_and_memory(team):
    _, r, p, a, b = team
    root = r.message(p['id'], 'human', 'Could exposure duration explain this?', targets=[a['id']])
    # Persisted records from the removed UI are ordinary messages again; no migration deletes text.
    r.store.patch(root['id'], exploration={'source': None, 'participants': [a['id']]}, exploration_id=root['id'])
    reply = r.message(p['id'], a['id'], 'We need comparable trajectories.', reply_to=root['id'], delivery='inform')
    r.store.patch(reply['id'], exploration_id=root['id'])
    assert [m['id'] for m in r.store.conversation(p['id'], thread=root['id'])['messages']] == [root['id'], reply['id']]
    assert root['id'] in [m['id'] for m in r.store.human_messages(p['id'], b['id'])[0]]
    assert {root['id'], reply['id']} <= {m['id'] for m in r.store.room_delta(b)['messages']}
    assert r.memory.read(p['id'], 'message:'+reply['id'], aid=b['id'])['content'] == reply['text']
    private = r.message(p['id'], 'human', 'This stays private.', channel=a['id'])
    r.store.patch(private['id'], exploration_id=private['id'], exploration={'participants': [a['id']]})
    assert private['id'] not in [m['id'] for m in r.store.human_messages(p['id'], b['id'])[0]]
    with pytest.raises(KeyError):
        r.memory.read(p['id'], 'message:'+private['id'], aid=b['id'])


@pytest.mark.asyncio
async def test_explicit_closure_authority_transaction_and_restart(team):
    _, r, p, a, b = team
    sent = await r.tool(a['id'], 'chat', {'text': 'Choose an approach', 'notify': [b['id']]}, uid())
    root = sent['message_id']
    count = len(r.store.list('message', p['id']))
    with pytest.raises(ValueError, match='author'):
        await r.tool(b['id'], 'chat', {'text': 'I close yours', 'reply_to': root, 'discussion_state': 'resolved'}, uid())
    assert len(r.store.list('message', p['id'])) == count  # Entire failed publication rolled back.
    closed = await r.tool(a['id'], 'chat', {'text': 'Agreed on option B', 'reply_to': root,
        'discussion_state': 'resolved', 'delivery': 'inform', 'kind': 'decision'}, uid())
    assert not discussions.listing(r.store, p['id'])['items']
    original = r.store.get(root)
    assert original['text'] == 'Choose an approach'
    assert original['discussion']['message'] == closed['message_id']
    restored = Runtime(r.s)
    try:
        row = discussions.listing(restored.store, p['id'], status='resolved')['items'][0]
        assert row['message']['discussion']['by'] == a['id']
        discussions.set_state(restored.store, p['id'], root, 'human', 'open')
        assert discussions.listing(restored.store, p['id'])['items'][0]['state'] == 'open'
    finally:
        restored.store.close()


@pytest.mark.asyncio
async def test_discussion_scopes_paging_progress_and_human_questions(team):
    app, r, p, a, b = team
    private = r.message(p['id'], a['id'], 'Private request', channel=pair_channel(a['id'], b['id']))
    with pytest.raises(ValueError):
        await r.tool(p['director'], 'read_room', {'view':'discussions', 'channel': private['channel']}, uid())
    with pytest.raises(ValueError):
        discussions.listing(r.store, p['id'], thread=private['id'])
    for i in range(35):
        r.message(p['id'], 'human', f'Question {i}')
    for i in range(510):
        progress = r.message(p['id'], a['id'], f'Progress {i}', kind='update')
        r.message(p['id'], a['id'], f'Progress {i}', progress_ref=progress['id'])
    page = await r.tool(a['id'], 'read_room', {'view':'discussions', 'limit':30}, uid())
    assert len(page['items']) == 30 and page['has_more']
    tail = discussions.listing(r.store, p['id'], offset=30)
    assert len(tail['items']) == 5 and not tail['has_more']
    assert all('Private' not in d['message']['text'] for d in page['items'])
    q = await r.tool(a['id'], 'ask_human', {'question':'Choose the limit', 'options':[], 'blocking':False}, uid())
    qm = next(m for m in r.store.list('message', p['id']) if m['reply_to'] == q['question_id'])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as c:
        response = await c.post(f'/api/projects/{p["id"]}/discussions/{qm["id"]}', json={'status':'resolved'})
        assert response.status_code == 400
        response = await c.get(f'/api/projects/{p["id"]}/discussions', params={'channel':private['channel']})
        assert response.json()['items'][0]['root'] == private['id']  # Operator may inspect private chats.
        other = r.project('Other', '')
        response = await c.post(f'/api/projects/{other["id"]}/discussions/{private["id"]}', json={'status':'resolved'})
        assert response.status_code == 400


@pytest.mark.asyncio
async def test_memory_perspective_original_attribution_and_source_links(team):
    app, r, p, a, b = team
    public = r.message(p['id'], a['id'], 'Recallneedle shared finding')
    private = r.message(p['id'], a['id'], 'Recallneedle private interpretation', channel=pair_channel(a['id'], b['id']))
    human = r.message(p['id'], 'human', 'Recallneedle human detail', channel=a['id'])
    path = r.workspace(p['id']) / 'notes' / 'finding.md'
    path.write_text(f'Recallneedle. Sources: message:{public["id"]}, message:{private["id"]}; file:STATE.md')
    assert len(r.memory.search(p['id'], 'Recallneedle', shared_only=True)) == 2
    assert len(r.memory.search(p['id'], 'Recallneedle', aid=p['director'])) == 2
    assert len(r.memory.search(p['id'], 'Recallneedle', aid=b['id'])) == 3
    accessible = r.memory.read(p['id'], 'file:notes/finding.md', aid=p['director'])
    assert [link['source'] for link in accessible['links']] == ['message:'+public['id'], 'file:STATE.md']
    source = r.memory.read(p['id'], 'message:'+private['id'])
    assert source['created'] == private['created'] and source['author_name'] == 'Analyst'
    assert source['ask_agent'] == a['id'] and source['channel'] == private['channel']
    assert r.memory.read(p['id'], 'message:'+human['id'])['ask_agent'] == a['id']
    folder = r.root / 'history' / a['id']
    folder.mkdir(parents=True)
    (folder/'0000.json').write_text(json.dumps([{'role':'model', 'parts':[
        {'text':'Recallneedle evidence'}, {'thought':True, 'text':'hidden internal text'}]}]))
    archive = r.memory.read(p['id'], f'archive:{a["id"]}:0000')
    assert 'hidden internal text' not in archive['content']
    assert archive['ask_agent'] == a['id']
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as c:
        response = await c.get(f'/api/projects/{p["id"]}/memory', params={'query':'Recallneedle','perspective':b['id']})
        assert len(response.json()) == 3
        assert all(row['source'] != 'message:'+human['id'] for row in response.json())
        other = r.project('Other', '')
        assert (await c.get(f'/api/projects/{other["id"]}/memory', params={'perspective':a['id']})).status_code == 400
        response = await c.get(f'/api/projects/{p["id"]}/file', params={'path':'notes/finding.md'})
        assert len(response.json()['links']) == 3
