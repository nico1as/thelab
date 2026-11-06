"""Real Chrome, controller, files and inventories. No inference or fabricated job results."""
import asyncio
import json
import socket
import tempfile
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab import files
from the_lab.api import create_app
from the_lab.config import Settings


async def main():
    with tempfile.TemporaryDirectory(prefix='thelab-inventory-ui-') as folder:
        app = create_app(Settings(_env_file=None, data_dir=Path(folder)))
        runtime = app.state.runtime
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                await asyncio.sleep(.05)
            project = runtime.project('Inventory UI check', '')
            pid, aid = project['id'], project['director']
            runtime.store.patch(pid, paused=True)
            root = runtime.workspace(pid)
            before = files.snapshot(root)
            (root / 'src').mkdir()
            for i in range(205):
                (root / f'src/module_{i:03}.py').write_text(f'value = {i}\n')
            env = root / 'custom_environment'
            env.mkdir()
            (env / 'pyvenv.cfg').write_text('home = /usr/bin\n')
            (env / 'library.py').write_text('dependency = True\n')
            diff = files.changes(before, files.snapshot(root))
            assert len(diff['created']) == 205
            compact = runtime.store.save_changes(pid, aid, diff)
            runtime.store.patch(aid, changes=compact)
            messages = []
            for label, receipt in [('Current', compact), ('Legacy format', diff)]:
                message = runtime.message(pid, aid, f'{label}: observed 205 created source files.',
                                          kind='result', dispatch=False)
                runtime.store.patch(message['id'], changes=receipt)
                messages.append(message)
            errors = []
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                try:
                    page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    await page.goto(base)
                    for message in messages:
                        row = page.locator(f'#messages [data-message-id="{message["id"]}"]')
                        await expect(row.locator('.result-footer')).to_contain_text('205 created')
                        await row.locator('[data-changes]').click()
                        await expect(page.locator('#drawer-content')).to_contain_text('1–200 of 205')
                        await expect(page.locator('#drawer-content [data-file]')).to_have_count(200)
                        await page.locator('#drawer-content [data-changes-offset="200"]').click()
                        await expect(page.locator('#drawer-content')).to_contain_text('201–205 of 205')
                        await expect(page.locator('#drawer-content [data-file]')).to_have_count(5)
                        async with page.expect_download() as download:
                            await page.locator('#drawer-content a[download]').click()
                        downloaded = await download.value
                        exported = json.loads(Path(await downloaded.path()).read_text())
                        assert exported['changes'] == diff
                        await page.locator('#drawer [data-close]').click()
                    await page.locator('#messages [data-changes]').first.click()
                    await page.locator('#drawer-content [data-file]').first.click()
                    await expect(page.locator('#file-workbench')).to_be_visible()
                    await expect(page.locator('#file-path')).to_contain_text('src/module_000.py')
                    assert not errors, errors
                    artifact = Path('artifacts/compact-inventory-ui')
                    artifact.mkdir(parents=True, exist_ok=True)
                    result = {'real_files_created': 205, 'environment_excluded': True,
                              'new_and_legacy_inventories': True, 'paged_inventory': True,
                              'exact_export': True, 'file_opened': True, 'page_errors': errors}
                    (artifact / 'result.json').write_text(json.dumps(result, indent=2))
                    print(json.dumps(result))
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == '__main__':
    asyncio.run(main())
