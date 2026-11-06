"""HTTP contracts for the workbench. Install before the project's catch-all action route."""
import asyncio
from typing import Literal

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from . import files
from .workbench import Workbench


class RunCreate(BaseModel):
    command: str = Field(min_length=1, max_length=30000)
    cwd: str = Field(default=".", max_length=2000)
    target: Literal["container", "host"] = "container"
    kind: Literal["run", "test", "terminal", "service"] = "run"
    port: int | None = Field(default=None, ge=1, le=65535)
    label: str = Field(default="", max_length=120)
    request_id: str | None = Field(default=None, min_length=1, max_length=120)


class TerminalAction(BaseModel):
    text: str = Field(default="", max_length=64000)
    cols: int = Field(default=100, ge=20, le=400)
    rows: int = Field(default=30, ge=5, le=200)


class HostDecision(BaseModel):
    approve: bool


class FileOperation(BaseModel):
    operation: Literal["create_file", "create_directory", "move", "delete"]
    path: str = Field(min_length=1, max_length=2000)
    destination: str | None = Field(default=None, max_length=2000)
    content: str = Field(default="", max_length=2_000_000)
    recursive: bool = False
    previous_hash: str | None = Field(default=None, max_length=64)


def install_workbench(app, runtime):
    workbench = getattr(runtime, "workbench", None) or Workbench(runtime)
    runtime.workbench = workbench

    @app.get("/api/projects/{pid}/workbench")
    async def snapshot(pid: str):
        return await workbench.snapshot(pid)

    @app.post("/api/projects/{pid}/runs", status_code=201)
    async def run(pid: str, body: RunCreate):
        return await workbench.run(pid, **body.model_dump())

    @app.get("/api/projects/{pid}/runs/{key}")
    async def detail(pid: str, key: str):
        return await workbench.sync(workbench.get(pid, key))

    @app.get("/api/projects/{pid}/runs/{key}/output")
    async def output(pid: str, key: str, offset: int = 0):
        return await asyncio.to_thread(workbench.output, pid, key, offset)

    @app.post("/api/projects/{pid}/runs/{key}/{action}")
    async def action(pid: str, key: str, action: str, body: TerminalAction | None = None):
        return await workbench.action(pid, key, action, **(body or TerminalAction()).model_dump())

    @app.post("/api/projects/{pid}/host-requests/{key}/decision")
    async def decision(pid: str, key: str, body: HostDecision):
        return await workbench.decide(pid, key, body.approve)

    @app.get("/api/projects/{pid}/entrypoints")
    async def entrypoints(pid: str):
        runtime.workspace(pid)
        return workbench.records("workbench_entrypoint", pid)

    @app.post("/api/projects/{pid}/entrypoints", status_code=201)
    async def entrypoint(pid: str, body: RunCreate):
        value = body.model_dump(exclude={"request_id"})
        return workbench.entrypoint(pid, **value)

    @app.delete("/api/projects/{pid}/entrypoints/{key}")
    async def delete_entrypoint(pid: str, key: str):
        workbench.get(pid, key, "workbench_entrypoint")
        with runtime.store.transaction():
            runtime.store.db.execute("DELETE FROM records WHERE id=?", (key,))
            runtime.store.event(pid, "workbench.entrypoint_removed", {"entrypoint_id": key})
        return {"deleted": True}

    @app.post("/api/projects/{pid}/files/operation")
    async def file_operation(pid: str, body: FileOperation):
        data = body.model_dump()
        data["name"] = data.pop("path")
        try:
            result = await asyncio.to_thread(files.operate, runtime.workspace(pid), **data)
        except OSError as exc:
            raise HTTPException(409, str(exc)) from exc
        runtime.store.event(pid, "file.changed", {**result, "agent_id": "human"})
        return result

    @app.get("/api/projects/{pid}/files/search")
    async def search_files(pid: str, q: str = "", limit: int = 100):
        root = runtime.workspace(pid)
        limit = min(200, max(1, limit))
        terms = q.casefold().split()

        def find():
            matches = [item for item in files.listing(root) if all(term in item["path"].casefold() for term in terms)]
            return {"items": [{**item, "type": "file"} for item in matches[:limit]], "has_more": len(matches) > limit}

        return await asyncio.to_thread(find)

    @app.websocket("/api/projects/{pid}/runs/{key}/terminal")
    async def terminal(websocket: WebSocket, pid: str, key: str):
        # HTTP middleware does not protect WebSockets. Enforce the same-origin rule here.
        origin = websocket.headers.get("origin", "").rstrip("/")
        host = websocket.headers.get("host", "")
        if origin not in {f"http://{host}", f"https://{host}"} or host.split(":")[0] not in {"localhost", "127.0.0.1", "testserver"}:
            await websocket.close(code=1008)
            return
        try:
            workbench.get(pid, key)
        except KeyError:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        offset = max(0, int(websocket.query_params.get("offset", "0")))

        async def receive():
            while True:
                payload = await websocket.receive_json()
                action = payload.get("action", "input")
                if action not in {"input", "resize"}:
                    raise ValueError("Use input or resize on a terminal connection")
                data = TerminalAction.model_validate({k: v for k, v in payload.items() if k != "action"})
                await workbench.action(pid, key, action, **data.model_dump())

        task = asyncio.create_task(receive())
        try:
            while not task.done():
                page = await asyncio.to_thread(workbench.output, pid, key, offset)
                state = await workbench.sync(workbench.get(pid, key))
                page["status"] = state["status"]
                if page["text"] or state["status"] not in {"starting", "running"}:
                    await websocket.send_json(page)
                offset = page["offset"]
                if state["status"] not in {"starting", "running"} and not page["next_offset"]:
                    break
                await asyncio.sleep(0.1)
        except (WebSocketDisconnect, OSError, ValueError):
            pass
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            try:
                await websocket.close()
            except (RuntimeError, WebSocketDisconnect, OSError):
                pass

    return workbench
