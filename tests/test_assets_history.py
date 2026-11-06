"""Real file, HTTP, SDK serialization and replay checks; no fabricated model outputs."""
import hashlib
import json

import httpx
import pytest

from the_lab.api import create_app
from the_lab.assets import capability, history_parts, hydrate
from the_lab.config import Settings
from the_lab.local_model import chat_history


@pytest.fixture
async def app(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    app.state.runtime.closing = True
    yield app
    await app.state.runtime.workbench.close()
    await app.state.runtime.close()


@pytest.mark.asyncio
async def test_private_caption_shared_original_and_send_idempotency(app):
    runtime = app.state.runtime
    project = runtime.project('Attachments', '')
    pid, director = project['id'], project['director']
    peer = runtime.agent(pid, 'Reader', 'Read sources', director)
    raw = b'%PDF-1.4\noriginal source\n'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
        upload = await client.post(f'/api/projects/{pid}/assets?filename=paper.pdf', content=raw)
        assert upload.status_code == 201, upload.text
        asset = upload.json()
        body = {'text': 'Private question', 'channel': peer['id'], 'attachments': [asset['id']], 'request_id': 'send-once'}
        first = await client.post(f'/api/projects/{pid}/messages', json=body)
        second = await client.post(f'/api/projects/{pid}/messages', json=body)
        assert first.status_code == second.status_code == 201
        assert first.json()['id'] == second.json()['id']
        assert len(runtime.store.list('message', pid)) == 1
        assert (await client.get(f'/api/projects/{pid}/assets')).json()['items'][0]['id'] == asset['id']
        assert not (await client.get(f'/api/projects/{pid}?channel=room')).json()['messages']
        # The shared working copy is editable; the original remains byte-for-byte stable.
        (runtime.workspace(pid) / asset['path']).write_bytes(b'changed working copy')
        original = await client.get(asset['url'])
        assert original.content == raw
        assert original.headers['content-security-policy'].startswith('sandbox;')
        assert original.headers['x-content-type-options'] == 'nosniff'
        changed = await client.post(f'/api/projects/{pid}/messages', json={**body, 'text': 'Different request'})
        assert changed.status_code == 409


@pytest.mark.asyncio
async def test_attachment_context_is_references_and_native_capabilities_are_honest(app):
    runtime = app.state.runtime
    project = runtime.project('Capabilities', '')
    pid, aid = project['id'], project['director']
    raw = b'\x89PNG\r\n\x1a\nrepresentation test'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
        item = (await client.post(f'/api/projects/{pid}/assets?filename=image.png', content=raw)).json()
        message = {'project_id': pid, 'attachments': [item['id']]}
        history = history_parts(runtime, [message], runtime.s)
        assert '_asset' in history[0]['parts'][0]
        assert len(json.dumps(history)) < 1000
        contents = hydrate(history, runtime.s)
        assert contents[0].parts[1].inline_data.data == raw
        assert contents[0].parts[1].inline_data.mime_type == 'image/png'
        local = runtime.s.model_copy(update={'provider': 'local'})
        assert not capability(item, local)['supported']
        local_history = history_parts(runtime, [message], local)
        assert '_asset' in local_history[0]['parts'][0]
        assert 'text only' in chat_history(local_history)[0]['content']
        # The immutable reference survives local -> cloud; capability is decided
        # at provider projection, not permanently frozen at message intake.
        assert hydrate(local_history, runtime.s)[0].parts[1].inline_data.data == raw
        assert 'text only' not in local_history[0]['parts'][0]['text']
        runtime.set_agent_inference(aid, {'provider': 'local'})
        response = await client.post(f'/api/projects/{pid}/messages', json={'attachments': [item['id']]})
        assert response.status_code == 201
        assert response.json()['attachment_warnings'][0]['mode'] == 'file'


@pytest.mark.asyncio
async def test_assets_reject_cross_project_reads_and_enforce_disk_and_upload_limit(app):
    runtime = app.state.runtime
    first = runtime.project('First', '')
    second = runtime.project('Second', '')
    runtime.assets.max_bytes = 20
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
        too_big = await client.post(f'/api/projects/{first["id"]}/assets?filename=large.txt', content=b'a' * 21)
        assert too_big.status_code == 413
        assert not list(runtime.assets.root.glob('upload-*'))
        item = (await client.post(f'/api/projects/{first["id"]}/assets?filename=note.txt', content=b'public')).json()
        wrong = await client.get(f'/api/projects/{second["id"]}/assets/{item["id"]}/content')
        assert wrong.status_code == 404
        runtime.store.patch(second['id'], disk_bytes=1)
        quota = await client.post(f'/api/projects/{second["id"]}/assets?filename=note.txt', content=b'public')
        assert quota.status_code == 413
        assert not list(runtime.assets.root.glob('upload-*'))
        blocked = await client.post(f'/api/projects/{first["id"]}/assets?filename=note.txt', content=b'x',
                                    headers={'Origin': 'http://evil.example'})
        assert blocked.status_code == 403


@pytest.mark.asyncio
async def test_history_stable_pagination_links_and_immutable_artifact(app):
    runtime = app.state.runtime
    project = runtime.project('Replay', '')
    pid, aid = project['id'], project['director']
    request = runtime.message(pid, 'human', 'Create a result', dispatch=False)
    call = runtime.store.put('call', pid, {'agent_id': aid, 'name': 'write_file', 'status': 'done',
                                         'source_message_ids': [request['id']], 'args': {'path': 'result.txt'},
                                         'result': {'path': 'result.txt'}})
    (runtime.workspace(pid) / 'result.txt').write_text('first result')
    asset = await runtime.assets.publish(pid, aid, 'result.txt', call['id'])
    (runtime.workspace(pid) / 'result.txt').write_text('later result')
    answer = runtime.message(pid, aid, 'Result ready', attachments=[asset['id']], reply_to=request['id'], dispatch=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
        response = (await client.get(f'/api/projects/{pid}/history?limit=2')).json()
        assert len(response['nodes']) == 2
        assert response['next_before']
        next_page = (await client.get(f'/api/projects/{pid}/history', params={'before': response['next_before']})).json()
        assert not {n['id'] for n in response['nodes']} & {n['id'] for n in next_page['nodes']}
        detail = (await client.get(f'/api/projects/{pid}/history/record:{call["id"]}')).json()
        assert any(e['source'] == 'record:' + request['id'] and e['relation'] == 'in context' for e in detail['edges'])
        reply = (await client.get(f'/api/projects/{pid}/history/record:{answer["id"]}')).json()
        assert any(e['source'] == 'record:' + asset['id'] and e['relation'] == 'attached' for e in reply['edges'])
        saved = (await client.get(asset['url'])).content
        assert hashlib.sha256(saved).hexdigest() == asset['sha256']
        assert saved == b'first result'
        agent = (await client.get(f'/api/projects/{pid}/history/record:{aid}')).json()
        assert 'history' not in agent['detail']
