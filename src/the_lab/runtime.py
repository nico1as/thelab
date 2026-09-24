import asyncio
import json
import re
import time

from . import files
from .execution import Sandbox
from .model import Gemini, ModelResponseError
from .store import Store, uid


def content(text):
    return {"role": "user", "parts": [{"text": text}]}


class Runtime:
    def __init__(self, settings):
        self.s = settings
        self.root = settings.data_dir.resolve()
        self.store = Store(self.root / "control.sqlite")
        self.model = Gemini(settings)
        self.sandbox = Sandbox(settings)
        self.tasks = {}
        self.monitor_task = None
        self.closing = False

    def workspace(self, pid):
        self.store.get(pid, "project")
        return self.root / "projects" / pid

    def project(self, name, objective):
        pid = uid()
        self.store.put(
            "project",
            pid,
            {
                "name": name,
                "objective": objective,
                "paused": False,
                "budget_usd": 30.0,
                "disk_bytes": 5_000_000_000,
                "usage": {"input": 0, "output": 0},
                "disk_used": 0,
            },
            pid,
        )
        path = self.workspace(pid)
        path.mkdir(parents=True)
        files.write(path, "OBJECTIVE.md", f"# {name}\n\n{objective}\n")
        files.write(path, "STATE.md", "# État du projet\n\nLe projet vient de commencer.\n")
        files.write(path, "DECISIONS.md", "# Décisions\n\nLes décisions importantes et leurs preuves.\n")
        agent = self.agent(pid, "Directeur", "Coordinate this project with the human. " + objective)
        self.store.patch(pid, director=agent["id"])
        if objective.strip():
            self.message(pid, "human", objective, targets=[agent["id"]])
        return self.store.get(pid)

    def agent(self, pid, name, task, parent=None):
        agents = self.store.list("agent", pid)
        if len([a for a in agents if a["status"] != "closed"]) >= self.s.max_agents:
            raise ValueError(
                "Active agent capacity reached; collect and close a finished colleague first"
            )
        if not re.fullmatch(r"[\wÀ-ÿ-]{1,32}", name):
            raise ValueError("Use a short name without spaces so @mentions are unambiguous")
        if any(a["name"].casefold() == name.casefold() for a in agents):
            raise ValueError("This agent name already exists in the project")
        value = self.store.put(
            "agent",
            pid,
            {
                "name": name,
                "task": task,
                "parent": parent,
                "status": "idle",
                "activity": "Disponible",
                "history": [],
                "pending": [],
                "error": None,
                "compactions": 0,
                "summary": "",
                "next_action": "",
                "baseline": None,
            },
        )
        self.store.event(pid, "agent.created", self.public_agent(value))
        return value

    @staticmethod
    def public_agent(agent):
        return {k: v for k, v in agent.items() if k not in {"history", "pending", "baseline"}}

    def resolve(self, pid, target, *, allow_closed=False):
        for a in self.store.list("agent", pid):
            if target.casefold() in {a["id"], a["name"].casefold()}:
                if a["status"] == "closed" and not allow_closed:
                    raise ValueError(f"{a['name']} is closed; their history and files remain available")
                return a["id"]
        raise ValueError(f"Unknown agent: {target}")

    def message(
        self,
        pid,
        sender,
        text,
        targets=None,
        channel="room",
        kind="message",
        reply_to=None,
        *,
        dispatch=True,
        interrupt=False,
    ):
        p = self.store.get(pid, "project")
        if not text.strip():
            raise ValueError("Message is empty")
        targets = list(targets or [])
        # Narrative updates/results may cite colleagues without addressing them.
        # Only conversational messages infer recipients from mentions.
        mentions = (
            re.findall(r"(?<!\w)@([\wÀ-ÿ-]+)", text) if sender == "human" or kind == "message" else []
        )
        for name in mentions:
            if name.lower() == "all":
                targets += [a["id"] for a in self.store.list("agent", pid) if a["status"] != "closed"]
            else:
                try:
                    mentioned = self.resolve(pid, name, allow_closed=True)
                except ValueError:
                    if sender == "human":
                        raise
                    continue
                if self.store.get(mentioned)["status"] != "closed":
                    targets.append(mentioned)
        if sender == "human" and not targets:
            targets = [p["director"]]
        targets = list(dict.fromkeys(self.resolve(pid, t) for t in targets))
        targets = [t for t in targets if t != sender]
        if channel != "room":
            self.resolve(pid, channel)
        with self.store.transaction():
            m = self.store.put(
                "message",
                pid,
                {
                    "sender": sender,
                    "text": text,
                    "targets": targets,
                    "channel": channel,
                    "kind": kind,
                    "reply_to": reply_to,
                    "interrupt": sender == "human" or interrupt,
                },
            )
            if dispatch:
                self.store.deliver(m["id"], targets)
            self.store.event(pid, "message", m)
        if sender == "human" and kind == "decision":
            path = files.safe_path(self.workspace(pid), "DECISIONS.md")
            files.write(
                self.workspace(pid),
                "DECISIONS.md",
                path.read_text()
                + f"\n## Décision humaine — {time.strftime('%Y-%m-%d %H:%M')}\n\n{text}\n",
            )
        if dispatch:
            for aid in targets:
                self.kick(aid)
        return m

    def kick(self, aid):
        if self.closing:
            return
        a = self.store.get(aid, "agent")
        p = self.store.get(a["project_id"], "project")
        if p["paused"] or a["status"] in {"closed", "paused", "waiting_human"}:
            return
        if a["status"] == "recovering" and a.get("retry_at", 0) > time.time():
            return
        task = self.tasks.get(aid)
        if not task or task.done():
            task = asyncio.create_task(self.run(aid), name="agent-" + aid)
            self.tasks[aid] = task

            def again(_):
                if not self.closing and self.store.inbox(aid):
                    state = self.store.get(aid)["status"]
                    if state not in {"failed", "paused", "closed", "waiting_human"}:
                        self.kick(aid)

            task.add_done_callback(again)

    def update_agent(self, aid, **data):
        a = self.store.patch(aid, **data)
        self.store.event(a["project_id"], "agent.updated", self.public_agent(a))
        return a

    def account(self, pid, usage):
        p = self.store.get(pid)
        total = {k: p["usage"].get(k, 0) + usage.get(k, 0) for k in ("input", "output")}
        self.store.patch(pid, usage=total)

    def cost(self, p):
        if not (self.s.input_usd_per_million and self.s.output_usd_per_million):
            return None
        u = p["usage"]
        return (
            u["input"] * self.s.input_usd_per_million + u["output"] * self.s.output_usd_per_million
        ) / 1e6

    def budget_reason(self, pid):
        p = self.store.get(pid)
        if p.get("disk_used", 0) >= p["disk_bytes"]:
            return "Stockage du projet atteint. Modifiez la limite puis reprenez."
        cost = self.cost(p)
        if cost is not None and cost >= p["budget_usd"]:
            return "Budget estimé atteint. Modifiez la limite puis reprenez."
        return None

    def context(self, a):
        pid = a["project_id"]
        root = self.workspace(pid)
        notes = {}
        for name in files.MEMORY:
            path = files.safe_path(root, name)
            text = path.read_text() if path.exists() else "Missing; reconstruct from evidence"
            notes[name] = text[:16000] + ("\n[Read file for remainder]" if len(text) > 16000 else "")
        room = [m for m in self.store.list("message", pid, 100) if m["channel"] == "room"][-12:]
        return json.dumps(
            {
                "you": {"id": a["id"], "name": a["name"], "task": a["task"]},
                "knowledge_files": notes,
                "team": [
                    {k: x.get(k) for k in ("id", "name", "task", "status", "activity", "summary")}
                    for x in self.store.list("agent", pid)
                    if x["status"] != "closed"
                ],
                "recent_room": [{k: m[k] for k in ("sender", "text", "kind")} for m in room],
                "open_questions": [q for q in self.store.list("question", pid) if q["status"] == "open"],
                "recent_jobs": [
                    {k: j.get(k) for k in ("id", "agent_id", "command", "status", "exit_code")}
                    for j in self.store.list("job", pid, 10)
                ],
            },
            ensure_ascii=False,
        )

    def intake(self, aid):
        with self.store.transaction():
            a = self.store.get(aid)
            inbox = self.store.inbox(aid)
            if inbox:
                history = a["history"] + [
                    content(
                        "Incoming messages. Respond to direct questions; "
                        "preserve your ongoing mission unless explicitly changed:\n"
                        + json.dumps(inbox, ensure_ascii=False)
                    )
                ]
                self.store.patch(aid, history=history, reply_channel=inbox[-1]["channel"])
                self.store.consume(aid, inbox)

    async def compact(self, aid):
        a = self.store.get(aid)
        if len(json.dumps(a["history"])) <= self.s.context_chars:
            return
        self.update_agent(aid, activity="Consolidation du contexte")
        # No trailing function-call pair is discarded: compression runs only between tool rounds.
        try:
            summary, usage = await self.model.summarize(a["history"])
        except ModelResponseError as exc:
            self.account(a["project_id"], exc.diagnostic["usage"])
            self.store.event(
                a["project_id"],
                "model.response",
                {
                    "agent_id": aid,
                    "stage": "summary",
                    **exc.diagnostic,
                },
            )
            raise
        self.account(a["project_id"], usage)
        path = self.root / "history" / aid / f"{a['compactions']:04}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(a["history"], ensure_ascii=False))
        self.store.patch(
            aid,
            history=[content("Previous work handoff (original history archived):\n" + summary)],
            compactions=a["compactions"] + 1,
        )
        self.store.event(a["project_id"], "context.compacted", {"agent_id": aid, "archive": str(path)})

    async def run(self, aid):
        a = self.store.get(aid)
        pid = a["project_id"]
        self.update_agent(
            aid, status="working", activity="Lecture du projet et des messages", error=None
        )
        if a.get("baseline") is None:
            self.store.patch(
                aid,
                baseline=await asyncio.to_thread(files.snapshot, self.workspace(pid)),
                validation="unverified",
                evidence_jobs=[],
            )
        try:
            while not self.closing:
                p = self.store.get(pid)
                reason = self.budget_reason(pid)
                if p["paused"] or reason:
                    self.update_agent(aid, status="paused", activity=reason or "Projet en pause")
                    return
                if self.store.get(aid)["pending"]:
                    if await self.execute_pending(aid):
                        return
                    continue
                self.intake(aid)
                await self.compact(aid)
                # A human message can arrive during the summary request.
                self.intake(aid)
                a = self.store.get(aid)
                if not a["history"]:
                    return
                self.update_agent(aid, activity="Prépare la prochaine action")

                async def record_response(diagnostic):
                    # Empty generations may be billed too; account and journal every attempt.
                    self.account(pid, diagnostic["usage"])
                    self.store.event(pid, "model.response", {"agent_id": aid, **diagnostic})
                    if diagnostic["will_retry"]:
                        self.update_agent(
                            aid,
                            activity=f"Gemini : réponse inexploitable "
                            f"({diagnostic['finish_reason']}), nouvelle tentative {diagnostic['attempt'] + 1}"
                            f"/{self.s.model_response_attempts}",
                        )
                        if reason := self.budget_reason(pid):
                            raise RuntimeError(reason)

                response, _usage = await self.model.generate(
                    a["history"],
                    self.context(a),
                    on_response=record_response,
                    recovering=bool(a.get("provider_failures")),
                )
                calls = []
                texts = []
                for part in response.get("parts", []):
                    if part.get("function_call"):
                        calls.append({"key": uid(), **part["function_call"]})
                    elif part.get("text") and not part.get("thought"):
                        texts.append(part["text"])
                self.store.patch(
                    aid,
                    history=a["history"] + [response],
                    pending=calls,
                    provider_failures=0,
                    retry_at=None,
                    provider_incident=None,
                )
                if texts and calls:
                    channel = a.get("reply_channel", "room")
                    self.message(pid, aid, "\n".join(texts), channel=channel, kind="update")
                if not calls:
                    await self.finish(aid, "idle", "Disponible", "\n".join(texts))
                    return
        except asyncio.CancelledError:
            raise
        except ModelResponseError as exc:
            self.defer_model_response(aid, exc)
        except Exception as exc:
            self.update_agent(
                aid,
                status="failed",
                activity="Intervention ou reprise nécessaire",
                error=f"{type(exc).__name__}: {exc}",
            )
            parent = self.store.get(aid).get("parent")
            self.message(
                pid,
                aid,
                "Mon travail est conservé, mais je suis interrompu : " + str(exc),
                targets=[parent] if parent and self.store.get(parent)["status"] != "closed" else [],
                kind="error",
            )

    def defer_model_response(self, aid, exc):
        a = self.store.get(aid)
        failures = a.get("provider_failures", 0) + 1
        retryable = exc.diagnostic["retryable"]
        delay = min(30 * 2 ** min(failures - 1, 4), 300)
        retry_at = time.time() + delay if retryable else None
        activity = (
            f"Gemini : récupération automatique dans {delay} s, travail conservé"
            if retryable
            else "Gemini a bloqué la réponse ; demande à revoir"
        )
        self.update_agent(
            aid,
            status="recovering" if retryable else "paused",
            activity=activity,
            error=None,
            provider_failures=failures,
            retry_at=retry_at,
            provider_incident=exc.diagnostic,
        )
        self.store.event(
            a["project_id"],
            "model.deferred",
            {
                "agent_id": aid,
                "retry_at": retry_at,
                "failures": failures,
                "diagnostic": exc.diagnostic,
            },
        )
        if failures == 1 or not retryable:
            self.message(
                a["project_id"],
                "system",
                f"{a['name']} : {activity}.",
                channel=a.get("reply_channel", "room"),
                kind="provider",
                dispatch=False,
            )

    def retry_model_responses(self, pid):
        for a in self.store.list("agent", pid):
            if a["status"] == "recovering":
                self.kick(a["id"])

    def has_interrupt(self, aid):
        # Ordinary peer notifications are consumed on the next model turn. They
        # must not starve useful tool execution. Humans retain priority; any agent
        # can explicitly flag a correction that invalidates pending actions.
        return any(m["sender"] == "human" or m.get("interrupt", False) for m in self.store.inbox(aid))

    async def execute_pending(self, aid):
        a = self.store.get(aid)
        responses = []
        stop = False
        for call in a["pending"]:
            name, args, key = call["name"], call.get("args", {}), call["key"]
            try:
                record = self.store.get(key, "call")
            except KeyError:
                record = None
            if record and record["status"] == "done":
                result = record["result"]
            elif record:
                result = {
                    "error": "Controller interrupted this action; outcome is uncertain. "
                    "Inspect files and jobs before retrying. Command job ID, if launched: j" + key
                }
                self.store.patch(key, status="done", result=result)
            elif stop or self.has_interrupt(aid):
                result = {
                    "interrupted": "A priority message or a yield arrived; this action was NOT executed. Reassess."
                }
            else:
                self.store.put(
                    "call",
                    a["project_id"],
                    {"agent_id": aid, "name": name, "args": args, "status": "running"},
                    key,
                )
                self.update_agent(aid, activity=self.describe(name, args))
                self.store.event(
                    a["project_id"],
                    "tool.started",
                    {"id": key, "agent_id": aid, "name": name, "args": args},
                )
                try:
                    result = await self.tool(aid, name, args, key)
                except Exception as exc:
                    result = {
                        "error": f"{type(exc).__name__}: {exc}",
                        "guidance": "Inspect the cause and try an appropriate correction. Your task continues.",
                    }
                self.store.patch(key, status="done", result=result)
                self.store.event(
                    a["project_id"],
                    "tool.completed",
                    {"id": key, "agent_id": aid, "name": name, "result": result},
                )
            responses.append(
                {
                    "function_response": {
                        "name": name,
                        "response": result,
                        **({"id": call["id"]} if call.get("id") else {}),
                    }
                }
            )
            stop = stop or bool(result.get("yield"))
        current = self.store.get(aid)
        self.store.patch(
            aid, history=current["history"] + [{"role": "user", "parts": responses}], pending=[]
        )
        return stop

    @staticmethod
    def describe(name, args):
        if name == "command":
            return "$ " + args["command"][:140]
        if name in {"write_file", "edit_file"}:
            return "Modifie " + args["path"]
        return {
            "job": "Suit une commande",
            "files": "Inspecte les fichiers",
            "search_web": "Recherche sur le web",
            "spawn_agent": "Délègue une tâche",
            "chat": "Échange avec l’équipe",
            "ask_human": "Vous pose une question",
        }.get(name, name)

    async def tool(self, aid, name, args, key):
        a = self.store.get(aid)
        pid, root = a["project_id"], self.workspace(a["project_id"])
        if name == "files":
            if args["operation"] == "list":
                return {"files": await asyncio.to_thread(files.listing, root)}
            path = files.safe_path(root, args["path"])
            offset, limit = max(0, args.get("offset", 0)), min(24000, max(1, args.get("limit", 16000)))
            if path.stat().st_size > 5_000_000:
                raise ValueError("Large file: use a bounded terminal command to inspect it")
            text = path.read_text()
            return {"text": text[offset : offset + limit], "offset": offset, "total_chars": len(text)}
        if name in {"write_file", "edit_file"}:
            text = args.get("content", "")
            if name == "edit_file":
                text = files.safe_path(root, args["path"]).read_text()
                if not args["old"] or text.count(args["old"]) != 1:
                    raise ValueError("Edit does not match exactly once. Re-read the current file")
                text = text.replace(args["old"], args["new"], 1)
            files.write(root, args["path"], text)
            self.store.event(pid, "file.changed", {"agent_id": aid, "path": args["path"]})
            return {"path": args["path"], "bytes": len(text.encode())}
        if name == "command":
            jid = "j" + key
            jobs = self.store.list("job", pid)
            if len([j for j in jobs if j["status"] in {"starting", "running"}]) >= self.s.max_jobs:
                raise ValueError("Job capacity reached; inspect or stop existing jobs")
            timeout = max(0, min(args.get("timeout", 600), 86400))
            cwd = str(files.safe_path(root, args.get("cwd", ".")).relative_to(root))
            self.store.put(
                "job",
                pid,
                {
                    "agent_id": aid,
                    "command": args["command"],
                    "cwd": cwd,
                    "status": "starting",
                    "timeout": timeout,
                },
                jid,
            )
            try:
                result = await self.sandbox.start(pid, root, jid, args["command"], cwd, timeout)
                self.store.patch(jid, status=result["status"])
            except Exception as exc:
                self.store.patch(jid, status="failed", error=str(exc))
                raise
            self.store.event(pid, "job.started", self.store.get(jid))
            return {
                "job_id": jid,
                "status": result["status"],
                "next": "Use job wait to inspect output and exit status",
            }
        if name == "job":
            job = self.store.get(args["id"], "job")
            if job["project_id"] != pid:
                raise ValueError("Job belongs to another project")
            op = args["operation"]
            if op in {"stop", "input"}:
                return await self.sandbox.action(pid, job["id"], op, text=args.get("text", ""))
            end = time.monotonic() + (20 if op == "wait" else 0)
            while True:
                state = await self.sync_job(job)
                if (
                    state["status"] not in {"starting", "running"}
                    or time.monotonic() >= end
                    or self.has_interrupt(aid)
                ):
                    break
                await asyncio.sleep(0.5)
            return {**state, "output": self.sandbox.output(pid, job["id"], -16000)["text"]}
        if name == "spawn_agent":
            child = self.agent(pid, args["name"], args["task"], aid)
            self.message(
                pid, aid, f"@{child['name']} {args['task']}", targets=[child["id"]], kind="assignment"
            )
            return {"agent_id": child["id"], "name": child["name"], "shared_workspace": True}
        if name == "chat":
            m = self.message(
                pid,
                aid,
                args["text"],
                targets=args.get("notify", []),
                interrupt=args.get("interrupt", False),
            )
            return {"message_id": m["id"], "delivered_to": m["targets"]}
        if name == "read_room":
            query = args.get("query", "").casefold()
            return {
                "messages": [
                    m
                    for m in self.store.list("message", pid, 500)
                    if m["channel"] == "room" and query in m["text"].casefold()
                ][-40:]
            }
        if name == "ask_human":
            q = self.store.put(
                "question",
                pid,
                {
                    "agent_id": aid,
                    "question": args["question"],
                    "options": args.get("options", []),
                    "blocking": args["blocking"],
                    "status": "open",
                },
            )
            self.message(pid, aid, args["question"], kind="question", reply_to=q["id"])
            if args["blocking"]:
                self.update_agent(aid, status="waiting_human", activity="Attend votre réponse")
            return {"question_id": q["id"], "yield": args["blocking"]}
        if name == "close_agent":
            child = self.store.get(args["id"], "agent")
            if child["parent"] != aid:
                raise ValueError("Only the parent or human can close this agent")
            await self.agent_action(child["id"], "close")
            return {"closed": child["id"]}
        if name == "search_web":
            result, usage = await self.model.search(args["query"])
            self.account(pid, usage)
            return result
        if name == "yield_work":
            evidence = []
            for jid in args.get("evidence_jobs", []):
                j = self.store.get(jid, "job")
                if j["project_id"] != pid:
                    raise ValueError("Evidence belongs to another project")
                evidence.append(await self.sync_job(j))
            validation = (
                "reported"
                if evidence and all(j["status"] == "completed" for j in evidence)
                else "unverified"
            )
            self.store.patch(
                aid,
                next_action=args.get("next_action", ""),
                validation=validation,
                evidence_jobs=[j["id"] for j in evidence],
            )
            await self.finish(
                aid,
                "waiting_team" if args.get("waiting") else "idle",
                "Attend l’équipe" if args.get("waiting") else "Disponible",
                args["summary"],
                publish_room=True,
            )
            return {"yield": True, "validation": validation}
        raise ValueError("Unknown tool")

    async def finish(self, aid, status, activity, summary, publish_room=False):
        a = self.store.get(aid)
        diff = files.changes(
            a.get("baseline") or {},
            await asyncio.to_thread(files.snapshot, self.workspace(a["project_id"])),
        )
        self.update_agent(
            aid, status=status, activity=activity, summary=summary, changes=diff, baseline=None
        )
        if summary:
            parent = a.get("parent")
            targets = [parent] if parent and self.store.get(parent)["status"] != "closed" else []
            channel = "room" if publish_room else a.get("reply_channel", "room")
            message = self.message(
                a["project_id"],
                aid,
                summary,
                targets=targets if channel == "room" else [],
                channel=channel,
                kind="result",
            )
            self.store.patch(
                message["id"],
                changes=diff,
                validation=a.get("validation", "unverified"),
                evidence_jobs=a.get("evidence_jobs", []),
            )

    async def sync_job(self, job):
        state = await self.sandbox.inspect(job["project_id"], job["id"])
        current = self.store.get(job["id"])
        if (
            state["status"] == "missing"
            and current["status"] == "starting"
            and time.time() - current["created"] < 60
        ):
            return current
        fields = {
            k: v for k, v in state.items() if k in {"status", "exit_code", "error", "ended", "started"}
        }
        if state["status"] != current["status"]:
            self.store.patch(job["id"], **fields)
            self.store.event(job["project_id"], "job.updated", self.store.get(job["id"]))
            a = self.store.get(job["agent_id"])
            if state["status"] not in {"running", "starting"} and a["status"] != "closed":
                self.message(
                    job["project_id"],
                    "system",
                    f"Commande {job['id']} : {state['status']} "
                    f"(exit={state.get('exit_code')}). Consultez la sortie avant de conclure.",
                    targets=[a["id"]],
                    kind="job",
                )
        return self.store.get(job["id"])

    async def answer(self, qid, text):
        q = self.store.get(qid, "question")
        if q["status"] != "open":
            raise ValueError("Question already answered")
        with self.store.transaction():
            self.store.patch(qid, status="answered", answer=text)
            if self.store.get(q["agent_id"])["status"] != "paused":
                self.store.patch(q["agent_id"], status="idle")
        return self.message(
            q["project_id"], "human", text, targets=[q["agent_id"]], reply_to=qid, kind="answer"
        )

    async def agent_action(self, aid, action):
        a = self.store.get(aid, "agent")
        if action == "resume":
            if a["status"] == "closed":
                raise ValueError("Closed agents retain history; create a new colleague to continue")
            if self.store.get(a["project_id"])["paused"]:
                # A project-wide stop must be released before any colleague can
                # run. The UI labels this action as resuming the project.
                await self.project_action(a["project_id"], "resume")
                return
            if reason := self.budget_reason(a["project_id"]):
                raise ValueError(reason)
            if any(
                q["agent_id"] == aid and q["status"] == "open" and q["blocking"]
                for q in self.store.list("question", a["project_id"])
            ):
                self.update_agent(
                    aid, status="waiting_human", activity="Attend votre réponse", error=None
                )
                return
            self.update_agent(aid, status="idle", activity="Reprise demandée", error=None)
            self.message(
                a["project_id"],
                "human",
                "Reprends ta mission depuis l’état réel. Inspecte les travaux interrompus avant toute relance.",
                targets=[aid],
            )
            for child in self.store.list("agent", a["project_id"]):
                if child.get("parent") == aid and child["status"] in {"paused", "failed"}:
                    await self.agent_action(child["id"], "resume")
            return
        if action not in {"pause", "close"}:
            raise ValueError("Unknown action")
        await self.stop_agents(a["project_id"], [aid], action)

    async def stop_agents(self, pid, roots, action):
        agents = self.store.list("agent", pid)
        affected = set(roots)
        while True:
            children = {a["id"] for a in agents if a.get("parent") in affected}
            if children <= affected:
                break
            affected |= children
        tasks = []
        # Persist every stop and cancel every loop before the first await. Done
        # callbacks and job notifications must never restart a stopped colleague.
        for a in agents:
            if a["id"] not in affected or a["status"] == "closed":
                continue
            self.update_agent(
                a["id"],
                status="closed" if action == "close" else "paused",
                activity="Fermé" if action == "close" else "En pause à votre demande",
                error=None,
            )
            task = self.tasks.get(a["id"])
            if task and not task.done():
                task.cancel()
                tasks.append(task)
        if action == "close":
            for q in self.store.list("question", pid):
                if q["agent_id"] in affected and q["status"] == "open":
                    self.store.patch(q["id"], status="cancelled")
        await asyncio.gather(*tasks, return_exceptions=True)
        for j in self.store.list("job", pid):
            if j["agent_id"] in affected and j["status"] in {"starting", "running"}:
                try:
                    await self.sandbox.action(pid, j["id"], "stop")
                except (OSError, ValueError) as exc:
                    state = await self.sandbox.inspect(pid, j["id"])
                    if state["status"] == "running":
                        self.message(
                            pid,
                            "system",
                            f"Arrêt de {j['id']} non confirmé : {exc}",
                            kind="control",
                            dispatch=False,
                        )
                    elif state["status"] == "missing" and j["status"] == "starting":
                        self.store.patch(j["id"], status="stopped", error="Stopped before launch")
                        self.store.event(pid, "job.updated", self.store.get(j["id"]))

    async def project_action(self, pid, action):
        if action == "resume":
            if reason := self.budget_reason(pid):
                raise ValueError(reason)
            self.store.patch(pid, paused=False)
            for entry in self.store.list("agent", pid):
                # A parent's resume can already have resumed its descendants.
                a = self.store.get(entry["id"])
                if a["status"] in {"paused", "failed"}:
                    await self.agent_action(a["id"], "resume")
                elif self.store.inbox(a["id"]):
                    self.kick(a["id"])
        elif action == "pause":
            self.store.patch(pid, paused=True)
            await self.stop_agents(pid, [a["id"] for a in self.store.list("agent", pid)], "pause")
        else:
            raise ValueError("Unknown action")

    async def start(self):
        # Restore the persisted loop and inbox. Never replay an uncertain shell command.
        for a in self.store.list("agent", limit=10000):
            if a["status"] in {"working", "recovering"} or self.store.inbox(a["id"]):
                self.kick(a["id"])
        self.monitor_task = asyncio.create_task(self.monitor())

    async def monitor(self):
        tick = 0
        while not self.closing:
            try:
                for p in self.store.list("project"):
                    self.retry_model_responses(p["id"])
                    for job in self.store.list("job", p["id"]):
                        if job["status"] in {"running", "starting"}:
                            await self.sync_job(job)
                    if tick % 10 == 0:

                        def size(pid=p["id"]):
                            total = 0
                            for root in (self.workspace(pid), self.sandbox.control(pid)):
                                for path in root.rglob("*"):
                                    try:
                                        if path.is_file() and not path.is_symlink():
                                            total += path.stat().st_size
                                    except FileNotFoundError:
                                        pass
                            return total

                        self.store.patch(p["id"], disk_used=await asyncio.to_thread(size))
                        if not p["paused"] and self.budget_reason(p["id"]):
                            await self.project_action(p["id"], "pause")
                            self.store.event(
                                p["id"], "budget.paused", {"reason": self.budget_reason(p["id"])}
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                import logging

                logging.getLogger(__name__).exception("Monitoring failed: %s", exc)
            tick += 1
            await asyncio.sleep(1)

    async def close(self):
        self.closing = True
        tasks = list(self.tasks.values()) + ([self.monitor_task] if self.monitor_task else [])
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.model.close()
        self.store.close()
