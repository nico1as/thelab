"""Human conversation snapshots must not reuse model-context or card-cache filters."""

import pytest
from fastapi.testclient import TestClient

from the_lab.api import create_app
from the_lab.config import Settings


@pytest.fixture
def project(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    runtime = app.state.runtime
    runtime.closing = True
    project = runtime.project('Conversation visibility', '')
    peer = runtime.agent(project['id'], 'Builder', 'Implement the interface', project['director'])
    with TestClient(app) as client:
        yield runtime, project, peer, client


def test_human_snapshot_keeps_older_speech_without_expanding_peer_context(project):
    runtime, project, peer, client = project
    pid, director = project['id'], project['director']
    runtime.message(pid, 'human', 'Where is the result?', dispatch=False)
    answer = runtime.message(pid, director, 'The result is in answer.py.', purpose='progress', dispatch=False)
    note = runtime.message(pid, director, 'Checking the exported result.', kind='update', dispatch=False)
    finding = runtime.message(pid, director, 'The interface uses version 2.', dispatch=False)
    private = runtime.message(pid, peer['id'], 'Your private answer.', channel=peer['id'],
                              purpose='progress', dispatch=False)
    for n in range(35):
        runtime.message(pid, director, f'Inspection {n}', purpose='progress', dispatch=False)

    response = client.get(f'/api/projects/{pid}?channel=room')
    assert response.status_code == 200
    data = response.json()
    ids = {m['id'] for m in data['messages']}
    assert {answer['id'], note['id'], finding['id']} <= ids
    assert private['id'] not in ids
    assert 'agent_updates' not in data  # There is one timeline source, not a second card cache.
    assert sum(m.get('purpose') == 'progress' for m in data['messages']) == 37

    peer_context = runtime.store.chat_messages(pid, channel='room', for_context=True)
    assert finding['id'] in {m['id'] for m in peer_context}
    assert answer['id'] not in {m['id'] for m in peer_context}
    assert not any(m['kind'] == 'update' or m.get('purpose') == 'progress' for m in peer_context)
    private_page = client.get(f'/api/projects/{pid}?channel={peer["id"]}').json()
    assert [m['id'] for m in private_page['messages']] == [private['id']]


def test_older_speech_remains_accessible_after_recent_timeline_page(project):
    runtime, project, _, client = project
    pid, director = project['id'], project['director']
    first = runtime.message(pid, director, 'Original explanation before the updates.',
                            purpose='progress', dispatch=False)
    for n in range(205):
        runtime.message(pid, director, f'Inspection {n}', purpose='progress', dispatch=False)
    recent = client.get(f'/api/projects/{pid}?channel=room').json()['messages']
    assert len(recent) == 200
    assert first['id'] not in {m['id'] for m in recent}
    archive = client.get(f'/api/projects/{pid}/conversation', params={
        'channel': 'room', 'before': recent[0]['id'],
    }).json()
    assert first['id'] in {m['id'] for m in archive['messages']}
    assert next(m['text'] for m in archive['messages'] if m['id'] == first['id']) == first['text']
