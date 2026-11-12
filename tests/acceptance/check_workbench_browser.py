"""Real browser/API acceptance for chat deliverables, graph and file editing.

Uses temporary projects and real HTML/PNG/WAV/WebM/Python files. Messages are
seeded UI fixtures, not generated model responses. No model requests or host
command approvals are sent; no production project is read or changed.
"""

import argparse
import asyncio
import base64
import json
import socket
import subprocess
import tempfile
import wave
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.config import Settings


async def main(shared_preview=False):
    artifact = Path('artifacts/workbench-shared-preview-ui' if shared_preview else 'artifacts/workbench-ui')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-deliverables-ui-') as folder:
        host = Settings()
        preview_port = 0
        if shared_preview:
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 0))
                preview_port = probe.getsockname()[1]
        app = create_app(Settings(_env_file=None, data_dir=Path(folder),
                                  docker_host=host.docker_host, sandbox_image=host.sandbox_image,
                                  userns=host.userns, selinux=host.selinux, preview_port=preview_port))
        runtime = app.state.runtime
        project = runtime.project('Motion design review', '')
        pid, director = project['id'], project['director']
        runtime.store.patch(pid, paused=True)
        child = runtime.agent(pid, 'Designer', 'Present an animation for review', director)
        root = runtime.workspace(pid)
        png = base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
        )
        (root / 'pixel.png').write_bytes(png)
        (root / 'motion.css').write_text(
            'body{margin:0;display:grid;place-content:center;min-height:280px;'
            'font:18px system-ui;background:#152238;color:#fff;text-align:center}'
            '.orbit{width:75px;height:75px;margin:auto;border:7px solid #f1b56a;'
            'border-left-color:transparent;border-radius:50%;animation:spin 3s linear infinite}'
            '@keyframes spin{to{transform:rotate(360deg)}}'
        )
        (root / 'motion.js').write_text(
            "window.renderIdentity=crypto.randomUUID();document.body.dataset.script='loaded';"
            "document.querySelector('button').onclick=()=>document.querySelector('h1').textContent='Approved';"
        )
        (root / 'index.html').write_text(
            '<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="motion.css">'
            '<div class="orbit"></div><h1>Orbital motion</h1><button>Approve this direction</button>'
            '<img src="pixel.png" width="1" height="1"><script src="motion.js"></script>'
        )
        (root / 'hello.py').write_text('def answer():\n    return 42\n')
        (root / 'README.md').write_text('# Motion design\n\nReview the result in the chat.\n')
        with wave.open(str(root / 'sound.wav'), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(8000)
            audio.writeframes(b'\0\0' * 8000 * 30)
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=64x64:r=5',
                        '-t', '1', '-an', '-c:v', 'libvpx-vp9', str(root / 'clip.webm')], check=True, timeout=30)
        assets = {}
        for filename in ['index.html', 'pixel.png', 'hello.py', 'sound.wav', 'clip.webm']:
            assets[filename] = await runtime.assets.publish(pid, child['id'], filename)
        runtime.message(pid, 'human', 'Create an orbital motion design and show me the result here.', dispatch=False)
        reply = runtime.message(pid, child['id'],
                                'Here is the motion design. Does this direction work for you?\n\n'
                                '```python\ndef preview():\n    return "<script>window.unsafe = true</script>"\n```',
                                attachments=[item['id'] for item in assets.values()], dispatch=False)
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        errors, failures = [], []
        browser = None
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome',
                    args=['--no-sandbox', '--autoplay-policy=no-user-gesture-required'])
                page = await browser.new_page(viewport={'width': 1500, 'height': 1000})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.on('response', lambda res: failures.append(f'{res.status} {res.url}') if res.status >= 400 else None)
                origin = f'http://127.0.0.1:{sock.getsockname()[1]}'
                await page.goto(origin)
                await expect(page.locator('#project-name')).to_have_text('Motion design review')
                # This fixture deliberately has no cloud credentials.
                if await page.locator('#connections-dialog').is_visible():
                    await page.locator('#connections-dialog [data-close]').click()
                await expect(page.locator('[data-workbench="terminal"], [data-file-run]')).to_have_count(0)
                html_card = page.locator(f'#messages [data-asset-id="{assets["index.html"]["id"]}"]')
                await html_card.scroll_into_view_if_needed()
                iframe = html_card.locator('iframe')
                frame = html_card.frame_locator('iframe')
                await expect(frame.locator('h1')).to_have_text('Orbital motion')
                await expect(frame.locator('body')).to_have_attribute('data-script', 'loaded')
                assert await frame.locator('body').evaluate('el => getComputedStyle(el).backgroundColor') == 'rgb(21, 34, 56)'
                await frame.locator('button').click()
                await expect(frame.locator('h1')).to_have_text('Approved')
                assert await iframe.get_attribute('sandbox') == 'allow-scripts'
                assert await frame.locator('body').evaluate('''() => {
                    try { return !!parent.document.body; } catch { return false; }
                }''') is False
                controller_access = await frame.locator('body').evaluate('''async (_, origin) => {
                    try { await fetch(origin + '/api/health'); return true; } catch { return false; }
                }''', origin)
                assert controller_access is False
                await page.evaluate('''() => {
                    window.savedFrame = document.querySelector('#messages iframe');
                    window.savedAudio = document.querySelector('#messages audio');
                    savedAudio.currentTime = 2; return savedAudio.play();
                }''')
                runtime.message(pid, director, 'The animation is ready for your review.', dispatch=False)
                runtime.store.event(pid, 'message.created', runtime.store.get(reply['id']))
                await page.evaluate('refresh()')
                await expect(page.locator('#messages')).to_contain_text('The animation is ready for your review.')
                assert await page.evaluate('savedFrame === document.querySelector("#messages iframe")')
                assert await page.evaluate('savedAudio === document.querySelector("#messages audio") && !savedAudio.paused && savedAudio.currentTime >= 2')
                await expect(frame.locator('h1')).to_have_text('Approved')
                await page.evaluate('savedAudio.pause()')
                (root / 'index.html').write_text('<h1>Changed after publication</h1>')
                (root / 'motion.js').write_text('document.body.textContent="Changed script"')
                (root / 'motion.css').write_text('body{background:red}')
                await html_card.locator('[data-asset-retry]').first.click()
                await expect(frame.locator('h1')).to_have_text('Orbital motion')
                await expect(frame.locator('body')).to_have_attribute('data-script', 'loaded')
                assert await frame.locator('body').evaluate('el => getComputedStyle(el).backgroundColor') == 'rgb(21, 34, 56)'
                await html_card.locator('[data-asset-source]').click()
                await expect(html_card.locator('.asset-source code')).to_contain_text('<h1>Orbital motion</h1>')
                await expect(html_card.locator('.asset-source .ace_tag').first).to_be_attached()
                await html_card.locator('[data-asset-source]').click()
                await expect(page.locator('#messages .asset-view-image img')).to_be_attached()
                await expect(page.locator('#messages .asset-view-code .ace_keyword').first).to_be_attached()
                assert await page.evaluate('window.unsafe === undefined')
                assert await page.locator('#messages video').evaluate('el => el.readyState >= 1')
                assert await page.locator('#messages .asset-view-image img').evaluate('el => el.naturalWidth') == 1
                await page.locator(f'[data-message-id="{reply["id"]}"]').evaluate('el => el.scrollIntoView({block: "start"})')
                await page.screenshot(path=str(artifact / 'inline-motion-desktop.png'))
                await page.locator('.toolbar [data-workbench="history"]').click()
                await expect(page.locator('.history-graph-node')).not_to_have_count(0)
                await page.locator('.history-graph-node').first.click()
                await expect(page.locator('#history-detail')).to_contain_text('Original record')
                await page.screenshot(path=str(artifact / 'history-desktop.png'))
                await page.locator('[data-history-mode="timeline"]').click()
                await expect(page.locator('.history-timeline li')).not_to_have_count(0)
                await page.locator('.workbench-header [data-workbench="close"]').click()
                await page.locator(f'#team [data-agent-model="{child["id"]}"]').click()
                original_director = runtime.agent_inference(director)
                await page.locator('#quick-thinking').select_option('low')
                await page.locator('#quick-model-apply').click()
                await expect(page.locator('#model-dialog')).not_to_be_visible()
                assert runtime.agent_inference(child['id'])['thinking_level'] == 'low'
                assert runtime.agent_inference(director) == original_director
                await page.keyboard.press('Control+p')
                await page.locator('#quick-open-query').fill('hello.py')
                await page.locator('[data-quick-file="hello.py"]').click()
                await expect(page.locator('#file-workbench')).to_be_visible()
                await page.evaluate('fileWorkbench.editor.setValue("print(42)\\n")')
                await page.locator('#file-save').click()
                await expect(page.locator('#file-save-state')).to_have_text('Saved')
                assert (root / 'hello.py').read_text() == 'print(42)\n'
                await page.locator('.workbench-header [data-workbench="close"]').click()
                await page.locator(f'#team [data-agent="{child["id"]}"]').click()
                await page.locator('#attachment-input').set_input_files({'name': 'reference.png', 'mimeType': 'image/png', 'buffer': png})
                await expect(page.locator('.attachment-draft')).to_contain_text('ready')
                await page.locator('#message').fill('Private caption with a shared reference.')
                await page.locator('#send').click()
                await expect(page.locator('#messages')).to_contain_text('Private caption with a shared reference.')
                await expect(page.locator('#messages .asset-card img')).to_have_count(1)
                await page.locator('#back-room').click()
                await html_card.scroll_into_view_if_needed()
                await page.set_viewport_size({'width': 390, 'height': 844})
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'Mobile chat overflow'
                await html_card.scroll_into_view_if_needed()
                await page.screenshot(path=str(artifact / 'inline-motion-mobile.png'))
                assert not errors, errors
                assert not failures, failures
                report = dict(browser_errors=errors, http_errors=failures, inline_motion_html=True,
                              bundled_css_js_image=True, immutable_html_snapshot=True,
                              inline_image_audio_video=True, syntax_highlighted_code=True,
                              preserved_iframe_and_audio_on_refresh=True, preview_isolation=True,
                              private_attachment=True, history_graph=True, responsive=True,
                              per_agent_model_change=True, file_edit_save=True,
                              removed_run_test_ui=True, model_calls=0, temporary_project=True)
                (artifact / 'result.json').write_text(json.dumps(report, indent=2))
                print(json.dumps(report))
        finally:
            print(json.dumps({'page_errors': errors, 'http_errors': failures}), flush=True)
            if browser:
                await browser.close()
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shared-preview', action='store_true', help='Test Docker-style preview origins')
    asyncio.run(main(parser.parse_args().shared_preview))
