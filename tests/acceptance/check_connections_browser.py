"""Real browser + controller onboarding, without paid generation or production data.

The deliberately nonfunctional key exercises credential storage only. This test
does not claim that a cloud account or model can generate a response.
"""

import asyncio
import json
import socket
import tempfile
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.config import Settings


async def main():
    artifact = Path('artifacts/connections-ui')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-connections-ui-') as folder:
        app = create_app(Settings(_env_file=None, data_dir=Path(folder), google_project='',
                                  GOOGLE_APPLICATION_CREDENTIALS=None))
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        errors, failures = [], []
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                try:
                    page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.on('response', lambda res: failures.append(f'{res.status} {res.url}') if res.status >= 400 else None)
                    origin = f'http://127.0.0.1:{sock.getsockname()[1]}'
                    await page.goto(origin)
                    await expect(page.locator('#connections-dialog')).to_be_visible()
                    await expect(page.locator('#connection-provider')).to_have_value('gemini_api')
                    await expect(page.locator('#connection-vertex-fields')).to_be_hidden()
                    await page.screenshot(path=str(artifact / 'first-launch.png'))
                    await page.select_option('#connection-provider', 'openai')
                    await expect(page.locator('#connection-model')).to_have_value('gpt-5.4-mini')
                    await page.fill('#connection-key', 'test-storage-only-not-a-real-key')
                    await page.click('#connection-save')
                    await expect(page.locator('#connection-result')).to_contain_text('Settings saved')
                    await expect(page.locator('#connection-key')).to_have_value('')
                    public = await (await page.request.get(origin + '/api/connections')).text()
                    assert 'test-storage-only-not-a-real-key' not in public
                    assert 'test-storage-only-not-a-real-key' not in await page.evaluate('JSON.stringify(localStorage)')
                    await page.reload()
                    await expect(page.locator('#connection')).to_have_text('Connected')
                    await expect(page.locator('#connections-dialog')).to_be_hidden()
                    await page.click('#open-connections')
                    await expect(page.locator('#connection-provider')).to_have_value('openai')
                    await expect(page.locator('#connection-key')).to_have_value('')
                    await page.select_option('#connection-provider', 'gemini')
                    await expect(page.locator('#connection-key-fields')).to_be_hidden()
                    await expect(page.locator('#connection-vertex-fields')).to_be_visible()
                    await page.locator('#connection-adc').set_input_files({
                        'name': 'adc.json', 'mimeType': 'application/json', 'buffer': json.dumps({
                            'type': 'authorized_user', 'quota_project_id': 'suggested-project',
                            'client_id': 'test-id', 'client_secret': 'test-secret', 'refresh_token': 'test-token'
                        }).encode()})
                    await expect(page.locator('#connection-project')).to_have_value('suggested-project')
                    await expect(page.locator('#connection-result')).to_contain_text('quota project may differ')
                    await page.click('#connection-save')
                    await expect(page.locator('#connection-result')).to_contain_text('Settings saved')
                    await page.select_option('#connection-provider', 'anthropic_vertex')
                    await expect(page.locator('#connection-key-fields')).to_be_hidden()
                    await expect(page.locator('#connection-vertex-fields')).to_be_visible()
                    await expect(page.locator('#connection-model')).to_have_value('claude-sonnet-5-5')
                    await expect(page.locator('#connection-saved')).to_contain_text('Connection settings found')
                    await page.fill('#connection-model', 'claude-opus-4-6')
                    await page.click('#connection-save')
                    await expect(page.locator('#connection-result')).to_contain_text('Settings saved')
                    saved = await (await page.request.get(origin + '/api/inference')).json()
                    assert saved['provider'] == 'anthropic_vertex' and saved['context_window_tokens'] == 1000000
                    await page.screenshot(path=str(artifact / 'claude-vertex.png'))
                    await page.select_option('#connection-provider', 'local')
                    await expect(page.locator('#connection-local-fields')).to_be_visible()
                    await expect(page.locator('#connection-vertex-fields')).to_be_hidden()
                    await page.select_option('#connection-provider', 'anthropic')
                    await expect(page.locator('#connection-model')).to_have_value('claude-sonnet-5-5')
                    await expect(page.locator('#connection-capabilities')).to_contain_text('Native media/search not yet enabled')
                    await page.set_viewport_size({'width': 390, 'height': 844})
                    await page.screenshot(path=str(artifact / 'mobile.png'))
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    await page.locator('#connections-dialog [data-close]').click()
                    assert not errors and not failures, {'errors': errors, 'failures': failures}
                    report = {'first_launch': True, 'save_without_generation': True, 'secret_not_returned': True,
                              'reload_without_wizard': True, 'adc_project_suggestion': True,
                              'claude_vertex_reuses_adc': True, 'vertex_1m_context': True,
                              'desktop_mobile': True, 'model_calls': 0}
                    (artifact / 'report.json').write_text(json.dumps(report, indent=2))
                    print(json.dumps(report))
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == '__main__':
    asyncio.run(main())
