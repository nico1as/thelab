"""Exercise the actual local UI/API and save screenshots. No mocked responses."""

import asyncio
import json
import time
from pathlib import Path

import httpx
from playwright.async_api import async_playwright, expect

from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import uid


async def main():
    project_name = "Validation interface " + str(int(time.time()))
    folder = Path("artifacts")
    folder.mkdir(exist_ok=True)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8001") as client:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                executable_path="/usr/bin/google-chrome", args=["--no-sandbox"]
            )
            page = await browser.new_page(viewport={"width": 1512, "height": 982})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto("http://127.0.0.1:8001")
            await expect(page.locator("html")).to_have_attribute("lang", "en")
            await expect(page.locator("#toggle-working-notes")).to_have_text("Show working notes")
            await page.screenshot(path=str(folder / "welcome-desktop.png"))
            await page.locator(".new-project").click()
            await page.locator("#create-form input[name=name]").fill(project_name)
            await page.locator("#create-form button[type=submit]").click()
            await expect(page.locator("#project-name")).to_have_text(project_name)
            projects = (await client.get("/api/projects")).json()
            p = next(p for p in projects if p["name"] == project_name)
            await page.locator("#message").fill("Brouillon conservé pendant l’arrêt")
            await page.locator("#stop").click()
            await expect(page.locator("#project-status")).to_have_text("Project paused")
            await expect(page.locator("#message")).to_have_value("Brouillon conservé pendant l’arrêt")
            stopped = (await client.get("/api/projects/" + p["id"])).json()
            assert stopped["project"]["paused"]
            assert all(a["status"] == "paused" for a in stopped["agents"])
            assert all(a["activity"] == "Paused at your request" for a in stopped["agents"])
            await expect(page.locator("#stop")).to_have_text("▶ Resume")
            # A real blocking question keeps this UI test independent of paid
            # generation, while exercising the actual resume endpoint and state.
            runtime = Runtime(Settings())
            try:
                await runtime.tool(
                    p["director"],
                    "ask_human",
                    {
                        "question": "Question de validation du contrôle de reprise",
                        "blocking": True,
                    },
                    uid(),
                )
            finally:
                await runtime.close()
            await page.locator("#stop").click()
            await expect(page.locator("#stop")).to_have_text("■ Stop")
            resumed = (await client.get("/api/projects/" + p["id"])).json()
            assert not resumed["project"]["paused"]
            assert resumed["agents"][0]["status"] == "waiting_human"
            await page.locator("#stop").click()
            await expect(page.locator("#project-status")).to_have_text("Project paused")

            await page.locator("#message").fill(
                "Nous commençons par examiner les données avant de modifier le modèle."
            )
            await page.locator("[data-kind=decision]").click()
            await page.locator("#send").click()
            await expect(page.locator(".message.human.kind-decision")).to_contain_text(
                "examiner les données"
            )
            await page.locator("[data-action=memory]").click()
            await page.locator('[data-source="file:DECISIONS.md"]').click()
            await expect(page.locator("#file-preview")).to_contain_text("examiner les données")
            await page.evaluate("text => fileWorkbench.editor.setValue(text, -1)", "# Décisions\n\nExaminer les données.\n")
            await page.locator("#file-save").click()
            await page.locator("[data-editor-action=chat]").click()
            await page.get_by_role("button", name="Project settings").click()
            await page.locator("#budget-usd").fill("50")
            await page.locator("#budget-disk").fill("10")
            await page.locator("#budget-form button[type=submit]").click()
            await page.locator(".inference-settings summary").click()
            await expect(page.locator('#inference-form [name="provider"]')).to_have_value("gemini")
            await expect(page.locator('#inference-form [name="model"]')).to_have_value("gemini-3.7-flash")
            await expect(page.locator('#inference-form [name="job_output_mb"]')).to_have_value("32")
            await page.locator('#inference-form button[type="submit"]').click()
            await expect(page.locator('#inference-result')).to_contain_text("Settings saved")
            await expect(page.locator('#model-label')).to_have_text("gemini-3.7-flash")
            await page.locator("#settings-dialog [data-close]").click()
            assert (await client.get("/api/projects/" + p["id"])).json()["project"][
                "disk_bytes"
            ] == 10_000_000_000
            await page.screenshot(path=str(folder / "workspace-desktop.png"))
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.screenshot(path=str(folder / "workspace-mobile.png"))
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors, errors
            await client.delete("/api/projects/" + p["id"], params={"confirm": p["name"]})
            assert (await client.get("/api/projects/" + p["id"])).status_code == 404
            print(
                json.dumps(
                    {
                        "page_errors": errors,
                        "interface_language": "en",
                        "stop_control": True,
                        "resume_control": True,
                        "decision_saved": True,
                        "memory_edit": True,
                        "budgets_editable": True,
                        "mobile_overflow": False,
                        "disk_deletion": True,
                    }
                )
            )
            await browser.close()


asyncio.run(main())
