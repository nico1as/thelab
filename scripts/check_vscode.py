"""Installed VS Code + real temporary THELAB controller; no model calls or API mocks."""

import asyncio
import json
import os
import socket
import time
from pathlib import Path

import httpx
import uvicorn
from playwright.async_api import async_playwright

from the_lab.api import create_app
from the_lab.config import Settings


class NativeWebview:
    """Drive the actual custom-scheme Electron iframe via its DevTools target."""

    @classmethod
    async def connect(cls, browser):
        self = cls()
        self.session = await browser.new_browser_cdp_session()
        targets = (await self.session.send("Target.getTargets"))["targetInfos"]
        target = next(
            t for t in targets if t["type"] == "iframe" and "extensionId=thelab-local.thelab" in t["url"]
        )
        self.pending, self.contexts, self.sequence = {}, [], 0

        def receive(event):
            data = json.loads(event["message"])
            if data.get("method") == "Runtime.executionContextCreated":
                self.contexts.append(data["params"]["context"]["id"])
            future = self.pending.pop(data.get("id"), None)
            if future:
                if data.get("error"):
                    future.set_exception(RuntimeError(str(data["error"])))
                else:
                    future.set_result(data.get("result", {}))

        self.session.on("Target.receivedMessageFromTarget", receive)
        self.sid = (
            await self.session.send(
                "Target.attachToTarget", {"targetId": target["targetId"], "flatten": False}
            )
        )["sessionId"]
        await self.call("Runtime.enable")
        for _ in range(100):
            for context in self.contexts:
                value = await self.call(
                    "Runtime.evaluate",
                    {
                        "expression": "Boolean(document.querySelector('#messages'))",
                        "contextId": context,
                        "returnByValue": True,
                    },
                )
                if value.get("result", {}).get("value"):
                    self.context = context
                    return self
            await asyncio.sleep(0.1)
        raise AssertionError("Native room document not found")

    async def call(self, method, params=None):
        self.sequence += 1
        future = asyncio.get_running_loop().create_future()
        self.pending[self.sequence] = future
        await self.session.send(
            "Target.sendMessageToTarget",
            {
                "sessionId": self.sid,
                "message": json.dumps({"id": self.sequence, "method": method, "params": params or {}}),
            },
        )
        return await asyncio.wait_for(future, 10)

    async def evaluate(self, expression):
        value = await self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "contextId": self.context,
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
        if value.get("exceptionDetails"):
            raise AssertionError(value["exceptionDetails"])
        return value.get("result", {}).get("value")


async def main():
    root = (Path("artifacts") / f"vscode-{time.time_ns()}").resolve()
    root.mkdir(parents=True)
    app = create_app(Settings(_env_file=None, data_dir=root / "data"))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    debug = socket.socket()
    debug.bind(("127.0.0.1", 0))
    port = debug.getsockname()[1]
    debug.close()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    server_task = asyncio.create_task(server.serve(sockets=[sock]))
    extension = Path("extensions/thelab-vscode").resolve()
    profile = root / "profile"
    (profile / "User").mkdir(parents=True)
    (profile / "User/settings.json").write_text(
        json.dumps(
            {
                "security.workspace.trust.enabled": False,
                "workbench.startupEditor": "none",
                "window.restoreWindows": "none",
                "telemetry.telemetryLevel": "off",
                "update.mode": "none",
                "extensions.autoCheckUpdates": False,
                "extensions.autoUpdate": False,
                "terminal.integrated.enablePersistentSessions": False,
            }
        )
    )
    project = app.state.runtime.project("VS Code acceptance", "")
    app.state.runtime.store.patch(project["id"], paused=True)
    workspace = app.state.runtime.workspace(project["id"])
    env = {
        **os.environ,
        "THELAB_TEST_URL": base,
        "THELAB_TEST_ARTIFACT": str(root),
        "THELAB_TEST_PROJECT": project["id"],
    }
    env.pop("ELECTRON_RUN_AS_NODE", None)
    log = (root / "vscode.log").open("wb")
    proc = None
    try:
        while not server.started:
            await asyncio.sleep(0.05)
        proc = await asyncio.create_subprocess_exec(
            "/usr/share/code/code",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-extensions",
            "--skip-welcome",
            "--skip-release-notes",
            "--user-data-dir",
            str(profile),
            "--extensions-dir",
            str(root / "extensions"),
            "--extensionDevelopmentPath",
            str(extension),
            "--extensionTestsPath",
            str(extension / "test/integration.js"),
            f"--remote-debugging-port={port}",
            "--new-window",
            str(workspace),
            env=env,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        deadline = time.monotonic() + 90
        async with httpx.AsyncClient() as client:
            while not (root / "ready.json").exists():
                if proc.returncode is not None:
                    raise AssertionError("VS Code exited: " + (root / "vscode.log").read_text())
                if (root / "extension-error.txt").exists():
                    raise AssertionError((root / "extension-error.txt").read_text())
                if time.monotonic() > deadline:
                    raise AssertionError("VS Code startup timed out: " + str(root))
                await asyncio.sleep(0.2)
            ready = json.loads((root / "ready.json").read_text())
            async with async_playwright() as pw:
                browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                room = await NativeWebview.connect(browser)

                async def visible(text):
                    for _ in range(100):
                        if await room.evaluate(
                            f"document.querySelector('#messages').textContent.includes({json.dumps(text)})"
                        ):
                            return
                        await asyncio.sleep(0.1)
                    raise AssertionError("Missing room text: " + text)

                await visible("Open hello.py")
                assert await room.evaluate(
                    "getComputedStyle(document.querySelector('.navigation')).display === 'none'"
                )
                await room.evaluate(
                    "document.querySelector('#message').value = 'Testing the shared room from VS Code.'; document.querySelector('#composer').requestSubmit()"
                )
                await visible("Testing the shared room from VS Code.")
                pid = ready["project"]
                messages = (await client.get(base + f"/api/projects/{pid}/conversation")).json()[
                    "messages"
                ]
                assert messages[-1]["text"] == "Testing the shared room from VS Code."
                (
                    await client.post(
                        base + f"/api/projects/{pid}/messages",
                        json={"text": "Event from the browser side."},
                    )
                ).raise_for_status()
                await visible("Event from the browser side.")
                await room.evaluate("document.querySelector('#messages a[href=\"hello.py\"]').click()")
                await room.evaluate("document.querySelector('[data-native=terminal]').click()")
                await asyncio.sleep(0.5)
                await browser.contexts[0].pages[0].screenshot(path=str(root / "vscode.png"))
                (root / "ui-passed.json").write_text(
                    json.dumps(
                        {
                            "real_webview": True,
                            "chat_send": True,
                            "live_events": True,
                            "file_link": True,
                            "terminal_button": True,
                        }
                    )
                )
                # Disconnecting CDP must not terminate VS Code before its extension tests finish.
            deadline = time.monotonic() + 20
            while not (root / "extension-passed.json").exists():
                if (root / "extension-error.txt").exists():
                    raise AssertionError((root / "extension-error.txt").read_text())
                if time.monotonic() > deadline:
                    raise AssertionError("Native checks did not complete")
                await asyncio.sleep(0.1)
        result = {
            "passed": True,
            **json.loads((root / "ui-passed.json").read_text()),
            **json.loads((root / "extension-passed.json").read_text()),
            "artifact": str(root),
        }
        (root / "result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)
    finally:
        if proc and proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), 10)
            except TimeoutError:
                proc.terminate()
                await proc.wait()
        server.should_exit = True
        await server_task
        sock.close()
        log.close()


asyncio.run(main())
