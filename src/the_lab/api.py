import asyncio
import json
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import files
from .config import Settings
from .runtime import Runtime


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    objective: str = Field(default="", max_length=20000)


class MessageCreate(BaseModel):
    text: str = Field(min_length=1, max_length=30000)
    targets: list[str] = []
    channel: str = "room"
    kind: str = "message"
    reply_to: str | None = None


class Budget(BaseModel):
    budget_usd: float = Field(gt=0)
    disk_bytes: int = Field(gt=0)


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    task: str = Field(min_length=1, max_length=10000)


def create_app(settings=None):
    settings = settings or Settings()
    runtime = Runtime(settings)

    @asynccontextmanager
    async def lifespan(app):
        await runtime.start()
        yield
        await runtime.close()

    app = FastAPI(title="THE LAB", lifespan=lifespan)
    app.state.runtime = runtime
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def local_origin(request, call_next):
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Cross-origin requests are disabled"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"detail": "Item not found"}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/api/health")
    async def health():
        return {
            "status": "ok",
            "model": settings.model,
            "location": settings.google_location,
            "pricing_configured": bool(
                settings.input_usd_per_million and settings.output_usd_per_million
            ),
        }

    @app.get("/api/projects")
    async def projects():
        return runtime.store.list("project")

    @app.post("/api/projects", status_code=201)
    async def create(body: ProjectCreate):
        return runtime.project(body.name.strip(), body.objective)

    @app.get("/api/projects/{pid}")
    async def detail(pid: str):
        project = runtime.store.get(pid, "project")
        return {
            "project": {
                **project,
                "path": str(runtime.workspace(pid)),
                "cost": runtime.cost(project),
                "budget_reason": runtime.budget_reason(pid),
            },
            "agents": [runtime.public_agent(a) for a in runtime.store.list("agent", pid)],
            "messages": runtime.store.list("message", pid, 200),
            "questions": runtime.store.list("question", pid),
            "jobs": runtime.store.list("job", pid, 100),
        }

    @app.post("/api/projects/{pid}/messages", status_code=201)
    async def message(pid: str, body: MessageCreate):
        if body.kind not in {"message", "idea", "decision"}:
            raise ValueError("Invalid message kind")
        return await runtime.human_message(pid, **body.model_dump())

    @app.post("/api/projects/{pid}/agents", status_code=201)
    async def spawn(pid: str, body: AgentCreate):
        p = runtime.store.get(pid, "project")
        a = runtime.agent(pid, body.name, body.task, p["director"])
        runtime.message(pid, "human", body.task, targets=[a["id"]], kind="assignment")
        return runtime.public_agent(a)

    @app.post("/api/agents/{aid}/{action}")
    async def agent_action(aid: str, action: str):
        await runtime.agent_action(aid, action)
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
            for x in runtime.store.list("agent", a["project_id"])
        ):
            raise ValueError("Name already used")
        return runtime.public_agent(runtime.update_agent(aid, name=name))

    @app.put("/api/projects/{pid}/budget")
    async def budget(pid: str, body: Budget):
        runtime.store.get(pid, "project")
        value = runtime.store.patch(pid, **body.model_dump())
        runtime.store.event(pid, "budget.updated", body.model_dump())
        return value

    @app.post("/api/projects/{pid}/{action}")
    async def project_action(pid: str, action: str):
        await runtime.project_action(pid, action)
        return {"ok": True}

    @app.post("/api/questions/{qid}/answer")
    async def answer(qid: str, body: MessageCreate):
        return await runtime.answer(qid, body.text)

    @app.get("/api/projects/{pid}/files")
    async def list_files(pid: str):
        return await asyncio.to_thread(files.listing, runtime.workspace(pid))

    @app.get("/api/projects/{pid}/file")
    async def read_file(pid: str, path: str):
        target = files.safe_path(runtime.workspace(pid), path)
        if not target.is_file():
            raise HTTPException(404, "File not found")
        if target.stat().st_size > 2_000_000:
            raise ValueError("File exceeds the 2 MB editor limit; inspect through the terminal")
        return {"path": path, "content": target.read_text(errors="replace")}

    @app.put("/api/projects/{pid}/file")
    async def save_file(pid: str, body: dict):
        root = runtime.workspace(pid)
        target = files.safe_path(root, body["path"])
        previous = target.read_text() if target.exists() else ""
        if body.get("previous") != previous:
            raise HTTPException(409, "This file changed since you opened it. Reload before saving.")
        if len(body["content"].encode()) > 2_000_000:
            raise ValueError("File exceeds editor limit")
        files.write(root, body["path"], body["content"])
        runtime.store.event(pid, "file.changed", {"agent_id": "human", "path": body["path"]})
        return {"ok": True}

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
                batch = runtime.store.events(pid, cursor)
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
        await runtime.sandbox.remove(pid)
        for path in (runtime.workspace(pid), runtime.sandbox.control(pid)):
            if path.exists():
                await asyncio.to_thread(shutil.rmtree, path)
        for a in runtime.store.list("agent", pid):
            path = runtime.root / "history" / a["id"]
            if path.exists():
                await asyncio.to_thread(shutil.rmtree, path)
        with runtime.store.transaction():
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
