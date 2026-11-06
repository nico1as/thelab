"""Real Chrome and isolated controller/SQLite. No provider calls or production writes."""

import asyncio
import json
import socket
import tempfile
from pathlib import Path

import httpx
import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.channels import pair_channel
from the_lab.config import Settings
from the_lab.store import uid


async def main():
    artifact = Path('artifacts/discussions-memory-ui')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-discussions-ui-') as folder:
        app = create_app(Settings(_env_file=None, data_dir=Path(folder)))
        r = app.state.runtime
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=base) as client:
                p = (await client.post('/api/projects', json={'name':'Discussions & memory acceptance'})).json()
                pid = p['id']
                (await client.post(f'/api/projects/{pid}/pause')).raise_for_status()
                a = r.agent(pid, 'Analyst', 'Inspect the data', p['director'])
                b = r.agent(pid, 'Reviewer', 'Verify the evidence', p['director'])
                root = r.message(pid, p['director'], 'Which evidence supports the revised approach?', targets=[a['id'], b['id']])
                first = r.message(pid, a['id'], 'The held-out check supports it.', reply_to=root['id'], delivery='inform')
                r.message(pid, 'human', 'Keep the held-out split unchanged.', reply_to=first['id'], kind='decision', delivery='inform')
                await r.tool(a['id'], 'ask_human', {'question':'Should we test the revised approach?', 'options':['Yes','Wait'], 'blocking':False}, uid())
                private = r.message(pid, a['id'], 'Memoryneedle private exchange with Reviewer.\n' + 'Evidence line.\n'*1400 + 'TAIL-EVIDENCE',
                                    channel=pair_channel(a['id'], b['id']), delivery='inform')
                r.message(pid, 'human', 'Memoryneedle private human instruction.', channel=a['id'])
                public = r.message(pid, a['id'], 'Memoryneedle public result', delivery='inform')
                (r.workspace(pid)/'notes'/'evidence.md').write_text('Evidence sources:\nmessage:'+public['id']+'\nfile:STATE.md')
                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                    page = await browser.new_page(viewport={'width':1440,'height':1000})
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    await page.goto(base)
                    await page.locator('.toolbar [data-action="discussions"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Needs your input')
                    await page.locator('[data-discussion-filter="pending"]').click()
                    await expect(page.locator('.discussion-list')).to_contain_text('Awaiting 1 linked reply')
                    r.message(pid, b['id'], 'I confirm the held-out check.', reply_to=first['id'], delivery='inform')
                    await expect(page.locator('.discussion-list')).to_contain_text('No matching discussions.', timeout=10000)
                    await page.locator('[data-discussion-filter="open"]').click()
                    await page.locator(f'.discussion-title[data-thread="{root["id"]}"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Replies received · still open')
                    await expect(page.locator('#drawer-content')).to_contain_text('I confirm the held-out check.')
                    await page.locator('[data-discussion-state="resolved"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Closed by You')
                    await page.locator('[data-discussion-state="open"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Reopened by You')
                    await page.locator('#drawer [data-action="discussions"]').click()
                    await page.locator('[data-discussion-filter="decisions"]').click()
                    await expect(page.locator('.discussion-list')).to_contain_text('Decision ↗')
                    await page.screenshot(path=str(artifact/'discussions.png'))
                    await page.locator('#drawer [data-close]').click()
                    await page.locator('.toolbar [data-action="memory"]').click()
                    await page.locator('#memory-query').fill('Memoryneedle')
                    await page.locator('#memory-kind').select_option('message')
                    await page.locator('#memory-perspective').select_option(b['id'])
                    await page.locator('#memory-search button').click()
                    await expect(page.locator('.memory-results .memory-result')).to_have_count(2)
                    await expect(page.locator('.memory-results')).not_to_contain_text('private human instruction')
                    await expect(page.locator('.memory-results')).to_contain_text('Analyst ↔ Reviewer' if a['id'] < b['id'] else 'Reviewer ↔ Analyst')
                    await page.locator(f'[data-source="message:{private["id"]}"]').click()
                    await expect(page.locator('.memory-source')).not_to_contain_text('TAIL-EVIDENCE')
                    await page.locator('#drawer button', has_text='Next →').click()
                    await expect(page.locator('.memory-source')).to_contain_text('TAIL-EVIDENCE')
                    count = len(r.store.list('message', pid))
                    await page.locator(f'[data-ask-source="message:{private["id"]}"]').click()
                    await expect(page.locator('#message')).to_have_value(f'About message:{private["id"]}: what do you know, which evidence supports it, and what is still uncertain?')
                    assert len(r.store.list('message', pid)) == count  # Draft only; no implicit send.
                    await page.locator('#message').fill('Explain that evidence to me privately.')
                    await page.locator('#send').click()
                    await expect(page.locator('#messages')).to_contain_text('Explain that evidence to me privately.')
                    actual = next(m for m in reversed(r.store.list('message', pid)) if m['sender']=='human')
                    assert actual['channel'] == a['id'] and actual['targets'] == [a['id']]
                    assert actual['id'] not in {m['id'] for m in r.store.inbox(b['id'])}
                    await page.locator('.toolbar [data-action="memory"]').click()
                    await page.locator('#memory-query').fill('')
                    await page.locator('#memory-kind').select_option('note')
                    await page.locator('#memory-perspective').select_option('room')
                    await page.locator('#memory-search button').click()
                    await page.locator('[data-source="file:notes/evidence.md"]').click()
                    await expect(page.locator('.source-links [data-source]')).to_have_count(2)
                    await page.locator(f'.source-links [data-source="message:{public["id"]}"]').click()
                    await expect(page.locator('.memory-source')).to_contain_text('Memoryneedle public result')
                    await page.screenshot(path=str(artifact/'memory-source.png'))
                    await page.set_viewport_size({'width':390, 'height':844})
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    await page.screenshot(path=str(artifact/'mobile.png'))
                    assert not errors, errors
                    result = {'linked_replies_live':True, 'human_questions':True, 'explicit_close_reopen':True,
                              'decision_sources':True, 'memory_perspective_filter':True,
                              'long_source_pagination':True, 'source_links':True,
                              'draft_without_automatic_send':True, 'private_recipient_isolated':True,
                              'mobile_overflow':False, 'page_errors':errors, 'model_calls':0}
                    (artifact/'result.json').write_text(json.dumps(result, indent=2))
                    print(json.dumps(result))
                    await browser.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == '__main__':
    asyncio.run(main())
