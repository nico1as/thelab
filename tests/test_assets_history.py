"""Real file, HTTP, SDK serialization and replay checks; no fabricated model outputs."""
import hashlib
import json
import os
from urllib.parse import urljoin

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


@pytest.mark.asyncio
async def test_html_artifact_captures_resources_recursively_and_stays_immutable(app):
    runtime = app.state.runtime
    project = runtime.project('Motion design', '')
    pid = project['id']
    workspace = runtime.workspace(pid)
    (workspace / 'web').mkdir()
    (workspace / 'web/css').mkdir()
    (workspace / 'web/js').mkdir()
    (workspace / 'web/images').mkdir()
    (workspace / 'web/index.html').write_text('''<!doctype html><link rel="stylesheet" href="css/main.css">
        <script type="module" src="js/main.js"></script><h1>Motion design</h1>''')
    (workspace / 'web/css/main.css').write_text('@import "colors.css"; h1 {background: url(../images/star.svg)}')
    (workspace / 'web/css/colors.css').write_text('h1 {color: red}')
    (workspace / 'web/images/star.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>')
    (workspace / 'web/js/main.js').write_text('import { animate } from "./animate.js"; animate();')
    (workspace / 'web/js/animate.js').write_text('export function animate() { document.body.dataset.motion="ready"; }')
    (workspace / 'web/data.json').write_text('{"duration": 1000}')
    (workspace / 'web/root.js').write_text('import "./js/animate.js";')
    with (workspace / 'web/index.html').open('a') as output:
        output.write('<script type="module" src="/root.js"></script>')
    (workspace / 'private.txt').write_text('not referenced')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
        response = await client.post(f'/api/projects/{pid}/assets/publish',
                                     json={'path': 'web/index.html', 'files': ['web/data.json']})
        assert response.status_code == 201, response.text
        asset = response.json()
        captured = {item['path'] for item in asset['bundle']['files']}
        assert captured == {'web/css/main.css', 'web/css/colors.css', 'web/images/star.svg',
                            'web/js/main.js', 'web/js/animate.js', 'web/data.json', 'web/root.js'}
        assert not asset['bundle']['notices']
        assert runtime.assets.bytes_used(pid) == asset['size'] + asset['bundle']['bytes']
        preview = (await client.post(f'/api/projects/{pid}/assets/{asset["id"]}/preview')).json()
        assert preview['url'].endswith('/web/index.html')
        (workspace / 'web/css/colors.css').write_text('h1 {color: green}')
        (workspace / 'web/index.html').write_text('replacement')
        async with httpx.AsyncClient() as browser:
            page = await browser.get(preview['url'])
            assert page.status_code == 200
            assert '<h1>Motion design</h1>' in page.text
            assert "sandbox allow-scripts" in page.headers['content-security-policy']
            assert "connect-src http://127.0.0.1:" in page.headers['content-security-policy']
            css = await browser.get(urljoin(preview['url'], 'css/colors.css'))
            assert css.text == 'h1 {color: red}'
            code = await browser.get(urljoin(preview['url'], 'js/animate.js'))
            assert 'javascript' in code.headers['content-type']
            assert 'dataset.motion' in code.text
            data = await browser.get(urljoin(preview['url'], 'data.json'))
            assert data.json() == {'duration': 1000}
            assert (await browser.get(urljoin(preview['url'], '/root.js'))).text == 'import "./js/animate.js";'
            assert 'dataset.motion' in (await browser.get(urljoin(preview['url'], '/js/animate.js'))).text
            assert (await browser.get(urljoin(preview['url'], '/private.txt'))).status_code == 404
            assert (await browser.get(urljoin(preview['url'], '/api/projects'))).status_code == 404
            assert (await browser.get(urljoin(preview['url'], '/web/%2e%2e/private.txt'))).status_code == 404
            assert (await browser.post(preview['url'], content=b'mutation')).status_code == 405
            assert (await browser.get(preview['url'], headers={'Host': 'untrusted.example'})).status_code == 403
        await runtime.assets.delete_project(pid)
        assert not runtime.assets.previews


@pytest.mark.asyncio
async def test_bundle_excludes_secrets_links_and_reports_unavailable_resources(app, tmp_path):
    runtime = app.state.runtime
    project = runtime.project('Confinement', '')
    pid = project['id']
    workspace = runtime.workspace(pid)
    (workspace / '.env').write_text('SECRET=hidden')
    (workspace / 'private.txt').write_text('secret through a symlink')
    (workspace / 'linked.txt').symlink_to(workspace / 'private.txt')
    outside = tmp_path / 'outside.txt'
    outside.write_text('outside project')
    (workspace / 'outside.txt').symlink_to(outside)
    (workspace / 'pipe.txt').parent.mkdir(exist_ok=True)
    os.mkfifo(workspace / 'pipe.txt')
    (workspace / 'index.html').write_text('''<script src="https://cdn.example/lib.js"></script>
        <script>fetch(".env"); fetch("linked.txt"); fetch("outside.txt"); fetch("pipe.txt");</script>
        <img src="../../outside.txt"><img src="missing.png">''')
    asset = await runtime.assets.publish(pid, project['director'], '/project/index.html')
    assert not asset['bundle']['files']
    assert any('External network' in warning for warning in asset['bundle']['notices'])
    assert any('excluded' in warning for warning in asset['bundle']['notices'])
    assert any('missing.png' in warning for warning in asset['bundle']['notices'])
    for include in [['.env'], ['linked.txt'], ['outside.txt'], ['pipe.txt'], ['../../outside.txt']]:
        with pytest.raises(ValueError):
            await runtime.assets.publish(pid, project['director'], 'index.html', include=include)
    with pytest.raises(ValueError):
        await runtime.assets.publish(pid, project['director'], 'linked.txt')
    assert not list(runtime.assets.root.glob('publish-*'))
    assert not list(runtime.assets.root.glob('bundle-*'))
    assert len(runtime.assets.listing(pid)) == 1


@pytest.mark.asyncio
async def test_html_bundle_storage_counts_toward_project_and_attachment_limit(app):
    runtime = app.state.runtime
    project = runtime.project('Bundle quota', '')
    pid = project['id']
    workspace = runtime.workspace(pid)
    (workspace / 'index.html').write_text('<script src="app.js"></script>')
    (workspace / 'app.js').write_text('x' * 400)
    runtime.store.patch(pid, disk_bytes=runtime.project_disk_usage(pid) + 100)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
        quota = await client.post(f'/api/projects/{pid}/assets/publish', json={'path': 'index.html'})
        assert quota.status_code == 413, quota.text
    assert not runtime.assets.listing(pid)
    runtime.store.patch(pid, disk_bytes=100000)
    runtime.assets.max_bytes = 100
    with pytest.raises(ValueError, match='Cannot capture'):
        await runtime.assets.publish(pid, project['director'], 'index.html', include=['app.js'])
    assert not list(runtime.assets.root.glob('publish-*'))
    assert not list(runtime.assets.root.glob('bundle-*'))
