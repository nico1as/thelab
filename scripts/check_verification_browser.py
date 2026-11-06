"""Real Chrome, SQLite and Docker; no model calls and no fabricated job outcomes."""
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
    with tempfile.TemporaryDirectory(prefix='thelab-check-ui-') as folder:
        app = create_app(Settings(data_dir=Path(folder)))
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
                p = (await client.post('/api/projects', json={'name': 'Verification UI'})).json()
                pid, aid = p['id'], p['director']
                (await client.post(f'/api/projects/{pid}/pause')).raise_for_status()
            (r.workspace(pid)/'target.py').write_text('value = 1\n')
            (r.workspace(pid)/'checks.py').write_text('from target import value\nassert value == 2\nprint("value=2 verified")\n')

            async def execute():
                j = await r.tool(aid, 'command', {'command': 'python -B checks.py', 'check': 'The value is 2',
                                                'check_paths': ['target.py', 'checks.py']}, uid())
                return await r.tool(aid, 'job', {'operation': 'wait', 'id': j['job_id']}, uid())

            assert (await execute())['exit_code'] != 0
            assert (await execute())['exit_code'] != 0
            errors = []
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: errors.append(str(e)))
                await page.goto(base)
                repeated = page.locator('#team .agent-recovery')
                await expect(repeated).to_contain_text('failed 2 times')
                await repeated.click()
                await expect(page.locator('#job-evidence')).to_contain_text('2 failed execution(s)')
                await expect(page.locator('#terminal')).to_contain_text('AssertionError')
                await expect(page.locator('#job-evidence [data-terminal]')).to_have_count(2)
                await page.locator('#drawer [data-close]').click()
                (r.workspace(pid)/'target.py').write_text('value = 2\n')
                passed = await execute()
                assert passed['exit_code'] == 0
                await r.tool(aid, 'yield_work', {'summary': 'The value assertion passed.'}, uid())
                await expect(repeated).to_have_count(0)
                receipt = page.locator(f'#messages [data-terminal="{passed["id"]}"]')
                await expect(receipt).to_contain_text('Declared check passed')
                await receipt.click()
                await expect(page.locator('#job-evidence')).to_contain_text('Declared check passed')
                await expect(page.locator('#job-evidence [data-file]')).to_have_count(2)
                await expect(page.locator('#terminal')).to_contain_text('value=2 verified')
                await page.locator('#drawer [data-close]').click()
                (r.workspace(pid)/'target.py').write_text('value = 3\n')
                await receipt.click()
                await expect(page.locator('#job-evidence')).to_contain_text('Files changed since check')
                artifact = Path('artifacts/verification-ui')
                artifact.mkdir(exist_ok=True)
                await page.screenshot(path=str(artifact/'stale-check.png'))
                await page.set_viewport_size({'width': 390, 'height': 844})
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not errors, errors
                result = {'real_commands': 3, 'repeat_failures_linked': True, 'full_logs_visible': True,
                          'receipt_linked_from_result': True, 'later_edit_detected': True,
                          'mobile_overflow': False, 'page_errors': errors}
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
