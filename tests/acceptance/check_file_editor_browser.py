"""Real editor acceptance: local controller/files + Chrome, no inference or network mocks."""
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


async def main():
    artifacts = Path('artifacts/file-editor-ui')
    artifacts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-editor-') as folder:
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
            async with httpx.AsyncClient(base_url=base) as client:
                project = (await client.post('/api/projects', json={'name': 'File workbench'})).json()
                (await client.post(f'/api/projects/{project["id"]}/pause')).raise_for_status()
                root = runtime.workspace(project['id'])
                source = 'def score(value):\n    return value * 2\n'
                (root / 'score.py').write_text(source)
                (root / 'README.md').write_text('# Results\n\n| Run | Score |\n| --- | --- |\n| baseline | 42 |\n\n<script>window.badMarkdown = true</script>\n')
                (root / 'metrics.json').write_text('{"score": 42}\n')
                errors, failed_assets = [], []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                    page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
                    await page.add_init_script(f"localStorage.setItem('lab-project', {json.dumps(project['id'])})")
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.on('console', lambda msg: errors.append((msg.text, msg.location)) if msg.type == 'error' and '409' not in msg.text and not msg.location.get('url', '').endswith('/favicon.ico') else None)
                    page.on('response', lambda resp: failed_assets.append(resp.url) if resp.status >= 400 and resp.status != 409 else None)
                    await page.goto(base)
                    async def open_file(path):
                        await page.locator(f'#projects [data-explorer-file="{path}"]').click()
                        await expect(page.locator('#file-path')).to_have_text(path)
                    await open_file('score.py')
                    await expect(page.locator('#file-workbench')).to_be_visible()
                    assert not await page.locator('#drawer').evaluate('(d) => d.open')
                    await expect(page.locator('#file-editor .ace_keyword').first).to_be_visible()
                    assert await page.locator('.ace_scroller').evaluate('(el) => getComputedStyle(el).position') == 'absolute'
                    assert await page.evaluate("fileWorkbench.editor.session.getMode().$id") == 'ace/mode/python'
                    # Real keyboard input; select-all belongs to the editor, never the page.
                    await page.evaluate('fileWorkbench.editor.focus(); fileWorkbench.editor.selectAll()')
                    draft = source + '\n# Human draft\n'
                    await page.keyboard.insert_text(draft)
                    await expect(page.locator('#file-save-state')).to_have_text('Unsaved changes')
                    await page.screenshot(path=str(artifacts / 'python.png'))
                    await open_file('README.md')
                    await expect(page.locator('#file-preview h1')).to_have_text('Results')
                    await expect(page.locator('#file-preview table')).to_be_visible()
                    assert not await page.evaluate('Boolean(window.badMarkdown)')
                    await page.locator('[data-file-tab][data-tab-path="score.py"]').click()
                    assert await page.evaluate('fileWorkbench.editor.getValue()') == draft
                    # SSE refreshes must leave the editor, cursor and draft alone.
                    await page.evaluate('refresh()')
                    assert await page.evaluate('fileWorkbench.editor.getValue()') == draft
                    await page.evaluate('fileWorkbench.editor.focus()')
                    async with page.expect_response(lambda r: r.request.method == 'PUT' and r.url.endswith('/file')):
                        await page.keyboard.press('Control+s')
                    await expect(page.locator('#file-save-state')).to_have_text('Saved')
                    assert (root / 'score.py').read_text() == draft
                    await page.locator('[data-editor-action=search]').click()
                    await expect(page.locator('.ace_search')).to_be_visible()
                    await page.keyboard.press('Escape')
                    # Concurrent agent write: human save must fail, preserving both versions.
                    await page.evaluate("fileWorkbench.editor.setValue('human = True\\n')")
                    (root / 'score.py').write_text('agent = True\n')
                    await page.locator('#file-save').click()
                    await expect(page.locator('#file-save-state')).to_contain_text('Your draft is preserved')
                    assert (root / 'score.py').read_text() == 'agent = True\n'
                    assert await page.evaluate('fileWorkbench.editor.getValue()') == 'human = True\n'
                    page.once('dialog', lambda d: d.dismiss())
                    await page.locator('[data-editor-action=reload]').click()
                    assert await page.evaluate('fileWorkbench.editor.getValue()') == 'human = True\n'
                    page.once('dialog', lambda d: d.accept())
                    await page.locator('[data-editor-action=reload]').click()
                    await expect(page.locator('#file-save-state')).to_have_text('Saved')
                    assert await page.evaluate('fileWorkbench.editor.getValue()') == 'agent = True\n'
                    # Reopening an unedited tab refreshes changes made by an agent.
                    await open_file('metrics.json')
                    (root / 'score.py').write_text('agent = 2\n')
                    await open_file('score.py')
                    await page.wait_for_function("() => fileWorkbench.editor.getValue() === 'agent = 2\\n'")
                    # Source/preview share one Markdown draft.
                    await open_file('README.md')
                    await page.locator('#file-source').click()
                    await expect(page.locator('#file-editor')).to_be_visible()
                    await page.evaluate("fileWorkbench.editor.setValue('# Improved results\\n\\n**Draft preview**\\n')")
                    await page.locator('#file-rendered').click()
                    await expect(page.locator('#file-preview h1')).to_have_text('Improved results')
                    await page.screenshot(path=str(artifacts / 'markdown.png'))
                    page.once('dialog', lambda d: d.dismiss())
                    await page.locator('.file-tab.active [data-file-close]').click()
                    await expect(page.locator('#file-path')).to_have_text('README.md')
                    # Navigating to an agent private chat preserves the draft.
                    await page.locator('.workbench-header [data-workbench="close"]').click()
                    await page.locator(f'#team [data-agent="{project["director"]}"]').click()
                    await expect(page.locator('#file-workbench')).not_to_be_visible()
                    await expect(page.locator('#message')).to_be_visible()
                    await open_file('README.md')
                    await expect(page.locator('#file-preview h1')).to_have_text('Improved results')
                    page.once('dialog', lambda d: d.accept())
                    await page.locator('.file-tab.active [data-file-close]').click()
                    await expect(page.locator('#file-path')).to_have_text('metrics.json')
                    # Syntax modes load under the real CSP from our server.
                    for path, mode in [('metrics.json', 'json'), ('README.md', 'markdown')]:
                        await open_file(path)
                        await page.wait_for_function('(mode) => fileWorkbench.active.session.getMode().$id === "ace/mode/" + mode', arg=mode)
                    await page.set_viewport_size({'width': 390, 'height': 844})
                    await page.locator('.workbench-header [data-workbench="close"]').click()
                    await page.locator('.toolbar [data-action=files]').click()
                    await page.locator('#drawer [data-explorer-file="score.py"]').click()
                    await expect(page.locator('#file-editor')).to_be_visible()
                    assert not await page.locator('#drawer').evaluate('(d) => d.open')
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    await page.screenshot(path=str(artifacts / 'mobile.png'))
                    # Closing every session, then reopening, must leave a functional editor.
                    while await page.locator('[data-file-close]').count():
                        await page.locator('[data-file-close]').last.click()
                    await expect(page.locator('#file-workbench')).not_to_be_visible()
                    await page.locator('.toolbar [data-action=files]').click()
                    await page.locator('#drawer [data-explorer-file="score.py"]').click()
                    await expect(page.locator('#file-editor')).to_be_visible()
                    assert await page.evaluate('fileWorkbench.editor.getValue()') == 'agent = 2\n'
                    assert not errors, (errors, failed_assets)
                    assert not failed_assets, failed_assets
                    assert not runtime.tasks
                    (artifacts / 'result.json').write_text(json.dumps({'syntax': True, 'tabs': True, 'draft_preservation': True, 'markdown_preview': True, 'safe_html': True, 'save_shortcut': True, 'search': True, 'concurrent_write_protection': True, 'reload': True, 'close_and_reopen': True, 'private_chat_navigation': True, 'mobile': True, 'page_errors': errors, 'failed_assets': failed_assets, 'model_calls': 0}, indent=2))
                    await browser.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == '__main__':
    asyncio.run(main())
