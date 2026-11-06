"""Lazy filesystem view with provenance from recorded writes, never inferred shell authorship."""
import json
import os
import threading
from collections import OrderedDict
from pathlib import PurePosixPath

from . import files


class Explorer:
    def __init__(self, store, root, resources):
        self.store, self.root, self.resources = store, root, resources
        self.lock = threading.RLock()
        self.cache = OrderedDict()

    def provenance(self, pid):
        # Incremental, disposable projection of the existing journal. No duplicate database.
        with self.lock:
            cursor, paths = self.cache.pop(pid, (0, {}))
            boundary = self.store.latest_event(pid)
            with self.store.lock:
                rows = self.store.db.execute(
                    "SELECT seq,data,created FROM events WHERE project=? AND kind='file.changed' "
                    "AND seq>? AND seq<=? ORDER BY seq", (pid, cursor, boundary),
                ).fetchall()
            for row in rows:
                data = json.loads(row["data"])
                path = str(data.get("path", ""))
                if path.startswith("/project/"):
                    path = path[len("/project/"):]
                path = os.path.normpath(path)
                if path.startswith("/") or ".." in PurePosixPath(path).parts:
                    continue
                item = paths.setdefault(path, {})
                author = {"id": data.get("agent_id", "system"), "at": row["created"]}
                if data.get("operation") == "created":
                    item["creator"] = author
                elif data.get("before_fingerprint") != item.get("fingerprint") or not data.get("before_fingerprint"):
                    item.pop("creator", None)  # An untracked replacement breaks creator continuity.
                item.update(last_editor=author, fingerprint=data.get("fingerprint"))
            self.cache[pid] = (boundary, paths)
            while len(self.cache) > 8:
                self.cache.popitem(last=False)
            return paths.copy()

    def directory(self, pid, path=".", offset=0, limit=200, active_agents=()):
        self.store.get(pid, "project")
        root = (self.root / "projects" / pid).resolve()
        base = files.safe_path(root, path)
        if any(part in files.IGNORED for part in base.relative_to(root).parts):
            raise ValueError("Internal and dependency folders are excluded from the explorer")
        ancestor = base
        while ancestor != root:
            if files.python_environment(ancestor):
                raise ValueError("Python environments are excluded from the project explorer; explicit file reads remain available")
            ancestor = ancestor.parent
        if not base.is_dir():
            raise ValueError("Directory not found")
        offset, limit = max(0, offset), min(200, max(1, limit))
        entries = []
        hidden = 0
        with os.scandir(base) as scan:
            for entry in scan:
                try:
                    if (entry.name in files.IGNORED or entry.is_symlink() or entry.name.endswith(".thelab-write")
                            or entry.name.startswith(".thelab-write-")):
                        hidden += 1
                        continue
                    directory = entry.is_dir(follow_symlinks=False)
                    if directory and files.python_environment(entry.path):
                        hidden += 1
                        continue
                    if not directory and not entry.is_file(follow_symlinks=False):
                        continue
                    entries.append((not directory, entry.name.casefold(), entry.name, entry))
                except FileNotFoundError:
                    continue
        entries.sort(key=lambda item: item[:3])
        provenance = self.provenance(pid)
        agents = self.store.agents(pid, limit=10000)
        names = {a["id"]: {"name": a["name"], "color": f"c{i % 5 + 1}"} for i, a in enumerate(agents)}
        names.update(human={"name": "You", "color": "human-avatar"}, system={"name": "THE LAB", "color": "system"})

        def identity(author):
            return {**author, **names.get(author["id"], {"name": "Archived agent", "color": "system"})}

        activity = []
        for record in self.resources.records(pid):
            claim = self.resources.current_claim(record)
            if claim:
                activity.append({"path": record["path"], "kind": "claimed",
                                 "job_id": claim.get("job_id"), **identity({"id": claim["owner"]})})
        if active_agents:
            with self.store.lock:
                calls = self.store.db.execute(
                    "SELECT json_extract(data,'$.agent_id'),json_extract(data,'$.args.path') FROM records "
                    "WHERE project=? AND kind='call' AND json_extract(data,'$.status')='running' "
                    "AND json_extract(data,'$.name') IN ('write_file','edit_file','append_file')", (pid,),
                ).fetchall()
            for aid, target in calls:
                if aid not in active_agents or not target:
                    continue
                try:
                    normalized = files.safe_path(root, target).relative_to(root).as_posix()
                except ValueError:
                    continue
                activity.append({"path": normalized, "kind": "writing", **identity({"id": aid})})
        result = []
        for is_file, _, name, entry in entries[offset:offset + limit]:
            try:
                stat = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            relative = (base / name).relative_to(root).as_posix()
            recorded = provenance.get(relative, {})
            confirmed = recorded.get("fingerprint") == [stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
            result.append({
                "path": relative, "name": name, "type": "file" if is_file else "directory",
                "bytes": stat.st_size if is_file else None, "modified": stat.st_mtime,
                "creator": identity(recorded["creator"]) if recorded.get("creator") else None,
                "last_editor": identity(recorded["last_editor"]) if recorded.get("last_editor") else None,
                "recorded_version_current": confirmed,
                "activity": [item for item in activity if relative == item["path"]
                             or relative.startswith(item["path"] + "/")
                             or not is_file and item["path"].startswith(relative + "/")],
            })
        end = min(len(entries), offset + limit)
        return {"path": base.relative_to(root).as_posix(), "entries": result, "total": len(entries),
                "offset": offset, "next_offset": end if end < len(entries) else None, "hidden": hidden,
                "notice": "Internal/dependency folders and symlinks are hidden. Authors come from recorded file edits; "
                          "shell or external changes may be unattributed. Working badges are declared resource claims; "
                          "Writing badges are live file-tool calls."}
