"""Paid real-provider acceptance via the public API. Keeps the project for inspection."""

import asyncio
import json
import time
from pathlib import Path

import httpx

OBJECTIVE = """Validation réelle et bornée de notre atelier. Nous voulons un module normalize.py avec une
fonction slug(text): minuscules, accents retirés, espaces et ponctuation en tirets, sans tirets aux bords.
Commence par me poser UNE question bloquante avec ask_human: faut-il garder ou retirer les accents ?
Après ma réponse, délègue normalize.py à un agent nommé Maya. Pendant ce temps, écris test_normalize.py
avec trois tests significatifs dont 'Été à Paris!' -> 'ete-a-paris'. Vous partagez le même dossier.
Échangez dans le salon sur votre version de Python avant de conclure. Utilise de vraies commandes,
exécute les tests, corrige les erreurs éventuelles. Note résultat et preuves dans STATE.md.
Termine par un bilan avec les identifiants des commandes de validation, puis ferme Maya après son résultat.
Pas de recherche web nécessaire, pas de dépendance supplémentaire si pytest est déjà disponible.
"""


async def main():
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8001", timeout=40) as c:
        p = (
            await c.post(
                "/api/projects", json={"name": "Atelier · validation réelle", "objective": OBJECTIVE}
            )
        ).json()
        pid = p["id"]
        Path("artifacts").mkdir(exist_ok=True)
        Path("artifacts/live-project.json").write_text(json.dumps(p))
        print("Project:", pid, flush=True)
        answered = False
        interjected = False
        last = None
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            d = (await c.get("/api/projects/" + pid)).json()
            status = [(a["name"], a["status"], a["activity"][:80]) for a in d["agents"]]
            if status != last:
                print(json.dumps(status, ensure_ascii=False), flush=True)
                last = status
            for a in d["agents"]:
                if a["status"] == "failed":
                    raise AssertionError(a.get("error"))
            if not answered and d["questions"]:
                q = d["questions"][0]
                assert q["status"] == "open"
                r = await c.post(
                    "/api/questions/" + q["id"] + "/answer",
                    json={"text": "Retire les accents. Le résultat doit être en ASCII."},
                )
                r.raise_for_status()
                answered = True
            maya = next((a for a in d["agents"] if a["name"] == "Maya"), None)
            if maya and not interjected and maya["status"] != "closed":
                r = await c.post(
                    "/api/projects/" + pid + "/messages",
                    json={
                        "text": "@Maya indique dans ton prochain bilan où se trouve normalize.py. Cela ne remplace pas ta mission."
                    },
                )
                r.raise_for_status()
                interjected = True
            if (
                answered
                and maya
                and all(a["status"] in {"idle", "closed"} for a in d["agents"])
                and d["jobs"]
            ):
                tests = [
                    j
                    for j in d["jobs"]
                    if ("pytest" in j["command"] or "unittest" in j["command"])
                    and j["status"] == "completed"
                ]
                if tests:
                    assert (Path(d["project"]["path"]) / "normalize.py").exists()
                    assert any(
                        m["sender"] == maya["id"] and m["channel"] == "room" for m in d["messages"]
                    )
                    Path("artifacts/live-result.json").write_text(
                        json.dumps(d, ensure_ascii=False, indent=2)
                    )
                    print(
                        json.dumps(
                            {
                                "human_question_answered": answered,
                                "mention_delivered": interjected,
                                "agents": len(d["agents"]),
                                "jobs": len(d["jobs"]),
                                "successful_test_jobs": len(tests),
                                "cost_estimate": d["project"]["cost"],
                                "project": pid,
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
                    return
            await asyncio.sleep(2)
        await c.post("/api/projects/" + pid + "/pause")
        raise AssertionError(
            "Live acceptance did not finish within 10 minutes; project preserved and paused"
        )


asyncio.run(main())
