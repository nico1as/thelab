"""Real browser + container resource controls. No model calls or production data."""

import asyncio
import json
import socket
import tempfile
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.config import Settings
from the_lab.store import uid


async def main():
    artifact = Path('artifacts/sandbox-compute-ui')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-compute-ui-') as folder:
        app = create_app(Settings(data_dir=Path(folder)))
        r = app.state.runtime
        r.closing = True
        project = r.project('Sandbox compute acceptance', '')
        pid = project['id']
        r.store.patch(pid, paused=True)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                page = await browser.new_page(viewport={'width':1440, 'height':1000})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                await page.goto(base)
                await page.locator('#budget-label').click()
                await expect(page.locator('#sandbox-save')).to_be_enabled()
                await page.locator('#sandbox-cpus').fill('1')
                await page.locator('#sandbox-memory').fill('0.5')
                await page.locator('#sandbox-save').click()
                await expect(page.locator('#sandbox-result')).to_contain_text('Applied.')
                assert r.sandbox.resource_status(pid)['effective']['memory_mb'] == 512
                jid = uid()
                await r.sandbox.start(pid, r.workspace(pid), jid, 'sleep 60', timeout=90)
                await page.locator('#sandbox-cpus').fill('2')
                await page.locator('#sandbox-memory').fill('1')
                await page.locator('#sandbox-save').click()
                await expect(page.locator('#sandbox-result')).to_contain_text('Applied.')
                assert (await r.sandbox.inspect(pid, jid))['status'] == 'running'
                await page.locator('#sandbox-memory').fill('0.5')
                await page.locator('#sandbox-save').click()
                await expect(page.locator('#sandbox-result')).to_contain_text('Commands are running')
                assert r.sandbox.resource_status(pid)['effective']['memory_mb'] == 1024
                await page.screenshot(path=str(artifact/'desktop.png'))
                await page.set_viewport_size({'width':390, 'height':844})
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                await page.screenshot(path=str(artifact/'mobile.png'))
                assert not errors, errors
                report = {'live_resize': True, 'busy_reduction_rejected': True,
                          'shared_project_limits': True, 'page_errors': errors, 'model_calls': 0}
                (artifact/'result.json').write_text(json.dumps(report, indent=2))
                print(json.dumps(report))
                await browser.close()
        finally:
            await r.sandbox.remove(pid)
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()
            await r.close()


if __name__ == '__main__':
    asyncio.run(main())
