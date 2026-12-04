import asyncio
import json
import math
import re
import shlex
import time
from contextlib import asynccontextmanager

from . import agent_inference, discussions, files, message_context, storage, workbench_tools
from .assets import Assets, history_parts
from .channels import can_read, pair_channel, participants
from .communication import Communication, validate_tool_arguments
from .context_window import ContextCapacityError, complete_suffix
from .evidence import check_state, fingerprints
from .execution import Sandbox
from .explorer import Explorer
from .memory import Memory
from .model import TOOLS, ModelResponseError, transient_provider_error
from .providers import make_provider
from .resources import Resources
from .store import Store, uid
from .workbench import Workbench
from .workspace_storage import check_shared_projects

# One incident budget, shared by empty/malformed responses and transport failures.
# Provider-internal HTTP retries are separate from these generation attempts.
PROVIDER_RECOVERY_ATTEMPTS = 6


def content(text):
    return {"role": "user", "parts": [{"text": text}]}


class Runtime:
    def __init__(self, settings):
        self.s = settings
        self.root = settings.data_dir.resolve()
        check_shared_projects(settings)
        self.store = Store(self.root / "control.sqlite")
        self.memory = Memory(self.store, self.root)
        self.resources = Resources(self.store, self.root, shared_projects=settings.shared_projects)
        self.explorer = Explorer(self.store, self.root, self.resources)
        self.model = make_provider(settings)
        self.sandbox = Sandbox(settings, self.store)
        self.assets = Assets(self)
        self.workbench = Workbench(self)
        self.tasks = {}
        self.monitor_task = None
        self.closing = False
        self.inference_gate = asyncio.Event()
        self.inference_gate.set()
        self.inference_waiters = set()
        self.inference_switch_task = None
        self.inference_switch = None
        self.providers = {}
        self.local_server = None
        # The owned router has one resident-model slot. Keep complete requests
        # (including their retries) exclusive, independently of cloud requests.
        self.local_inference_lock = asyncio.Lock()
        self.local_busy = None
        self.monitor_errors = {}
        self.last_activity = time.monotonic()
        self.storage_maintenance = None

    def agent_settings(self, agent):
        a = self.store.get(agent, "agent", metadata_only=True) if isinstance(agent, str) else agent
        return agent_inference.configured(self.s, a.get("inference") or agent_inference.selection(self.s))

    def agent_inference(self, aid):
        return agent_inference.selection(self.agent_settings(aid))

    def model_for(self, aid):
        settings = self.agent_settings(aid)
        key = agent_inference.cache_key(settings)
        if key not in self.providers:
            self.providers[key] = make_provider(settings)
        return self.providers[key]

    def set_agent_inference(self, aid, updates):
        """Human API only. A running model/tool round keeps its original selection."""
        a = self.store.get(aid, "agent")
        base = self.agent_settings(a)
        selected = agent_inference.configured(base, updates)
        values = agent_inference.selection(selected)
        self.check_local_selection(a, selected)
        task = self.tasks.get(aid)
        deferred = bool((task and not task.done()) or a.get("pending"))
        self.update_agent(aid, inference_error=None,
                          **({"inference_pending": values} if deferred else {
            "inference": values, "inference_pending": None, "context_usage": None,
            "compaction_retry_tokens": 0,
        }))
        self.store.event(a["project_id"], "agent.inference_requested" if deferred else "agent.inference_changed", {
            "agent_id": aid, "actor": "human", "before": agent_inference.selection(base), "after": values,
        })
        return self.public_agent(self.store.get(aid, "agent", metadata_only=True))

    def check_local_selection(self, a, selected):
        if selected.provider == "local":
            for other in self.store.agents(a["project_id"]):
                if other["id"] == a["id"] or other["status"] == "closed":
                    continue
                configs = [self.agent_inference(other["id"]), other.get("inference_pending")]
                for config in configs:
                    if config and config["provider"] == "local" and (
                        config["local_model"], config["local_base_url"].rstrip("/")
                    ) != (selected.local_model, selected.local_base_url.rstrip("/")):
                        raise ValueError("This project already uses another local model. Select Gemini for those "
                                         "agents first and wait for that change; one local model can be mixed "
                                         "with Gemini in each team.")

    def cancel_agent_inference(self, aid):
        return self.public_agent(self.update_agent(aid, inference_pending=None))

    def freeze_inference_defaults(self):
        """Migrate older agent records before a global default is changed."""
        for a in self.store.agents(limit=10000):
            if not a.get("inference"):
                self.store.patch(a["id"], inference=agent_inference.selection(self.s))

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
                "max_agents": self.s.max_agents,
                "max_jobs": self.s.max_jobs,
                "usage": {"input": 0, "output": 0},
                "disk_used": 0,
            },
            pid,
        )
        path = self.workspace(pid)
        path.mkdir(parents=True)
        files.write(path, "OBJECTIVE.md", f"# {name}\n\n{objective}\n")
        files.write(path, "STATE.md", "# Project state\n\nThe project has just started.\n")
        files.write(
            path, "DECISIONS.md", "# Decisions\n\nImportant decisions and supporting evidence.\n"
        )
        for name in files.MEMORY:
            self.store.event(pid, "file.changed", {"agent_id": "system", **files.change_details(path, name, False)})
        agent = self.agent(pid, "Director", "Coordinate this project with the human. " + objective)
        self.store.patch(pid, director=agent["id"])
        if objective.strip():
            self.message(pid, "human", objective, targets=[agent["id"]])
        return self.store.get(pid)

    def agent(self, pid, name, task, parent=None):
        agents = self.store.agents(pid)
        if self.quota_usage(pid, "max_agents") >= self.limit(pid, "max_agents"):
            question = self.request_quota(pid, "max_agents", parent)
            raise ValueError(
                f"Active agent capacity reached. Human quota decision {question['id']}: "
                f"{question['status']}. Continue with existing colleagues or collect a finished "
                "colleague's result and put it to sleep; do not repeatedly retry the same spawn."
            )
        if not re.fullmatch(r"[\wÀ-ÿ-]{1,32}", name):
            raise ValueError("Use a short name without spaces so @mentions are unambiguous")
        if any(a["name"].casefold() == name.casefold() for a in agents):
            raise ValueError("This agent name already exists in the project")
        selected = self.agent_settings(parent) if parent else self.s
        value = self.store.put(
            "agent",
            pid,
            {
                "name": name,
                "task": task,
                "parent": parent,
                "status": "idle",
                "activity": "Available",
                "history": [],
                "pending": [],
                "error": None,
                "compactions": 0,
                "summary": "",
                "next_action": "",
                "baseline": None,
                "inference_model": agent_inference.identity(selected),
                "inference": agent_inference.selection(selected),
                "inference_pending": None,
                "room_cursor": self.store.latest_event(pid),
                "observed_event_seq": self.store.latest_event(pid),
                "waiting_for": None,
            },
        )
        self.memory.ensure(pid, [value])
        self.store.event(pid, "agent.created", self.public_agent(value))
        return value

    @staticmethod
    def public_agent(agent):
        return Store.wire_record({k: v for k, v in agent.items() if k not in {"history", "pending", "baseline"}},
                                 source='agent_changes:' + agent['id'])

    def resolve(self, pid, target, *, allow_closed=False):
        for a in self.store.agents(pid):
            if target.casefold() in {a["id"], a["name"].casefold()}:
                if a["status"] == "closed" and not allow_closed:
                    raise ValueError(f"{a['name']} is closed; their history and files remain available")
                return a["id"]
        raise ValueError(f"Unknown agent: {target}")

    def resolve_channel(self, pid, channel, actor=None):
        if channel != 'room' and not channel.startswith('dm:'):
            channel = self.resolve(pid, channel, allow_closed=True)
        for member in participants(channel):
            if member != 'human':
                self.resolve(pid, member, allow_closed=True)
        if actor not in {None, 'human', 'system'} and not can_read(channel, actor):
            raise ValueError('Private conversation is restricted to its participants')
        return channel

    def conversations(self, pid, aid=None):
        agents = self.store.agents(pid)
        tags = {'room', *(a['id'] for a in agents)}
        if aid:
            tags.update(pair_channel(aid, a['id']) for a in agents if a['id'] != aid and a['status'] != 'closed')
        else:
            with self.store.lock:
                tags.update(r[0] for r in self.store.db.execute(
                    "SELECT DISTINCT json_extract(data,'$.channel') FROM records "
                    "WHERE kind='message' AND project=? AND json_extract(data,'$.channel') LIKE 'dm:%'", (pid,)))
        return [{'channel': tag, 'participants': participants(tag)} for tag in sorted(tags)
                if aid is None or can_read(tag, aid)]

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
        infer_mentions=True,
        delivery=None,
        purpose=None,
        progress_ref=None,
        discussion_state=None,
        attachments=None,
        request_id=None,
    ):
        self.last_activity = time.monotonic()
        p = self.store.get(pid, "project")
        attachments = list(attachments or [])
        for ident in attachments:
            self.assets.get(pid, ident)
        if not text.strip() and not attachments:
            raise ValueError("Message is empty")
        if sender == "human" and request_id:
            previous = self.store.message_request(pid, request_id)
            if previous:
                if (previous["text"] != text or previous["channel"] != channel
                        or previous.get("attachments", []) != attachments):
                    raise ValueError("This message request ID was already used for a different message")
                return previous
        channel = self.resolve_channel(pid, channel, sender)
        purpose = purpose or ('progress' if kind == 'update' and sender != 'human' else 'conversation')
        if purpose not in {'progress', 'conversation'}:
            raise ValueError('Message purpose must be progress or conversation')
        if sender == 'human' and channel.startswith('dm:'):
            raise ValueError('Agent-to-agent conversations are read-only for you. Send to the selected agent\'s private chat.')
        targets = list(targets or [])
        # Narrative updates/results may cite colleagues without addressing them.
        # Only conversational messages infer recipients from mentions.
        mentions = (
            re.findall(r"(?<!\w)@([\wÀ-ÿ-]+)", text)
            if infer_mentions and channel == "room" and (sender == "human" or kind in {'message', 'idea', 'decision'})
            else []
        )
        for name in mentions:
            if name.lower() == "all":
                targets += [a["id"] for a in self.store.agents(pid) if a["status"] not in {"closed", "sleeping"}]
            else:
                try:
                    mentioned = self.resolve(pid, name, allow_closed=True)
                except ValueError:
                    if sender == "human":
                        raise
                    continue
                if self.store.get(mentioned, metadata_only=True)["status"] != "closed":
                    targets.append(mentioned)
        broadcast = channel == "room" and not reply_to and (
            not targets or any(name.lower() == "all" for name in mentions)
        )
        if channel != "room":
            members = participants(channel)
            if any(self.resolve(pid, t) not in members for t in targets):
                raise ValueError("Direct conversations can only address their participants")
            targets = targets or [m for m in members if m not in {sender, 'human'}
                                  and self.store.get(m, metadata_only=True)['status'] != 'closed']
        if reply_to and kind not in {"question", "answer"}:
            reply = self.store.get(reply_to, "message")
            if reply["project_id"] != pid or reply["channel"] != channel:
                raise ValueError("Reply must belong to this conversation")
            if infer_mentions and not targets and reply["sender"] not in {sender, "human", "system"}:
                if self.store.get(reply["sender"], metadata_only=True)["status"] != "closed":
                    targets.append(reply["sender"])
        if sender == "human" and not targets:
            targets = [p["director"]]
        targets = list(dict.fromkeys(self.resolve(pid, t) for t in targets))
        targets = [t for t in targets if t != sender]
        if purpose == 'progress':
            targets, delivery = [], 'inform'
        delivery = delivery or ("request" if targets else "inform")
        if delivery not in {"inform", "request"}:
            raise ValueError("Delivery must be inform or request")
        if delivery == "request" and not targets and sender not in {"human", "system"}:
            parent = self.store.get(sender, metadata_only=True).get("parent")
            if parent and self.store.get(parent, metadata_only=True)["status"] != "closed":
                targets = [parent]
                broadcast = False
        wake_targets = []
        if dispatch and purpose != 'progress' and delivery == 'request':
            wake_targets = [t for t in targets if (c := self.store.get(t, metadata_only=True))["status"] == "sleeping"
                            and sender in {"human", c.get("parent")}]
            if wake_targets:
                self.check_wake_capacity(pid, len(wake_targets), sender)
        with self.store.transaction():
            for target in wake_targets:
                self.wake_agent(target, sender, "Direct request", temporary=True)
            m = self.store.put(
                "message",
                pid,
                {
                    "sender": sender,
                    "sender_name": self.store.get(sender, metadata_only=True)["name"]
                    if sender not in {"human", "system"}
                    else sender,
                    "text": text,
                    "targets": targets,
                    "channel": channel,
                    "kind": kind,
                    "reply_to": reply_to,
                    "interrupt": interrupt,
                    "delivery": delivery,
                    "broadcast": broadcast,
                    "purpose": purpose,
                    "progress_ref": progress_ref,
                    "thread_id": (reply.get("thread_id") or reply["id"]) if reply_to and kind not in {"question", "answer"} else None,
                    "attachments": attachments,
                    "request_id": request_id if sender == "human" else None,
                },
            )
            if dispatch and purpose != 'progress' and (delivery == "request" or channel.startswith('dm:')):
                self.store.deliver(m["id"], targets)
            if not m["thread_id"]:
                m = self.store.patch(m["id"], thread_id=m["id"])
            if discussion_state:
                if not reply_to or purpose == 'progress' or kind in {'question', 'answer'}:
                    raise ValueError('Close or reopen a discussion with a conversational reply_to')
                discussions.set_state(self.store, pid, reply_to, sender, discussion_state, m['id'])
            self.store.event(pid, "message", m)
            if sender not in {"human", "system"} and channel == "room":
                self.store.patch(sender, _metadata_only=True, last_public_update=m["created"])
        if sender == "human" and kind == "decision" and channel == "room":
            path = files.safe_path(self.workspace(pid), "DECISIONS.md")
            self.memory.observe(pid, "DECISIONS.md")
            files.write(
                self.workspace(pid),
                "DECISIONS.md",
                path.read_text()
                + f"\n## Human decision — {time.strftime('%Y-%m-%d %H:%M')}\n\n{text}\n",
            )
            self.memory.observe(pid, "DECISIONS.md")
        if dispatch and purpose != 'progress':
            if delivery == "request":
                for aid in targets:
                    self.kick(aid)
            if channel == "room" and sender != "system" and kind != "update":
                self.signal(pid, "message", m["id"], sender=sender, reply_to=reply_to,
                            broadcast=broadcast, targets=targets, message_kind=kind)
            elif channel != "room" and kind == "message":
                self.signal(pid, "message", m["id"], sender=sender, reply_to=reply_to, channel=channel)
        return m

    def kick(self, aid):
        self.last_activity = time.monotonic()
        if self.closing:
            return
        a = self.store.get(aid, "agent", metadata_only=True)
        p = self.store.get(a["project_id"], "project")
        if p["paused"] or a["status"] in {"closed", "paused", "sleeping"}:
            return
        if a["status"] == "waiting_human" and not a.get("waiting_for"):
            return
        if a["status"] == "recovering" and a.get("retry_at", 0) > time.time():
            return
        task = self.tasks.get(aid)
        if not task or task.done():
            task = asyncio.create_task(self.run(aid), name="agent-" + aid)
            self.tasks[aid] = task

            def again(finished):
                if self.tasks.get(aid) is finished:
                    self.tasks.pop(aid, None)
                if not self.closing and self.store.inbox(aid):
                    state = self.store.get(aid)["status"]
                    if state not in {"failed", "paused", "closed"}:
                        self.kick(aid)

            task.add_done_callback(again)

    def update_agent(self, aid, **data):
        before = self.store.get(aid, metadata_only=True)
        a = self.store.patch(aid, _metadata_only=True, **data)
        self.store.event(a["project_id"], "agent.updated", self.public_agent(a))
        if a["status"] in {"failed", "paused", "closed", "sleeping"} and before["status"] != a["status"]:
            self.signal(a["project_id"], "agent", aid, status=a["status"])
        return a

    def account(self, pid, usage, *, aid=None, settings=None):
        settings = settings or (self.agent_settings(aid) if aid else self.s)
        p = self.store.get(pid)
        previous_cost = self.cost(p)
        charge = 0.0 if settings.provider == "local" else (
            (usage.get("input", 0) * settings.input_usd_per_million
             + usage.get("output", 0) * settings.output_usd_per_million) / 1e6
            if settings.input_usd_per_million and settings.output_usd_per_million else None
        )
        total = {k: p["usage"].get(k, 0) + usage.get(k, 0) for k in ("input", "output")}
        providers = p.get("usage_by_provider", {"gemini": dict(p["usage"])})
        previous = providers.get(settings.provider, {})
        providers[settings.provider] = {
            k: previous.get(k, 0) + usage.get(k, 0) for k in ("input", "output")
        }
        models = p.get("usage_by_model", {})
        key = agent_inference.identity(settings)
        previous = models.get(key, {})
        models[key] = {k: previous.get(k, 0) + usage.get(k, 0) for k in ("input", "output")}
        models[key]["estimated_cost_usd"] = (previous.get("estimated_cost_usd", 0) + charge
            if previous.get("estimated_cost_usd", 0) is not None and charge is not None else None)
        self.store.patch(pid, usage=total, usage_by_provider=providers, usage_by_model=models,
                         accrued_cost_usd=previous_cost + charge
                         if previous_cost is not None and charge is not None else None)

    def cost(self, p):
        if "accrued_cost_usd" in p:
            return p["accrued_cost_usd"]
        u = p.get("usage_by_provider", {}).get("gemini", p["usage"])
        if not any(u.values()):
            return 0.0
        if not (self.s.input_usd_per_million and self.s.output_usd_per_million):
            return None
        return (
            u["input"] * self.s.input_usd_per_million + u["output"] * self.s.output_usd_per_million
        ) / 1e6

    def budget_reason(self, pid):
        p = self.store.get(pid)
        if p.get("disk_used", 0) >= p["disk_bytes"]:
            return (
                f"Project storage limit reached ({p['disk_used'] / 1e9:.2f} GB used / "
                f"{p['disk_bytes'] / 1e9:.2f} GB allowed). Free space or update the limit, then resume."
            )
        cost = self.cost(p)
        if cost is not None and cost >= p["budget_usd"]:
            return (
                f"Estimated budget reached (${cost:.2f} / ${p['budget_usd']:.2f}). "
                "Update the limit, then resume."
            )
        return None

    def limit(self, pid, key):
        p = self.store.get(pid, "project")
        return p.get(key, getattr(self.s, key, None))

    def quota_usage(self, pid, key):
        p = self.store.get(pid, "project")
        if key == "disk_bytes":
            return p.get("disk_used", 0)
        if key == "budget_usd":
            return self.cost(p) or 0
        if key in {"max_agents", "max_jobs"}:
            kind = "agent" if key == "max_agents" else "job"
            condition = "NOT IN ('closed','sleeping')" if key == "max_agents" else "IN ('starting','running')"
            with self.store.lock:
                return self.store.db.execute(
                    "SELECT count(*) FROM records WHERE project=? AND kind IN (?,?) AND "
                    f"json_extract(data,'$.status') {condition}",
                    (pid, kind, "workbench_run" if key == "max_jobs" else kind),
                ).fetchone()[0]
        raise ValueError("Unknown adjustable quota")

    def request_quota(self, pid, key, requester=None):
        """A durable director question; no provider call is needed to request more budget."""
        used = self.quota_usage(pid, key)
        limit = self.limit(pid, key)
        requests = self.store.questions(pid, quota_key=key)
        latest = requests[-1] if requests else None
        requester = requester or self.store.get(pid)["director"]
        if latest and (
            latest["status"] == "open"
            or (latest.get("decision") in {"keep", "pause"} and latest["limit"] == limit)
        ):
            self.store.patch(
                latest["id"], requesters=list(dict.fromkeys([*latest.get("requesters", []), requester]))
            )
            return self.store.get(latest["id"])
        labels = {
            "disk_bytes": "project storage",
            "budget_usd": "estimated cost",
            "max_agents": "active agents",
            "max_jobs": "concurrent commands",
        }
        unit = "GB" if key == "disk_bytes" else "USD" if key == "budget_usd" else ""
        scale = 1e9 if key == "disk_bytes" else 1
        proposed = math.ceil(max(limit * 1.5, used * 1.25) / scale) * scale
        if key in {"max_agents", "max_jobs"}:
            proposed = min(int(limit) + 2, 32 if key == "max_agents" else 64)
        director = self.store.get(pid)["director"]
        text = (
            f"The {labels[key]} limit has been reached ({used / scale:g} / {limit / scale:g} {unit}). "
            "May I increase it? Choose a new limit, keep the current limit, or pause the project. "
            + (
                "Work remains paused until storage and cost limits allow resuming."
                if key in {"disk_bytes", "budget_usd"}
                else "The team can continue within the current limits while you decide."
            )
        )
        q = self.store.put(
            "question",
            pid,
            {
                "agent_id": director,
                "question": text,
                "options": [],
                "status": "open",
                "blocking": key in {"disk_bytes", "budget_usd"},
                "kind": "quota",
                "quota_key": key,
                "label": labels[key],
                "limit": limit,
                "used": used,
                "proposed": proposed,
                "unit": unit,
                "scale": scale,
                "requesters": [requester],
                "origin": "controller",  # UI must not imply model-generated reasoning.
            },
        )
        self.message(pid, director, text, kind="question", reply_to=q["id"], dispatch=False)
        return q

    def request_budget_decisions(self, pid):
        for key in ("disk_bytes", "budget_usd"):
            if self.quota_usage(pid, key) >= self.limit(pid, key):
                self.request_quota(pid, key)

    def resolve_satisfied_quotas(self, pid):
        for q in self.store.questions(pid, status="open"):
            if q.get("kind") == "quota" and q["status"] == "open":
                key = q["quota_key"]
                if self.quota_usage(pid, key) < self.limit(pid, key):
                    updated = self.store.patch(
                        q["id"], status="resolved", answer="Capacity available under current limits"
                    )
                    self.store.event(pid, "question.updated", updated)

    async def decide_quota(self, qid, decision, value=None):
        if decision not in {"increase", "keep", "pause"}:
            raise ValueError("Unknown quota decision")
        # No await until the answer and limit change have committed together.
        with self.store.transaction():
            q = self.store.get(qid, "question")
            if q.get("kind") != "quota" or q["status"] != "open":
                raise ValueError("This quota question is no longer open")
            pid, key = q["project_id"], q["quota_key"]
            current = self.limit(pid, key)
            if decision == "increase":
                if value is None or not math.isfinite(value) or value <= current:
                    raise ValueError("Choose a finite limit greater than the current limit")
                if key in {"disk_bytes", "max_agents", "max_jobs"}:
                    if value != int(value):
                        raise ValueError("This limit must be a whole number")
                    value = int(value)
                if key in {"max_agents", "max_jobs"} and value > (32 if key == "max_agents" else 64):
                    raise ValueError("This exceeds the supported local capacity")
                if value <= self.quota_usage(pid, key):
                    raise ValueError("The new limit must leave room above current usage")
                self.store.patch(pid, **{key: value})
                self.store.event(pid, "budget.updated", {key: value, "question_id": qid})
            self.store.patch(
                qid,
                status="answered",
                decision=decision,
                approved_value=value if decision == "increase" else None,
            )
        if decision == "pause":
            await self.project_action(pid, "pause")
        p = self.store.get(pid)
        targets = [
            a
            for a in dict.fromkeys([q["agent_id"], *q["requesters"]])
            if self.store.get(a)["status"] != "closed"
        ]
        label, scale, unit = q.get("label", key), q["scale"], q["unit"]
        text = (
            f"Quota decision: {label} increased from {current / scale:g} to {value / scale:g} {unit}. "
            "Inspect the current state before retrying interrupted work."
            if decision == "increase"
            else f"Quota decision: keep {label} at {current / scale:g} {unit}. Do not request the same increase again; "
            "adapt within this limit. "
            + ("The project is paused." if decision == "pause" or p["paused"] else "")
        )
        # Explicit recipients; an empty target set must not fall back to a closed director.
        if targets:
            self.message(pid, "human", text, targets=targets, kind="answer", reply_to=qid)
        if (
            decision == "increase"
            and p["paused"]
            and p.get("pause_cause") == "budget"
            and not self.budget_reason(pid)
        ):
            await self.project_action(pid, "resume")
        return {
            "ok": True,
            "paused": self.store.get(pid)["paused"],
            "budget_reason": self.budget_reason(pid),
        }

    @staticmethod
    def reference_window(messages, count, budget):
        # Keep the first and latest source intact, even for a long initial request or cancellation.
        selected = {m["id"] for m in messages[:1] + messages[-1:]}
        used = sum(len(m["text"]) for m in messages if m["id"] in selected)
        for m in reversed(messages[1:-1]):
            if used + len(m["text"]) > budget:
                break  # Preserve a contiguous recent window, not arbitrary shorter messages.
            selected.add(m["id"])
            used += len(m["text"])
        return {
            "messages": [
                {
                    "source": "message:" + m["id"],
                    "sender": m["sender"],
                    "targets": m.get("targets", []),
                    "delivery": m.get("delivery"),
                    "broadcast": m.get("broadcast", False),
                    "channel": m["channel"],
                    "created": m["created"],
                    "text": m["text"],
                }
                for m in messages
                if m["id"] in selected
            ],
            "omitted_messages": count - len(selected),
        }

    def human_reference(self, a):
        """Keep human words outside the recursive summary; never infer a replacement goal."""
        messages, count = self.store.human_messages(a["project_id"], a["id"])
        return {
            "project_request_at_creation": self.store.get(a["project_id"]).get("objective", ""),
            **self.reference_window(messages, count, max(6000, min(30000, self.agent_settings(a).active_context_chars // 3))),
            "interpretation": (
                "Original human messages, in chronological order, not a list of active tasks. "
                "Later explicit changes or cancellations supersede earlier requests. "
                "A correction to a method does not cancel the rest of a mission. "
                "Use these sources to check handoffs and notes, which may be incomplete or wrong. "
                "Use memory.search/read for omitted messages or ambiguity before declaring work complete. "
                "Direct messages stay in this agent's context, not shared notes."
            ),
        }

    def mission_reference(self, a):
        parent = self.store.get(a["parent"], "agent", metadata_only=True) if a.get("parent") else None
        messages, count = (
            self.store.parent_messages(a["project_id"], a["id"], parent["id"]) if parent else ([], 0)
        )

        def excerpt(text):
            limit = max(500, min(3000, self.agent_settings(a).active_context_chars // 32))
            return text[:limit] + (
                "\n[Excerpt: retrieve the full work interval from memory if needed.]"
                if len(text) > limit
                else ""
            )

        return {
            "scope": "delegated mission" if parent else "project coordination",
            "assignment_at_creation": a["task"],
            "recent_command_failures": self.store.recent_command_failures(a['project_id'], a['id']),
            "parent": {"id": parent["id"], "name": parent["name"]} if parent else None,
            "parent_instructions": self.reference_window(
                messages, count, max(3000, min(12000, self.agent_settings(a).active_context_chars // 6))
            ),
            "last_work_interval": {
                "summary": excerpt(a.get("summary", "")),
                "next_action": excerpt(a.get("next_action", "")),
                "validation": a.get("validation", "unverified"),
                "evidence_jobs": a.get("evidence_jobs", []),
            },
            "interpretation": (
                "The project goal provides direction; your own assignment defines your contribution. "
                "Later addressed human or parent instructions can revise it. Respect human decisions. "
                "General room information informs your work without replacing your assignment. "
                "Instructions addressed to another agent are context, not a reassignment to you. "
                "Track intermediate steps in your free-form working notes. A completed step does not "
                "finish your whole mission; finish your own deliverable without taking over the whole project. "
                "Old summaries and next actions are recollections, not authorization to revive cancelled work."
            ),
        }

    def context(self, a):
        pid = a["project_id"]
        settings = self.agent_settings(a)
        root = self.workspace(pid)
        notes = {}
        # Bound the supplemental context separately from the working history.
        # Full documents remain available through files/memory, never silently authoritative.
        allowance = max(300, min(6000, settings.active_context_chars // 24))
        for name in (*files.MEMORY, 'notes/procedures.md', *self.memory.paths(a["id"])):
            path = files.safe_path(root, name)
            if path.exists():
                self.memory.observe(pid, name)
                with path.open() as note:
                    text = note.read(allowance + 1)
            else:
                text = "Missing; reconstruct from evidence"
            notes[name] = text[:allowance] + (
                "\n[Excerpt: use files.read for the full note]" if len(text) > allowance else ""
            )
        questions = self.store.questions(pid)
        private_questions = {q["id"] for q in questions
                             if not can_read(q.get("channel", "room"), a['id'])}

        def shared_wait(agent):
            wait = agent.get("waiting_for")
            if wait and private_questions.intersection(wait.get("questions", [])):
                return {"reason": "Waiting for a private human answer"}
            return wait

        return json.dumps(
            {
                "you": {"id": a["id"], "name": a["name"]},
                "conversation": {
                    "channel": a.get("reply_channel", "room"),
                    "available": self.conversations(pid, a['id']),
                    "notice": "Fallback channel for standalone answers. Optional action communication uses "
                    "an explicit stable tag: room, your ID for the human DM, or a listed dm tag. "
                    "Use chat for team exchanges. Never copy private information into the room.",
                },
                "human_reference": self.human_reference(a),
                "mission_reference": self.mission_reference(a),
                "knowledge_files": notes,
                "last_tool_failure": a.get("last_tool_failure"),
                "collaboration": {
                    "room_cursor": a.get("room_cursor", 0),
                    "more_room_messages": a.get("room_has_more", False),
                    "event_cursor": a.get("observed_event_seq", 0),
                    "waiting_for": a.get("waiting_for"),
                    "return_to_sleep": a.get("return_to_sleep", False),
                    "last_wait_event": a.get("wait_outcome"),
                    "notice": "New team exchanges enter history once at work boundaries. read_room retrieves "
                    "earlier exchanges and archived progress; more_room_messages means later pages remain. "
                    "Informational messages do not require replies or reassign you. last_public_action is a "
                    "tool receipt, not a lock or proof of validation. wait_for subscribes to events; sleeping "
                    "agents require an explicit wake. return_to_sleep means answer the direct request, then finish.",
                },
                "retrieved_sources": {
                    "notice": "Last 40 source paths read or authored by you, preserved across compaction. "
                    "These are revision receipts, not current file contents. Reopen the exact path when needed. "
                    "A missing alternative path does not mean the original source is inaccessible.",
                    "files": a.get("source_reads", {}),
                },
                "environment": {
                    "cwd": "/project", "root_filesystem": "read-only; apt cannot install packages",
                    "python": "persistent /project/.thelab/venv; pip installs supported",
                    "terminal": "bash, git, curl, wget, rg, C/C++ compiler; no shell state between jobs",
                    "pdf": "pdftotext in the new sandbox image; pip pypdf fallback for older containers",
                    **({"file_metadata": "SELinux labels are host-managed. For content snapshots use "
                        "shutil.copyfile or shutil.copy; copy2/copystat also attempt extended attributes "
                        "and may cause relabel denials. Keep the destination's security label."}
                       if self.s.selinux else {}),
                    **self.sandbox.limits(pid),
                    "resource_scope": "Shared project container; GPU access is shared with host inference. "
                                      "Only the human can change these limits.",
                    "job_output_limit_bytes": self.s.job_output_bytes,
                    "inference": settings.provider, "model": settings.active_model,
                    "web_search": settings.provider in {"gemini", "gemini_api"},
                    "model_selection": "The human selects models. Children inherit your model at creation.",
                },
                "team": [
                    {
                        "id": x["id"],
                        "name": x["name"],
                        "status": x["status"],
                        "parent": x.get("parent"),
                        "model": agent_inference.identity(self.agent_settings(x)),
                        "task": x["task"],
                        "summary": x.get("public_summary", "")[:500],
                        "summary_is_excerpt": len(x.get("public_summary", "")) > 500,
                        "last_public_action": x.get("last_public_action"),
                        "waiting_for": shared_wait(x),
                    }
                    for x in self.store.agents(pid)
                    if x["status"] != "closed" and x["id"] != a["id"]
                ],
                "memory": {
                    "notebooks": self.memory.paths(a["id"]),
                    "library": "notes/",
                    "procedures": "notes/procedures.md — reusable methods with evidence; revise when stale",
                    "working": "Latest complete exchanges stay in working context. working.md is your editable task notebook.",
                    "episodes": "Original messages, jobs, tool results and archived work remain retrievable; summaries are fallible indexes.",
                    "recall": "Use memory.search/read for older notes, conversations and your archives. "
                    "Notebooks are shared files; keep direct conversations out of them unless shared explicitly.",
                },
                "resources": {
                    "coordination": self.resources.summary(pid),
                    "disk_bytes_limit": self.store.get(pid)["disk_bytes"],
                    "disk_bytes_used_last_scan": self.store.get(pid).get("disk_used", 0),
                    "estimated_cost_usd": self.cost(self.store.get(pid)),
                    "budget_usd": self.store.get(pid)["budget_usd"],
                    "max_agents": self.limit(pid, "max_agents"),
                    "max_jobs": self.limit(pid, "max_jobs"),
                    "note": "Limits are project-wide. Large downloads/installations share this space.",
                },
                "open_questions": [q for q in questions
                                   if q["status"] == "open" and can_read(q.get("channel", "room"), a['id'])],
                "recent_jobs": [
                    {**{k: j.get(k) for k in ("id", "agent_id", "command", "status", "exit_code")},
                     "check": ({"claim": j['check'].get('claim'), "paths": j['check'].get('paths', []),
                                "state_at_completion": j['check'].get('state'), "checked_at": j.get('ended'),
                                "notice": "Historical receipt, not current validation. Use job inspect to "
                                          "check current declared file revisions and read the actual output. "
                                          "Files listed do not prove test coverage or browser execution."}
                               if j.get('check') else None)}
                    for j in self.store.list("job", pid, 10)
                ],
            },
            ensure_ascii=False,
        )

    @staticmethod
    def matches_wait(a, event):
        wait = a.get("waiting_for") or {}
        kind, resource = event["type"], event["resource"]
        if not can_read(event.get('channel', 'room'), a['id']):
            return False
        if kind == "message":
            return event.get("sender") != a["id"] and (
                (event.get("channel", "room") == "room" and event.get("sender") in wait.get("agents", [])
                 and (event.get("message_kind") == "result" or a['id'] in event.get('targets', [])))
                or event.get("reply_to") in wait.get("replies", [])
            )
        return resource in wait.get({"agent": "agents", "job": "jobs", "question": "questions", "approval": "approvals"}.get(kind, ""), []) or (
            kind == "agent" and resource in wait.get("reply_agents", [])
            and event.get("status") in {"failed", "closed", "paused", "sleeping"}
        )

    @staticmethod
    def room_can_resume(a, event):
        wait = a.get("waiting_for") or {}
        return (a["status"] in {"waiting_team", "waiting_human"} and wait.get("listen_room", True)
                and event["type"] == "message" and event.get("channel", "room") == "room"
                and event.get("sender") != a["id"]
                and event.get("message_kind") in {"message", "idea", "decision"}
                and (event.get("broadcast") or a["id"] in event.get("targets", [])))

    def signal(self, pid, kind, resource, **details):
        event = {"type": kind, "resource": resource, **details}
        seq = self.store.event(pid, "collaboration.signal", event)
        for a in self.store.agents(pid):
            if a["status"] not in {"closed", "sleeping"} and a.get("waiting_for") and seq > a["waiting_for"]["after"] and self.matches_wait(a, event):
                self.wake_wait(a, {**event, "seq": seq})
            elif (a.get("waiting_for") and seq > a["waiting_for"].get("room_after", a["waiting_for"]["after"])
                  and self.room_can_resume(a, event)):
                self.wake_wait(a, {**event, "seq": seq}, retain=True)

    def wake_wait(self, a, event, *, retain=False):
        """Atomically turn a persisted subscription into one durable notification."""
        aid, pid = a["id"], a["project_id"]
        with self.store.transaction():
            current = self.store.get(aid, metadata_only=True)
            if current["status"] in {"closed", "sleeping"} or not current.get("waiting_for"):
                return
            wait = current["waiting_for"]
            observed = self.store.get(event['resource'], 'message') if retain else None
            if retain:
                self.store.patch(aid, _metadata_only=True, waiting_for={**wait, "room_after":event['seq']})
                text = ("Shared-room observation; your dependency is STILL pending: " + wait['reason']
                        + ". This notification does not assign you the observed request. "
                        "Use relevant information within your own mission; you may discuss it or return to waiting.")
            else:
                self.store.patch(aid, _metadata_only=True, waiting_for=None, wait_outcome=event)
                text = "An event you were waiting for arrived. Inspect its evidence and reassess: " + json.dumps(event, ensure_ascii=False)
            if observed and observed.get("delivery") == "request" and aid in observed.get("targets", []):
                # The original durable request is sufficient, including crash reconciliation.
                self.store.deliver(observed["id"], [aid])
            else:
                m = self.store.put("message", pid, {
                    "sender": "system", "sender_name": "system", "channel": a.get("reply_channel", "room"),
                    "kind": "event", "delivery": "inform" if retain else "request",
                    "targets": [aid], "interrupt": False,
                    "text": text, "observed_message_id": observed['id'] if observed else None,
                })
                self.store.deliver(m["id"], [aid])
                self.store.event(pid, "message", m)
            self.store.event(pid, "agent.updated", self.public_agent(self.store.get(aid, metadata_only=True)))
        self.kick(aid)

    def reconcile_wait(self, a):
        wait = a.get("waiting_for")
        if not wait or a["status"] in {"closed", "sleeping"}:
            return
        # Replay matching events only on registration/restart, never in a model polling loop.
        with self.store.lock:
            rows = self.store.db.execute(
                "SELECT seq,kind,data FROM events WHERE project=? AND kind IN ('collaboration.signal','message') AND seq>? ORDER BY seq",
                (a["project_id"], wait["after"]),
            )
            found, ambient = None, None
            for row in rows:
                event = json.loads(row["data"])
                if row["kind"] == "message":
                    # A crash can occur after the message commit and before live dispatch.
                    if event['sender'] == 'system' or event['kind'] == 'update' or event.get('purpose') == 'progress':
                        continue
                    event = {"type": "message", "resource": event['id'], "sender": event['sender'],
                             "channel": event['channel'], "reply_to": event.get('reply_to'),
                             "broadcast": event.get('broadcast', not event.get('targets')),
                             "targets": event.get('targets', []), "message_kind": event['kind']}
                if self.matches_wait(a, event):
                    found = {**event, "seq": row["seq"]}
                    break
                if row['seq'] > wait.get('room_after', wait['after']) and self.room_can_resume(a, event):
                    ambient = {**event, "seq": row['seq']}
            rows.close()
        if found:
            self.wake_wait(a, found)
            return
        for jid in wait.get("jobs", []):
            try:
                j = self.store.get(jid, "job")
            except KeyError:
                j = self.store.get(jid, "workbench_run")
            if j["status"] not in {"starting", "running"}:
                self.wake_wait(a, {"type": "job", "resource": jid, "status": j["status"]})
                return
        for approval_id in wait.get("approvals", []):
            approval = self.store.get(approval_id, "workbench_approval")
            if approval["status"] != "pending":
                self.wake_wait(a, {"type": "approval", "resource": approval_id, "status": approval["status"]})
                return
        for qid in wait.get("questions", []):
            q = self.store.get(qid, "question")
            if q["status"] != "open":
                self.wake_wait(a, {"type": "question", "resource": qid, "status": q["status"]})
                return
        for colleague in dict.fromkeys([*wait.get("agents", []), *wait.get("reply_agents", [])]):
            other = self.store.get(colleague, metadata_only=True)
            if other["status"] in {"closed", "failed", "paused", "sleeping"} or (
                colleague in wait.get("agents", []) and other["status"] == "idle"
                and other.get("last_turn_ended_at") and not self.store.inbox(colleague)
            ):
                self.wake_wait(a, {"type": "agent", "resource": colleague, "status": other["status"]})
                return
        if ambient:
            self.wake_wait(a, ambient, retain=True)

    async def inference_boundary(self, aid):
        if not self.inference_gate.is_set():
            self.inference_waiters.add(aid)
            self.update_agent(aid, activity="Waiting for model switch")
            try:
                await self.inference_gate.wait()
            finally:
                self.inference_waiters.discard(aid)
        a = self.store.get(aid, "agent")
        if a.get("inference_pending") and not a.get("pending"):
            selected = a["inference_pending"]
            try:
                self.check_local_selection(a, agent_inference.configured(self.s, selected))
            except ValueError as exc:
                # A child may have inherited the old model while the parent was
                # finishing a tool round. Keep work running on its previous model.
                self.update_agent(aid, inference_pending=None, inference_error=str(exc))
                self.store.event(a["project_id"], "agent.inference_failed", {
                    "agent_id": aid, "reason": str(exc), "requested": selected,
                })
                return
            self.update_agent(aid, inference=selected, inference_pending=None,
                              context_usage=None, compaction_retry_tokens=0)
            self.store.event(a["project_id"], "agent.inference_changed", {
                "agent_id": aid, "actor": "human", "before": a.get("inference"), "after": selected,
            })

    def intake(self, aid):
        with self.store.transaction():
            a = self.store.get(aid)
            inbox = self.store.inbox(aid)
            # Wake notifications schedule attention; they must not turn another
            # agent's request into an assignment. Also handles legacy wrappers.
            notifications = [m for m in inbox if m['sender'] == 'system' and m.get('observed_message_id')]
            incoming = [m for m in inbox if m not in notifications]
            addressed = {m["id"] for m in incoming}
            observations = {}
            for notice in notifications:
                mid = notice['observed_message_id']
                if mid in addressed or mid in observations:
                    continue
                original = self.store.get(mid, 'message')
                if original['project_id'] != a['project_id'] or original['channel'] != 'room':
                    continue
                consumed = self.store.db.execute(
                    'SELECT consumed FROM deliveries WHERE message=? AND agent=?', (mid, aid)
                ).fetchone()
                if consumed and consumed[0]:
                    continue
                if original.get('delivery') == 'request' and aid in original.get('targets', []):
                    incoming.append(original)
                    addressed.add(mid)
                else:
                    observations[mid] = original
                self.store.deliver(mid, [aid])
                self.store.consume(aid, [original])
            page = self.store.room_delta(a)
            for m in page['messages']:
                if m['id'] not in addressed:
                    observations[m['id']] = m
            ambient = sorted(observations.values(), key=lambda m: (m['created'], m['id']))
            additions = []
            if incoming:
                additions += [
                    content(
                        message_context.INCOMING
                        + json.dumps([message_context.for_model(m) for m in incoming], ensure_ascii=False)
                    )
                ]
                additions += history_parts(self, incoming, self.agent_settings(a))
                self.store.patch(aid, active_message_ids=[m["id"] for m in incoming])
                # A colleague's request must not redirect an answer to the human.
                # Peer replies have an explicit source (chat reply_to); only human
                # messages select the default human conversation.
                replies = [m for m in incoming if m["sender"] == "human"
                           and m["kind"] not in {"memory", "job", "event"}]
                if replies:
                    self.store.patch(aid, reply_channel=replies[-1]["channel"])
            self.store.consume(aid, inbox)
            if ambient:
                if notifications and a.get('waiting_for'):
                    additions.append(content(
                        "Room observation only. Your dependency is STILL pending: "
                        + a['waiting_for']['reason']
                        + ". The following messages retain their original addressees. "
                        "They do not assign you someone else's task; relevant human constraints still apply."
                    ))
                additions.append(content(
                    message_context.AMBIENT
                    + json.dumps([message_context.for_model(m) for m in ambient], ensure_ascii=False)
                ))
            self.store.patch(aid, history=a["history"] + additions,
                             room_cursor=page["cursor"], room_has_more=page["has_more"],
                             observed_event_seq=self.store.latest_event(a["project_id"]))
            if a.get('waiting_for'):
                self.store.patch(aid, waiting_for={**a['waiting_for'], 'room_after':self.store.latest_event(a['project_id'])})
        return bool(additions)

    @asynccontextmanager
    async def model_activity(self, aid, phase, label):
        """Expose provider waits, including retries; always clear them on cancellation."""
        settings = self.agent_settings(aid)
        local = settings.provider == "local"
        acquired = False
        try:
            if local:
                self.update_agent(aid, activity="Waiting for local inference capacity",
                                  model_request={"phase": "queued", "started": time.time(),
                                                 "provider": "local", "model": settings.active_model})
                await self.local_inference_lock.acquire()
                acquired = True
                self.local_busy = {"agent_id": aid, "model": settings.active_model}
                if self.local_server and settings.local_base_url.rstrip("/") == self.local_server.base_url:
                    await self.local_server.ensure()
            self.update_agent(aid, activity=label, model_request={"phase": phase, "started": time.time(),
                              "provider": settings.provider, "model": settings.active_model})
            yield
        finally:
            if acquired:
                self.local_busy = None
                self.local_inference_lock.release()
            # A stop may already have changed status/activity. Preserve that decision.
            self.update_agent(aid, model_request=None)

    def normalize_message_history(self, aid):
        """Lossless repair of legacy metadata-heavy intake, before any provider call."""
        a = self.store.get(aid)

        def authorize(message):
            try:
                original = self.store.get(message.get("id", ""), "message")
            except KeyError:
                return False
            return (original["project_id"] == a["project_id"]
                    and can_read(original["channel"], aid)
                    and all(message.get(k) == original.get(k) for k in ("sender", "channel", "text")))

        history = message_context.normalize_history(a["history"], authorize)
        if history == a["history"]:
            return a
        # Timestamp names are separate from sequential compaction archives.
        path = self.root / "history" / aid / f"{time.time_ns()}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x") as output:
            json.dump(a["history"], output, ensure_ascii=False)
        with self.store.transaction():
            self.store.patch(aid, history=history, context_usage=None, compaction_retry_tokens=0)
            self.store.event(a["project_id"], "context.metadata_normalized", {
                "agent_id": aid, "source": f"archive:{aid}:{path.stem}",
                "before_chars": len(json.dumps(a["history"], ensure_ascii=False)),
                "after_chars": len(json.dumps(history, ensure_ascii=False)),
            })
        return self.store.get(aid)

    async def summarize_preserved(self, a, history):
        """Bound every summary request by the destination model's capacity.

        A model switch can shrink the window dramatically. Summarizing the whole
        old history with the new model first defeats the purpose of compaction.
        Intermediate summaries are never installed as the working history.
        """
        aid, settings = a["id"], self.agent_settings(a)
        model = self.model_for(aid)
        window = settings.local_context_tokens if settings.provider == "local" else settings.context_window_tokens
        if settings.provider == "local":
            async with self.model_activity(aid, "context", "Checking destination model capacity"):
                try:
                    window = await model.effective_window()
                except Exception:
                    # Compatible custom servers may not have /props. The owned
                    # router's actual configured window is known even before load.
                    if self.local_server and settings.local_base_url.rstrip('/') == self.local_server.base_url:
                        window = min(window, 32768)
        output = agent_inference.summary_output_tokens(settings, a)
        human, mission = self.human_reference(a), self.mission_reference(a)
        reference_bytes = len(json.dumps({"human": human, "mission": mission}).encode())
        # One byte per token is deliberately conservative. Leave room for both
        # summary instructions and JSON escaping of quoted transcript fragments.
        budget = (window - output - reference_bytes - 4096) // 2
        if budget < 1024:
            raise ContextCapacityError("The selected model cannot hold the mission references and a summary. "
                                       "Select a larger context; the original history is preserved.")
        current = history
        previous_size = None
        for reduction in range(8):
            parts = list(agent_inference.summary_chunks(current, budget))
            summaries = []
            for index, part in enumerate(parts):
                if reason := self.budget_reason(a["project_id"]):
                    raise RuntimeError(reason)
                try:
                    async with self.model_activity(aid, "compaction",
                            f"Preparing {settings.active_model} context · part {index + 1}/{len(parts)}"):
                        summary, usage = await model.summarize(part, human, mission, output_limit=output)
                except ModelResponseError as exc:
                    exc.diagnostic.update(stage="summary", provider=settings.provider, model=settings.active_model)
                    self.account(a["project_id"], exc.diagnostic["usage"], settings=settings)
                    self.store.event(a["project_id"], "model.response", {"agent_id": aid, **exc.diagnostic})
                    raise
                self.account(a["project_id"], usage, settings=settings)
                self.store.event(a["project_id"], "model.response", {
                    "agent_id": aid, "stage": "summary", "provider": settings.provider,
                    "model": settings.active_model, "usage": usage, "accepted": True,
                    "summary_part": index + 1, "summary_parts": len(parts), "reduction": reduction,
                })
                summaries.append(content(summary))
            if len(summaries) == 1:
                return summaries[0]["parts"][0]["text"]
            size = len(json.dumps(summaries).encode())
            if previous_size is not None and size >= previous_size:
                raise ContextCapacityError("Summaries did not reduce the preserved history enough for this model. "
                                           "Choose a larger context; original evidence is intact.")
            previous_size, current = size, summaries
        raise ContextCapacityError("The selected context is too small for a reliable handoff. "
                                   "Original history is intact; choose a larger context.")

    async def compact(self, aid):
        a = self.normalize_message_history(aid)
        settings, model = self.agent_settings(a), self.model_for(aid)
        identity = agent_inference.identity(settings)
        previous = a.get("inference_model", identity)
        # A new agent may receive its first human message after a model switch.
        # Plain input has no provider-specific state: preserve it verbatim instead
        # of spending a generation interpreting a task that has not even started.
        has_model_work = any(turn.get("role") in {"model", "assistant"} for turn in a["history"])
        if previous != identity and has_model_work:
            # Tool signatures are provider/model-specific. Archive the original and
            # hand off facts in text rather than replaying foreign signed tool turns.
            prefix, unseen = agent_inference.handoff_parts(a["history"])
            summary = await self.summarize_preserved(a, prefix)
            self.save_compaction(a, summary, unseen)
            a = self.store.get(aid)
        self.store.patch(aid, inference_model=identity)
        context = self.context(a)
        async with self.model_activity(aid, "context", "Checking working context"):
            usage = await model.context_usage(a['history'], context)
        self.store.patch(aid, context_usage={**usage.public(), 'measured_at': time.time()})
        if usage.input_limit < 2048:
            raise ContextCapacityError('The context window leaves too little room after reserving model output. '
                                       'Increase context tokens or reduce the output limit; work is preserved.')
        if not usage.pressure:
            return context
        if usage.fits and usage.input_tokens < a.get('compaction_retry_tokens', 0):
            return context
        # Aim to free substantial space, but NEVER drop the latest complete round
        # merely because one result is larger than the desired suffix.
        target_chars = int(len(json.dumps(a['history'])) *
                           min(.5, usage.input_limit * .35 / max(1, usage.input_tokens)))
        prefix, recent = self.compaction_parts(a["history"], target_chars)
        if not prefix:
            if usage.fits:
                return context  # All of this is current work. Nothing safely old enough yet.
            raise ContextCapacityError('Current work exceeds the model context window. History is intact; '
                             'increase the context token limit or choose a larger-context model. '
                             'The latest evidence was not discarded.')
        self.update_agent(aid, activity="Summarizing older work; keeping latest evidence")
        summary = await self.summarize_preserved(a, prefix)
        candidate = [self.handoff(a, summary), *recent]
        async with self.model_activity(aid, "context", "Checking compacted context"):
            after = await model.context_usage(candidate, context)
        if not after.fits or after.input_tokens >= usage.input_tokens:
            # A poor summary must never replace good evidence or trigger a retry loop.
            self.store.event(a['project_id'], 'context.compaction_skipped', {
                'agent_id': aid, 'reason': 'summary did not free enough space',
                'before': usage.public(), 'after': after.public(),
            })
            if usage.fits:
                self.store.patch(aid, compaction_retry_tokens=usage.next_compaction_tokens)
                return context
            raise ContextCapacityError('Context is full and the summary did not free enough space. '
                             'Original history preserved; increase the context token limit.')
        self.save_compaction(a, summary, recent, pressure={
            'before': usage.public(), 'after': after.public(),
            'retained_turns': len(recent), 'summarized_turns': len(prefix),
        })
        self.store.patch(aid, context_usage={**after.public(), 'measured_at': time.time()},
                         compaction_retry_tokens=after.next_compaction_tokens)
        await asyncio.to_thread(self.memory.sync, a["project_id"])
        return context

    def save_compaction(self, a, summary, recent, pressure=None):
        aid = a["id"]
        path = self.root / "history" / aid / f"{a['compactions']:04}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(a["history"], ensure_ascii=False))
        self.store.patch(
            aid,
            history=[self.handoff(a, summary), *recent],
            compactions=a["compactions"] + 1,
            summary_output_limit=None,
            compaction_retry_tokens=0,
        )
        self.store.event(a["project_id"], "context.compacted", {
            "agent_id": aid, "archive": str(path), **(pressure or {}),
        })

    @staticmethod
    def handoff(a, summary):
        return content(
            "Earlier work, not a new assignment or an authoritative replacement for sources. "
            f"Use memory.read source=archive:{a['id']}:{a['compactions']:04} for the original. "
            "The complete recent exchanges below remain your current work. Continue from them; "
            "do not restart discovery because older work was summarized. Preserve direct conversation boundaries.\n"
            + summary
        )

    @staticmethod
    def compaction_parts(history, tail_chars):
        return complete_suffix(history, tail_chars)

    async def run(self, aid):
        a = self.store.get(aid)
        pid = a["project_id"]
        if a["status"] in {"sleeping", "closed", "paused"} or self.store.get(pid)["paused"]:
            return
        if a.get('provider_attempts', 0) >= PROVIDER_RECOVERY_ATTEMPTS:
            # A lifecycle wake or restart must not silently reopen an exhausted incident.
            self.update_agent(aid, status='paused', retry_at=None,
                              activity='Provider recovery exhausted; review the model or request, then resume')
            return
        self.update_agent(aid, status="working", activity="Reading the project and messages", error=None)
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
                    if reason:
                        self.request_budget_decisions(pid)
                    self.update_agent(aid, status="paused", activity=reason or "Project paused")
                    return
                if self.store.get(aid)["pending"]:
                    if await self.execute_pending(aid):
                        return
                    continue
                await self.inference_boundary(aid)
                self.intake(aid)
                prepared_context = await self.compact(aid)
                # Work on the measured snapshot. Ambient messages remain durably queued
                # for the next action; continuously draining them here can starve generation.
                if self.has_conversation(aid):
                    continue  # Include addressed input that arrived during context preparation.
                a = self.store.get(aid)
                settings, model = self.agent_settings(a), self.model_for(aid)
                if not a["history"]:
                    return
                self.update_agent(aid, activity="Preparing the next action")
                turn_id = uid()
                self.store.patch(aid, turn_id=turn_id)

                async def record_response(diagnostic):
                    # Empty generations may be billed too; account and journal every attempt.
                    self.account(pid, diagnostic["usage"], settings=settings)
                    self.store.event(pid, "model.response", {"agent_id": aid, **diagnostic,
                                     "provider": settings.provider, "model": settings.active_model,
                                     "turn_id": turn_id, "source_message_ids": a.get("active_message_ids", [])})
                    if diagnostic["will_retry"]:
                        detail = (
                            "empty response"
                            if diagnostic.get("failure_kind") == "empty_response"
                            else "invalid communication fields"
                            if diagnostic.get("failure_kind") == "invalid_communication"
                            else "invalid tool arguments"
                            if diagnostic.get("failure_kind") == "invalid_tool_call"
                            else f"unusable response ({diagnostic['finish_reason']})"
                        )
                        self.update_agent(
                            aid,
                            activity=f"{settings.active_model}: {detail}, retry {diagnostic['attempt'] + 1}"
                            f"/{settings.model_response_attempts}",
                        )
                        if reason := self.budget_reason(pid):
                            raise RuntimeError(reason)

                async with self.model_activity(aid, "generation", f"Waiting for {settings.active_model}"):
                    response, _usage = await model.generate(
                        a["history"],
                        prepared_context,
                        on_response=record_response,
                        recovering=bool(a.get("provider_failures")),
                        attempts_remaining=PROVIDER_RECOVERY_ATTEMPTS - a.get('provider_attempts', 0),
                        output_capacity=a['context_usage']['output_capacity'],
                    )
                calls = []
                texts = []
                for part in response.get("parts", []):
                    if part.get("function_call"):
                        calls.append({"key": uid(), **part["function_call"], "turn_id": turn_id,
                                      "source_message_ids": a.get("active_message_ids", []),
                                      "channel": a.get("reply_channel", "room")})
                    elif part.get("text") and not part.get("thought"):
                        texts.append(part["text"])
                self.store.patch(
                    aid,
                    history=a["history"] + [response],
                    pending=calls,
                    provider_failures=0,
                    provider_attempts=0,
                    retry_at=None,
                    provider_incident=None,
                )
                if texts and calls:
                    channel = a.get("reply_channel", "room")
                    # Tool presence says nothing about whether text answers the human.
                    # Public intentions are explicitly posted with chat(audience=intention).
                    self.message(
                        pid, aid, "\n".join(texts), channel=channel, kind="message"
                    )
                if not calls:
                    await self.finish(aid, "idle", "Available", "\n".join(texts))
                    return
        except asyncio.CancelledError:
            raise
        except ContextCapacityError as exc:
            self.store.event(pid, 'context.blocked', {'agent_id': aid, 'reason': str(exc)})
            question = next((q for q in self.store.questions(pid, status='open', agent_id=aid)
                             if q.get('kind') == 'context'), None)
            if question is None:
                result = await self.tool(aid, 'ask_human', {
                    'question': str(exc) + ' Work and original evidence are preserved. '
                    'Review the context settings below, then retry this agent when ready.',
                    'options': [], 'blocking': True,
                }, uid())
                question = self.store.patch(result['question_id'], kind='context')
            # There is no room for independent work until capacity is restored.
            self.update_agent(aid, status='waiting_human', activity='Context capacity needs your decision',
                              waiting_for={'questions':[question['id']],
                                           'after':self.store.latest_event(pid), 'listen_room':False,
                                           'reason':str(exc), 'return_status':'waiting_human'})
        except ModelResponseError as exc:
            self.defer_model_response(aid, exc)
        except Exception as exc:
            if transient_provider_error(exc):
                self.defer_model_response(
                    aid,
                    ModelResponseError(
                        str(exc),
                        {
                            "retryable": True,
                            "attempt": getattr(exc, 'provider_attempts', 1),
                            "failure_kind": "transport",
                            "finish_reason": type(exc).__name__,
                            "usage": {"input": 0, "output": 0},
                            "message": str(exc) or type(exc).__name__,
                        },
                    ),
                )
                return
            self.update_agent(
                aid,
                status="failed",
                activity="Intervention or resume required",
                error=f"{type(exc).__name__}: {exc}",
            )
            parent = self.store.get(aid).get("parent")
            self.message(
                pid,
                aid,
                "My work is preserved, but I was interrupted: " + type(exc).__name__ + ": " + str(exc),
                targets=[parent] if parent and self.store.get(parent)["status"] != "closed" else [],
                kind="error",
            )

    def defer_model_response(self, aid, exc):
        a = self.store.get(aid, metadata_only=True)
        failures = a.get("provider_failures", 0) + 1
        attempts = a.get('provider_attempts', 0) + max(1, exc.diagnostic.get('attempt', 1))
        exhausted = attempts >= PROVIDER_RECOVERY_ATTEMPTS
        retryable = exc.diagnostic["retryable"] and not exhausted
        delay = min(30 * 2 ** min(failures - 1, 4), 300)
        retry_at = time.time() + delay if retryable else None
        summary_limit = a.get("summary_output_limit")
        detail = ""
        if exc.diagnostic.get("stage") == "summary" and exc.diagnostic["finish_reason"] == "MAX_TOKENS":
            # Persist the larger ceiling across recovery/restart; never install a truncated handoff.
            previous_limit = exc.diagnostic["max_output_tokens"]
            summary_limit = agent_inference.summary_output_tokens(
                self.agent_settings(aid), {"summary_output_limit": previous_limit * 2})
            detail = f"Summary exceeded {previous_limit:,} output tokens"
            if summary_limit > previous_limit:
                detail += f"; next summary allows {summary_limit:,}"
            else:
                # The configured response cap is a human limit. Repeating the
                # same truncated request cannot increase it or repair the handoff.
                retryable = False
                retry_at = None
                detail += "; increase the model response limit, then resume. Original history preserved"
        activity = (
            f"{self.agent_settings(aid).active_model}: " + (detail + ". " if detail else "")
            + f"automatic recovery in {delay}s; work preserved"
            if retryable
            else detail or "The model blocked the response; review the request"
        )
        if exhausted and exc.diagnostic["retryable"]:
            activity = ((detail + ". " if detail else "")
                        + f"Provider recovery paused after {attempts} attempts; work preserved. "
                        "Review the model or request, then resume")
        self.update_agent(
            aid,
            status="recovering" if retryable else "paused",
            activity=activity,
            error=None,
            provider_failures=failures,
            provider_attempts=attempts,
            retry_at=retry_at,
            provider_incident=exc.diagnostic,
            summary_output_limit=summary_limit,
        )
        self.store.event(
            a["project_id"],
            "model.deferred",
            {
                "agent_id": aid,
                "retry_at": retry_at,
                "failures": failures,
                "attempts": attempts,
                "attempt_limit": PROVIDER_RECOVERY_ATTEMPTS,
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
        for a in self.store.agents(pid):
            if a["status"] == "recovering":
                self.kick(a["id"])

    def has_interrupt(self, aid):
        # Conversation is consumed at the next complete tool-round boundary.
        # Only an explicit invalidation cancels queued tools. Pause/Stop controls
        # cancel the loop separately; never classify natural language by keywords.
        return any(m.get("interrupt", False) for m in self.store.inbox(aid))

    def has_conversation(self, aid):
        """A request releases an idle wait, without cancelling a running process or planned tools."""
        return any((m["sender"] != "system" and m.get('delivery', 'request') == 'request') or m.get("interrupt", False)
                   for m in self.store.inbox(aid))

    def conversation_for_reply(self, agent, message_id):
        source = self.store.get(message_id, 'message')
        if source['project_id'] != agent['project_id'] or not can_read(source['channel'], agent['id']):
            raise ValueError('Reply source belongs to another conversation')
        return source['channel']

    def publish_communication(self, agent, value, *, call_id=None):
        """Use the existing durable chat transport; publish each action's fields once."""
        # Calls persisted before explicit per-action routing keep their original scope.
        # New provider responses must include channel (validated before acceptance).
        legacy = isinstance(value, dict) and 'channel' not in value
        communication = Communication.model_validate(
            {**value, 'channel': agent.get('reply_channel', 'room')} if legacy else value)
        aid, pid = agent['id'], agent['project_id']
        channel = self.resolve_channel(pid, communication.channel, aid)
        messages = []
        for share in communication.share:
            for target in share.notify:
                self.resolve(pid, target)
            if share.reply_to:
                source = self.store.get(share.reply_to, 'message')
                if source['project_id'] != pid or source['channel'] != 'room':
                    raise ValueError('Team shares can only reply to a public room message')
        # All routing must succeed together. Never leak part of a private exchange
        # or execute an action whose accompanying message was rejected.
        with self.store.transaction():
            if communication.strategy.strip():
                messages.append(self.message(pid, aid, communication.strategy, channel=channel,
                                             kind='update', infer_mentions=False, delivery='inform'))
            if communication.natural_speech.strip():
                messages.append(self.message(pid, aid, communication.natural_speech,
                                             channel=channel, infer_mentions=False, delivery='inform',
                                             purpose='conversation' if channel.startswith('dm:') else 'progress'))
            for share in communication.share:
                # One action may redundantly emit the same status as progress and share.
                # Keep its team delivery, but attach the duplicate display to the progress.
                progress_ref = next((m['id'] for m in messages
                                     if m['channel'] == 'room' and m['purpose'] == 'progress'
                                     and ' '.join(m['text'].split()) == ' '.join(share.text.split())), None)
                messages.append(self.message(
                    pid, aid, share.text, targets=share.notify, reply_to=share.reply_to or None,
                    infer_mentions=False, delivery='request' if share.notify else 'inform',
                    progress_ref=progress_ref if not share.notify and not share.reply_to else None,
                ))
            if not legacy:
                self.store.patch(aid, reply_channel=channel)
            if call_id:
                for message in messages:
                    if message.get('purpose') == 'progress':
                        self.store.patch(message['id'], action_call=call_id)
        return [m['id'] for m in messages]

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
                    "Inspect files and jobs before retrying.",
                    "job_id": "j" + key if name == "command" else args.get("id") if name == "job" else None
                }
                self.store.patch(key, status="done", result=result)
                public_action = a.get('last_public_action')
                if public_action and public_action['call_id'] == key:
                    self.update_agent(aid, last_public_action={**public_action, 'status': 'interrupted',
                                                             'finished': time.time()})
            elif stop or self.has_interrupt(aid):
                result = {
                    "interrupted": "A priority message or a yield arrived; this action was NOT executed. Reassess."
                }
            else:
                self.store.put(
                    "call",
                    a["project_id"],
                    {"agent_id": aid, "name": name, "args": args, "status": "running",
                     "turn_id": call.get("turn_id"),
                     "source_message_ids": call.get("source_message_ids", a.get("active_message_ids", [])),
                     "channel": call.get("channel", a.get("reply_channel", "room"))},
                    key,
                )
                publications = []
                public_action = None
                result = None
                try:
                    validate_tool_arguments([{'function_call': {'name': name, 'args': args}}], TOOLS)
                    self.update_agent(aid, activity=self.describe(name, args))
                    self.store.event(
                        a["project_id"], "tool.started",
                        {"id": key, "agent_id": aid, "name": name, "args": args},
                    )
                    action_args = {k: v for k, v in args.items() if k != 'communication'}
                    publications = (self.publish_communication(self.store.get(aid, metadata_only=True), args['communication'], call_id=key)
                                    if 'communication' in args else [])
                    # Only explicitly public work becomes peer context. Never copy
                    # activity strings, command bodies or private tool arguments.
                    if args.get('communication', {}).get('channel') == 'room':
                        public_action = {'call_id': key, 'tool': name, 'status': 'running',
                                         'started': time.time(),
                                         **{k: args[k] for k in ('path', 'action') if k in args}}
                        self.update_agent(aid, last_public_action=public_action)
                    result = await self.tool(aid, name, action_args, key)
                except Exception as exc:
                    result = {
                        "error": f"{type(exc).__name__}: {exc}",
                        "guidance": "Inspect the cause and try an appropriate correction. Your task continues.",
                    }
                finally:
                    if public_action:
                        self.update_agent(aid, last_public_action={
                            **public_action, 'finished': time.time(),
                            'status': ('interrupted' if result is None else
                                       'failed' if result.get('error') or result.get('status') in
                                       {'failed', 'stopped', 'interrupted'} else 'returned'),
                            **({'job_id': result.get('job_id') or result.get('id'),
                                'job_status_at_return': result.get('status')}
                               if result and name in {'command', 'job'} else {}),
                        })
                if publications:
                    result = {**result, 'communication_published': publications}
                failed = result.get("error") or (
                    f"Command exit={result.get('exit_code')}"
                    if result.get("status") in {"failed", "stopped", "interrupted"} else None
                )
                resource = args.get("path") or args.get("command") or args.get("id") or name
                job = None
                if name in {'command', 'job'} and (result.get('job_id') or result.get('id')):
                    try:
                        job = self.store.get(result.get('job_id') or result['id'], 'job')
                    except KeyError:
                        job = None
                    if job and job['status'] == 'failed':
                        attempts = self.store.command_attempts(job)
                        result['previous_attempts'] = attempts
                        if attempts['attempts'] >= 2:
                            result['recovery_notice'] = (
                                f"This command has failed in {attempts['attempts']} distinct executions. "
                                "Read the prior logs, test a different explanation or ask a colleague; "
                                "the task continues. Polling a job does not count as another attempt.")
                if job is None:
                    previous = self.store.get(aid, metadata_only=True).get("last_tool_failure") or {}
                    if failed:
                        repeats = previous.get("attempts", 0) + 1 if (
                            previous.get("tool") == name and previous.get("resource") == resource
                            and previous.get("error") == failed
                        ) else 1
                        failure = {"tool": name, "resource": resource, "error": failed,
                                   "attempts": repeats, "call_id": key, "observed_at": time.time()}
                        self.store.patch(aid, last_tool_failure=failure)
                        if repeats >= 2:
                            result["recovery_notice"] = (
                                f"This failure has repeated {repeats} times. The task continues. "
                                "Inspect the actual file/output and test a different explanation before retrying. "
                                "Ask a colleague for a focused second opinion if useful; do not repeat unchanged actions."
                            )
                    elif previous.get("tool") == name and previous.get("resource") == resource:
                        self.store.patch(aid, last_tool_failure=None)
                self.store.patch(key, status="done", result=result)
                self.store.event(
                    a["project_id"],
                    "tool.completed",
                    {"id": key, "agent_id": aid, "name": name, "result": result},
                )
            # Full results remain in the call journal. Large payloads enter working
            # memory as an explicitly paged source, never an invisible truncation.
            raw = json.dumps(result, ensure_ascii=False, indent=2)
            projection = result
            if len(raw) > 16000 and name != 'memory':
                self.store.patch(key, memory_source='tool:' + key)
                projection = {
                    **{k: result[k] for k in ('status', 'exit_code', 'error', 'job_id', 'path', 'yield') if k in result},
                    'source': 'tool:' + key, 'excerpt': raw[:12000],
                    'offset': 0, 'next_offset': 12000, 'total_chars': len(raw),
                    'notice': 'Paged tool result, not the complete evidence. The full original is preserved. '
                    'Use memory.read with this source and next_offset to continue; do not rerun the command '
                    'or infer missing content from this excerpt.',
                }
            responses.append(
                {
                    "function_response": {
                        "name": name,
                        "response": projection,
                        **({"id": call["id"]} if call.get("id") else {}),
                    }
                }
            )
            stop = stop or bool(result.get("yield"))
        current = self.store.get(aid)
        self.store.patch(
            aid, history=current["history"] + [{"role": "user", "parts": responses}]
                         + current.get("pending_media", []), pending=[], pending_media=[]
        )
        return stop

    @staticmethod
    def describe(name, args):
        if name == "command":
            return "$ " + args["command"][:140]
        if name in {"write_file", "edit_file"}:
            return "Editing " + args["path"]
        return {
            "job": "Monitoring a command",
            "files": "Inspecting files",
            "search_web": "Searching the web",
            "spawn_agent": "Delegating a task",
            "chat": "Messaging the team",
            "ask_human": "Asking you a question",
            "resources": "Coordinating shared resources",
        }.get(name, name)

    def remember_file(self, aid, path, revision, covered, total, origin='read'):
        """Persist factual file knowledge, shared by context and replacement guards."""
        sources = dict(self.store.get(aid, metadata_only=True).get('source_reads', {}))
        sources.pop(path, None)
        sources[path] = {'revision': revision, 'covered_chars': covered, 'total_chars': total,
                         'complete': covered >= total, 'origin': origin, 'observed_at': time.time()}
        self.store.patch(aid, _metadata_only=True, source_reads=dict(list(sources.items())[-40:]))

    async def tool(self, aid, name, args, key):
        a = self.store.get(aid, metadata_only=True)
        pid, root = a["project_id"], self.workspace(a["project_id"])
        if name in {'host_command', 'publish_entrypoint'}:
            raise ValueError('The integrated Run/Test interface was removed. Use command in the project container, '
                             'or provide a setup/launch script for the human to run in their own terminal. '
                             'Publish visual deliverables with attachment instead.')
        if name in workbench_tools.NAMES:
            return await workbench_tools.execute(self, aid, name, args, key)
        if name == 'resources':
            op = args.get('operation', 'inspect')
            if op == 'inspect':
                return await asyncio.to_thread(self.resources.inspect, pid, args.get('path', ''),
                                               args.get('offset', 0), args.get('limit', 30))
            if op == 'packages':
                return await asyncio.to_thread(self.resources.packages, pid, args.get('path', '.thelab/venv'),
                                               args.get('offset', 0), args.get('limit', 100))
            return self.resources.update(pid, aid, op, args.get('path', ''), label=args.get('label', ''),
                                         note=args.get('note', ''), source=args.get('source', ''))
        if name == "memory":
            if args["operation"] == "search":
                return {
                    "results": await asyncio.to_thread(
                        self.memory.search,
                        pid,
                        args.get("query", ""),
                        aid,
                        args.get("kind", ""),
                        args.get("offset", 0),
                        args.get("limit", 20),
                    )
                }
            if args["operation"] == "read":
                return await asyncio.to_thread(
                    self.memory.read,
                    pid,
                    args["source"],
                    aid,
                    args.get("offset", 0),
                    args.get("limit", 16000),
                )
            raise ValueError("Unknown memory operation")
        if name == "files":
            if args["operation"] == "list":
                base = files.safe_path(root, args.get("path", "."))
                entries = await asyncio.to_thread(files.listing, base)
                prefix = str(base.relative_to(root))
                if prefix != ".":
                    entries = [{**e, "path": prefix + "/" + e["path"]} for e in entries]
                offset, limit = max(0, args.get("offset", 0)), min(500, max(1, args.get("limit", 100)))
                end = min(len(entries), offset + limit)
                return {
                    "files": entries[offset:end],
                    "offset": offset,
                    "total_files": len(entries),
                    "next_offset": end if end < len(entries) else None,
                }
            path = files.safe_path(root, args["path"])
            if path.is_dir():
                raise ValueError("This is a directory. Use files operation=list with this path.")
            offset, limit = max(0, args.get("offset", 0)), min(24000, max(1, args.get("limit", 16000)))
            if path.stat().st_size > 5_000_000:
                raise ValueError("Large file: use a bounded terminal command to inspect it")
            try:
                text = await asyncio.to_thread(files.read_text, root, args['path'], 5_000_000)
            except UnicodeDecodeError as exc:
                raise ValueError("This is a binary document, not UTF-8 text. For PDFs use command "
                                 "pdftotext INPUT.pdf OUTPUT.txt, then files.read on OUTPUT.txt. "
                                 "If missing, pip install pypdf is available; apt is not writable.") from exc
            if "start_line" in args or "line_count" in args:
                if "offset" in args or "limit" in args:
                    raise ValueError("Use start_line/line_count or character offset/limit, not both.")
                result = files.line_page(text, args.get("start_line", 1), args.get("line_count", 200))
            else:
                result = files.page(text, offset, limit)
            source_path = path.relative_to(root).as_posix()
            receipt = a.get('source_reads', {}).get(source_path) or a.get('source_reads', {}).get(args['path'])
            covered = receipt['covered_chars'] if receipt and receipt['revision'] == result['revision'] else 0
            if result["offset"] <= covered:
                covered = max(covered, result["end_offset"])
            self.remember_file(aid, source_path, result['revision'], covered, len(text))
            return {**result, "path": args["path"]}
        if name in {"write_file", "edit_file", "append_file"}:
            text = args.get("content", "")
            target = files.safe_path(root, args["path"])
            existed = target.exists()
            before = files.fingerprint(target) if existed else None
            source_path = target.relative_to(root).as_posix()
            receipt = a.get('source_reads', {}).get(source_path) or a.get('source_reads', {}).get(args['path'])
            current = await asyncio.to_thread(files.read_text, root, args["path"], 8_000_000) if existed else ''
            revision = files.page(current, 0, 1)['revision']
            fully_known = bool(receipt and receipt['revision'] == revision
                               and receipt['covered_chars'] >= len(current))
            if name == "write_file" and target.exists():
                if (
                    args.get("expected_revision") != revision
                    or not fully_known
                ):
                    raise ValueError(
                        "Replacing an existing file requires a complete current read and its expected_revision. Read all pages or use edit_file for a targeted change; never replace from an excerpt."
                    )
            if name == "append_file":
                text = current + args["content"]
            if name == "edit_file":
                if not existed:
                    raise FileNotFoundError(args['path'])
                if args.get('expected_revision') is not None and args['expected_revision'] != revision:
                    raise ValueError('File revision changed. No changes made; inspect the affected region.')
                if 'edits' in args and ('old' in args or 'new' in args):
                    raise ValueError('Use edits or one old/new pair, not both. No changes made.')
                edits = args['edits'] if 'edits' in args else [{'old': args.get('old'), 'new': args.get('new')}]
                text = files.apply_edits(current, edits)
            self.memory.observe(pid, args["path"])
            files.write(root, args["path"], text)
            self.memory.observe(pid, args["path"])
            new_revision = files.page(text, 0, 1)['revision']
            if name == 'write_file' or fully_known or not existed:
                # Text just authored is already known; no read-back model round is needed.
                self.remember_file(aid, source_path, new_revision, len(text), len(text), origin='authored')
            self.store.event(pid, "file.changed", {"agent_id": aid, "source_call": key, **files.change_details(root, args["path"], existed, before)})
            return {"path": args["path"], "bytes": len(text.encode()),
                    "revision": new_revision,
                    **({'edits_applied': len(edits)} if name == 'edit_file' else {})}
        if name == "command":
            jid = "j" + key
            cwd = str(files.safe_path(root, args.get("cwd", ".")).relative_to(root))
            for existing in self.store.active_jobs(pid):
                if (
                    existing["status"] in {"running", "starting"}
                    and existing["command"] == args["command"]
                    and existing.get("cwd", ".") == cwd
                    and not args.get("allow_parallel")
                ):
                    current = await self.sync_job(existing)
                    if current["status"] in {"running", "starting"}:
                        raise ValueError(
                            f"The same command is already active: {existing['id']}. Inspect/wait for it, stop it, or explicitly set allow_parallel=true if concurrent execution is intentional."
                        )
            if self.quota_usage(pid, "max_jobs") >= self.limit(pid, "max_jobs"):
                question = self.request_quota(pid, "max_jobs", aid)
                raise ValueError(
                    f"Command capacity reached. Human quota decision {question['id']}: {question['status']}. "
                    "Wait for existing jobs or do independent work; do not repeatedly retry."
                )
            timeout = max(0, min(args.get("timeout", 600), 86400))
            check = None
            if args.get('check_paths') and not args.get('check', '').strip():
                raise ValueError('Describe what the check verifies in check before declaring check_paths')
            if args.get('check', '').strip():
                paths = list(dict.fromkeys(str(files.safe_path(root, path).relative_to(root))
                                           for path in args.get('check_paths', [])))
                check = {'claim': args['check'], 'paths': paths,
                         'before': await asyncio.to_thread(fingerprints, root, paths)}
            execution_command = args['command']
            if args.get('environment_change'):
                execution_command = 'flock -x /project/.thelab/install.lock /bin/bash --noprofile --norc -c ' + shlex.quote(execution_command)
            with self.store.transaction():
                self.store.put("job", pid, {
                    "agent_id": aid, "source_call": key,
                    "source_message_ids": a.get("active_message_ids", []),
                    "command": args["command"],
                    "cwd": cwd,
                    "status": "starting",
                    "timeout": timeout,
                    "purpose": args.get("purpose", ""),
                    "output_limit_bytes": self.s.job_output_bytes,
                    "check": check,
                    "environment_change": bool(args.get('environment_change')),
                    "execution_command": execution_command,
                }, jid)
                paths = self.resources.bind(pid, aid, args.get('resource_paths', []), jid)
                self.store.patch(jid, resource_paths=paths)
            try:
                result = await self.sandbox.start(pid, root, jid, execution_command, cwd, timeout)
                self.store.patch(jid, status=result["status"])
            except Exception as exc:
                self.store.patch(jid, status="failed", error=str(exc))
                raise
            self.store.event(pid, "job.started", self.store.get(jid))
            deadline = time.monotonic() + self.s.command_wait_seconds
            while time.monotonic() < deadline and not self.has_conversation(aid):
                state = await self.sync_job(self.store.get(jid, "job"))
                if state["status"] not in {"starting", "running"}:
                    output = self.sandbox.output(pid, jid, 0, 16000)
                    return {**state, "job_id": jid, "output": output.pop("text"),
                            "output_page": output,
                            "notice": "Process finished. Inspect output; exit 0 alone is not validation."}
                await asyncio.sleep(0.05)
            return {
                "job_id": jid, "status": self.store.get(jid)["status"],
                "next": ("A conversation request arrived. The process continues independently; read and answer "
                         "the message, then continue your mission without restarting this command."
                         if self.has_conversation(aid) else "Use job wait to inspect output and exit status"),
            }
        if name == "job":
            try:
                job = self.store.get(args["id"], "job")
            except KeyError:
                return await workbench_tools.inspect_run(self, aid, args)
            if job["project_id"] != pid:
                raise ValueError("Job belongs to another project")
            op = args["operation"]
            if op in {"stop", "input"}:
                return await self.sandbox.action(pid, job["id"], op, text=args.get("text", ""))
            end = time.monotonic() + args["wait_seconds"] if args.get("wait_seconds") else None
            while True:
                state = await self.sync_job(job)
                if (
                    state["status"] not in {"starting", "running"}
                    or op != "wait"
                    or (end is not None and time.monotonic() >= end)
                    or self.has_conversation(aid)
                ):
                    break
                await asyncio.sleep(0.5)
            output = self.sandbox.output(pid, job["id"], args.get("output_offset", -16000), 16000)
            return {
                **state,
                **({'evidence': await self.check_receipt(state)} if state.get('check') else {}),
                "output": output.pop("text"),
                "output_page": output,
                "output_notice": "Byte offsets: use job output_offset=0 for the beginning and output_page.next_offset for more. This may be an excerpt; the full log is preserved.",
                **({"notice": "A conversation request arrived. The process is still running; "
                    "read the message, respond, then continue independent work or wait again."}
                   if op == "wait" and state["status"] in {"starting", "running"}
                   and self.has_conversation(aid) else {}),
            }
        if name == "spawn_agent":
            child = self.agent(pid, args["name"], args["task"], aid)
            self.store.patch(child["id"], source_call=key)
            self.message(
                pid, aid, f"@{child['name']} {args['task']}", targets=[child["id"]], kind="assignment"
            )
            return {"agent_id": child["id"], "name": child["name"], "shared_workspace": True}
        if name == "chat":
            channel = args.get('channel') or (a.get('reply_channel', 'room')
                       if args.get('audience') in {'human', 'intention'} else 'room')
            if args.get("reply_to"):
                source_channel = self.conversation_for_reply(a, args['reply_to'])
                if args.get('channel') and self.resolve_channel(pid, args['channel'], aid) != source_channel:
                    raise ValueError('Reply must belong to the selected conversation')
                channel = source_channel
            delivery = args.get('delivery')
            if args.get('audience') == 'human' and not args.get('notify'):
                # Addressing the human does not make their answer mere progress,
                # nor turn an untargeted request into a request to our parent.
                delivery = 'inform'
            m = self.message(
                pid,
                aid,
                args["text"],
                targets=args.get("notify", []),
                delivery=delivery,
                interrupt=args.get("interrupt", False),
                reply_to=args.get("reply_to"),
                infer_mentions="notify" not in args
                and args.get("audience") not in {"human", "intention"},
                channel=channel,
                kind="update" if args.get("audience") == "intention" else args.get('kind', 'message'),
                discussion_state=args.get('discussion_state'),
                attachments=args.get('attachments'),
            )
            return {"message_id": m["id"], "channel": m['channel'], "thread_id": m["thread_id"], "delivery": m["delivery"],
                    "recipients": m["targets"],
                    "delivered_to": m["targets"] if m["delivery"] == "request" else [],
                    "sleeping_recipients": [t for t in m["targets"] if self.store.get(t, metadata_only=True)["status"] == "sleeping"],
                    "notice": ('Intention recorded for the human; use chat for a team contribution.'
                               if m['purpose'] == 'progress' else
                               'Request recorded. Sleeping recipients remain asleep unless their parent or human wakes them.'
                               if m['delivery'] == 'request' else
                               'Information only; no reply requested. Use ask_human for a human decision '
                               'or delivery=request with notify for a colleague question.')}
        if name == "read_room":
            if args.get('view') == 'discussions':
                return discussions.listing(
                    self.store, pid, self.resolve_channel(pid, args.get('channel', 'room'), aid),
                    status=args.get('status', 'open'), offset=args.get('offset', 0),
                    limit=args.get('limit', 20), thread=args.get('thread'),
                )
            page = self.store.conversation(
                pid,
                channel=self.resolve_channel(pid, args.get('channel', 'room'), aid),
                query=args.get("query", ""),
                before=args.get("before"),
                after=args.get("after"),
                limit=args.get("limit", 20),
                thread=args.get("thread"),
            )
            return {**page, "messages": [message_context.for_model(m) for m in page["messages"]]}
        if name == "wait_for":
            if args.get("cancel"):
                self.update_agent(aid, waiting_for=None, activity="Continuing: " + args["reason"])
                return {"cancelled": True, "yield": False}
            wait = {k: list(dict.fromkeys(args.get(k, []))) for k in ("agents", "jobs", "replies", "questions", "approvals")}
            wait["agents"] = [self.resolve(pid, x, allow_closed=True) for x in wait["agents"]]
            if aid in wait["agents"] or not any(wait.values()):
                raise ValueError("Wait for another agent, a job, a reply, a human question or a host approval")
            for field, kind in (("jobs", "job"), ("replies", "message"), ("questions", "question"), ("approvals", "workbench_approval")):
                for identifier in wait[field]:
                    try:
                        item = self.store.get(identifier, kind)
                    except KeyError:
                        if field != "jobs":
                            raise
                        item = self.store.get(identifier, "workbench_run")
                    if item["project_id"] != pid:
                        raise ValueError("Wait source belongs to another project")
                    if field == "replies" and not can_read(item['channel'], aid):
                        raise ValueError("Cannot subscribe to another agent's direct conversation")
                    if field in {"questions", "approvals"} and item["agent_id"] != aid:
                        raise ValueError("Wait for your own human question, or for the colleague who asked theirs")
            reply_agents = []
            for mid in wait['replies']:
                reply_agents += self.store.get(mid)['targets']
            wait.update(after=a.get("observed_event_seq", 0), reason=args["reason"],
                        listen_room=args.get('listen_room', True),
                        reply_agents=[x for x in dict.fromkeys(reply_agents) if x != aid])
            await self.finish(aid, "waiting_team", "Waiting: " + args["reason"], args.get("summary", ""),
                              publish_room=True, subscription=wait)
            return {"yield": True, "waiting_for": wait,
                    "notice": "Resumes on the first matching event or an addressed request. General room information can also "
                    "resume reflection without resolving this dependency. No periodic model calls."}
        if name == "ask_human":
            channel = self.resolve_channel(pid, args.get('channel') or a.get('reply_channel', 'room'), aid)
            q = self.store.put(
                "question",
                pid,
                {
                    "agent_id": aid,
                    "channel": channel,
                    "question": args["question"],
                    "options": args.get("options", []),
                    "blocking": args["blocking"],
                    "status": "open",
                },
            )
            self.message(pid, aid, args["question"], channel=channel, kind="question", reply_to=q["id"])
            if args["blocking"]:
                self.update_agent(aid, status="waiting_human", activity="Waiting for your answer",
                                  waiting_for={"questions":[q['id']], "after":a.get('observed_event_seq',0),
                                               "reason":args['question'], "listen_room":True,
                                               "return_status":"waiting_human"})
                self.reconcile_wait(self.store.get(aid, metadata_only=True))
            return {"question_id": q["id"], "yield": args["blocking"]}
        if name in {"manage_agent", "close_agent"}:
            child_id = self.resolve(pid, args["id"], allow_closed=True)
            action = "archive" if name == "close_agent" else args["action"]
            receipt = await self.manage_agent(child_id, action, aid, args.get("instruction", ""),
                                              reply_to=args.get("reply_to"))
            return {"agent_id": child_id, "status": self.store.get(child_id, metadata_only=True)["status"],
                    **(receipt or {})}
        if name == "search_web":
            async with self.model_activity(aid, "search", "Searching the web with Gemini"):
                result, usage = await self.model_for(aid).search(args["query"])
            self.account(pid, usage, aid=aid)
            return result
        if name == "yield_work":
            evidence = []
            for jid in args.get("evidence_jobs", []):
                j = self.store.get(jid, "job")
                if j["project_id"] != pid:
                    raise ValueError("Evidence belongs to another project")
                evidence.append(await self.sync_job(j))
            self.store.patch(
                aid,
                next_action=args.get("next_action", ""),
                evidence_jobs=[j["id"] for j in evidence] if 'evidence_jobs' in args else a.get('evidence_jobs', []),
            )
            await self.finish(
                aid,
                "waiting_team" if args.get("waiting") else "idle",
                "Waiting for the team" if args.get("waiting") else "Available",
                args["summary"],
                publish_room=True,
                release_wait=not args.get("waiting"),
            )
            return {"yield": True, "validation": self.store.get(aid, metadata_only=True)['validation']}
        raise ValueError("Unknown tool")

    async def finish(self, aid, status, activity, summary, publish_room=False, release_wait=False, subscription=None):
        a = self.store.get(aid)
        receipts = [await self.check_receipt(self.store.get(jid, 'job')) for jid in a.get('evidence_jobs', [])]
        validation = 'reported' if receipts and all(r['state'] == 'passed' for r in receipts) else 'unverified'
        channel = "room" if publish_room else a.get("reply_channel", "room")
        diff = await asyncio.to_thread(
            lambda: files.changes(
                a.get("baseline") or {}, files.snapshot(self.workspace(a["project_id"]))
            )
        )
        diff = self.store.save_changes(a['project_id'], aid, diff, channel=channel)
        current = self.store.get(aid, metadata_only=True)
        # An awaited event may have arrived while the filesystem diff ran.
        wait = subscription if subscription is not None else None if release_wait else current.get('waiting_for')
        # A conversational answer ends a model turn, not an independent process.
        # Preserve an existing dependency; otherwise wait on our running jobs.
        # Explicit yield_work may still declare the work handed off/completed.
        background = []
        if status == 'idle' and not wait and not release_wait:
            background = [j['id'] for j in self.store.active_jobs(a['project_id']) if j['agent_id'] == aid]
            if background:
                wait = {'jobs': background, 'after': current.get('observed_event_seq', 0),
                        'reason': 'Background commands running', 'listen_room': True}
        if wait and status == 'idle':
            status, activity = wait.get('return_status', 'waiting_team'), 'Waiting: ' + wait['reason']
        if status == 'waiting_team' and not wait:
            wait = {'after': current.get('observed_event_seq', 0), 'reason': activity, 'listen_room':True}
        if (status == 'idle' and current.get('return_to_sleep') and not wait
                and not any(j['agent_id'] == aid for j in self.store.active_jobs(a['project_id']))
                and not any(x.get('parent') == aid and x['status'] not in {'sleeping', 'closed'}
                            for x in self.store.agents(a['project_id']))
                and not self.store.inbox(aid)):
            status, activity = 'sleeping', 'Sleeping · direct request answered'
        self.update_agent(
            aid,
            status=status,
            activity="Turn ended" if status == "idle" else activity,
            last_turn_ended_at=time.time(),
            summary=summary,
            changes=diff,
            validation=validation,
            evidence_receipts=receipts,
            baseline=None,
            waiting_for=wait,
            public_summary=summary if channel == "room" else a.get("public_summary", ""),
        )
        if summary and (status not in {"waiting_team", "waiting_human"} or summary != a.get("public_summary")):
            parent = a.get("parent")
            targets = [parent] if parent and self.store.get(parent)["status"] != "closed" else []
            message = self.message(
                a["project_id"],
                aid,
                summary,
                targets=targets if channel == "room" and status not in {"waiting_team", "waiting_human"} else [],
                channel=channel,
                kind="result",
            )
            self.store.patch(
                message["id"],
                changes=diff,
                validation=validation,
                evidence_jobs=a.get("evidence_jobs", []),
                evidence_receipts=receipts,
            )
        if status in {"idle", "sleeping"}:
            if status == "sleeping":
                lifecycle = {"action": "sleep", "actor": aid, "reason": "Direct request answered", "at": time.time()}
                self.update_agent(aid, lifecycle=lifecycle)
                self.store.event(a["project_id"], "agent.lifecycle", {"agent_id": aid, **lifecycle})
            self.resources.release_finished_turn(a['project_id'], aid)
            # A completed answer does not redirect future event-driven work to its DM.
            self.store.patch(aid, reply_channel='room')
            if status == "idle":  # update_agent already signals the sleeping transition.
                self.signal(a["project_id"], "agent", aid, status=status)
        elif status in {'waiting_team', 'waiting_human'}:
            if background:
                self.store.patch(aid, reply_channel='room')
            self.reconcile_wait(self.store.get(aid, metadata_only=True))

    async def check_receipt(self, job):
        job = await self.sync_job(job)
        check = job.get('check') or {}
        current = await asyncio.to_thread(fingerprints, self.workspace(job['project_id']), check.get('paths', []))
        return {'job_id': job['id'], 'claim': check.get('claim'), 'state': check_state(job, current),
                'paths': check.get('paths', []), 'checked_at': job.get('ended'), 'assessed_at': time.time(),
                'exit_code': job.get('exit_code'), 'revisions': check.get('after', {}),
                'scope_notice': 'Declared files only. A passing command does not establish coverage or correctness of the claim.'}

    async def sync_job(self, job):
        # Completed logs/receipts survive container removal; never turn them into "missing".
        current = self.store.get(job['id'])
        state = (current if current['status'] not in {'starting', 'running'}
                 else await self.sandbox.inspect(job["project_id"], job["id"]))
        current = self.store.get(job["id"])
        if (
            state["status"] == "missing"
            and current["status"] == "starting"
            and time.time() - current["created"] < 60
        ):
            return current
        fields = {
            k: v for k, v in state.items() if k in {"status", "exit_code", "error", "ended", "started", "output_bytes"}
        }
        if state["status"] == "stopped" and current.get("stop_reason"):
            fields["error"] = current["stop_reason"]
        if state['status'] not in {'starting', 'running'} and current.get('check') and 'after' not in current['check']:
            after = await asyncio.to_thread(fingerprints, self.workspace(job['project_id']), current['check']['paths'])
            current = self.store.get(job['id'])
            if 'after' not in current['check']:
                check = {**current['check'], 'after': after}
                check['state'] = check_state({**current, **fields, 'check': check})
                self.store.patch(job['id'], check=check)
                owner = self.store.get(job['agent_id'], metadata_only=True)
                latest = {}
                for jid in [*owner.get('evidence_jobs', []), job['id']]:
                    candidate = self.store.get(jid, 'job')
                    key = (candidate['command'], candidate.get('cwd', '.'))
                    if key not in latest or candidate['created'] > latest[key]['created']:
                        latest[key] = candidate
                self.store.patch(owner['id'], _metadata_only=True,
                                 evidence_jobs=[j['id'] for j in latest.values()])
        if state["status"] != current["status"]:
            self.store.patch(job["id"], **fields)
            self.store.event(job["project_id"], "job.updated", self.store.get(job["id"]))
            if state["status"] not in {"running", "starting"}:
                self.signal(job["project_id"], "job", job["id"], status=state["status"])
            a = self.store.get(job["agent_id"], metadata_only=True)
            if state["status"] not in {"running", "starting"} and a["status"] != "closed":
                self.message(
                    job["project_id"],
                    "system",
                    f"Command {job['id']}: {state['status']} "
                    f"(exit={state.get('exit_code')}). "
                    + (f"Reason: {fields['error']}. " if fields.get("error") else "")
                    + "Inspect the output before drawing conclusions.",
                    targets=[a["id"]],
                    kind="job",
                )
        return self.store.get(job["id"])

    async def answer(self, qid, text):
        q = self.store.get(qid, "question")
        if q.get('kind') == 'context':
            if text == 'Keep waiting':
                return q  # Waiting must not re-run compaction or ask the same question again.
            raise ValueError('Open context settings, then use Retry agent. A chat answer does not change context capacity.')
        if q.get("kind") == "quota":
            raise ValueError("Use the quota decision controls to approve a precise limit or decline")
        if q["status"] != "open":
            raise ValueError("Question already answered")
        if self.store.get(q["agent_id"], metadata_only=True)["status"] == "sleeping":
            self.check_wake_capacity(q["project_id"], 1, "human")
        with self.store.transaction():
            self.store.patch(qid, status="answered", answer=text)
            if self.store.get(q["agent_id"])["status"] not in {"paused", "sleeping", "closed"}:
                self.store.patch(q["agent_id"], status="idle")
        self.signal(q["project_id"], "question", qid, status="answered")
        return self.message(
            q["project_id"], "human", text, targets=[q["agent_id"]], reply_to=qid, kind="answer",
            channel=q['agent_id'] if q.get('channel', 'room').startswith('dm:') else q.get('channel', 'room'),
        )

    def check_wake_capacity(self, pid, count, actor):
        if self.quota_usage(pid, "max_agents") + count > self.limit(pid, "max_agents"):
            self.request_quota(pid, "max_agents", None if actor == "human" else actor)
            raise ValueError("Active agent capacity reached. Adjust the limit or put another agent to sleep.")

    def wake_agent(self, aid, actor, reason, *, temporary=False):
        """Explicit activation only; scheduling remains with the durable request."""
        a = self.store.get(aid, "agent", metadata_only=True)
        if actor not in {"human", a.get("parent")}:
            raise ValueError("Only the parent or human can wake this agent")
        if a["status"] != "sleeping":
            raise ValueError("Only sleeping agents can be woken")
        if actor == 'human':
            self.store.patch(aid, provider_failures=0, provider_attempts=0, retry_at=None, provider_incident=None)
        self.update_agent(aid, status="idle", activity="Woken explicitly", error=None,
                          waiting_for=None, return_to_sleep=temporary,
                          lifecycle={"action": "wake", "actor": actor, "reason": reason, "at": time.time()})
        self.store.event(a["project_id"], "agent.lifecycle", {
            "agent_id": aid, "action": "wake", "actor": actor, "reason": reason,
        })

    async def manage_agent(self, aid, action, actor="human", instruction="", *, reply_to=None):
        a = self.store.get(aid, "agent", metadata_only=True)
        pid = a["project_id"]
        if actor not in {"human", a.get("parent")}:
            raise ValueError("Only the parent or human can manage this agent")
        if not a.get("parent"):
            raise ValueError("The director remains available; pause the project to stop it")
        if action == "wake":
            channel = aid if actor == "human" else "room"
            if reply_to:
                source = self.store.get(reply_to, "message")
                if source["project_id"] != pid or source["channel"] != channel:
                    raise ValueError("Wake instruction must reply to a message in its destination conversation")
            self.check_wake_capacity(pid, 1, actor)
            if not instruction.strip():
                instruction = "Review your preserved work and ask what is needed next. Do not restart your completed mission."
            with self.store.transaction():
                self.wake_agent(aid, actor, "Explicit wake", temporary=False)
                message = self.message(pid, actor, instruction, targets=[aid],
                                       channel=channel, reply_to=reply_to)
            return {"message_id": message["id"], "thread_id": message["thread_id"],
                    "channel": message["channel"], "delivery": message["delivery"],
                    "delivered_to": message["targets"],
                    "notice": "Agent woken and instruction already sent as a durable chat request. "
                              "Do not resend the assignment with chat; send only new details or follow-up questions."}
        if action not in {"sleep", "archive"}:
            raise ValueError("Use sleep, wake or archive")
        if a["status"] == "closed":
            raise ValueError("Archived agents retain their history but cannot be reactivated")
        # A parent cannot park an active subtree or leave supervised work behind.
        agents = self.store.agents(pid)
        affected = {aid}
        while children := {x["id"] for x in agents if x.get("parent") in affected} - affected:
            affected |= children
        for x in agents:
            if x["id"] not in affected or x["status"] == "closed":
                continue
            task = self.tasks.get(x["id"])
            if x["status"] in {"working", "recovering"} or (task and not task.done()) or self.store.get(x["id"]).get("pending"):
                raise ValueError(f"{x['name']} has work in progress. Wait for its handoff or explicitly pause it first.")
        if any(j["agent_id"] in affected for j in self.store.active_jobs(pid)):
            raise ValueError("Active commands remain. Collect their results or explicitly stop them before sleeping or archiving.")
        if action == "archive":
            await self.stop_agents(pid, [aid], "close")
        else:
            for x in agents:
                if x["id"] in affected and x["status"] not in {"closed", "sleeping"}:
                    self.update_agent(x["id"], status="sleeping", activity="Sleeping · explicit wake only",
                                      waiting_for=None, return_to_sleep=False, error=None)
                    self.resources.release_finished_turn(pid, x["id"])
        self.update_agent(aid, lifecycle={"action": action, "actor": actor, "at": time.time()})
        self.store.event(pid, "agent.lifecycle", {"agent_id": aid, "action": action, "actor": actor})
        actor_name = "You" if actor == "human" else self.store.get(actor, metadata_only=True)["name"]
        self.message(pid, "system", f"{actor_name} {'put to sleep' if action == 'sleep' else 'archived'} "
                     + ", ".join(x["name"] for x in agents if x["id"] in affected and x["status"] != "closed"),
                     kind="control", dispatch=False)

    async def agent_action(self, aid, action, instruction=""):
        a = self.store.get(aid, "agent", metadata_only=True)
        if action in {"sleep", "wake", "archive"}:
            await self.manage_agent(aid, action, instruction=instruction)
            return
        if action == "resume" and a["status"] == "sleeping":
            await self.manage_agent(aid, "wake")
            return
        if action == 'retry_context':
            if self.store.get(a['project_id'])['paused']:
                raise ValueError('Resume the paused project before retrying context')
            if reason := self.budget_reason(a['project_id']):
                raise ValueError(reason)
            questions = self.store.questions(a['project_id'], status='open', agent_id=aid)
            if a['status'] != 'waiting_human' or not any(q.get('kind') == 'context' for q in questions):
                raise ValueError('This agent is not waiting for context capacity')
            if any(q.get('kind') != 'context' and q.get('blocking') for q in questions):
                raise ValueError('Answer the other pending decision before retrying')
            with self.store.transaction():
                for q in questions:
                    if q.get('kind') == 'context':
                        self.store.patch(q['id'], status='answered', answer='Context retry requested')
                self.update_agent(aid, status='idle', activity='Rechecking context', waiting_for=None, error=None)
                self.store.event(a['project_id'], 'context.retry_requested', {'agent_id': aid})
            self.kick(aid)
            return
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
                q["blocking"]
                for q in self.store.questions(a["project_id"], status="open", agent_id=aid)
            ):
                self.update_agent(
                    aid, status="waiting_human", activity="Waiting for your answer", error=None
                )
                return
            self.update_agent(aid, status="idle", activity="Resume requested", error=None,
                              provider_failures=0, provider_attempts=0, retry_at=None, provider_incident=None)
            self.message(
                a["project_id"],
                "human",
                "Resume your task from the actual state. Inspect interrupted work before restarting anything.",
                targets=[aid],
            )
            for child in self.store.agents(a["project_id"]):
                if child.get("parent") == aid and child["status"] in {"paused", "failed"}:
                    await self.agent_action(child["id"], "resume")
            return
        if action not in {"pause", "close"}:
            raise ValueError("Unknown action")
        await self.stop_agents(a["project_id"], [aid], action)

    async def stop_agents(self, pid, roots, action, reason=None):
        agents = self.store.agents(pid)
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
            if action == "pause" and a["status"] == "sleeping":
                continue
            self.update_agent(
                a["id"],
                status="closed" if action == "close" else "paused",
                activity=reason or ("Closed" if action == "close" else "Paused at your request"),
                error=None,
            )
            task = self.tasks.get(a["id"])
            if task and not task.done():
                task.cancel()
                tasks.append(task)
        if action == "close":
            for q in self.store.questions(pid, status="open"):
                if q["agent_id"] in affected and q["status"] == "open":
                    self.store.patch(q["id"], status="cancelled")
        await asyncio.gather(*tasks, return_exceptions=True)
        for j in self.store.active_jobs(pid):
            if j["agent_id"] in affected and j["status"] in {"starting", "running"}:
                try:
                    self.store.patch(
                        j["id"],
                        stop_reason=reason
                        or ("Agent closed" if action == "close" else "Stopped at your request"),
                    )
                    await self.sandbox.action(pid, j["id"], "stop")
                except (OSError, ValueError) as exc:
                    state = await self.sandbox.inspect(pid, j["id"])
                    if state["status"] == "running":
                        self.message(
                            pid,
                            "system",
                            f"Stop for {j['id']} was not confirmed: {exc}",
                            kind="control",
                            dispatch=False,
                        )
                    elif state["status"] == "missing" and j["status"] == "starting":
                        self.store.patch(j["id"], status="stopped", error="Stopped before launch")
                        self.store.event(pid, "job.updated", self.store.get(j["id"]))

        for run in self.workbench.records("workbench_run", pid, active=True):
            if run.get("actor") in affected:
                try:
                    await self.workbench.action(pid, run["id"], "stop", actor="system")
                    await self.workbench.sync(run)
                except (OSError, ValueError):
                    self.store.event(pid, "workbench.stop_unconfirmed", {"run_id": run["id"]})
        if action == "close":
            for approval in self.workbench.records("workbench_approval", pid):
                if approval.get("agent_id") in affected and approval["status"] == "pending":
                    self.store.patch(approval["id"], status="cancelled")

    async def project_action(self, pid, action):
        if action == "resume":
            if reason := self.budget_reason(pid):
                raise ValueError(reason)
            self.resolve_satisfied_quotas(pid)
            self.store.patch(pid, paused=False, pause_reason=None, pause_cause=None)
            for entry in self.store.agents(pid):
                # A parent's resume can already have resumed its descendants.
                a = self.store.get(entry["id"])
                if a["status"] in {"paused", "failed"}:
                    await self.agent_action(a["id"], "resume")
                elif self.store.inbox(a["id"]):
                    self.kick(a["id"])
        elif action == "pause":
            self.store.patch(
                pid, paused=True, pause_cause="human", pause_reason="Paused at your request"
            )
            await self.stop_agents(pid, [a["id"] for a in self.store.agents(pid)], "pause")
        else:
            raise ValueError("Unknown action")

    async def pause_for_budget(self, pid):
        reason = self.budget_reason(pid)
        if reason and (
            not self.store.get(pid)["paused"] or self.store.get(pid).get("pause_cause") == "budget"
        ):
            self.request_budget_decisions(pid)
        if self.store.get(pid)["paused"] or not reason:
            return False
        explanation = "Paused automatically: " + reason
        # Record and explain the actual cause before stopping any process.
        self.store.patch(pid, paused=True, pause_cause="budget", pause_reason=explanation)
        self.store.event(pid, "budget.paused", {"reason": reason})
        self.message(pid, "system", explanation, kind="control", dispatch=False)
        await self.stop_agents(
            pid, [a["id"] for a in self.store.agents(pid)], "pause", reason=explanation
        )
        return True

    async def start(self):
        self.freeze_inference_defaults()
        for p in self.store.list("project", limit=10000):
            await asyncio.to_thread(self.memory.ensure, p["id"], self.store.agents(p["id"], 10000))
            # Run/Test was removed from the UI. No agent should wait forever on
            # a host-command approval the human can no longer answer.
            for approval in self.workbench.records('workbench_approval', p['id'], pending=True):
                record = self.store.patch(approval['id'], status='cancelled',
                                          reason='Integrated Run/Test was removed; use a local launch script.')
                self.store.event(p['id'], 'host.approval_decided', record)
                self.workbench.notify_approval(record)
        # Restore the persisted loop and inbox. Never replay an uncertain shell command.
        for a in self.store.agents(limit=10000):
            if a.get("waiting_for"):
                self.reconcile_wait(a)
            if not a.get("inference_model"):
                # Legacy histories came from Gemini. Recover the actual model from
                # its diagnostic journal before handing off signed tool rounds.
                with self.store.lock:
                    row = self.store.db.execute(
                        "SELECT json_extract(data,'$.model_version') FROM events "
                        "WHERE project=? AND kind='model.response' AND json_extract(data,'$.agent_id')=? "
                        "AND json_extract(data,'$.model_version') IS NOT NULL ORDER BY seq DESC LIMIT 1",
                        (a["project_id"], a["id"]),
                    ).fetchone()
                identity = "gemini:" + row[0] if row else "legacy:unknown"
                self.store.patch(a["id"], inference_model=identity)
            if a.get("model_request"):
                self.update_agent(a["id"], model_request=None)
            if "public_summary" not in a:
                # Legacy summary may contain a direct answer: recover only a known room result.
                with self.store.lock:
                    row = self.store.db.execute(
                        "SELECT data FROM records WHERE kind='message' AND project=? "
                        "AND json_extract(data,'$.sender')=? AND json_extract(data,'$.channel')='room' "
                        "AND json_extract(data,'$.kind')='result' ORDER BY created DESC LIMIT 1",
                        (a["project_id"], a["id"]),
                    ).fetchone()
                self.store.patch(a["id"], public_summary=json.loads(row[0])["text"] if row else "")
            if a["status"] in {"working", "recovering"} or self.store.inbox(a["id"]):
                self.kick(a["id"])
        self.monitor_task = asyncio.create_task(self.monitor())

    async def monitor(self):
        import logging

        log = logging.getLogger(__name__)
        tick = 0
        while not self.closing:
            try:
                projects = self.store.list("project", limit=10000)
                self.monitor_errors.pop("projects", None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                projects = []
                self.monitor_errors["projects"] = str(exc)
                log.exception("Cannot list projects for monitoring")
            for p in projects:
                pid = p["id"]
                try:
                    self.retry_model_responses(pid)
                    await self.workbench.tick(pid)
                    for job in self.store.active_jobs(pid):
                        try:
                            if job["status"] in {"running", "starting"}:
                                await self.sync_job(job)
                            self.monitor_errors.pop(job["id"], None)
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            # A damaged job receipt must not freeze its peers or
                            # every subsequent project in the controller.
                            if self.monitor_errors.get(job["id"]) != str(exc):
                                log.exception("Cannot monitor job %s in project %s", job["id"], pid)
                            self.monitor_errors[job["id"]] = str(exc)
                    self.resolve_satisfied_quotas(pid)
                    if tick % 30 == 0:
                        await self.sandbox.upgrade_idle(pid)
                    if tick % 10 == 0:
                        self.store.patch(pid, disk_used=await asyncio.to_thread(self.project_disk_usage, pid))
                        await self.pause_for_budget(pid)
                    self.monitor_errors.pop(pid, None)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if self.monitor_errors.get(pid) != str(exc):
                        log.exception("Cannot monitor project %s", pid)
                    self.monitor_errors[pid] = str(exc)
            if tick % 30 == 0:
                try:
                    await self.maintain_storage()
                    self.monitor_errors.pop('storage', None)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if self.monitor_errors.get('storage') != str(exc):
                        log.exception('Cannot reclaim SQLite storage')
                    self.monitor_errors['storage'] = str(exc)
            tick += 1
            await asyncio.sleep(1)

    async def maintain_storage(self):
        if (self.closing or time.monotonic() - self.last_activity < 30
                or any(not task.done() for task in self.tasks.values())
                or self.inference_switch_task and not self.inference_switch_task.done()):
            return
        self.storage_maintenance = await asyncio.to_thread(storage.reclaim, self.root / 'control.sqlite')

    def project_disk_usage(self, pid):
        total = 0
        for root in (self.workspace(pid), self.sandbox.control(pid), self.root / "assets" / pid, self.root / "host-runtime" / pid):
            for path in root.rglob("*"):
                try:
                    if path.is_file() and not path.is_symlink():
                        total += path.stat().st_size
                except FileNotFoundError:
                    pass
        return total

    async def close(self):
        self.closing = True
        tasks = list(self.tasks.values()) + ([self.monitor_task] if self.monitor_task else [])
        if self.inference_switch_task:
            tasks.append(self.inference_switch_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(*(provider.close() for provider in
                               {self.model, *self.providers.values()}), return_exceptions=True)
        await self.workbench.close()
        await self.assets.close()
        self.store.close()
