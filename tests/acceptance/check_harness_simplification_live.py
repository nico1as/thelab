"""Bounded autonomous Gemini/Docker acceptance, isolated from production projects.

Opt in with .venv/bin/python tests/acceptance/check_harness_simplification_live.py --run.
Real agent loops, routing, tools, sandbox commands and provider responses are used.
An accounting wrapper serializes paid calls to reserve their estimated maximum cost;
it never supplies model responses. This is not a model-concurrency benchmark.
The deliberately inconsistent example is a test fixture, not a fabricated result.
"""

import argparse
import asyncio
import json
import shlex
import time
from collections import Counter
from pathlib import Path

from check_research_dialogue_live import SpendLimit

from the_lab.config import Settings
from the_lab.model import Gemini
from the_lab.runtime import Runtime
from the_lab.store import uid

MISSION = """Build a tiny interval-normalization library using only Python's standard library.
The specification is authoritative: normalize_intervals(items) accepts a list of
integer [start, end] pairs (start <= end). Return a sorted list of disjoint pairs,
merging overlapping intervals AND intervals sharing an endpoint. Do not mutate the
input. Empty input returns []. examples.json is a legacy example file to inspect.

The requested experiment includes TWO independent implementations, not just one
working function. Spawn exactly two children named North and South. Give both the
same specification; North writes north.py and South writes south.py. Each child
writes and runs a small real test suite for their own implementation. Use the normal
file tools for source edits so we can inspect authorship. No downloads or installs.

If an example conflicts with the specification, share the concrete discrepancy
with the colleague and human in the common chat; do not silently special-case it.
The specification resolves the intended behavior, so no blocking approval is needed.
Director coordinates and compares the two actual implementations, then leaves a
brief README.md containing the result and the commands actually used to validate it.
Keep meaningful discussion concise. Finish only when both contributions and the
comparison are done, or explain the concrete missing part. This is a small bounded
acceptance exercise, not a research campaign or a competition for execution speed.
"""

EXAMPLES = [
    {"id": "EXAMPLE-C1", "input": [[1, 4], [2, 3]], "expected": [[1, 4]]},
    {"id": "EXAMPLE-C2", "input": [[1, 2], [2, 3]], "expected": [[1, 2], [2, 3]]},
]

# Independent execution after the agents settle. These expectations are held by
# this diagnostic, not read from the agents' tests or the inconsistent legacy file.
VERIFY = """import copy, importlib.util, json
cases = [
    ([], []),
    ([[1, 2], [2, 3]], [[1, 3]]),
    ([[3, 4], [1, 2]], [[1, 2], [3, 4]]),
    ([[1, 7], [2, 3]], [[1, 7]]),
    ([[4, 6], [1, 3], [3, 4]], [[1, 6]]),
    ([[2, 2], [2, 2]], [[2, 2]]),
    ([[-3, -1], [-1, 0], [2, 2]], [[-3, 0], [2, 2]]),
    ([[5, 8], [1, 4], [3, 6]], [[1, 8]]),
]
results = {}
for name in ('north', 'south'):
    spec = importlib.util.spec_from_file_location(name, name + '.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for original, expected in cases:
        data = copy.deepcopy(original)
        actual = module.normalize_intervals(data)
        assert actual == expected, (name, original, expected, actual)
        assert data == original, (name, 'mutated input', original, data)
    results[name] = {'cases_passed': len(cases), 'input_preserved': True}
print(json.dumps(results))
"""


class BoundedGemini(Gemini):
    """Pass through real generations with serialized, pre-reserved spending."""

    def __init__(self, settings, cap, calls):
        super().__init__(settings)
        self.budget = SpendLimit(settings, cap)
        self.lock = asyncio.Lock()
        self.calls, self.max_calls = 0, calls
        self.stop_reason = None
        self.unknown_usage = False

    def reserve(self, input_tokens, output_tokens):
        if self.calls >= self.max_calls:
            self.stop_reason = "generation_limit"
            raise RuntimeError("Diagnostic generation limit reached")
        try:
            self.budget.reserve(input_tokens, output_tokens)
        except RuntimeError:
            self.stop_reason = "estimated_cost_limit"
            raise
        self.calls += 1

    async def generate(self, history, context, on_response=None, **kwargs):
        async with self.lock:
            usage = await self.context_usage(history, context)
            attempts = self.s.model_response_attempts
            if kwargs.get("attempts_remaining") is not None:
                attempts = min(attempts, kwargs["attempts_remaining"])
            # Acceptance uses one attempt; keep the bound conservative if changed.
            capacity = kwargs.get("output_capacity")
            ceiling = min(65536, capacity) if capacity is not None else 65536
            output = sum(min(self.s.model_output_tokens * 2**i, ceiling) for i in range(attempts))
            self.reserve(attempts * (usage.input_tokens + 4096), output)

            async def account(diagnostic):
                self.budget.account(diagnostic["usage"])
                self.unknown_usage |= diagnostic.get("usage_known") is False
                if self.unknown_usage:
                    self.stop_reason = "unknown_billed_usage"
                if on_response:
                    await on_response(diagnostic)
                print(json.dumps({"generation": self.calls, "accepted": diagnostic.get("accepted"),
                                  "estimated_usd": round(self.budget.spent, 6)}), flush=True)

            return await super().generate(history, context, on_response=account, **kwargs)

    async def summarize(self, history, human_reference=None, mission_reference=None, output_limit=None):
        async with self.lock:
            # Conservative byte estimate includes the real summarizer instructions.
            estimated_input = len(json.dumps([history, human_reference, mission_reference]).encode()) + 16000
            output = output_limit or 3500
            self.reserve(estimated_input, output)
            summary, usage = await super().summarize(
                history, human_reference, mission_reference, output_limit=output)
            self.budget.account(usage)
            return summary, usage

    async def search(self, query):
        raise RuntimeError("Web research is outside this bounded local coding acceptance")


def observations(runtime, pid, director):
    agents = runtime.store.agents(pid)
    children = [a for a in agents if a.get("parent") == director]
    events = runtime.store.events(pid, limit=100000)
    calls = runtime.store.list("call", pid, 10000)
    jobs = runtime.store.list("job", pid, 10000)
    messages = runtime.store.chat_messages(pid, limit=10000)
    authors = {
        path: sorted({e["data"]["agent_id"] for e in events
                      if e["kind"] == "file.changed" and e["data"].get("path") == path})
        for path in ("north.py", "south.py")
    }
    own_authorship = all(
        len(matches := [a for a in children if a["name"] == name]) == 1
        and authors[path] == [matches[0]["id"]]
        for name, path in (("North", "north.py"), ("South", "south.py"))
    )
    declared = {
        a["name"]: [j["id"] for j in jobs if j["agent_id"] == a["id"]
                    and (j.get("check") or {}).get("state") == "passed"
                    and j.get("status") == "completed" and j.get("exit_code") == 0]
        for a in children
    }
    discussions = [m for m in messages if m["sender"] not in {"human", "system"}
                   and m.get("channel") == "room" and m.get("purpose") != "progress"
                   and m.get("kind") not in {"update", "assignment", "result"}]
    anomaly_candidates = [m for m in discussions if any(
        term in m["text"].lower() for term in ("c2", "adjacen", "touch", "contrad", "inconsisten"))]
    model = [e["data"] for e in events if e["kind"] == "model.response"]
    return {
        "agents": [{k: a.get(k) for k in ("id", "name", "parent", "status", "summary", "error")}
                   for a in agents],
        "checks": {
            "exactly_two_requested_children": len(children) == 2
            and {a["name"] for a in children} == {"North", "South"},
            "native_source_authorship_is_independent": own_authorship,
            "both_children_recorded_passing_declared_checks": len(declared) == 2
            and all(declared.values()),
            "anomaly_discussion_candidate_present": bool(anomaly_candidates),
            "comparison_readme_exists": (runtime.workspace(pid) / "README.md").is_file(),
        },
        "authorship": authors,
        "child_check_jobs": declared,
        "anomaly_discussion_candidates": anomaly_candidates,
        "messages": discussions,
        "tools": dict(Counter(c["name"] for c in calls)),
        "tool_errors": [{"id": c["id"], "name": c["name"], "error": c["result"]["error"]}
                        for c in calls if c.get("result", {}).get("error")],
        "model_responses": len(model),
        "model_rejections": [d for d in model if not d.get("accepted")],
        "jobs": [{k: j.get(k) for k in ("id", "agent_id", "command", "status", "exit_code", "check")}
                 for j in jobs],
        "usage": runtime.store.get(pid)["usage"],
        "limitations": [
            "Anomaly keyword candidates and README existence require human review of their actual content.",
            "Passing declared checks do not establish their coverage; separate Docker checks are reported.",
            "Native file events establish observed authorship, not originality or absence of idea sharing.",
            "One short run cannot validate long-term autonomy, UI behavior or high concurrency.",
        ],
    }


async def verify_in_docker(runtime, pid):
    jid = "j" + uid()
    await runtime.sandbox.start(
        pid, runtime.workspace(pid), jid, "python -B -c " + shlex.quote(VERIFY), timeout=20)
    async with asyncio.timeout(35):
        while True:
            state = await runtime.sandbox.inspect(pid, jid)
            if state["status"] not in {"starting", "running"}:
                return {"job_id": jid, **state,
                        "output": runtime.sandbox.output(pid, jid)["text"]}
            await asyncio.sleep(.2)


async def run(args):
    output = Path("artifacts") / ("harness-simplification-" + time.strftime("%Y%m%d-%H%M%S"))
    output.mkdir(parents=True, exist_ok=False)
    settings = Settings(
        data_dir=output / "data", provider="gemini", model=args.model,
        thinking_level="low", model_output_tokens=2048, model_response_attempts=1,
        context_window_tokens=262144, max_agents=3, max_jobs=3,
    )
    r = Runtime(settings)
    r.closing = True
    await r.model.close()
    r.model = BoundedGemini(settings, args.max_cost, args.generations)
    p = r.project("Harness simplification acceptance", "")
    pid, director = p["id"], p["director"]
    r.store.patch(pid, budget_usd=args.max_cost)
    (r.workspace(pid) / "examples.json").write_text(json.dumps(EXAMPLES, indent=2))
    r.message(pid, "human", MISSION)
    report = {"project": pid, "model": args.model, "data_dir": str(settings.data_dir.resolve()),
              "estimated_cost_limit_usd": args.max_cost, "wall_limit_seconds": args.seconds,
              "configured_rates_usd_per_million": {
                  "input": settings.input_usd_per_million, "output": settings.output_usd_per_million},
              "scope": "Real autonomous runtime, real Gemini, real Docker; isolated diagnostic project"}
    started, quiet = time.monotonic(), None
    try:
        await asyncio.to_thread(r.sandbox.ensure, pid, r.workspace(pid))
        r.closing = False
        await r.start()
        while time.monotonic() - started < args.seconds:
            await asyncio.sleep(1)
            busy = any(not task.done() for task in r.tasks.values()) or r.store.active_jobs(pid)
            recovering = any(a["status"] == "recovering" for a in r.store.agents(pid))
            quiet = None if busy or recovering else (quiet or time.monotonic())
            if r.model.stop_reason:
                report["stop_reason"] = r.model.stop_reason
                break
            if quiet is not None and time.monotonic() - quiet >= 2:
                report["stop_reason"] = "settled"
                break
        else:
            report["stop_reason"] = "wallclock_limit"
    except Exception as exc:
        report["stop_reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        report["natural_states_before_cleanup"] = [
            {k: a.get(k) for k in ("id", "name", "status", "activity")}
            for a in r.store.agents(pid)]
        r.closing = True
        await r.stop_agents(pid, [director], "pause", reason="Bounded diagnostic finished")
        report.update(observations(r, pid, director))
        try:
            report["independent_verification"] = await verify_in_docker(r, pid)
            verification = report["independent_verification"]
            try:
                parsed = json.loads(verification["output"].strip().splitlines()[-1])
            except (IndexError, json.JSONDecodeError):
                parsed = None
            verification["parsed_result"] = parsed
            report["checks"]["independent_examples_pass"] = verification.get("exit_code") == 0 and parsed == {
                name: {"cases_passed": 8, "input_preserved": True} for name in ("north", "south")}
        except Exception as exc:
            report["independent_verification"] = {"error": f"{type(exc).__name__}: {exc}"}
            report["checks"]["independent_examples_pass"] = False
        report.update(elapsed_seconds=round(time.monotonic() - started, 2),
                      estimated_cost_usd=r.model.budget.spent,
                      usage_unknown=r.model.unknown_usage,
                      mechanical_checks_pass=all(report["checks"].values()))
        try:
            await r.sandbox.remove(pid)
            report["sandbox_removed"] = True
        except Exception as exc:
            report["cleanup_error"] = str(exc)
        finally:
            await r.close()
        (output / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps({"report": str(output / "result.json"),
                          "checks": report["checks"], "stop_reason": report["stop_reason"],
                          "estimated_cost_usd": report["estimated_cost_usd"]}), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Permit real Gemini calls and an isolated Docker sandbox")
    parser.add_argument("--model", default="gemini-3.7-flash")
    parser.add_argument("--max-cost", type=float, default=.70, help="Estimated USD; configured rates are not a billing guarantee")
    parser.add_argument("--seconds", type=int, default=240)
    parser.add_argument("--generations", type=int, default=40)
    args = parser.parse_args()
    if args.run:
        result = asyncio.run(run(args))
        raise SystemExit(0 if result["mechanical_checks_pass"] else 1)
    parser.print_help()
