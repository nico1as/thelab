"""Real browser/model-picker acceptance on an isolated server (8002 by default).
Tests cloud connection only if --check-cloud is supplied; no agent work is started.
"""
import argparse
import asyncio
import json
from pathlib import Path

import httpx
from playwright.async_api import async_playwright, expect


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:8002')
    parser.add_argument('--check-cloud', action='store_true')
    args = parser.parse_args()
    async with httpx.AsyncClient(base_url=args.url, timeout=30) as client:
        original = (await client.get('/api/inference')).json()
        project = (await client.post('/api/projects', json={'name': 'Model picker acceptance'})).json()
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
            page = await browser.new_page(viewport={'width': 1450, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            try:
                await page.goto(args.url)
                await expect(page.locator('#model-label')).to_contain_text(original['model'])
                await page.locator('#model-label').click()
                await expect(page.locator('#model-dialog')).to_be_visible()
                await page.locator('#quick-model').select_option('gemini-2.5-pro')
                await page.locator('#quick-thinking').select_option('high')
                await page.locator('#quick-model-apply').click()
                await expect(page.locator('#model-label')).to_contain_text('Gemini 2.5 Pro', timeout=15000)
                await expect(page.locator('#model-label')).to_contain_text('High')
                current = (await client.get('/api/inference')).json()
                assert current['thinking_level'] == 'high' and current['google_location'] == 'europe-west4'
                await page.locator('#model-label').click()
                # Inspect Qwen capability without loading GPU weights in this browser check.
                await page.evaluate("document.querySelector('#quick-model option[value=qwen3-coder]').disabled = false")
                await page.locator('#quick-model').select_option('qwen3-coder')
                await expect(page.locator('#quick-thinking')).to_be_disabled()
                await expect(page.locator('#quick-thinking')).to_have_value('off')
                await page.locator('#quick-model').select_option('gemini-3.7-flash')
                await page.locator('#quick-thinking').select_option('medium')
                await page.locator('#quick-model-apply').click()
                await expect(page.locator('#model-label')).to_contain_text('Gemini 3.7 Flash', timeout=15000)
                await expect(page.locator('#model-label')).to_contain_text('Medium')
                await page.locator('#model-label').click()
                await page.locator('[data-action=advanced-models]').click()
                await expect(page.locator('.inference-settings')).to_have_attribute('open', '')
                if args.check_cloud:
                    await page.locator('#inference-check').click()
                    await expect(page.locator('#inference-result')).to_contain_text('Real response received', timeout=120000)
                await page.locator('#model-preset').select_option('custom')
                await page.locator('#inference-form [name=model]').fill('gemini-future-model')
                assert (await client.get('/api/inference')).json()['model'] == 'gemini-3.7-flash'
                await page.locator('#settings-dialog [data-close]').click()
                await page.locator('#model-label').click()
                Path('artifacts').mkdir(exist_ok=True)
                await page.screenshot(path='artifacts/model-picker-desktop.png')
                await page.set_viewport_size({'width': 390, 'height': 844})
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                await page.screenshot(path='artifacts/model-picker-mobile.png')
                assert not errors, errors
                print(json.dumps({'page_errors': errors, 'cloud_presets': True, 'thinking_persisted': True, 'qwen_non_thinking': True, 'custom_id': True,
                                  'test_does_not_switch': args.check_cloud, 'mobile_overflow': False}))
            finally:
                await browser.close()
                (await client.put('/api/inference', json=original)).raise_for_status()
                (await client.delete('/api/projects/'+project['id'], params={'confirm': project['name']})).raise_for_status()


asyncio.run(main())
