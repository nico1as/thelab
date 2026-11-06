"""Real browser + real storage on an isolated controller; no model generations required."""
import asyncio
import json

import httpx
from playwright.async_api import async_playwright, expect


async def main():
    async with httpx.AsyncClient(base_url='http://127.0.0.1:8002', timeout=20) as c:
        p = (await c.post('/api/projects', json={'name':'Discussion browser acceptance'})).json()
        base = '/api/projects/'+p['id']
        (await c.post(base+'/pause')).raise_for_status()
        root = (await c.post(base+'/messages', json={'text':'A shared hypothesis'})).json()
        reply = (await c.post(base+'/messages', json={'text':'An alternative to examine', 'reply_to':root['id']})).json()
        await c.post(base+'/messages', json={'text':'An unrelated discussion'})
        errors = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
                page = await browser.new_page(viewport={'width':1400,'height':950})
                page.on('pageerror', lambda e: errors.append(str(e)))
                await page.goto('http://127.0.0.1:8002')
                await page.locator(f'#messages [data-thread="{root["id"]}"]').click()
                await expect(page.locator('#drawer-content')).to_contain_text('An alternative to examine')
                await expect(page.locator('#drawer-content')).not_to_contain_text('An unrelated discussion')
                await page.locator(f'#drawer [data-message-reply="{reply["id"]}"]').click()
                await expect(page.locator('#reply-banner')).to_contain_text('An alternative to examine')
                await page.locator('#message').fill('Let us test this alternative')
                await page.locator('#send').click()
                await expect(page.locator('#messages')).to_contain_text('Let us test this alternative')
                messages = (await c.get(base+'/conversation', params={'thread':root['id']})).json()['messages']
                assert len(messages)==3 and messages[-1]['reply_to']==reply['id']
                await page.locator(f'#messages [data-thread="{root["id"]}"]').click()
                await c.post(base+'/messages', json={'text':'Live addition to the discussion', 'reply_to':root['id']})
                await expect(page.locator('#drawer-content')).to_contain_text('Live addition', timeout=15000)
                await page.screenshot(path='artifacts/discussion-desktop.png')
                await page.set_viewport_size({'width':390,'height':844})
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                await page.screenshot(path='artifacts/discussion-mobile.png')
                await browser.close()
                assert not errors, errors
                print(json.dumps({'nested_thread':True, 'human_reply':True, 'live_refresh':True, 'page_errors':errors}))
        finally:
            (await c.delete(base, params={'confirm':p['name']})).raise_for_status()


asyncio.run(main())
