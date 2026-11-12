"""Opt-in real Vertex AI recall + compaction check in a temporary project.

Uses configured credentials; makes paid model calls. Executes only memory tools.
No user project or container is changed.
"""

import asyncio
import json
import tempfile
from pathlib import Path

from the_lab.config import Settings
from the_lab.runtime import Runtime, content
from the_lab.store import uid


async def main():
    with tempfile.TemporaryDirectory(prefix="thelab-memory-live-") as directory:
        r = Runtime(Settings(data_dir=Path(directory), context_chars=20000))
        try:
            p = r.project("Real recall check", "")
            aid = p["director"]
            r.store.patch(p["id"], paused=True)
            r.message(
                p["id"],
                "human",
                "Diagnostic: consult original sources before answering.",
                dispatch=False,
            )
            m = r.message(
                p["id"],
                "human",
                "For this validation, the export filename must be checks/report.txt, "
                "encoded in UTF-8. Never modify the raw inputs.",
                dispatch=False,
            )
            for i in range(120):
                r.message(p["id"], "system", f"Older journal entry {i}", dispatch=False)
            # Keep the source outside the protected first/recent-human window so this
            # remains a retrieval check, not a read of already-injected source text.
            for i in range(45):
                r.message(p["id"], "human", f"Diagnostic note {i}: no new instruction.", dispatch=False)
            assert "checks/report.txt" not in json.dumps(r.human_reference(r.store.get(aid)))
            history = [
                content(
                    "Find the old human instruction about the export filename with memory search, "
                    "then read its source. Report the exact filename, encoding and constraint. "
                    "Use only memory tools; do not write files or run commands."
                )
            ]
            operations = []
            answer = ""
            for _ in range(6):
                response, usage = await r.model.generate(history, r.context(r.store.get(aid)))
                r.account(p["id"], usage)
                history.append(response)
                calls = [p["function_call"] for p in response["parts"] if p.get("function_call")]
                if not calls:
                    answer = "\n".join(
                        p.get("text", "") for p in response["parts"] if not p.get("thought")
                    )
                    break
                results = []
                for call in calls:
                    assert call["name"] == "memory", "Only memory tools are allowed in this check"
                    operations.append(call["args"]["operation"])
                    result = await r.tool(aid, "memory", call["args"], uid())
                    results.append({"function_response": {"name": "memory", "response": result}})
                history.append({"role": "user", "parts": results})
            assert "search" in operations and "read" in operations, operations
            assert "checks/report.txt" in answer and "UTF-8" in answer, answer
            # A real provider summary of a long history, with recent tool exchanges retained.
            history.insert(
                0,
                content(
                    "Human constraint: never modify raw inputs. Export checks/report.txt as UTF-8.\n"
                    + "Historical progress entry: no new conclusion.\n" * 1000
                ),
            )
            r.store.patch(aid, history=history)
            # Deliberate recall/handoff diagnostic, independent of production token thresholds.
            a = r.store.get(aid)
            prefix, recent = r.compaction_parts(history, 4000)
            summary, usage = await r.model.summarize(prefix, r.human_reference(a), r.mission_reference(a))
            r.account(p['id'], usage)
            r.save_compaction(a, summary, recent)
            state = r.store.get(aid)
            assert state["compactions"] == 1
            handoff = state["history"][0]["parts"][0]["text"]
            assert "checks/report.txt" in handoff and "UTF-8" in handoff, handoff
            original = r.memory.read(p["id"], f"archive:{aid}:0000", aid=aid, limit=24000)
            assert "never modify raw inputs" in original["content"]
            restored = Runtime(r.s)
            try:
                assert restored.store.get(aid)["history"] == state["history"]
                assert restored.memory.search(p["id"], "export filename", aid=aid)
            finally:
                await restored.close()
            print(
                json.dumps(
                    {
                        "real_model": r.s.model,
                        "memory_operations": operations,
                        "original_message": m["id"],
                        "answer": answer,
                        "compactions": state["compactions"],
                        "archive_retrieved": True,
                        "restart_preserved_history": True,
                        "usage": r.store.get(p["id"])["usage"],
                    },
                    ensure_ascii=False,
                )
            )
        finally:
            await r.close()


asyncio.run(main())
