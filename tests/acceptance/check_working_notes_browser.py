"""Real browser/API/Docker acceptance; message fixtures exercise legacy presentation, no inference."""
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
from the_lab.store import uid


async def main():
    artifact = Path('artifacts/dialogue-emphasis-ui')
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='thelab-working-notes-ui-') as folder:
        host = Settings()
        app = create_app(Settings(_env_file=None, data_dir=Path(folder), command_wait_seconds=.1,
                                  docker_host=host.docker_host, sandbox_image=host.sandbox_image,
                                  userns=host.userns, selinux=host.selinux))
        runtime = app.state.runtime
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        pid = None
        try:
            while not server.started:
                await asyncio.sleep(.05)
            project = runtime.project('Team conversation', '')
            pid = project['id']
            runtime.store.patch(pid, paused=True)
            builder = runtime.agent(pid, 'Builder', 'Implement the module', project['director'])
            reviewer = runtime.agent(pid, 'Reviewer', 'Review the behavior', project['director'])
            aid = builder['id']
            root = runtime.workspace(pid)
            before = files.snapshot(root)
            (root / 'answer.py').write_text('value = 42\n')
            changes = runtime.store.save_changes(pid, aid, files.changes(before, files.snapshot(root)))
            first_progress = runtime.message(pid, aid, 'Inspecting the input contract.', purpose='progress', dispatch=False)
            runtime.message(pid, aid, 'Input contract checked; preparing the interface.', purpose='progress', dispatch=False)
            runtime.message(pid, reviewer['id'], 'I suggest keeping the API small.', dispatch=False)
            runtime.message(pid, aid, 'Checking the public interface next.', kind='update', dispatch=False)
            runtime.message(pid, reviewer['id'], 'Reading the module.', purpose='progress', dispatch=False)
            runtime.message(pid, aid, 'The interface is ready for review.', dispatch=False)
            result = runtime.message(pid, aid, 'The module is in answer.py.', kind='result', dispatch=False)
            runtime.store.patch(result['id'], changes=changes)
            runtime.message(pid, 'human', 'Where is the file?', targets=[aid], channel=aid, dispatch=False)
            runtime.message(pid, aid, 'Locating the module.', channel=aid, kind='update', dispatch=False)
            runtime.message(pid, aid, 'Your file is answer.py.', channel=aid, purpose='progress', dispatch=False)
            # Native execution pipeline, actual Docker command and an intentional nonzero exit.
            key = uid()
            runtime.store.patch(aid, pending=[{'key': key, 'name': 'command', 'args': {
                'command': 'python -u -c "import time,sys; print(\'Browser acceptance command running\', flush=True); time.sleep(8); sys.exit(7)"',
                'communication': {'channel': 'room', 'natural_speech': 'Running a command to inspect its outcome.'},
            }}])
            await runtime.execute_pending(aid)
            job = runtime.store.get(key)['result']
            assert job['status'] in {'starting', 'running'}
            errors = []
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                try:
                    page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    await page.goto(f'http://127.0.0.1:{sock.getsockname()[1]}')
                    await expect(page.locator('#messages .working-notes')).to_have_count(4)
                    await expect(page.locator('#messages .working-notes-content:visible')).to_have_count(0)
                    await expect(page.locator('#messages')).not_to_contain_text('Inspecting the input contract.')
                    await expect(page.locator('#messages')).to_contain_text('Input contract checked; preparing the interface.')
                    await expect(page.locator('#messages')).to_contain_text('Reading the module.')
                    await expect(page.locator('#messages')).to_contain_text('I suggest keeping the API small.')
                    await expect(page.locator('#messages')).to_contain_text('The module is in answer.py.')
                    await expect(page.locator('#messages .result-footer')).to_contain_text('1 created')
                    await expect(page.locator('#messages')).not_to_contain_text('Shared information')
                    await expect(page.locator('#messages .kind-result .message-label')).to_have_text('Summary')
                    chat = page.locator('#messages .conversation-message').filter(has_text='I suggest keeping the API small.')
                    await expect(chat.locator('.message-label')).to_have_text('Chat')
                    surfaces = await page.evaluate('''() => {
                        const style = selector => {
                            const s = getComputedStyle(document.querySelector(selector));
                            return {background: s.backgroundColor, border: s.borderLeftColor};
                        };
                        return {chat: style('.conversation-message:not(.human) > .message-body'),
                            summary: style('.kind-result > .message-body'),
                            progress: style('.working-notes > .message-body')};
                    }''')
                    assert len({v['background'] for v in surfaces.values()}) == 3
                    assert len({v['border'] for v in surfaces.values()}) == 3
                    await expect(page.locator('#messages .working-notes > .message-body > .message-meta .message-label')).to_have_text(['Progress'] * 4)
                    await expect(page.locator('#work-status')).to_contain_text('1 command running')
                    await page.screenshot(path=str(artifact / 'chat-folded.png'))
                    notes = page.locator(f'#messages [data-progress-start="{first_progress["id"]}"]')
                    await notes.locator('[data-working-notes]').click()
                    await expect(notes).to_contain_text('Inspecting the input contract.')
                    await expect(notes).not_to_contain_text('Checking the public interface next.')
                    await page.evaluate('refresh()')
                    await expect(notes.locator('[data-working-notes]')).to_have_attribute('aria-expanded', 'true')
                    await page.locator('#toggle-working-notes').click()
                    await expect(page.locator('#messages .working-notes-content:visible')).to_have_count(2)
                    action = page.locator(f'#messages [data-action-call="{key}"]')
                    await expect(action).to_contain_text('Action')
                    await expect(action).to_contain_text('Observed by the harness')
                    await expect(action).to_contain_text('Failed · exit 7', timeout=15000)
                    await expect(action).not_to_contain_text('passed')
                    await action.locator('[data-terminal]').click()
                    await expect(page.locator('#terminal')).to_contain_text('Browser acceptance command running')
                    await page.locator('#drawer [data-close]').click()
                    await page.screenshot(path=str(artifact / 'chat-expanded.png'))
                    await page.locator('#toggle-working-notes').click()
                    await page.locator(f'#team [data-agent="{aid}"]').click()
                    await expect(page.locator('#messages')).to_contain_text('Where is the file?')
                    await expect(page.locator('#messages')).to_contain_text('Your file is answer.py.')
                    await expect(page.locator('#messages')).not_to_contain_text('I suggest keeping the API small.')
                    await expect(page.locator('#messages .working-notes')).to_have_count(1)
                    await expect(page.locator('#messages')).not_to_contain_text('Shared information')
                    await expect(page.locator('#messages .kind-result')).to_have_count(0)
                    await page.locator('.toolbar [data-action="activity"]').click()
                    await page.locator(f'#drawer [data-terminal="{job["job_id"]}"]').first.click()
                    await expect(page.locator('#terminal')).to_contain_text('Browser acceptance command running')
                    await page.locator('#drawer [data-close]').click()
                    await page.set_viewport_size({'width': 390, 'height': 844})
                    assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    assert not errors, errors
                    report = {'consecutive_progress_grouping': True, 'latest_progress_visible': True,
                              'conversations_visible': True,
                              'private_answer_visible': True, 'progress_and_summary_labels': True,
                              'distinct_conversation_summary_progress_surfaces': surfaces,
                              'observed_action_real_failure': True,
                              'evidence_footer_preserved': True, 'fold_survives_refresh': True,
                              'real_command_busy_and_output': True, 'mobile_overflow': False,
                              'page_errors': errors}
                    (artifact / 'result.json').write_text(json.dumps(report, indent=2))
                    print(json.dumps(report))
                finally:
                    await browser.close()
        finally:
            try:
                if pid:
                    await runtime.sandbox.remove(pid)
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 15)
                sock.close()


if __name__ == '__main__':
    asyncio.run(main())
