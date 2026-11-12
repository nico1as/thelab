"""Real browser/API/storage acceptance for Markdown and a discussion-first forum."""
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

REPORT = r"""### Comparatif

| Catégorie | Résultat | Comparaison | Rang |
|---|---|---|:---:|
| **Petites & Moyennes instances** | **Optimal** :<br>• $A1$ : perte $22.0\%$, résidu $4185\text{ mm}$<br>• $A3$ : 3 plaques | **Top 1 – Top 3** | **1er – 3ème** |
| **Instances denses** | $A5$ : 4 plaques, $-91.4\%$ de perte | Finalistes | **Top 5** |
| **Très grandes instances** | $A13$ : 13 plaques | $3\text{s}$ à $5\text{s}$ | **Top 6 – Top 8** |

$$V(I) = 0.1 \times V_3(I) + 0.9 \times V_{60}(I)$$

- First check
- Second check

```python
price = "$30"
literal = "**not bold** <br> $x$"
```

Inline code: `$x$ <br>`; budget $30 and $50.
"""


async def main():
    with tempfile.TemporaryDirectory(prefix='thelab-forum-') as folder:
        app = create_app(Settings(data_dir=Path(folder)))
        r = app.state.runtime
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=base) as client:
                p = (await client.post('/api/projects', json={'name': 'Forum rendering'})).json()
                pid, director = p['id'], p['director']
                (await client.post(f'/api/projects/{pid}/pause')).raise_for_status()
                peer = (await client.post(f'/api/projects/{pid}/agents', json={
                    'name': 'Validator', 'task': 'Validate the interface'})).json()['id']
                report = r.message(pid, director, REPORT, kind='result', dispatch=False)
                finding = r.message(pid, peer, 'Confirmed interface v2; evidence in checks.json.', dispatch=False)
                for n in range(35):
                    r.publish_communication(r.store.get(peer if n % 2 else director), {
                        'channel': 'room', 'natural_speech': f'Routine inspection {n}',
                        'strategy': f'Inspect source {n} before editing',
                        'share': [{'text': f'Routine inspection {n}', 'notify': []}],
                    })
                # Human-facing speech is part of the timeline, not a latest-20 card cache.
                # Model intake still excludes routine progress independently.
                data = (await client.get(f'/api/projects/{pid}?channel=room')).json()
                assert {report['id'], finding['id']} <= {m['id'] for m in data['messages']}
                assert len([m for m in data['messages'] if m.get('purpose') == 'progress']) == 70
                assert not any(m.get('purpose') == 'progress' for m in
                               r.store.chat_messages(pid, channel='room', for_context=True))

            errors, external = [], []
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.on('request', lambda request: external.append(request.url) if not request.url.startswith(base) else None)
                await page.goto(base)
                await expect(page.locator('#project-name')).to_have_text('Forum rendering')
                body = page.locator(f'#messages [data-message-id="{report["id"]}"]')
                await expect(body.locator('table tbody tr')).to_have_count(3)
                await expect(body.locator('table th')).to_have_count(4)
                await expect(body.locator('table td br')).to_have_count(2)
                assert await body.locator('.katex').count() >= 8
                await expect(body.locator('.katex-display')).to_have_count(1)
                await expect(body.locator('.katex-error')).to_have_count(0)
                await expect(body.locator('pre code')).to_contain_text('**not bold** <br> $x$')
                await expect(body.locator('code .katex')).to_have_count(0)
                await expect(body).to_contain_text('budget $30 and $50.')
                await expect(page.locator('#messages')).to_contain_text('Routine inspection 0')
                await expect(page.locator('#messages')).to_contain_text('Routine inspection 34')
                await expect(page.locator('#messages .working-notes')).to_have_count(35)
                await expect(page.locator('#team .working-notes')).to_have_count(0)
                await expect(page.locator(f'#team [data-agent-card="{peer}"] .agent-current')).to_contain_text('Current activity')
                await expect(page.locator(f'#messages [data-message-id="{finding["id"]}"]')).to_contain_text('Confirmed interface v2')
                await expect(page.locator('#team .working-note')).to_have_count(0)
                last_group = await page.locator(f'[data-notes-agent="{peer}"]').last.get_attribute('data-progress-start')
                group = page.locator(f'[data-progress-start="{last_group}"]')
                toggle = group.locator('.working-notes-toggle')
                await toggle.click()
                await expect(toggle).to_have_attribute('aria-expanded', 'true')
                await expect(group.locator('.working-notes-content')).to_contain_text('Inspect source 33 before editing')
                await page.evaluate('refresh()')
                await expect(toggle).to_have_attribute('aria-expanded', 'true')
                r.publish_communication(r.store.get(peer), {
                    'channel': 'room', 'natural_speech': 'New live progress',
                    'strategy': 'Inspect one more source', 'share': [],
                })
                await expect(page.locator('#messages')).to_contain_text('New live progress')
                await expect(toggle).to_have_attribute('aria-expanded', 'true')
                await toggle.focus()
                await page.keyboard.press('Enter')
                await expect(toggle).to_have_attribute('aria-expanded', 'false')

                # Sanitized Markdown cannot create executable markup or app control buttons.
                safe = await page.evaluate(r'''() => {
                    const div = document.createElement('div');
                    div.innerHTML = markdown('<img src=x onerror="window.BAD=1"><script>window.BAD=1</script>' +
                        '<button data-action="delete-project">Delete</button><a href="javascript:alert(1)">bad</a>' +
                        '<span style="position:fixed;inset:0" onclick="window.BAD=1">text</span>' +
                        '\n$\\href{javascript:alert(1)}{click}$');
                    return {unsafe: div.querySelectorAll('script,img,button,[onclick],[onerror],[href^="javascript:"]').length,
                        rawStyle: div.querySelectorAll('span[style*="fixed"]').length};
                }''')
                assert safe == {'unsafe': 0, 'rawStyle': 0}, safe
                artifact = Path('artifacts/forum-ui')
                artifact.mkdir(exist_ok=True)
                await page.screenshot(path=str(artifact/'desktop.png'))
                await page.locator('#toggle-working-notes').click()
                assert await page.locator('.working-notes-toggle[aria-expanded="false"]').count() == 0
                await page.reload()
                await expect(page.locator('#toggle-working-notes')).to_have_attribute('aria-pressed', 'true')
                await page.locator('#toggle-working-notes').click()
                await page.set_viewport_size({'width': 390, 'height': 844})
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert await body.locator('.table-scroll').evaluate('el => el.scrollWidth > el.clientWidth')
                # Working notes stay in the chat on mobile, not duplicated in a team drawer.
                await page.locator('button.compact-team').click()
                await expect(page.locator('#drawer [data-working-notes]')).to_have_count(0)
                await page.locator('#drawer [data-close]').click()
                mobile_toggle = group.locator('[data-working-notes]')
                await mobile_toggle.click()
                await expect(mobile_toggle).to_have_attribute('aria-expanded', 'true')
                r.publish_communication(r.store.get(peer), {
                    'channel': 'room', 'natural_speech': 'Mobile live progress',
                })
                await expect(page.locator('#messages')).to_contain_text('Mobile live progress')
                await expect(mobile_toggle).to_have_attribute('aria-expanded', 'true')
                await page.screenshot(path=str(artifact/'mobile.png'))
                # Human-facing answers remain visible in a private conversation.
                r.publish_communication(r.store.get(peer), {
                    'channel': peer, 'natural_speech': 'Your file is in src/checker.py',
                    'strategy': 'Answer your private question', 'share': [],
                })
                await page.set_viewport_size({'width': 1440, 'height': 1000})
                await page.locator(f'#team [data-agent="{peer}"]').click()
                await expect(page.locator('#messages')).to_contain_text('Your file is in src/checker.py')
                await expect(page.locator('.conversation #agent-progress')).to_have_count(0)
                await expect(page.locator('#team')).not_to_contain_text('Your file is in src/checker.py')
                assert not errors and not external, (errors, external)
                result = {'tables_math_code': True, 'sanitized': True, 'consecutive_progress_grouping': True,
                          'latest_progress_visible': True,
                          'speech_survives_more_than_20_updates': True, 'live_expansion_preserved': True,
                          'private_answers_visible': True, 'mobile_overflow': False,
                          'external_requests': external, 'page_errors': errors}
                (artifact/'result.json').write_text(json.dumps(result, indent=2))
                print(json.dumps(result))
                await browser.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == '__main__':
    asyncio.run(main())
