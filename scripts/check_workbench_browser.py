"""Real browser/API/PTY acceptance in temporary data, with no model requests.

Requires the configured Podman/Docker socket and THELAB sandbox image, plus
/usr/bin/google-chrome. Reads Settings for that sandbox configuration only;
never opens or mutates production projects. Outputs screenshots and result.json
under artifacts/workbench-ui. Agent messages are seeded UI records, not model
outputs. Terminal commands, uploads, previews and approvals execute for real.
"""

import asyncio
import base64
import json
import socket
import tempfile
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright, expect

from the_lab.api import create_app
from the_lab.config import Settings


async def main():
    artifact = Path("artifacts/workbench-ui")
    artifact.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thelab-workbench-ui-") as folder:
        settings = Settings()
        app = create_app(
            Settings(
                _env_file=None,
                data_dir=Path(folder),
                docker_host=settings.docker_host,
                sandbox_image=settings.sandbox_image,
                userns=settings.userns,
                selinux=settings.selinux,
            )
        )
        runtime = app.state.runtime
        project = runtime.project("Workbench validation", "")
        pid = project["id"]
        runtime.store.patch(pid, paused=True)
        child = runtime.agent(pid, "Researcher", "Inspect test evidence", project["director"])
        root = runtime.workspace(pid)
        (root / "hello.py").write_text("print('HELLO_WORKBENCH')\n")
        (root / "README.md").write_text("# Workbench demo\n\nRun the script to see its output.\n")
        (root / "index.html").write_text(
            '<!doctype html><h1>Isolated live preview</h1><button onclick="this.textContent=42">Calculate</button>'
        )
        runtime.message(pid, "human", "Inspect the live outputs.", dispatch=False)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        browser = None
        errors = []
        failures = []
        try:
            while not server.started:
                await asyncio.sleep(0.05)
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]
                )
                page = await browser.new_page(viewport={"width": 1500, "height": 1000})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on(
                    "response",
                    lambda res: (
                        failures.append(f"{res.status} {res.url}") if res.status >= 400 else None
                    ),
                )
                await page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}")
                await expect(page.locator("#project-name")).to_have_text("Workbench validation")

                # File context operations update the real workspace and preserve navigation.
                async def new_file_name(dialog):
                    await dialog.accept("scratch.py")

                page.once("dialog", new_file_name)
                await page.locator('[data-explorer-create="create_file"]').click()
                await expect(page.locator("#file-path")).to_have_text("scratch.py")
                assert (root / "scratch.py").is_file()
                await page.locator('[data-explorer-file="scratch.py"]').click(button="right")

                async def renamed_file(dialog):
                    await dialog.accept("renamed.py")

                page.once("dialog", renamed_file)
                await page.locator('[data-file-operation="move"]').click()
                await expect(page.locator("#file-path")).to_have_text("renamed.py")
                assert (root / "renamed.py").is_file() and not (root / "scratch.py").exists()
                await page.locator('[data-explorer-file="renamed.py"]').click(button="right")

                async def accept_delete(dialog):
                    await dialog.accept()

                page.once("dialog", accept_delete)
                await page.locator('[data-file-operation="delete"]').click()
                await expect(page.locator('[data-explorer-file="renamed.py"]')).to_have_count(0)
                assert not (root / "renamed.py").exists()
                await page.locator(f'#team [data-agent-model="{child["id"]}"]').click()
                await expect(page.locator("#quick-model-scope")).to_contain_text("Researcher only")
                await expect(page.locator("#quick-model")).not_to_have_value("")
                original_director = runtime.agent_inference(project["director"])
                await page.locator("#quick-thinking").select_option("low")
                await page.locator("#quick-model-apply").click()
                await expect(page.locator("#model-dialog")).not_to_be_visible()
                assert runtime.agent_inference(child["id"])["thinking_level"] == "low"
                assert runtime.agent_inference(project["director"]) == original_director
                await page.keyboard.press("Control+p")
                await page.locator("#quick-open-query").fill("hello.py")
                await page.locator('[data-quick-file="hello.py"]').click()
                await expect(page.locator("#file-workbench")).to_be_visible()
                await expect(page.locator(".conversation")).to_be_visible()
                await page.evaluate("fileWorkbench.editor.setValue(\"print('HELLO_EDITED')\\n\")")
                await page.locator("#file-save").click()
                await expect(page.locator("#file-save-state")).to_have_text("Saved")
                assert (root / "hello.py").read_text() == "print('HELLO_EDITED')\n"
                await page.locator('[data-file-run="run"]').click()
                await expect(page.locator("#run-form textarea")).to_have_value("python 'hello.py'")
                await page.locator('#run-form select[name="target"]').select_option("host")
                await page.locator('#run-form button[type="submit"]').click()
                await expect(page.locator("#run-status")).to_contain_text("completed", timeout=20000)
                await expect(page.locator(".xterm-rows")).to_contain_text("HELLO_EDITED")
                await page.screenshot(path=str(artifact / "terminal-desktop.png"))
                await page.locator("#run-form textarea").fill(
                    "python -u -c \"print('READY', flush=True); print('GOT:' + input())\""
                )
                await page.locator('#run-form button[type="submit"]').click()
                await expect(page.locator(".xterm-rows")).to_contain_text("READY")
                await page.evaluate("labWorkbench.input('browser-input\\n')")
                await expect(page.locator("#run-status")).to_contain_text("completed", timeout=20000)
                await expect(page.locator(".xterm-rows")).to_contain_text("GOT:browser-input")
                await page.locator("#run-form textarea").fill("python -u -c \"print('REAL_CONTAINER')\"")
                await page.locator('#run-form select[name="target"]').select_option("container")
                await page.locator('#run-form button[type="submit"]').click()
                await expect(page.locator("#run-status")).to_contain_text("completed", timeout=30000)
                await expect(page.locator(".xterm-rows")).to_contain_text("REAL_CONTAINER")
                # Real isolated live service, including interaction inside the sandboxed iframe.
                port_socket = socket.socket()
                port_socket.bind(("127.0.0.1", 0))
                service_port = port_socket.getsockname()[1]
                port_socket.close()
                await page.locator('#run-form select[name="target"]').select_option("host")
                await page.locator('#run-form select[name="kind"]').select_option("service")
                await page.locator("#run-form textarea").fill(
                    f"python -m http.server {service_port} --bind 127.0.0.1"
                )
                await page.locator('#run-form input[name="port"]').fill(str(service_port))
                await page.locator('#run-form button[type="submit"]').click()
                await expect(page.locator("#run-status")).to_contain_text("running", timeout=15000)
                await page.locator('.workbench-header [data-workbench="preview"]').click()
                await expect(page.frame_locator(".application-preview").locator("h1")).to_have_text(
                    "Isolated live preview", timeout=15000
                )
                await page.frame_locator(".application-preview").locator("button").click()
                await expect(page.frame_locator(".application-preview").locator("button")).to_have_text(
                    "42"
                )
                preview_url = await page.locator(".application-preview").get_attribute("src")
                assert preview_url.split(":")[2].split("/")[0] != str(sock.getsockname()[1])
                await page.screenshot(path=str(artifact / "preview-desktop.png"))
                # Publish an immutable HTML snapshot; editing source must not alter the snapshot.
                await page.evaluate("fileWorkbench.open('index.html')")
                await page.locator("[data-file-publish]").click()
                await expect(page.frame_locator(".asset-page").locator("h1")).to_have_text(
                    "Isolated live preview"
                )
                (root / "index.html").write_text("<h1>Changed afterwards</h1>")
                await expect(page.frame_locator(".asset-page").locator("h1")).to_have_text(
                    "Isolated live preview"
                )
                # Pending host commands are visible in chat while the workbench is closed.
                await page.locator('.workbench-header [data-workbench="close"]').click()
                await runtime.workbench.request_host(
                    child["id"], "python -c \"print('APPROVED_ONCE')\"", request_id="ui-approval"
                )
                await expect(page.locator("#host-approvals")).to_contain_text(
                    "APPROVED_ONCE", timeout=10000
                )
                await page.locator('[data-host-decision="approve"]').click()
                await expect(page.locator("#host-approvals")).not_to_contain_text("APPROVED_ONCE")
                await page.locator(f'#team [data-agent="{child["id"]}"]').click()
                png = base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
                )
                await page.locator("#attachment-input").set_input_files(
                    {"name": "pixel.png", "mimeType": "image/png", "buffer": png}
                )
                await expect(page.locator(".attachment-draft")).to_contain_text("ready")
                await page.locator("#message").fill("Private caption with a shared file.")
                await page.locator("#send").click()
                await expect(page.locator("#messages")).to_contain_text(
                    "Private caption with a shared file."
                )
                await expect(page.locator("#messages .asset-card img")).to_have_count(1)
                await page.locator('.toolbar [data-workbench="history"]').click()
                await expect(page.locator(".history-timeline li")).not_to_have_count(0)
                await page.locator('[data-history-mode="graph"]').click()
                await expect(page.locator(".history-graph-node")).not_to_have_count(0)
                await page.locator(".history-graph-node").first.click()
                await expect(page.locator("#history-detail")).to_contain_text("Original record")
                await page.screenshot(path=str(artifact / "history-desktop.png"))
                await page.locator('.workbench-header [data-workbench="assets"]').click()
                await expect(page.locator(".asset-gallery .asset-card")).to_have_count(2)
                await page.set_viewport_size({"width": 390, "height": 844})
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                    "Mobile overflow"
                )
                await page.screenshot(path=str(artifact / "mobile.png"))
                await page.locator('.workbench-header [data-workbench="close"]').click()
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                    "Mobile chat overflow"
                )
                assert not errors, errors
                assert not failures, failures
                report = {
                    "browser_errors": errors,
                    "http_errors": failures,
                    "host_run": True,
                    "container_run": True,
                    "interactive_input": True,
                    "private_attachment": True,
                    "history_graph": True,
                    "responsive": True,
                    "host_approval": True,
                    "isolated_live_web_preview": True,
                    "immutable_html_snapshot": True,
                    "model_calls": 0,
                    "per_agent_model_change": True,
                    "file_create_move_delete": True,
                    "temporary_project": True,
                }
                (artifact / "result.json").write_text(json.dumps(report, indent=2))
                print(json.dumps(report))
        finally:
            print(json.dumps({"page_errors": errors, "http_errors": failures}), flush=True)
            if browser:
                await browser.close()
            for run in runtime.workbench.records("workbench_run", pid):
                if run["status"] in {"starting", "running"}:
                    try:
                        await runtime.workbench.action(pid, run["id"], "stop")
                    except Exception:
                        pass
            await runtime.sandbox.remove(pid)
            server.should_exit = True
            await asyncio.wait_for(task, 15)
            sock.close()


if __name__ == "__main__":
    asyncio.run(main())
