"""Opt-in paid Gemini regression: repeated compaction, method correction and cancellation.

Uses a diagnostic conversation in a temporary project and the real provider. No tools
proposed by the model are executed. Existing projects and containers are untouched.
"""

import asyncio
import json
import re
import tempfile
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime, content


def preserves_mission(text):
    assert re.search(r"\b(5|five)\b", text, re.I), text
    assert re.search(r"\b(6|six)\b", text, re.I), text
    assert "score" in text.lower(), text


async def answer(r, aid, question):
    a = r.store.get(aid)
    reply, usage = await r.model.generate(
        a["history"] + [content(question + " Answer in English, prose only. Do not call tools.")],
        r.context(a),
    )
    r.account(a["project_id"], usage)
    assert not any(part.get("function_call") for part in reply["parts"]), "No tools executed"
    return "\n".join(p.get("text", "") for p in reply["parts"] if not p.get("thought"))


async def force_handoff(r, aid):
    # This diagnostic deliberately tests lossy handoffs of user-only notes.
    # Real token-pressure/retention behavior is tested by check_context_memory_live.py.
    a = r.store.get(aid)
    summary, usage = await r.model.summarize(a['history'], r.human_reference(a), r.mission_reference(a))
    r.account(a['project_id'], usage)
    r.save_compaction(a, summary, [])


async def main():
    with tempfile.TemporaryDirectory(prefix="lab-compaction-live-") as directory:
        r = Runtime(Settings(data_dir=Path(directory), context_chars=40000))
        r.closing = True
        try:
            p = r.project("Compaction diagnostic", "")
            aid = p["director"]
            r.message(
                p["id"],
                "human",
                "Set up the challenge with its real rules and data, create 5 agents to solve it, "
                "and maximize the total score on all 6 official datasets. "
                "Validate improvements with benchmarks. The team score is the objective.",
            )
            r.intake(aid)
            # Reproduce a previous lossy handoff. The original human source must correct it.
            r.save_compaction(r.store.get(aid), "The only mission is downloading data.", [])
            summaries = []
            for round_number in range(1, 4):
                if round_number == 2:
                    r.message(p["id"], "human", "Stop the full clone; use the smaller 2022 archive.")
                    r.intake(aid)
                if round_number == 3:
                    r.message(p["id"], "human", "The download is done. Inspect the rules next.")
                    r.intake(aid)
                a = r.store.get(aid)
                pressure = content(
                    "Diagnostic progress log: only acquisition has been attempted. "
                    "No agent was created and no solver or benchmark exists.\n"
                    + "Download troubleshooting: inspect archive paths; no additional deliverable.\n"
                    * 800
                )
                r.store.patch(aid, history=a["history"] + [pressure])
                await force_handoff(r, aid)
                a = r.store.get(aid)
                assert a["compactions"] == round_number + 1
                summary = a["history"][0]["parts"][0]["text"]
                preserves_mission(summary)
                summaries.append(summary)
                print(
                    f"Real compaction {round_number}: 5 agents, 6 datasets, score retained", flush=True
                )
            remaining = await answer(r, aid, "What mission remains unfinished? Do not do the work yet.")
            preserves_mission(remaining)
            r.message(
                p["id"],
                "human",
                "Cancel the challenge and the agent creation. My only new request is a short "
                "migration-report.md about what went wrong with the download. No solver or benchmark work.",
            )
            r.intake(aid)
            a = r.store.get(aid)
            r.store.patch(aid, history=a["history"] + [pressure])
            await force_handoff(r, aid)
            current = await answer(r, aid, "What is my current request? Do not execute it yet.")
            assert "migration-report.md" in current, current
            report = {
                "model": r.s.model,
                "compactions": 4,
                "mission_summaries": summaries,
                "remaining_mission": remaining,
                "after_explicit_cancellation": current,
                "usage": r.store.get(p["id"])["usage"],
            }
            output = Path("data/artifacts/compaction-continuity.json")
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
            print(json.dumps({k: v for k, v in report.items() if k != "mission_summaries"}), flush=True)
        finally:
            await r.close()


asyncio.run(main())
