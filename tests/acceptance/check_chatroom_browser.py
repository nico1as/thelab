"""Real browser/storage: one room composer, including messages from the retired Explore UI."""
import asyncio
import json
import os
import socket
import tempfile
from pathlib import Path

import httpx
import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.store import uid


async def main():
    artifact = Path('artifacts/chatroom-ui')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-chatroom-ui-') as folder:
        app = create_app(Settings(_env_file='.env' if os.getenv('LAB_CONTAINER_TESTS') == '1' else None,
                                  data_dir=Path(folder)))
        r = app.state.runtime
        sandbox_project = None
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=base) as client:
                p = (await client.post('/api/projects', json={'name':'One shared room'})).json()
                pid = p['id']
                (await client.post(f'/api/projects/{pid}/pause')).raise_for_status()
                a = r.agent(pid, 'Analyst', 'Inspect evidence', p['director'])
                r.message(pid, a['id'], 'Inspecting timing evidence.', kind='update')
                r.message(pid, a['id'], 'First timing sample collected.', purpose='progress')
                original = r.message(pid, 'human', 'Could duration explain the failures?', targets=[a['id']])
                r.store.patch(original['id'], exploration={'participants':[a['id']]}, exploration_id=original['id'])
                answer = r.message(pid, a['id'], 'We should compare equal durations.', reply_to=original['id'], delivery='inform')
                r.store.patch(answer['id'], exploration_id=original['id'])
                r.message(pid, 'human', 'Private information remains private.', channel=a['id'])
                r.message(pid, a['id'], 'Private diagnostic stays private.', channel=a['id'], kind='update')
                r.message(pid, a['id'], 'Comparing equal-duration samples.', purpose='progress')
                if os.getenv('LAB_CONTAINER_TESTS') == '1':
                    sandbox_project = pid
                    await r.tool(a['id'], 'command', {'command': 'sleep 30', 'timeout': 45}, uid())
                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                    page = await browser.new_page(viewport={'width':1440,'height':1000})
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    await page.goto(base)
                    await expect(page.locator('#messages')).to_contain_text(original['text'])
                    await expect(page.locator('#messages')).to_contain_text(answer['text'])
                    await expect(page.locator('#messages')).not_to_contain_text('Private information')
                    await expect(page.locator('[data-explore], #exploration-composer, .exploration-link')).to_have_count(0)
                    blocks = page.locator('#messages .working-notes')
                    await expect(blocks).to_have_count(1)
                    await expect(blocks.first.locator('.working-notes-content')).not_to_be_visible()
                    await expect(page.locator('#messages')).to_contain_text('First timing sample collected.')
                    await expect(page.locator('#messages')).to_contain_text('Comparing equal-duration samples.')
                    await blocks.first.locator('[data-working-notes]').click()
                    await expect(blocks.first.locator('.working-notes-content')).to_contain_text('Inspecting timing evidence.')
                    await expect(page.locator('#team [data-working-notes]')).to_have_count(0)
                    await expect(page.locator('#messages')).not_to_contain_text('Private diagnostic')
                    await page.locator('#toggle-working-notes').click()
                    await expect(blocks.last.locator('.working-notes-content')).to_be_visible()
                    await page.locator('#toggle-working-notes').click()
                    await expect(blocks.first.locator('.working-notes-content')).not_to_be_visible()
                    await page.locator(f'#messages [data-message-reply="{answer["id"]}"]').click()
                    await expect(page.locator('#reply-banner')).to_contain_text(answer['text'])
                    await expect(page.locator('#drawer')).not_to_be_visible()
                    await page.locator('#message').fill('Yes, compare them after the current run.')
                    await page.locator('#send').click()
                    await expect(page.locator('#messages')).to_contain_text('Yes, compare them after the current run.')
                    latest = r.store.conversation(pid)['messages'][-1]
                    assert latest['reply_to'] == answer['id'] and latest['targets'] == [a['id']]
                    assert latest['channel'] == 'room' and not latest.get('exploration_id')
                    card = page.locator(f'#team [data-agent-card="{a["id"]}"]')
                    await expect(card.locator('.agent-queued')).to_contain_text('3 messages queued')
                    await expect(card.locator('.agent-queued')).to_contain_text('awaiting resume')
                    r.intake(a['id'])
                    r.update_agent(a['id'], activity='Messages read')
                    await expect(card.locator('.agent-queued')).to_have_count(0)
                    if sandbox_project:
                        await expect(card.locator('.agent-background')).to_contain_text('1 command running')
                    await page.screenshot(path=str(artifact/'desktop.png'))
                    await page.set_viewport_size({'width':390,'height':844})
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    await page.screenshot(path=str(artifact/'mobile.png'))
                    assert not errors, errors
                    await browser.close()
                result = {'passed':True,'single_composer':True,'legacy_messages_visible':True,
                          'ordinary_replies':True,'private_boundaries':True,'queue_receipts':True,
                          'real_running_command':bool(sandbox_project),'one_working_notes_block_per_agent':True,'page_errors':errors}
                (artifact/'result.json').write_text(json.dumps(result, indent=2))
                print(json.dumps(result))
        finally:
            try:
                if sandbox_project:
                    await r.sandbox.remove(sandbox_project)
            finally:
                server.should_exit = True
                await task
                sock.close()


asyncio.run(main())
