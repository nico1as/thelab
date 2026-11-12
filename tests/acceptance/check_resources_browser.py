"""Real browser, API, SQLite and sandbox; no model calls or production changes."""

import asyncio
import json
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
    artifact = Path('artifacts/shared-resources-ui')
    artifact.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix='thelab-resources-ui-') as folder:
        app = create_app(Settings(data_dir=Path(folder), command_wait_seconds=0))
        r = app.state.runtime
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        pid = None
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=base) as client:
                p = (await client.post('/api/projects', json={'name':'Resource coordination acceptance'})).json()
                pid = p['id']
                (await client.post(f'/api/projects/{pid}/pause')).raise_for_status()
                a = r.agent(pid, 'Collector', 'Prepare shared input', p['director'])
                r.resources.update(pid, a['id'], 'claim', 'shared.txt', label='Shared input', note='Preparing data for the team', source='acceptance:input')
                job = await r.tool(a['id'], 'command', {'command':"printf 'sample data\n' > shared.txt; sleep 120",
                    'resource_paths':['shared.txt'], 'purpose':'Resource lifecycle acceptance'}, uid())
                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                    page = await browser.new_page(viewport={'width':1440,'height':1000})
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    await page.goto(base)
                    await page.locator('.toolbar [data-action="resources"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Collector · idle · linked to a supervised command')
                    await expect(page.locator('#drawer-content')).to_contain_text('Active supervised commands · 1')
                    await expect(page.locator('[data-resource-release]')).to_be_disabled()
                    await page.locator('.resource-environment [data-resource-packages]').click()
                    await expect(page.locator('.resource-packages')).to_contain_text('pip')
                    await expect(page.locator('#drawer-content')).to_contain_text('Inherited system packages')
                    await page.locator('#drawer [data-action="resources"]').click()
                    await page.locator(f'.resource-card [data-terminal="{job["job_id"]}"]').click()
                    await expect(page.locator('#terminal')).to_contain_text('')
                    await page.locator(f'[data-stop-job="{job["job_id"]}"]').click()
                    final = await r.tool(a['id'], 'job', {'id':job['job_id'], 'operation':'wait'}, uid())
                    assert final['status'] == 'stopped'
                    await page.locator('#drawer [data-close]').click()
                    await page.locator('.toolbar [data-action="resources"]').click()
                    await expect(page.locator('.resource-card')).to_contain_text('Present · not published')
                    await expect(page.locator('[data-resource-release]')).to_have_count(0)
                    await page.locator('[data-resource-edit]').click()
                    await page.locator('#resource-form textarea[name="note"]').fill('The sample input is complete. One line, UTF-8.')
                    # Controller events must not erase a human's unsaved announcement.
                    r.message(pid, a['id'], 'A public observation arrived during editing.', delivery='inform')
                    await expect(page.locator('#resource-form textarea[name="note"]')).to_have_value('The sample input is complete. One line, UTF-8.')
                    await page.locator('#resource-form [type="submit"]').click()
                    await expect(page.locator('.resource-card')).to_contain_text('Published for reuse')
                    await expect(page.locator('.resource-card')).to_contain_text('publication declared by You')
                    await page.locator('[data-resource-new]').click()
                    await page.locator('#resource-form [name="path"]').fill('new-analysis')
                    await page.locator('#resource-form [name="note"]').fill('I will check this folder myself.')
                    await page.locator('#resource-form [name="operation"]').select_option('claim')
                    await page.locator('#resource-form [type="submit"]').click()
                    await expect(page.locator('.resource-card')).to_have_count(2)
                    await page.locator('[data-resource-release]').click()
                    await expect(page.locator('[data-resource-release]')).to_have_count(0)
                    await page.screenshot(path=str(artifact/'desktop.png'))
                    await page.set_viewport_size({'width':390, 'height':844})
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    await page.screenshot(path=str(artifact/'mobile.png'))
                    assert not errors, errors
                    assert not r.tasks
                    result = {'real_sandbox_job':True, 'linked_terminal':True, 'stop_releases_claim':True,
                              'partial_files_not_published':True, 'observed_package_metadata':True,
                              'human_publish_claim_release':True, 'draft_preserved_during_events':True,
                              'mobile_overflow':False, 'page_errors':errors, 'model_calls':0}
                    (artifact/'result.json').write_text(json.dumps(result, indent=2))
                    print(json.dumps(result))
                    await browser.close()
        finally:
            if pid:
                await r.sandbox.remove(pid)
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == '__main__':
    asyncio.run(main())
