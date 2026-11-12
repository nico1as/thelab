"""Exercise the real UI/API/SQLite lifecycle with inference paused; no provider calls."""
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
from the_lab.store import uid


async def main():
    artifact = Path("artifacts/agent-lifecycle-ui")
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thelab-lifecycle-ui-") as folder:
        app = create_app(Settings(_env_file=None, data_dir=Path(folder)))
        r = app.state.runtime
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=base) as client:
                response = await client.post("/api/projects", json={"name": "Agent lifecycle acceptance"})
                response.raise_for_status()
                p = response.json()
                (await client.post(f"/api/projects/{p['id']}/pause")).raise_for_status()
                spawned = await r.tool(p["director"], "spawn_agent", {"name": "Eval", "task": "Validate the report"}, uid())
                child = r.store.get(spawned["agent_id"])
                nested = await r.tool(child["id"], "spawn_agent", {"name": "Checker", "task": "Check the evaluation"}, uid())
                grandchild = r.store.get(nested["agent_id"])
                await r.tool(p["director"], "spawn_agent", {"name": "Builder", "task": "Build the report"}, uid())
                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
                    page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    await page.goto(base)
                    card = page.locator(f'#team [data-agent-card="{child["id"]}"]')
                    child_node = page.locator(f'#team [data-team-node="{child["id"]}"]')
                    nested_card = page.locator(f'#team [data-agent-card="{grandchild["id"]}"]')
                    await expect(page.locator('#team > .team-tree > .team-node')).to_have_count(1)
                    await expect(page.locator(f'#team [data-team-node="{p["director"]}"] > .team-children > .team-node')).to_have_count(2)
                    await expect(child_node.locator(f':scope > .team-children > [data-team-node="{grandchild["id"]}"]')).to_have_count(1)
                    await expect(nested_card).to_contain_text("parent: Eval")
                    await page.screenshot(path=str(artifact / "hierarchy-desktop.png"))
                    branch = child_node.locator(':scope > [data-team-branch]')
                    await branch.click()
                    await expect(branch).to_be_focused()
                    await expect(nested_card).not_to_be_visible()
                    r.message(p["id"], "system", "The hierarchy is preserved during live updates.", kind="control", dispatch=False)
                    await expect(page.locator("#messages")).to_contain_text("hierarchy is preserved")
                    await expect(branch).to_have_attribute("aria-expanded", "false")
                    await branch.click()
                    await expect(nested_card).to_be_visible()
                    await card.locator('[data-agent-action="sleep"]').click()
                    await expect(page.locator('#team [data-action="sleepers"]')).to_contain_text("Sleeping agents · 2")
                    await expect(card).to_have_count(0)
                    await page.locator('#team [data-action="sleepers"]').click()
                    await expect(card).to_contain_text("Memory preserved")
                    await expect(nested_card).to_contain_text("Sleeping")
                    await expect(child_node.locator(f':scope > .team-children > [data-team-node="{grandchild["id"]}"]')).to_have_count(1)
                    page.once("dialog", lambda dialog: dialog.accept("You own the HTML dashboard."))
                    await card.locator('[data-agent-action="wake"]').click()
                    await expect(card).to_contain_text("Last wake · You")
                    assert r.store.inbox(child["id"])[-1]["text"] == "You own the HTML dashboard."
                    assert r.store.get(grandchild["id"])["status"] == "sleeping"
                    assert r.store.get(p["id"])["paused"] and not r.tasks
                    await card.locator('[data-agent-action="sleep"]').click()
                    await expect(card).to_contain_text("Sleeping")
                    await card.locator("[data-agent]").click()
                    await expect(page.locator("#routing-hint")).to_contain_text("wakes them for this request")
                    await page.screenshot(path=str(artifact / "desktop.png"))
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.locator('.toolbar [data-action="team"]').click()
                    await expect(page.locator(f'#drawer [data-team-node="{child["id"]}"] > .team-children > [data-team-node="{grandchild["id"]}"]')).to_be_visible()
                    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    await page.screenshot(path=str(artifact / "mobile.png"))
                    await page.locator('#drawer [data-close]').click()
                    await page.set_viewport_size({"width": 1440, "height": 1000})
                    await card.locator('[data-agent-action="archive"]').click()
                    await expect(page.locator('#team [data-action="archives"]')).to_be_visible()
                    await page.locator('#team [data-action="archives"]').click()
                    await expect(card).to_contain_text("Archived")
                    assert r.store.get(child["id"])["status"] == "closed"
                    assert not errors, errors
                    (artifact / "result.json").write_text(json.dumps({
                        "sleep_group": True, "explicit_wake_instruction": True,
                        "global_pause_preserved": True, "private_wake_hint": True,
                        "archive": True, "mobile_overflow": False,
                        "real_nested_spawn": True, "nested_tree_and_siblings": True,
                        "fold_preserved_on_live_updates": True, "mobile_team_tree": True,
                        "page_errors": errors, "model_calls": 0,
                    }, indent=2))
                    await browser.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == "__main__":
    asyncio.run(main())
