import asyncio
import json
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.genai import types
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import discussions, files
from .assets import capability, install_assets
from .config import Settings
from .history import install_history
from .inference_catalog import LocalServer
from .local_model import LocalModel
from .model import Gemini, thinking_config
from .runtime import Runtime
from .workbench_api import install_workbench


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    objective: str = Field(default="", max_length=20000)


class MessageCreate(BaseModel):
    text: str = Field(default="", max_length=30000)
    attachments: list[str] = Field(default_factory=list, max_length=12)
    request_id: str | None = Field(default=None, max_length=80)
    targets: list[str] = []
    channel: str = "room"
    kind: str = "message"
    reply_to: str | None = None
    delivery: Literal["inform", "request"] | None = None


class Budget(BaseModel):
    budget_usd: float = Field(gt=0, allow_inf_nan=False)
    disk_bytes: int = Field(gt=0)
    max_agents: int | None = Field(default=None, ge=1, le=32)
    max_jobs: int | None = Field(default=None, ge=1, le=64)


class QuotaDecision(BaseModel):
    decision: Literal["increase", "keep", "pause"]
    value: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class DiscussionState(BaseModel):
    status: Literal['open', 'resolved']


class ResourceUpdate(BaseModel):
    operation: Literal['claim', 'publish', 'release']
    path: str = Field(min_length=1, max_length=1000)
    label: str = Field(default='', max_length=120)
    note: str = Field(default='', max_length=4000)
    source: str = Field(default='', max_length=2000)
    revision: int | None = Field(default=None, ge=1)


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    task: str = Field(min_length=1, max_length=10000)

class AgentAction(BaseModel):
    instruction: str = Field(default="", max_length=10000)


class InferenceSettings(BaseModel):
    provider: Literal["gemini", "local"]
    model: str = Field(min_length=1, max_length=120)
    thinking_level: Literal["auto", "low", "medium", "high"] = "auto"
    google_location: str = Field(min_length=1, max_length=60)
    local_base_url: str = Field(min_length=1, max_length=300)
    local_model: str = Field(min_length=1, max_length=120)
    local_context_chars: int = Field(default=48000, ge=8000, le=1_000_000)
    local_context_tokens: int = Field(default=32768, ge=4096, le=1_000_000)
    context_window_tokens: int = Field(default=131072, ge=8192, le=2_000_000)
    local_thinking: bool = False
    local_output_tokens: int = Field(ge=512, le=32768)
    job_output_bytes: int = Field(ge=65536, le=1_000_000_000)
    input_usd_per_million: float = Field(ge=0, allow_inf_nan=False)
    output_usd_per_million: float = Field(ge=0, allow_inf_nan=False)


class ModelSelection(BaseModel):
    preset: str
    thinking: str = "auto"


def create_app(settings=None):
    if settings is None:
        settings = Settings()
        config_path = settings.data_dir / "inference.json"
        if config_path.exists():
            saved = InferenceSettings.model_validate_json(config_path.read_text())
            settings = settings.reconfigured(saved.model_dump())
    runtime = Runtime(settings)
    local_server = LocalServer(runtime.root, settings.local_server_port)
    runtime.local_server = local_server

    @asynccontextmanager
    async def lifespan(app):
        if (settings.provider == "local" and settings.local_base_url.rstrip("/") == local_server.base_url
                and settings.local_model in local_server.installed()):
            try:
                await local_server.ensure()
            except (ValueError, OSError) as exc:
                import logging
                logging.getLogger(__name__).warning("Local inference startup failed: %s", exc)
        await runtime.start()
        yield
        await runtime.workbench.close()
        await runtime.close()
        await local_server.close()

    app = FastAPI(title="THE LAB", lifespan=lifespan)
    app.state.runtime = runtime
    install_workbench(app, runtime)
    install_assets(app, runtime)
    install_history(app, runtime)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def local_origin(request, call_next):
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Cross-origin requests are disabled"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers.setdefault("Content-Security-Policy", (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "media-src 'self' blob:; frame-src 'self' http://127.0.0.1:* http://*.localhost:*; connect-src 'self'; frame-ancestors 'none'"
        ))
        return response

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Item not found"}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/api/health")
    async def health():
        settings = runtime.s
        return {
            "status": "degraded" if runtime.monitor_errors else "ok",
            "harness_version": "2026-11-12-incremental-storage",
            "storage_maintenance": runtime.storage_maintenance,
            "monitor_errors": runtime.monitor_errors,
            "token_context": True,
            "collaboration_events": True,
            "provider": settings.provider,
            "model": settings.active_model,
            "thinking": ("on" if settings.local_thinking else "off")
            if settings.provider == "local" else settings.thinking_level,
            "model_switch": runtime.inference_switch,
            "location": settings.local_base_url if settings.provider == "local" else settings.google_location,
            "pricing_configured": bool(
                settings.input_usd_per_million and settings.output_usd_per_million
            ),
        }

    @app.get("/api/inference")
    async def inference():
        return InferenceSettings.model_validate(runtime.s.model_dump()).model_dump()

    @app.get("/api/inference/catalog")
    async def inference_catalog():
        return {"presets": local_server.catalog(), "local_server": await local_server.status(),
                "notice": "Preset availability depends on your provider permissions. Custom IDs are supported."}

    @app.post("/api/inference/local/start")
    async def start_local():
        await local_server.ensure()
        return await local_server.status()

    @app.post("/api/inference/local/stop")
    async def stop_local():
        if runtime.local_inference_lock.locked():
            raise HTTPException(409, "A local model request is active; wait for it before stopping inference")
        async with runtime.local_inference_lock:
            await local_server.close()
        return await local_server.status()

    async def local_probe(candidate, provider):
        async with runtime.local_inference_lock:
            runtime.local_busy = {'agent_id': 'human', 'model': candidate.local_model}
            try:
                if (candidate.local_base_url.rstrip('/') == local_server.base_url
                        and candidate.local_model in local_server.installed()):
                    await local_server.ensure()
                return await provider.request([{'role': 'user', 'content': 'Reply only OK.'}], limit=128)
            finally:
                runtime.local_busy = None

    @app.post("/api/inference/check")
    async def check_inference(body: InferenceSettings):
        if not runtime.inference_gate.is_set() or any(not t.done() for t in runtime.tasks.values()):
            raise HTTPException(409, "Pause working agents before testing another model")
        candidate = runtime.s.reconfigured(body.model_dump())
        provider = LocalModel(candidate) if candidate.provider == "local" else Gemini(candidate)
        try:
            if candidate.provider == "local":
                result = await local_probe(candidate, provider)
                answer = result.get("choices", [{}])[0].get("message", {}).get("content")
                usage = result.get("usage", {})
            else:
                result = await provider.client.aio.models.generate_content(
                    model=candidate.model, contents="Reply only OK.",
                    config=types.GenerateContentConfig(max_output_tokens=256,
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)))
                answer = result.text
                usage = result.usage_metadata.model_dump(exclude_none=True) if result.usage_metadata else {}
            if not answer or not answer.strip():
                raise ValueError("The model responded without usable text")
            return {"ok": True, "model": candidate.active_model, "usage": usage,
                    "notice": "Real response received. Settings unchanged; no project history sent or tools executed."}
        except Exception as exc:
            return {"ok": False, "model": candidate.active_model, "error": str(exc)}
        finally:
            await provider.close()

    @app.put("/api/inference")
    async def configure_inference(body: InferenceSettings):
        if not runtime.inference_gate.is_set() or any(not t.done() for t in runtime.tasks.values()):
            raise HTTPException(409, "Pause working agents before changing the shared inference provider")
        return await apply_inference(body)

    async def apply_inference(body):
        updated = runtime.s.reconfigured(body.model_dump())
        if updated.provider == "gemini":
            thinking_config(updated)  # Validate before altering settings or starting a provider.
        managed = (updated.provider == "local" and updated.local_base_url.rstrip("/") == local_server.base_url
                   and updated.local_model in local_server.installed())
        if managed:
            await local_server.ensure()
            # Requests can arrive while the server starts; recheck before switching.
            if any(not t.done() and aid not in runtime.inference_waiters
                   for aid, t in runtime.tasks.items()):
                raise HTTPException(409, "An agent started working; pause it before switching models")
        provider = LocalModel(updated) if updated.provider == "local" else Gemini(updated)
        if managed:
            try:
                local_server.log_offset = (local_server.root / 'server.log').stat().st_size
                # The router being ready does not mean the weights can load.
                # Keep the previous provider/config until an actual generation succeeds.
                result = await local_probe(updated, provider)
                answer = result.get('choices', [{}])[0].get('message', {}).get('content')
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError('Local model returned no usable text during the switch check.')
                if any(not t.done() and aid not in runtime.inference_waiters
                       for aid, t in runtime.tasks.items()):
                    raise HTTPException(409, 'An agent started working; pause it before switching models')
            except BaseException as exc:
                await provider.close()
                if isinstance(exc, (httpx.HTTPError, ValueError)):
                    raise local_server.failure(f'Local model check failed: {exc}') from exc
                raise
        runtime.freeze_inference_defaults()
        # No credentials are saved here. Preserve model identity for a safe text handoff.
        for agent in runtime.store.agents(limit=10000):
            if not agent.get("inference_model"):
                runtime.store.patch(agent["id"], inference_model=f"{runtime.s.provider}:{runtime.s.active_model}")
        path = runtime.root / "inference.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(body.model_dump_json(indent=2))
        # Freeze accrued estimates at the old prices; changing model/rates must
        # not retroactively discount work already charged to a project budget.
        for project in runtime.store.list("project", limit=10000):
            runtime.store.patch(project["id"], accrued_cost_usd=runtime.cost(project))
        temp.replace(path)
        old = runtime.model
        runtime.s = updated
        runtime.sandbox.s = updated
        runtime.model = provider
        await old.close()
        return {"saved": True, "provider": updated.provider, "model": updated.active_model,
                "notice": ("Settings saved. Local model response verified. Projects remain in their current state."
                           if managed else "Settings saved. Reachability has not been tested. Projects remain in their current state.")}

    @app.post("/api/inference/select")
    async def select_model(body: ModelSelection):
        preset = next((p for p in local_server.catalog() if p["id"] == body.preset), None)
        if preset is None or body.thinking not in preset["thinking"]:
            raise ValueError("Choose a listed model and a supported thinking level")
        if runtime.inference_switch_task and not runtime.inference_switch_task.done():
            raise HTTPException(409, "A model switch is already pending")
        draft = InferenceSettings.model_validate({**runtime.s.model_dump(by_alias=True), **preset["settings"]})
        if draft.provider == "local":
            if body.preset not in local_server.installed():
                raise ValueError("This local model is not installed")
            draft.local_thinking = body.thinking == "on"
        else:
            draft.thinking_level = body.thinking
        runtime.inference_switch = {"model": body.preset, "thinking": body.thinking, "status": "pending"}
        runtime.inference_gate.clear()

        async def switch():
            try:
                # Let complete signed model/tool rounds finish. No sandbox job is killed.
                while any(not t.done() and aid not in runtime.inference_waiters
                          for aid, t in runtime.tasks.items()):
                    await asyncio.sleep(0.1)
                runtime.inference_switch["status"] = "applying"
                await apply_inference(draft)
                runtime.inference_switch = {"model": body.preset, "thinking": body.thinking, "status": "applied"}
            except asyncio.CancelledError:
                runtime.inference_switch = {"model": body.preset, "status": "cancelled"}
                raise
            except Exception as exc:
                runtime.inference_switch = {"model": body.preset, "status": "failed", "error": str(exc)}
            finally:
                runtime.inference_gate.set()

        runtime.inference_switch_task = asyncio.create_task(switch(), name="model-switch")
        return JSONResponse({"status": "pending", "notice": "Switching after current actions; sandbox commands continue."}, status_code=202)

    @app.delete("/api/inference/select")
    async def cancel_model_switch():
        task = runtime.inference_switch_task
        if task and not task.done():
            if runtime.inference_switch.get("status") == "applying":
                raise HTTPException(409, "Settings are being applied; wait for completion before switching again")
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # A newly created task can be cancelled before its finally block starts.
            runtime.inference_gate.set()
            runtime.inference_switch = {**runtime.inference_switch, "status": "cancelled"}
        return {"status": runtime.inference_switch}

    @app.get("/api/projects")
    async def projects():
        return runtime.store.list("project")

    @app.post("/api/projects", status_code=201)
    async def create(body: ProjectCreate):
        return runtime.project(body.name.strip(), body.objective)

    @app.get("/api/projects/{pid}")
    async def detail(pid: str, channel: str | None = None):
        cursor = runtime.store.latest_event(pid)
        project = runtime.store.get(pid, "project")
        if channel is not None and channel != "room":
            channel = runtime.resolve_channel(pid, channel)
        return {
            "event_cursor": cursor,
            "project": {
                **project,
                "max_agents": runtime.limit(pid, "max_agents"),
                "max_jobs": runtime.limit(pid, "max_jobs"),
                "path": str(runtime.workspace(pid)),
                "cost": runtime.cost(project),
                "budget_reason": runtime.budget_reason(pid),
            },
            "agents": [runtime.store.wire_record(runtime.public_agent(a)) for a in runtime.store.agents(pid)],
            # This is the human conversation view. Model intake has its own
            # progress filter; applying it here hid public agent speech.
            "messages": runtime.store.presentation_messages(runtime.store.chat_messages(
                pid, channel=channel, for_forum=channel == 'room')),
            "conversation_queue": runtime.store.conversation_queue(pid),
            "command_failures": {a['id']: runtime.store.recent_command_failures(pid, a['id'], limit=3)
                                 for a in runtime.store.agents(pid)},
            "conversations": runtime.conversations(pid),
            "questions": runtime.store.questions(pid, status="open"),
            "jobs": list({j['id']: j for j in [*runtime.store.list("job", pid, 100),
                                               *runtime.store.active_jobs(pid)]}.values()),
        }

    @app.get("/api/projects/{pid}/conversation")
    async def conversation(
        pid: str,
        channel: str = "room",
        before: str | None = None,
        after: str | None = None,
        query: str = "",
        limit: int = 30,
        thread: str | None = None,
    ):
        runtime.store.get(pid, "project")
        if channel != "room":
            channel = runtime.resolve_channel(pid, channel)
        page = runtime.store.conversation(
            pid, channel, before=before, after=after, query=query, limit=limit, thread=thread
        )
        return {**page, "messages": runtime.store.presentation_messages(page["messages"])}

    @app.get('/api/projects/{pid}/changes')
    async def change_inventory(pid: str, source: str, offset: int = 0, limit: int = 200):
        record = runtime.store.change_details(pid, source)
        changes = record['changes']
        offset, limit = max(0, offset), min(500, max(1, limit))
        entries, position = [], 0
        for operation in ('created', 'modified', 'deleted'):
            for path in changes.get(operation, []):
                if offset <= position < offset + limit:
                    entries.append({'operation': operation, 'path': path})
                position += 1
        end = min(position, offset + len(entries))
        return {**{k: v for k, v in record.items() if k != 'changes'},
                'summary': runtime.store.compact_changes(changes, source),
                'entries': entries, 'offset': offset, 'total': position,
                'next_offset': end if end < position else None}

    @app.get('/api/projects/{pid}/changes/export')
    async def export_changes(pid: str, source: str):
        record = runtime.store.change_details(pid, source)
        return StreamingResponse(json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(record),
                                 media_type='application/json',
                                 headers={'Content-Disposition': 'attachment; filename="file-changes.json"'})
    @app.get('/api/projects/{pid}/discussions')
    async def discussion_list(pid: str, channel: str = 'room', status: str = 'open',
                              offset: int = 0, limit: int = 30, thread: str | None = None):
        runtime.store.get(pid, 'project')
        channel = runtime.resolve_channel(pid, channel)
        page = await asyncio.to_thread(discussions.listing, runtime.store, pid, channel,
                                       status, offset, limit, thread)
        return {**page, 'items': [{**item, 'message': runtime.store.wire_record(item['message'])}
                                for item in page['items']]}

    @app.post('/api/projects/{pid}/discussions/{mid}')
    async def discussion_state(pid: str, mid: str, body: DiscussionState):
        return discussions.set_state(runtime.store, pid, mid, 'human', body.status)

    @app.get("/api/projects/{pid}/conversation/export")
    async def export_conversation(pid: str, channel: str = "room"):
        import sqlite3

        runtime.store.get(pid, "project")
        if channel != "room":
            channel = runtime.resolve_channel(pid, channel)
        names = {a["id"]: a["name"] for a in runtime.store.agents(pid)}

        def lines():
            # Dedicated read transaction: a consistent export without materializing the room.
            connection = sqlite3.connect(f"file:{runtime.root / 'control.sqlite'}?mode=ro", uri=True)
            try:
                for row in connection.execute(
                    "SELECT data FROM records WHERE kind='message' AND project=? AND "
                    "json_extract(data,'$.channel')=? AND COALESCE(json_extract(data,'$.kind'),'message') NOT IN ('job','event') "
                    "ORDER BY created,id",
                    (pid, channel),
                ):
                    message = json.loads(row[0])
                    message.setdefault("sender_name", names.get(message["sender"], message["sender"]))
                    yield json.dumps(message, ensure_ascii=False) + "\n"
            finally:
                connection.close()

        return StreamingResponse(
            lines(),
            media_type="application/x-ndjson",
            headers={"Content-Disposition": 'attachment; filename="conversation.jsonl"'},
        )

    @app.post("/api/projects/{pid}/messages", status_code=201)
    async def message(pid: str, body: MessageCreate):
        if body.kind not in {"message", "idea", "decision"}:
            raise ValueError("Invalid message kind")
        previous = runtime.store.message_request(pid, body.request_id)
        if previous:
            if (previous['text'] != body.text or previous.get('attachments', []) != body.attachments
                    or previous['channel'] != runtime.resolve_channel(pid, body.channel)):
                raise HTTPException(409, 'This send ID already belongs to another message')
            return previous
        assets = [runtime.assets.get(pid, ident) for ident in dict.fromkeys(body.attachments)]
        if not body.text.strip() and not assets:
            raise ValueError('Write a message or attach a file')
        message = runtime.message(pid, "human", **body.model_dump())
        warnings = []
        for aid in message.get('targets', []):
            for asset in assets:
                cap = capability(asset, runtime.agent_settings(aid))
                if not cap['supported']:
                    warnings.append({'agent_id': aid, 'asset_id': asset['id'], **cap})
        if warnings:
            message = runtime.store.patch(message['id'], attachment_warnings=warnings)
            runtime.store.event(pid, 'message.updated', {'id': message['id']})
        return message

    @app.post("/api/projects/{pid}/agents", status_code=201)
    async def spawn(pid: str, body: AgentCreate):
        p = runtime.store.get(pid, "project")
        a = runtime.agent(pid, body.name, body.task, p["director"])
        runtime.message(pid, "human", body.task, targets=[a["id"]], kind="assignment")
        return runtime.public_agent(a)

    @app.get('/api/agents/{aid}/inference')
    async def agent_inference(aid: str):
        agent = runtime.store.get(aid, 'agent', metadata_only=True)
        return {**runtime.agent_inference(aid), 'pending': agent.get('inference_pending')}

    @app.put('/api/agents/{aid}/inference')
    async def agent_configure(aid: str, body: dict):
        return runtime.set_agent_inference(aid, body)

    @app.post('/api/agents/{aid}/inference/select', status_code=202)
    async def agent_select(aid: str, body: ModelSelection):
        preset = next((p for p in local_server.catalog() if p['id'] == body.preset), None)
        if preset is None or body.thinking not in preset['thinking']:
            raise ValueError('Choose a listed model and supported thinking level')
        updates = dict(preset['settings'])
        if updates['provider'] == 'local':
            if body.preset not in local_server.installed():
                raise ValueError('This local model is not installed')
            updates['local_thinking'] = body.thinking == 'on'
        else:
            updates['thinking_level'] = body.thinking
        return runtime.set_agent_inference(aid, updates)

    @app.delete('/api/agents/{aid}/inference/select')
    async def cancel_agent_select(aid: str):
        return runtime.cancel_agent_inference(aid)

    @app.post("/api/agents/{aid}/{action}")
    async def agent_action(aid: str, action: str, body: AgentAction | None = None):
        await runtime.agent_action(aid, action, body.instruction if body else "")
        return {"ok": True}

    @app.patch("/api/agents/{aid}")
    async def rename(aid: str, body: dict):
        a = runtime.store.get(aid, "agent")
        name = body.get("name", "")
        import re

        if not re.fullmatch(r"[\wÀ-ÿ-]{1,32}", name):
            raise ValueError("Use a short name without spaces")
        if any(
            x["id"] != aid and x["name"].casefold() == name.casefold()
            for x in runtime.store.agents(a["project_id"])
        ):
            raise ValueError("Name already used")
        return runtime.public_agent(runtime.update_agent(aid, name=name))

    @app.put("/api/projects/{pid}/budget")
    async def budget(pid: str, body: Budget):
        runtime.store.get(pid, "project")
        changes = body.model_dump(exclude_none=True)
        value = runtime.store.patch(pid, **changes)
        runtime.resolve_satisfied_quotas(pid)
        runtime.store.event(pid, "budget.updated", changes)
        return value

    @app.post('/api/projects/{pid}/resources')
    async def resource_update(pid: str, body: ResourceUpdate):
        return runtime.resources.update(pid, 'human', **body.model_dump())

    @app.post("/api/projects/{pid}/{action}")
    async def project_action(pid: str, action: str):
        await runtime.project_action(pid, action)
        return {"ok": True}

    @app.post("/api/questions/{qid}/answer")
    async def answer(qid: str, body: MessageCreate):
        return await runtime.answer(qid, body.text)

    @app.post("/api/questions/{qid}/quota")
    async def quota_decision(qid: str, body: QuotaDecision):
        return await runtime.decide_quota(qid, body.decision, body.value)

    @app.get('/api/projects/{pid}/resources')
    async def resource_list(pid: str, path: str = '', offset: int = 0, limit: int = 30):
        return await asyncio.to_thread(runtime.resources.inspect, pid, path, offset, limit)

    @app.get('/api/projects/{pid}/resources/packages')
    async def resource_packages(pid: str, path: str = '.thelab/venv', offset: int = 0, limit: int = 100):
        return await asyncio.to_thread(runtime.resources.packages, pid, path, offset, limit)

    @app.get("/api/projects/{pid}/files")
    async def list_files(pid: str):
        return await asyncio.to_thread(files.listing, runtime.workspace(pid))

    @app.get("/api/projects/{pid}/tree")
    async def directory(pid: str, path: str = ".", offset: int = 0, limit: int = 200):
        active = {aid for aid, task in runtime.tasks.items() if not task.done()}
        return await asyncio.to_thread(runtime.explorer.directory, pid, path, offset, limit, active)

    @app.get("/api/projects/{pid}/memory")
    async def memory(pid: str, query: str = "", kind: str = "", offset: int = 0, limit: int = 30,
                     perspective: str = ''):
        aid = runtime.resolve(pid, perspective, allow_closed=True) if perspective and perspective != 'room' else None
        return await asyncio.to_thread(runtime.memory.search, pid, query, aid, kind, offset, limit,
                                       shared_only=perspective == 'room')

    @app.get("/api/projects/{pid}/memory/read")
    async def memory_read(pid: str, source: str, offset: int = 0, limit: int = 16000):
        return await asyncio.to_thread(runtime.memory.read, pid, source, None, offset, limit)

    @app.get("/api/projects/{pid}/memory/versions")
    async def memory_versions(pid: str, path: str):
        return await asyncio.to_thread(runtime.memory.versions, pid, path)

    @app.get("/api/projects/{pid}/memory/version")
    async def memory_version(pid: str, path: str, revision: str):
        return await asyncio.to_thread(runtime.memory.version, pid, path, revision)

    @app.get("/api/projects/{pid}/file")
    async def read_file(pid: str, path: str):
        target = files.safe_path(runtime.workspace(pid), path)
        if not target.is_file():
            raise HTTPException(404, "File not found")
        if target.stat().st_size > 2_000_000:
            raise ValueError("File exceeds the 2 MB editor limit; inspect through the terminal")
        raw = await asyncio.to_thread(files.read_bytes, runtime.workspace(pid), path, 2_000_000)
        try:
            body = raw.decode("utf-8")
        except UnicodeDecodeError:
            return {"path": path, "binary": True, "bytes": len(raw)}
        if b"\0" in raw:
            return {"path": path, "binary": True, "bytes": len(raw)}
        data = {"path": path, "content": body}
        from .memory import is_note
        if is_note(path):
            data.update(runtime.memory.describe(pid, {'source': 'file:' + path, 'channel': 'room'}))
            data['links'] = runtime.memory.links(pid, body)
        return data

    @app.put("/api/projects/{pid}/file")
    async def save_file(pid: str, body: dict):
        root = runtime.workspace(pid)
        target = files.safe_path(root, body["path"])
        existed = target.exists()
        before = files.fingerprint(target) if existed else None
        previous = await asyncio.to_thread(files.read_text, root, body["path"], 2_000_000) if existed else ""
        if body.get("previous") != previous:
            raise HTTPException(409, "This file changed since you opened it. Reload before saving.")
        if len(body["content"].encode()) > 2_000_000:
            raise ValueError("File exceeds editor limit")
        runtime.memory.observe(pid, body["path"])
        files.write(root, body["path"], body["content"])
        runtime.memory.observe(pid, body["path"])
        runtime.store.event(pid, "file.changed", {"agent_id": "human", **files.change_details(root, body["path"], existed, before)})
        from .memory import is_note

        if is_note(body["path"]):
            # Persist a notification without waking idle agents or interrupting their tools.
            recipients = [a["id"] for a in runtime.store.agents(pid) if a["status"] != "closed"]
            match = body["path"].split("/")
            if len(match) >= 4 and match[:2] == ["notes", "agents"] and match[2] in recipients:
                recipients = [match[2]]
            notice = runtime.message(
                pid,
                "system",
                f"The human edited {body['path']}. Re-read it when relevant to your work.",
                targets=recipients,
                kind="memory",
                dispatch=False,
            )
            runtime.store.deliver(notice["id"], recipients)
        return {"ok": True}

    @app.get("/api/jobs/{jid}")
    async def job_detail(jid: str):
        j = runtime.store.get(jid, 'job')
        receipt = await runtime.check_receipt(j)
        return {**runtime.store.get(jid, 'job'), 'receipt': receipt,
                'attempts': runtime.store.command_attempts(j)}

    @app.get("/api/jobs/{jid}/output")
    async def job_output(jid: str, offset: int = 0):
        j = runtime.store.get(jid, "job")
        return {**runtime.sandbox.output(j["project_id"], jid, offset), "status": j["status"]}

    @app.post("/api/jobs/{jid}/{action}")
    async def job_action(jid: str, action: str, body: dict | None = None):
        if action not in {"stop", "input"}:
            raise ValueError("Invalid terminal action")
        j = runtime.store.get(jid, "job")
        return await runtime.sandbox.action(
            j["project_id"], jid, action, text=(body or {}).get("text", "")
        )

    @app.get("/api/projects/{pid}/events")
    async def events(pid: str, request: Request, after: int = 0):
        runtime.store.get(pid, "project")
        cursor = max(after, int(request.headers.get("last-event-id", "0")))

        async def stream():
            nonlocal cursor
            while not await request.is_disconnected():
                batch = runtime.store.events(pid, cursor, compact=True)
                for event in batch:
                    cursor = event["seq"]
                    yield f"id: {cursor}\ndata: {json.dumps(event)}\n\n"
                if not batch:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(1)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    @app.delete("/api/projects/{pid}")
    async def delete(pid: str, confirm: str):
        p = runtime.store.get(pid, "project")
        if confirm != p["name"]:
            raise ValueError("Type the project name to confirm deletion from disk")
        await runtime.project_action(pid, "pause")
        await runtime.workbench.delete_project(pid)
        await runtime.assets.delete_project(pid)
        await runtime.sandbox.remove(pid)
        for path in (runtime.workspace(pid), runtime.sandbox.control(pid), runtime.assets.root / pid):
            if path.exists():
                await asyncio.to_thread(shutil.rmtree, path)
        for a in runtime.store.agents(pid):
            path = runtime.root / "history" / a["id"]
            if path.exists():
                await asyncio.to_thread(shutil.rmtree, path)
        with runtime.store.transaction():
            runtime.memory.delete(pid)
            runtime.store.db.execute(
                "DELETE FROM deliveries WHERE message IN (SELECT id FROM records WHERE project=?)",
                (pid,),
            )
            runtime.store.db.execute("DELETE FROM records WHERE project=?", (pid,))
            runtime.store.db.execute("DELETE FROM events WHERE project=?", (pid,))
        return {"deleted": True}

    static = Path(__file__).with_name("static")
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/")
    async def index():
        return FileResponse(static / "index.html")

    return app
