"""Real browser and isolated controller; no generation or production changes."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
from playwright.async_api import async_playwright, expect


async def main():
    with tempfile.TemporaryDirectory(prefix='lab-memory-ui-') as root:
        log = Path(root, 'server.log').open('w')
        proc = subprocess.Popen([sys.executable, '-m', 'the_lab', '--port', '8003'],
                                env={**os.environ, 'LAB_DATA_DIR':root}, stdout=log, stderr=log)
        try:
            async with httpx.AsyncClient(base_url='http://127.0.0.1:8003', timeout=10) as c:
                for _ in range(100):
                    try:
                        if (await c.get('/api/health')).is_success:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(.1)
                p = (await c.post('/api/projects', json={'name':'Memory inspection'})).json()
                (await c.post('/api/projects/'+p['id']+'/pause')).raise_for_status()
                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                    page = await browser.new_page(viewport={'width':1400,'height':950})
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    await page.goto('http://127.0.0.1:8003')
                    await page.locator('.toolbar [data-action="memory"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Agents’ working memory')
                    await page.locator('#drawer-content details summary').click()
                    await page.locator(f'[data-source="working:{p["director"]}"]').click()
                    await expect(page.locator('#drawer-content')).to_contain_text('Visible to you and Director')
                    await page.locator('#drawer-content [data-action="memory"]').click()
                    await page.locator('#drawer-content [data-file="notes/procedures.md"]').click()
                    await expect(page.locator('#file-preview')).to_contain_text('Working procedures')
                    await page.locator('[data-editor-action=chat]').click()
                    await page.locator('.toolbar [data-action="memory"]').click()
                    await page.screenshot(path='artifacts/memory-desktop.png')
                    await page.set_viewport_size({'width':390,'height':844})
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    await page.screenshot(path='artifacts/memory-mobile.png')
                    # The actual form fields use tokens, with no obsolete required character field.
                    assert await page.locator('input[name="local_context_tokens"]').count() == 1
                    assert await page.locator('input[name="context_window_tokens"]').count() == 1
                    assert await page.locator('input[name="local_context_chars"]').count() == 0
                    await browser.close()
                    assert not errors, errors
                    print(json.dumps({'working_history':True, 'procedures':True, 'mobile':True, 'page_errors':errors}))
        finally:
            proc.terminate()
            try:
                await asyncio.wait_for(asyncio.to_thread(proc.wait), 15)
            except asyncio.TimeoutError:
                proc.kill()
                await asyncio.to_thread(proc.wait)
            log.close()


if __name__ == '__main__':
    asyncio.run(main())
