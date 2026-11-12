"""Real browser + API + file tools. All projects paused; no model responses simulated."""
import asyncio
import json
import re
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
    artifact = Path("artifacts/workspace-explorer-ui")
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thelab-explorer-ui-") as folder:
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
                p = (await client.post("/api/projects", json={"name": "Research workspace"})).json()
                other = (await client.post("/api/projects", json={"name": "Other project"})).json()
                for project in (p, other):
                    (await client.post(f"/api/projects/{project['id']}/pause")).raise_for_status()
                a = r.agent(p["id"], "Builder", "Build dashboard", p["director"])
                nested = r.agent(p["id"], "Checker", "Review", a["id"])
                await r.tool(a["id"], "write_file", {"path": "src/main.py", "content": "value = 1\n"}, uid())
                await r.tool(p["director"], "edit_file", {"path": "src/main.py", "old": "1", "new": "2"}, uid())
                await r.tool(a["id"], "write_file", {"path": "src/components/chart.js", "content": "export const score = 42;\n"}, uid())
                await r.tool(nested["id"], "write_file", {"path": "reports/metrics.json", "content": '{"score": 42}\n'}, uid())
                await r.tool(other["director"], "write_file", {"path": "src/main.py", "content": "other_project = True\n"}, uid())
                root = r.workspace(p["id"])
                (root / "empty").mkdir()
                (root / "data").mkdir()
                (root / "sample.bin").write_bytes(b"\x00\xffbinary")
                for i in range(205):
                    (root / "data" / f"sample-{i:03}.csv").write_text("x,y\n1,2\n")
                r.resources.update(p["id"], a["id"], "claim", "src/components", note="Working on chart")
                r.message(p["id"], a["id"], "Chart work is announced.", delivery="inform")
                errors = []
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
                    page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                    await page.add_init_script(f"localStorage.setItem('lab-project', {json.dumps(p['id'])})")
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.goto(base)
                    src = page.locator(f'#projects [data-explorer-project="{p["id"]}"][data-explorer-dir="src"]')
                    await expect(src).to_be_visible()
                    await expect(page.locator('#projects [data-explorer-file="src/main.py"]')).to_have_count(0)
                    await src.click()
                    main_file = page.locator(f'#projects [data-explorer-project="{p["id"]}"][data-explorer-file="src/main.py"]')
                    await expect(main_file).to_have_attribute("title", re.compile("Recorded creator: Builder"))
                    await expect(main_file.locator(".file-author")).to_contain_text("D")
                    components = page.locator('#projects [data-explorer-dir="src/components"]')
                    await expect(components.locator(".file-busy")).to_be_visible()
                    await components.click()
                    await expect(page.locator('#projects [data-explorer-file="src/components/chart.js"]')).to_be_visible()
                    await main_file.click()
                    await expect(page.locator(".file-provenance")).to_contain_text("Last recorded edit: Director")
                    await page.evaluate("text => fileWorkbench.editor.setValue(text, -1)", "value = 3\n# human draft\n")
                    await r.tool(a["id"], "write_file", {"path": "src/new.py", "content": "pass\n"}, uid())
                    await expect(page.locator('#projects [data-explorer-file="src/new.py"]')).to_have_count(1)
                    assert await page.evaluate("fileWorkbench.editor.getValue()") == "value = 3\n# human draft\n"
                    async with page.expect_response(lambda response: response.request.method == "PUT" and response.url.endswith("/file")):
                        await page.locator('#file-save').click()
                    await expect(page.locator("#toast")).to_contain_text("File saved")
                    assert (root / "src/main.py").read_text() == "value = 3\n# human draft\n"
                    await page.locator('[data-editor-action=chat]').click()
                    await expect(main_file.locator(".file-author")).to_contain_text("Y")
                    await page.locator('#projects [data-explorer-dir="data"]').click()
                    await expect(page.locator('#projects [data-explorer-more="data"]')).to_contain_text("200 / 205")
                    await page.locator('#projects [data-explorer-more="data"]').click()
                    await expect(page.locator('#projects [data-explorer-file^="data/"]')).to_have_count(205)
                    await page.locator('#projects [data-explorer-dir="data"]').click()
                    await page.locator('#projects [data-explorer-dir="empty"]').click()
                    await expect(page.locator("#projects")).to_contain_text("Empty folder")
                    await expect(page.locator("#team .agent-last-share")).to_have_count(0)
                    await page.screenshot(path=str(artifact / "desktop.png"))
                    # Browse a nonselected project, then open/edit its file in the correct workspace.
                    await page.locator(f'[data-project-tree="{other["id"]}"]').click()
                    await page.locator(f'#projects [data-explorer-project="{other["id"]}"][data-explorer-dir="src"]').click()
                    await page.locator(f'#projects [data-explorer-project="{other["id"]}"][data-explorer-file="src/main.py"]').click()
                    await page.wait_for_function("() => fileWorkbench.editor.getValue() === 'other_project = True\\n'")
                    await page.evaluate("text => fileWorkbench.editor.setValue(text, -1)", "other_project = 2\n")
                    async with page.expect_response(lambda response: response.request.method == "PUT" and response.url.endswith("/file")):
                        await page.locator('#file-save').click()
                    await expect(page.locator("#toast")).to_contain_text("File saved")
                    await page.locator('[data-editor-action=chat]').click()
                    assert (root / "src/main.py").read_text() == "value = 3\n# human draft\n"
                    assert (r.workspace(other["id"]) / "src/main.py").read_text() == "other_project = 2\n"
                    await page.locator(f'#projects [data-project="{p["id"]}"]').click()
                    await page.locator('#projects [data-explorer-file="sample.bin"]').click()
                    await expect(page.locator("#file-binary")).to_contain_text("Binary file")
                    await expect(page.locator("#file-editor")).not_to_be_visible()
                    await page.locator('[data-editor-action=chat]').click()
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.locator('.toolbar [data-action="files"]').click()
                    await expect(page.locator('#drawer [data-explorer-file="src/components/chart.js"]')).to_be_visible()
                    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    await page.screenshot(path=str(artifact / "mobile.png"))
                    assert not errors, errors
                    assert not r.tasks
                    (artifact / "result.json").write_text(json.dumps({
                        "lazy_tree": True, "empty_folders": True, "pagination": True,
                        "recorded_authors": True, "announced_work": True,
                        "draft_survives_events": True, "cross_project_save": True,
                        "binary_not_editable": True, "last_team_message_removed": True,
                        "mobile_overflow": False, "page_errors": errors, "model_calls": 0,
                    }, indent=2))
                    await browser.close()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == "__main__":
    asyncio.run(main())
