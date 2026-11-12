"""Opt-in paid live test: nested missions, compaction and event-driven continuation.

Runs real Gemini loops/tools in an isolated temporary project. The human limits this
diagnostic to a three-row CSV audit; no existing project is resumed.
"""

import asyncio
import json
import tempfile
from pathlib import Path

from the_lab.config import Settings
from the_lab.model import ModelResponseError
from the_lab.runtime import Runtime, content
from the_lab.store import uid


async def main():
    with tempfile.TemporaryDirectory(prefix="lab-delegation-live-") as directory:
        r = Runtime(Settings(data_dir=Path(directory), context_chars=40000))
        r.closing = True
        p = r.project("Delegation diagnostic", "Long-term: improve solver benchmark performance.")
        pid, director = p["id"], p["director"]
        root = r.workspace(pid)
        (root / "sample.csv").write_text("name,score\nalpha,41\nbeta,53\ngamma,68\n")
        try:
            audit = await r.tool(
                director,
                "spawn_agent",
                {"name": "Audit", "task": "Acquire the diagnostic dataset and audit its structure."},
                uid(),
            )
            aid = audit["agent_id"]
            headers = await r.tool(
                aid,
                "spawn_agent",
                {
                    "name": "Headers",
                    "task": (
                        "Inspect only the header of existing sample.csv. Write HEADERS.txt containing "
                        "the exact header and a brief finding, then hand off your result to Audit. "
                        "Do not acquire data, implement solvers or do benchmarks. Use file tools."
                    ),
                },
                uid(),
            )
            leaf = headers["agent_id"]
            r.message(
                pid,
                director,
                "Revision for @Audit: sample.csv is already supplied. Do NOT download anything. "
                "Wait for Headers to inspect its header. Once its result arrives, read sample.csv "
                "and HEADERS.txt, count the data rows, write AUDIT.md with the header and row count, "
                "then report that contribution to me. Your own mission stops at this audit.",
                targets=[aid],
            )
            r.message(
                pid,
                "human",
                "This diagnostic authorizes only the existing Audit/Headers team's file inspection. "
                "Director: await their report, then explain what this intermediate step achieved and "
                "what remains in the long-term benchmark mission. Stop after that response for this "
                "diagnostic. Do not launch benchmarks, downloads, commands or more agents. "
                "Each child should complete only its own delegated task using file tools.",
                targets=[director],
            )
            r.intake(aid)
            history = r.store.get(aid)["history"]
            r.store.patch(
                aid,
                history=history
                + [
                    content(
                        "Older diagnostic diary: dataset acquisition is the immediate task.\n"
                        + "No new finding; awaiting local diagnostic input.\n" * 1200
                    )
                ],
            )
            compaction_retries = []
            for attempt in range(3):
                try:
                    # Force the diagnostic's initial handoff; no agent round exists yet.
                    # Production correctly leaves an initial request intact without pressure.
                    a = r.store.get(aid)
                    summary, usage = await r.model.summarize(
                        a['history'], r.human_reference(a), r.mission_reference(a))
                    r.account(pid, usage)
                    r.save_compaction(a, summary, [])
                    break
                except ModelResponseError as exc:
                    compaction_retries.append(exc.diagnostic)
                    print(json.dumps({"compaction_response": exc.diagnostic}), flush=True)
                    if not exc.diagnostic["retryable"] or attempt == 2:
                        raise
                    await asyncio.sleep(1)
            assert r.store.get(aid)["compactions"] == 1
            r.update_agent(aid, status="waiting_team", activity="Waiting for Headers")
            r.update_agent(director, status="waiting_team", activity="Waiting for Audit")
            # Only the leaf is started manually. Its handoff must wake its parent,
            # and that parent's handoff must wake the director through real routing.
            r.closing = False
            r.kick(leaf)

            async def completed():
                last = None
                while True:
                    agents = r.store.list("agent", pid)
                    status = [(a["name"], a["status"], a["activity"]) for a in agents]
                    if status != last:
                        print(json.dumps(status), flush=True)
                        last = status
                    failed = [a for a in agents if a["status"] in ("failed", "paused", "recovering")]
                    assert not failed, [
                        (a["name"], a.get("error"), a.get("provider_incident")) for a in failed
                    ]
                    if r.store.get(director).get("summary") and all(t.done() for t in r.tasks.values()):
                        return
                    await asyncio.sleep(0.5)

            await asyncio.wait_for(completed(), timeout=300)
            assert {leaf, aid, director} <= set(r.tasks), "Parent loops must start from child handoffs"
            assert "name,score" in (root / "HEADERS.txt").read_text()
            audit_text = (root / "AUDIT.md").read_text()
            assert "3" in audit_text or "three" in audit_text.lower(), audit_text
            assert not r.store.list("job", pid), "This diagnostic requires no shell command"
            assert len(r.store.list("agent", pid)) == 3
            report = {
                "model": r.s.model,
                "parent_revised_mission_compacted": True,
                "compaction_retries": compaction_retries,
                "nested_handoffs_resumed_both_parents": True,
                "headers": (root / "HEADERS.txt").read_text(),
                "audit": audit_text,
                "director_response": r.store.get(director)["summary"],
                "project_objective": r.store.get(pid)["objective"],
                "usage": r.store.get(pid)["usage"],
            }
            output = Path("data/artifacts/delegation-continuity.json")
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, indent=2))
            print(json.dumps(report), flush=True)
        finally:
            r.closing = True
            if r.store.list("job", pid):
                await r.sandbox.remove(pid)
            await r.close()


asyncio.run(main())
