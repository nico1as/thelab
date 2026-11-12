"""Real Gemini session across an actual controller process restart (paid API)."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx


async def main():
    root = Path("artifacts/restart-" + str(int(time.time()))).resolve()
    root.mkdir(parents=True)
    env = {**os.environ, "LAB_DATA_DIR": str(root)}
    log = (root / "controller.log").open("w")
    process = None

    async def launch(client):
        proc = subprocess.Popen(
            [sys.executable, "-m", "the_lab", "--port", "8002"], env=env, stdout=log, stderr=log
        )
        for _ in range(100):
            try:
                if (await client.get("/api/health")).status_code == 200:
                    return proc
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
        proc.terminate()
        raise AssertionError("Controller did not start")

    async def wait(client, pid, predicate):
        for _ in range(150):
            d = (await client.get("/api/projects/" + pid)).json()
            if any(a["status"] == "failed" for a in d["agents"]):
                raise AssertionError([(a["name"], a.get("error")) for a in d["agents"]])
            if predicate(d):
                return d
            await asyncio.sleep(2)
        raise AssertionError("Timed out; inspect saved project")

    try:
        async with httpx.AsyncClient(base_url="http://127.0.0.1:8002", timeout=30) as c:
            process = await launch(c)
            p = (
                await c.post(
                    "/api/projects",
                    json={
                        "name": "Reprise réelle",
                        "objective": "Test borné de reprise. Crée resume.py contenant print('resume proof'). Ensuite pose UNE "
                        "question bloquante ask_human pour demander si tu peux le lancer. Attends ma réponse. "
                        "Après la réponse, exécute python resume.py, vérifie la sortie, mets STATE.md à jour et "
                        "termine avec yield_work et l'identifiant de validation. Ne délègue pas ce petit test.",
                    },
                )
            ).json()
            pid = p["id"]
            before = await wait(c, pid, lambda d: any(q["status"] == "open" for q in d["questions"]))
            q = next(q for q in before["questions"] if q["status"] == "open")
            path = Path(before["project"]["path"]) / "resume.py"
            original = path.read_text()
            print("Question and file persisted; restarting controller", flush=True)
            process.terminate()
            await asyncio.to_thread(process.wait, 20)
            process = await launch(c)
            restored = (await c.get("/api/projects/" + pid)).json()
            assert restored["questions"][0]["id"] == q["id"]
            assert restored["questions"][0]["status"] == "open"
            assert path.read_text() == original
            r = await c.post(
                "/api/questions/" + q["id"] + "/answer",
                json={"text": "Oui, lance le script et vérifie sa sortie."},
            )
            r.raise_for_status()
            final = await wait(
                c, pid, lambda d: d["jobs"] and all(a["status"] == "idle" for a in d["agents"])
            )
            jobs = [j for j in final["jobs"] if j["status"] == "completed"]
            assert jobs, final["jobs"]
            outputs = [(await c.get("/api/jobs/" + j["id"] + "/output")).json()["text"] for j in jobs]
            assert any("resume proof" in text for text in outputs)
            proof = {
                "question_survived_restart": True,
                "files_preserved": True,
                "model_session_resumed": True,
                "real_command_succeeded": True,
                "project": pid,
                "data_dir": str(root),
                "cost": final["project"]["cost"],
            }
            (Path("artifacts") / "restart-result.json").write_text(json.dumps(proof, indent=2))
            print(json.dumps(proof), flush=True)
            # Remove only the test container; retain evidence files and database.
            from the_lab.config import Settings
            from the_lab.execution import Sandbox

            await Sandbox(Settings(data_dir=root)).remove(pid)
    finally:
        if process and process.poll() is None:
            process.terminate()
            await asyncio.to_thread(process.wait, 20)
        log.close()


asyncio.run(main())
