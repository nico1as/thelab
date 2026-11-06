"""File navigation and read-only compatibility for historical operator runs."""
import asyncio
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import files
from .workbench import Workbench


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

    @app.get("/api/projects/{pid}/runs/{key}")
    async def detail(pid: str, key: str):
        return await workbench.sync(workbench.get(pid, key))

    @app.get("/api/projects/{pid}/runs/{key}/output")
    async def output(pid: str, key: str, offset: int = 0):
        return await asyncio.to_thread(workbench.output, pid, key, offset)

    @app.post("/api/projects/{pid}/runs/{key}/stop")
    async def stop_legacy_run(pid: str, key: str):
        return await workbench.action(pid, key, "stop")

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

    return workbench
