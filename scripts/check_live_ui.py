"""Inspect real live results, then ask the director an actual direct question."""

import asyncio
import json
from pathlib import Path

import httpx
from playwright.async_api import async_playwright, expect


async def main():
    pid = json.loads(Path("artifacts/live-project.json").read_text())["id"]
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8001", timeout=30) as c:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]
            )
            page = await browser.new_page(viewport={"width": 1512, "height": 982})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto("http://127.0.0.1:8001")
            await page.locator('[data-project="' + pid + '"]').click()
            await expect(page.locator("#messages")).to_contain_text("normalize.py")
            await page.locator("[data-action=archives]").click()
            await page.screenshot(path="artifacts/live-room.png")
            await page.locator("[data-action=activity]").click()
            await page.locator("[data-terminal]").first.click()
            await expect(page.locator("#terminal")).to_contain_text("3 passed")
            await page.screenshot(path="artifacts/live-terminal.png")
            await page.locator("#drawer [data-close]").click()
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.locator("[data-action=team]").click()
            d = (await c.get("/api/projects/" + pid)).json()
            aid = d["project"]["director"]
            await page.locator('#drawer [data-agent="' + aid + '"]').click()
            await expect(page.locator("#drawer")).not_to_be_visible()
            await expect(page.locator("#room-title")).to_have_text("Avec Directeur")
            await page.locator("#message").fill(
                "Où as-tu mis normalize.py ? Réponds brièvement avec son emplacement, sans modifier de fichier."
            )
            await page.locator("#send").click()
            await expect(page.locator(".message:not(.human) .message-text")).to_contain_text(
                "normalize.py", timeout=90000
            )
            await page.screenshot(path="artifacts/live-direct-mobile.png")
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors, errors
            print(
                json.dumps(
                    {
                        "real_terminal_visible": True,
                        "mobile_team_access": True,
                        "direct_agent_answer": True,
                        "page_errors": errors,
                    }
                )
            )
            await browser.close()


asyncio.run(main())
