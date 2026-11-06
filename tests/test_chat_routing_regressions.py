"""Conversation routing contracts using real persistence and optional real jobs."""

import asyncio
import json
import os

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.channels import pair_channel
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


@pytest.fixture
def team(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    runtime.closing = True  # Exercise the protocol without generating model responses.
    project = runtime.project("Conversation contracts", "")
    worker = runtime.agent(project["id"], "Worker", "Inspect the inputs", project["director"])
    peer = runtime.agent(project["id"], "Peer", "Implement the parser", project["director"])
    yield runtime, project, worker, peer
    runtime.store.close()


@pytest.mark.parametrize("same_intake", [True, False])
def test_peer_request_does_not_redirect_private_human_reply(team, same_intake):
    runtime, project, worker, peer = team
    runtime.message(project["id"], "human", "Where is my private file?", channel=worker["id"])
    if not same_intake:
        runtime.intake(worker["id"])
    runtime.message(project["id"], peer["id"], "@Worker Which parser version did you install?")
    runtime.intake(worker["id"])
    assert runtime.store.get(worker["id"])["reply_channel"] == worker["id"]
    assert json.loads(runtime.context(runtime.store.get(worker["id"])))["conversation"]["channel"] == worker["id"]

    # A later human request in the room can deliberately switch the conversation back.
    runtime.message(project["id"], "human", "@Worker Please give the team an update.")
    runtime.intake(worker["id"])
    assert runtime.store.get(worker["id"])["reply_channel"] == "room"


@pytest.mark.asyncio
async def test_explicit_reply_uses_source_conversation_without_retargeting_default(team):
    runtime, project, worker, peer = team
    private = runtime.message(project["id"], "human", "Private file location?", channel=worker["id"])
    runtime.intake(worker["id"])
    reply = await runtime.tool(worker["id"], "chat", {
        "text": "The file is in private_notes.txt.", "reply_to": private["id"],
    }, uid())
    assert runtime.store.get(reply["message_id"])["channel"] == worker["id"]
    assert not runtime.store.inbox(project["director"])

    shared = runtime.message(project["id"], peer["id"], "@Worker Which parser?", targets=[worker["id"]])
    runtime.intake(worker["id"])
    answer = await runtime.tool(worker["id"], "chat", {
        "text": "Use parser version 2.", "reply_to": shared["id"],
    }, uid())
    assert runtime.store.get(answer["message_id"])["channel"] == "room"
    assert runtime.store.get(worker["id"])["reply_channel"] == worker["id"]


@pytest.mark.asyncio
async def test_agent_cannot_reply_into_another_private_conversation(team):
    runtime, project, worker, peer = team
    private = runtime.message(project["id"], "human", "Private peer detail", channel=peer["id"])
    with pytest.raises(ValueError):
        await runtime.tool(worker["id"], "chat", {
            "text": "This must not be published.", "reply_to": private["id"],
        }, uid())


@pytest.mark.asyncio
async def test_completed_private_answer_does_not_capture_future_work(team):
    runtime, project, worker, peer = team
    runtime.message(project['id'], 'human', 'What is your role?', channel=worker['id'])
    runtime.intake(worker['id'])
    await runtime.finish(worker['id'], 'idle', 'Available', 'I implement the parser.')
    answers = runtime.store.chat_messages(project['id'], channel=worker['id'])
    assert answers[-1]['text'] == 'I implement the parser.'
    assert runtime.store.get(worker['id'])['reply_channel'] == 'room'
    assert 'I implement the parser.' not in runtime.context(runtime.store.get(peer['id']))


@pytest.mark.asyncio
async def test_proactive_private_channels_do_not_require_a_human_message(team):
    r, p, worker, peer = team
    channel = pair_channel(worker['id'], peer['id'])
    private = await r.tool(worker['id'], 'chat', {
        'channel': channel, 'text': 'Private parser debate: use library version 4?',
    }, uid())
    assert private['channel'] == channel
    assert private['recipients'] == [peer['id']]
    assert r.store.inbox(peer['id'])[0]['id'] == private['message_id']
    assert not r.store.inbox(p['director'])
    # A stable channel works in both directions, independently of message IDs.
    r.intake(peer['id'])
    await r.tool(peer['id'], 'chat', {'channel': channel, 'text': 'Version 4 is compatible.'}, uid())
    assert len((await r.tool(worker['id'], 'read_room', {'channel': channel}, uid()))['messages']) == 2
    assert not r.store.chat_messages(p['id'], channel='room')
    r.intake(p['director'])
    assert 'Private parser debate' not in str(r.store.get(p['director'])['history'])
    for aid in [worker['id'], peer['id']]:
        assert channel in [c['channel'] for c in json.loads(r.context(r.store.get(aid)))['conversation']['available']]
        assert r.memory.read(p['id'], 'message:' + private['message_id'], aid=aid)['channel'] == channel
    with pytest.raises(KeyError):
        r.memory.read(p['id'], 'message:' + private['message_id'], aid=p['director'])
    assert r.memory.read(p['id'], 'message:' + private['message_id'])['channel'] == channel
    # The agent can independently start its own human DM as well.
    proactive = await r.tool(worker['id'], 'chat', {
        'channel': worker['id'], 'text': 'May I discuss an idea with you privately?',
    }, uid())
    assert r.store.get(proactive['message_id'])['channel'] == worker['id']


@pytest.mark.asyncio
async def test_private_pair_access_and_recipient_boundaries(team):
    r, p, worker, peer = team
    channel = pair_channel(worker['id'], peer['id'])
    for action in ['chat', 'read_room', 'ask_human']:
        with pytest.raises(ValueError, match='participants'):
            await r.tool(p['director'], action, {
                'channel': channel, 'text': 'Intrusion', 'question': 'Intrusion?', 'blocking': False,
            }, uid())
    with pytest.raises(ValueError, match='participants'):
        await r.tool(worker['id'], 'chat', {
            'channel': channel, 'text': 'Secret', 'notify': [p['director']],
        }, uid())
    source = r.message(p['id'], worker['id'], 'Private source', channel=channel)
    with pytest.raises(ValueError, match='selected conversation'):
        await r.tool(peer['id'], 'chat', {
            'channel': 'room', 'reply_to': source['id'], 'text': 'Wrong channel',
        }, uid())


def test_private_information_is_delivered_without_requesting_a_reply(team):
    r, p, worker, peer = team
    channel = pair_channel(worker['id'], peer['id'])
    r.message(p['id'], worker['id'], 'Private finding', channel=channel, delivery='inform')
    assert len(r.store.inbox(peer['id'])) == 1
    assert not r.has_conversation(peer['id'])
    r.intake(peer['id'])
    assert 'Private finding' in str(r.store.get(peer['id'])['history'])


def test_human_cannot_publish_into_pair_even_with_one_delivery_target(team):
    r, p, worker, peer = team
    channel = pair_channel(worker['id'], peer['id'])
    for targets in [[], [worker['id']], [worker['id'], peer['id']]]:
        with pytest.raises(ValueError, match='read-only'):
            r.message(p['id'], 'human', 'Only for Worker', channel=channel, targets=targets)
    assert not r.store.chat_messages(p['id'], channel=channel)
    assert not r.store.inbox(worker['id']) and not r.store.inbox(peer['id'])
    m = r.message(p['id'], 'human', 'Only for Worker, even mentioning @Peer', channel=worker['id'])
    assert m['targets'] == [worker['id']]
    assert m['id'] in {x['id'] for x in r.store.human_messages(p['id'], worker['id'])[0]}
    assert m['id'] not in {x['id'] for x in r.store.human_messages(p['id'], peer['id'])[0]}
    with pytest.raises(KeyError):
        r.memory.read(p['id'], 'message:' + m['id'], aid=peer['id'])


@pytest.mark.asyncio
async def test_answer_to_pair_question_is_private_to_asking_agent(team):
    r, p, worker, peer = team
    channel = pair_channel(worker['id'], peer['id'])
    question = await r.tool(worker['id'], 'ask_human', {
        'channel': channel, 'question': 'Which option?', 'blocking': False,
    }, uid())
    r.intake(peer['id'])
    reply = await r.answer(question['question_id'], 'Private decision for Worker')
    assert reply['channel'] == worker['id'] and reply['targets'] == [worker['id']]
    assert not r.store.inbox(peer['id'])
    assert 'Private decision for Worker' not in r.context(r.store.get(peer['id']))
    with pytest.raises(KeyError):
        r.memory.read(p['id'], 'message:' + reply['id'], aid=peer['id'])


def test_operator_api_lists_reads_and_exports_private_agent_conversations(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        r = app.state.runtime
        p = r.project('Operator visibility', '')
        r.store.patch(p['id'], paused=True)
        peer = r.agent(p['id'], 'Peer', 'Review', p['director'])
        channel = pair_channel(p['director'], peer['id'])
        m = r.message(p['id'], p['director'], 'Private review discussion', channel=channel)
        url = f"/api/projects/{p['id']}"
        detail = client.get(url, params={'channel': channel})
        assert detail.status_code == 200
        assert [x['id'] for x in detail.json()['messages']] == [m['id']]
        assert {'channel': channel, 'participants': sorted([p['director'], peer['id']])} in detail.json()['conversations']
        for path in ['/conversation', '/conversation/export']:
            response = client.get(url + path, params={'channel': channel})
            assert response.status_code == 200
            assert 'Private review discussion' in response.text
        refused = client.post(url + '/messages', json={'channel': channel, 'text': 'My opinion'})
        assert refused.status_code == 400 and 'read-only' in refused.text
        assert len(r.store.chat_messages(p['id'], channel=channel)) == 1
        sent = client.post(url + '/messages', json={'channel': peer['id'], 'text': 'Only for Peer'}).json()
        assert sent['targets'] == [peer['id']]


@pytest.mark.asyncio
async def test_private_intention_stays_private_but_team_chat_remains_explicit(team):
    runtime, project, worker, peer = team
    runtime.message(project["id"], "human", "Inspect my private note", channel=worker["id"])
    runtime.intake(worker["id"])
    posted = await runtime.tool(worker["id"], "chat", {
        "text": "I will inspect your private note.", "audience": "intention",
    }, uid())
    intention = runtime.store.get(posted["message_id"])
    assert intention["channel"] == worker["id"]
    assert intention["kind"] == "update"
    assert intention["text"] not in runtime.context(runtime.store.get(peer["id"]))

    shared = await runtime.tool(worker["id"], "chat", {
        "text": "@Peer The public parser accepts this format.", "delivery": "inform",
    }, uid())
    assert runtime.store.get(shared["message_id"])["channel"] == "room"
    assert not runtime.store.inbox(peer["id"])


@pytest.mark.asyncio
async def test_private_question_answer_and_open_question_context_keep_their_scope(team):
    runtime, project, worker, peer = team
    runtime.message(project["id"], "human", "Inspect a confidential dataset", channel=worker["id"])
    runtime.intake(worker["id"])
    result = await runtime.tool(worker["id"], "ask_human", {
        "question": "Use confidential-source-42?", "blocking": True,
    }, uid())
    question = runtime.store.get(result["question_id"])
    assert question["channel"] == worker["id"]
    published = [m for m in runtime.store.list("message", project["id"])
                 if m["kind"] == "question" and m["reply_to"] == question["id"]]
    assert len(published) == 1 and published[0]["channel"] == worker["id"]
    assert "confidential-source-42" not in runtime.context(runtime.store.get(peer["id"]))
    own_context = json.loads(runtime.context(runtime.store.get(worker["id"])))
    assert any(q["id"] == question["id"] for q in own_context["open_questions"])

    answered = await runtime.answer(question["id"], "Yes, use confidential-source-42.")
    assert answered["channel"] == worker["id"]
    runtime.intake(peer["id"])
    assert "confidential-source-42" not in json.dumps(runtime.store.get(peer["id"])["history"])


@pytest.mark.asyncio
async def test_legacy_question_without_channel_remains_public(team):
    runtime, project, worker, peer = team
    question = runtime.store.put("question", project["id"], {
        "agent_id": worker["id"], "question": "Choose the public format?", "options": [],
        "blocking": False, "status": "open",
    })
    assert "Choose the public format?" in runtime.context(runtime.store.get(peer["id"]))
    answered = await runtime.answer(question["id"], "CSV")
    assert answered["channel"] == "room"


def test_project_snapshot_loads_selected_conversation_before_pagination(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    with TestClient(app) as client:
        runtime = app.state.runtime
        project = runtime.project("A busy shared room", "")
        runtime.store.patch(project["id"], paused=True)
        worker = runtime.agent(project["id"], "Worker", "Inspect", project["director"])
        old_private = runtime.message(project["id"], "human", "Remember our private discussion", channel=worker["id"])
        for i in range(205):
            runtime.message(project["id"], "human", f"Shared message {i}")
        url = f"/api/projects/{project['id']}"
        shared = client.get(url).json()
        assert all(m["channel"] == "room" for m in shared["messages"])
        direct = client.get(url, params={"channel": worker["id"]})
        assert direct.status_code == 200
        assert [m["id"] for m in direct.json()["messages"]] == [old_private["id"]]
        assert client.get(url, params={"channel": "unknown-agent"}).status_code == 400


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("LAB_CONTAINER_TESTS") != "1", reason="Enable real container tests explicitly")
@pytest.mark.asyncio
async def test_peer_request_releases_wait_without_stopping_the_real_command(tmp_path):
    runtime = Runtime(Settings(data_dir=tmp_path, command_wait_seconds=0.1))
    runtime.closing = True
    project = runtime.project("Responsive peer conversation", "")
    aid = project["director"]
    peer = runtime.agent(project["id"], "Peer", "Review the shared environment", aid)
    try:
        job = await runtime.tool(aid, "command", {
            "command": "printf 'started\\n'; sleep 4; printf 'completed\\n'", "timeout": 15,
        }, uid())
        wait = asyncio.create_task(runtime.tool(aid, "job", {
            "id": job["job_id"], "operation": "wait",
        }, uid()))
        await asyncio.sleep(0.1)
        assert not wait.done()
        request = runtime.message(project["id"], peer["id"],
                                  "@Director Which library version should I use?", delivery="request")
        interrupted_wait = await asyncio.wait_for(wait, timeout=2)
        assert interrupted_wait["status"] == "running"
        assert not runtime.has_interrupt(aid)  # A request does not invalidate planned file edits.
        assert request["id"] in {m["id"] for m in runtime.store.inbox(aid)}
        assert (await runtime.sandbox.inspect(project["id"], job["job_id"]))["status"] == "running"

        runtime.intake(aid)
        completed = await runtime.tool(aid, "job", {
            "id": job["job_id"], "operation": "wait",
        }, uid())
        assert completed["status"] == "completed" and completed["exit_code"] == 0
        assert "completed" in completed["output"]
    finally:
        await runtime.sandbox.remove(project["id"])
        await runtime.close()
