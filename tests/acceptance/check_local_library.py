"""Real browser, isolated controller and installed GPU model. No production project input.

Requires the Gemma preset with its projector. Uses temporary hard links on the
same filesystem to avoid duplicating weights. No model download or cloud call.
"""

import asyncio
import json
import os
import shutil
import socket
import tempfile
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.assets import history_parts
from the_lab.config import Settings
from the_lab.local_model import LocalModel, chat_history


async def main():
    output = Path('artifacts/local-model-audit').resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = Path('data/local-inference').resolve()
    installed = json.loads((source / 'installed.json').read_text())
    gemma = next(m for m in installed['models'] if m['id'] == 'gemma4-31b')
    with tempfile.TemporaryDirectory(prefix='library-', dir=output) as tmp:
        data = Path(tmp)
        root = data / 'local-inference'
        root.mkdir()
        engine_source = Path(installed['engine']['binary']).parent
        shutil.copytree(engine_source, root / 'engine', copy_function=os.link)
        engine = {**installed['engine'], 'binary': str(root / 'engine/llama-server')}
        copied = dict(gemma)
        for field, item in [('weights', copied), ('projector', copied['projector'].copy())]:
            destination = root / 'models' / Path(item['path']).name
            destination.parent.mkdir(exist_ok=True)
            os.link(item['path'], destination)
            if field == 'weights':
                copied['path'] = str(destination)
            else:
                copied['projector'] = {**item, 'path': str(destination)}
        (root / 'installed.json').write_text(json.dumps({'engine':engine, 'models':[copied]}))
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            model_port = probe.getsockname()[1]
        app = create_app(Settings(_env_file=None, data_dir=data, google_project='', local_server_port=model_port))
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        errors = []
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                try:
                    page = await browser.new_page(viewport={'width':1440, 'height':1000})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    await page.goto(f'http://127.0.0.1:{sock.getsockname()[1]}')
                    await expect(page.locator('#connections-dialog')).to_be_visible()
                    await page.select_option('#connection-provider', 'local')
                    await page.click('#connection-local-library')
                    await expect(page.locator('#local-library-dialog')).to_be_visible()
                    await expect(page.locator('#library-engine')).to_have_value('managed')
                    card = page.locator('.local-model-card').filter(has=page.get_by_text('Gemma 4 31B · Q4', exact=True))
                    await expect(card).to_contain_text('Installed')
                    await page.screenshot(path=str(output / 'library-desktop.png'))
                    await card.get_by_role('button', name='Load & select').click()
                    await expect(page.locator('#local-library-dialog')).to_be_hidden(timeout=180000)
                    await expect(page.locator('#connection-vision')).to_be_checked()
                    await expect(page.locator('#connection-model')).to_have_value('gemma4-31b')
                    await page.click('#connection-save')
                    await expect(page.locator('#connection-result')).to_contain_text('Settings saved', timeout=60000)
                    runtime = app.state.runtime
                    assert runtime.s.local_vision and runtime.s.local_base_url == runtime.local_server.base_url
                    # Actual attachment -> provider projection -> local GPU inference.
                    project = runtime.project('Local vision acceptance', '')
                    upload = data / 'diagnostic.png'
                    upload.write_bytes((output / 'vision-test.png').read_bytes())
                    asset = runtime.assets.commit(project['id'], upload, 'diagnostic.png')
                    history = history_parts(runtime, [{'project_id':project['id'], 'attachments':[asset['id']]}], runtime.s)
                    history[0]['parts'].insert(0, {'text':'Describe the colored shapes and their relative positions in one sentence.'})
                    provider = LocalModel(runtime.s)
                    try:
                        usage = await provider.context_usage(history, 'Image diagnostic only')
                        assert '8192-token allowance' in usage.counting
                        result = await provider.request(chat_history(history, runtime.s), limit=256)
                        answer = result['choices'][0]['message']['content']
                        assert all(word in answer.lower() for word in ['blue','square','red','circle']), answer
                    finally:
                        await provider.close()
                    await page.click('#connection-local-library')
                    await page.select_option('#library-engine', 'lmstudio')
                    await expect(page.locator('#library-lmstudio')).to_be_visible()
                    await page.set_viewport_size({'width':390,'height':844})
                    await page.screenshot(path=str(output / 'library-mobile.png'))
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    assert not errors, errors
                    report = {'ui_load_and_select':True, 'model':'gemma4-31b', 'vision':answer,
                              'context_usage':usage.public(), 'browser_errors':errors,
                              'lmstudio_setup_screen':True, 'lmstudio_live_test':False}
                    (output / 'library-report.json').write_text(json.dumps(report, indent=2))
                    print(json.dumps(report), flush=True)
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == '__main__':
    asyncio.run(main())
