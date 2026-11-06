"""Published results belong to real chat messages, with ordinary channel rules."""

import httpx
import pytest

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.model import TOOLS
from the_lab.store import uid


@pytest.mark.asyncio
async def test_agent_publishes_caption_and_multiple_results_in_private_chat(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    runtime = app.state.runtime
    runtime.closing = True
    project = runtime.project('Inline results', '')
    pid, aid = project['id'], project['director']
    peer = runtime.agent(pid, 'Animator', 'Create motion design', aid)
    other = runtime.project('Unrelated', '')
    root = runtime.workspace(pid)
    (root / 'motion.html').write_text('<h1>Motion</h1><script>document.title="Ready"</script>')
    (root / 'main.py').write_text('print("<script>not HTML</script>")\n')
    try:
        published = await runtime.tool(peer['id'], 'attachment', {
            'operation': 'publish', 'path': 'motion.html', 'caption': 'Here is the animation.',
            'channel': peer['id'],
        }, uid())
        caption = runtime.store.list('message', pid)[0]
        assert caption['text'] == 'Here is the animation.'
        assert caption['attachments'] == [published['id']]
        code = await runtime.tool(peer['id'], 'attachment', {
            'operation': 'publish', 'path': 'main.py',
        }, uid())
        result = await runtime.tool(peer['id'], 'chat', {
            'text': 'Both saved versions, together.', 'audience': 'human', 'channel': peer['id'],
            'attachments': [published['id'], code['id']],
        }, uid())
        answer = runtime.store.get(result['message_id'], 'message')
        assert answer['attachments'] == [published['id'], code['id']]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            room = (await client.get(f'/api/projects/{pid}?channel=room')).json()
            assert not room['messages']
            private = (await client.get(f'/api/projects/{pid}', params={'channel': peer['id']})).json()
            assert len(private['messages']) == 2
            # Original shared code is unchanged and served as a download, never executable HTML.
            saved = await client.get(code['url'])
            assert saved.content == b'print("<script>not HTML</script>")\n'
            assert saved.headers['x-content-type-options'] == 'nosniff'
        with pytest.raises((ValueError, KeyError)):
            await runtime.tool(other['director'], 'chat', {
                'text': 'Wrong project', 'attachments': [code['id']],
            }, uid())
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_removed_launch_controls_cannot_execute_from_agent_or_http(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    runtime = app.state.runtime
    runtime.closing = True
    project = runtime.project('No integrated runner', '')
    pid, aid = project['id'], project['director']
    try:
        assert not {'host_command', 'publish_entrypoint'} & {tool['name'] for tool in TOOLS}
        for tool in ('host_command', 'publish_entrypoint'):
            with pytest.raises(ValueError, match='Run/Test interface was removed'):
                await runtime.tool(aid, tool, {'operation': 'request', 'command': 'touch should-not-exist'}, uid())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            for route in ('runs', 'entrypoints'):
                response = await client.post(f'/api/projects/{pid}/{route}', json={
                    'command': 'touch should-not-exist', 'target': 'host',
                })
                assert response.status_code >= 400
        assert not (runtime.workspace(pid) / 'should-not-exist').exists()
        assert not runtime.workbench.records('workbench_run', pid)
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_restart_releases_legacy_pending_approval_without_launching(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path))
    runtime = app.state.runtime
    runtime.closing = True
    project = runtime.project('Pending old approval', '')
    pid, aid = project['id'], project['director']
    try:
        request = await runtime.workbench.request_host(aid, 'touch should-not-exist', request_id=uid())
        await runtime.tool(aid, 'wait_for', {'approvals': [request['id']], 'reason': 'Old request'}, uid())
        await runtime.start()
        assert runtime.store.get(request['id'])['status'] == 'cancelled'
        assert not runtime.store.get(aid).get('waiting_for')
        assert not runtime.workbench.records('workbench_run', pid)
        assert not (runtime.workspace(pid) / 'should-not-exist').exists()
    finally:
        await runtime.close()
