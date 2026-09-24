"""Inspect real stored conversations in Chrome; no model calls or fabricated replies."""

import argparse
import asyncio
import json
from pathlib import Path

import httpx
from playwright.async_api import async_playwright, expect


async def main(pid):
    base = "http://127.0.0.1:8001"
    async with httpx.AsyncClient(base_url=base) as client:
        data = (await client.get("/api/projects/" + pid)).json()
    raw = [m for m in data["messages"] if m["channel"] == "room"]
    assert any(m["kind"] == "update" for m in raw), "Choose a project with real agent intentions"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]
        )
        page = await browser.new_page(viewport={"width": 1512, "height": 982})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(base)
        await page.locator(f'[data-project="{pid}"]').click()
        await expect(page.locator("#project-name")).to_have_text(data["project"]["name"])
        toggles = page.locator(".intention-toggle")
        await expect(toggles.first).to_be_visible()
        assert await page.locator('.intention-toggle[aria-expanded="true"]').count() == 0
        assert await page.locator(".intention-content:visible").count() == 0
        displayed = await page.locator("#messages > *").count()
        assert displayed < len(raw)
        # Existing spoken messages remain visible and intact, while intentions
        # share their message rather than occupying a separate full chat bubble.
        attached = page.locator(".message:not(.intent-only):has(.intention-toggle)").first
        await expect(attached.locator(".message-body > .message-text")).to_be_visible()
        toggle = attached.locator(".intention-toggle")
        key = await toggle.get_attribute("data-intention")
        await toggle.click()
        selected = page.locator(f'[data-intention="{key}"]')
        await expect(selected).to_have_attribute("aria-expanded", "true")
        await expect(page.locator(f"#intentions-{key}")).to_be_visible()
        await page.evaluate("refresh()")  # Actual API refresh, as with live SSE updates.
        await expect(selected).to_have_attribute("aria-expanded", "true")
        await selected.focus()
        await page.keyboard.press("Enter")
        await expect(selected).to_have_attribute("aria-expanded", "false")
        compact = page.locator(".compact-result .message-body > .message-text").first
        assert await compact.evaluate("e => getComputedStyle(e).fontStyle") == "italic"
        assert await compact.evaluate("e => parseFloat(getComputedStyle(e).fontSize)") < 13
        folder = Path("artifacts")
        folder.mkdir(exist_ok=True)
        await page.screenshot(path=str(folder / "intentions-collapsed.png"))
        await page.locator("#toggle-intentions").click()
        assert await page.locator('.intention-toggle[aria-expanded="false"]').count() == 0
        await page.reload()
        await expect(page.locator("#project-name")).to_have_text(data["project"]["name"])
        await expect(page.locator("#toggle-intentions")).to_have_attribute("aria-pressed", "true")
        assert await page.locator('.intention-toggle[aria-expanded="false"]').count() == 0
        await page.screenshot(path=str(folder / "intentions-expanded.png"))
        await page.locator("#toggle-intentions").click()
        assert await page.locator('.intention-toggle[aria-expanded="true"]').count() == 0
        await page.set_viewport_size({"width": 390, "height": 844})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.screenshot(path=str(folder / "intentions-mobile.png"))
        assert not errors, errors
        print(
            json.dumps(
                {
                    "raw_messages": len(raw),
                    "displayed_rows": displayed,
                    "folded_groups": await toggles.count(),
                    "individual_toggle": True,
                    "survives_refresh": True,
                    "global_preference_saved": True,
                    "keyboard": True,
                    "small_italic_results": True,
                    "mobile_overflow": False,
                    "page_errors": errors,
                }
            )
        )
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("project_id")
    asyncio.run(main(parser.parse_args().project_id))
