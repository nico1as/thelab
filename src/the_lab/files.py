import hashlib
import os
from pathlib import Path

MEMORY = ("OBJECTIVE.md", "STATE.md", "DECISIONS.md")
IGNORED = {".git", ".thelab", "node_modules", "__pycache__", ".venv", ".pytest_cache"}


def safe_path(root, name):
    root = Path(root).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or any(
        p in {".git", ".thelab"} for p in path.relative_to(root).parts
    ):
        raise ValueError("Path must stay inside the project, outside internal directories")
    return path


def write(root, name, content):
    path = safe_path(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".thelab-write")
    temp.write_text(content)
    temp.replace(path)


def listing(root):
    result = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED and not (Path(folder) / d).is_symlink())
        for name in sorted(names):
            path = Path(folder) / name
            if path.is_symlink():
                continue
            result.append({"path": str(path.relative_to(root)), "bytes": path.stat().st_size})
            if len(result) >= 2000:
                return result
    return result


def snapshot(root):
    result = {}
    for item in listing(root):
        path = Path(root) / item["path"]
        if item["bytes"] > 2_000_000:
            result[item["path"]] = (str(path.stat().st_mtime_ns), None)
        else:
            data = path.read_bytes()
            result[item["path"]] = (
                hashlib.sha256(data).hexdigest(),
                data.decode(errors="replace").splitlines() if b"\0" not in data else None,
            )
    return result


def changes(before, after):
    import difflib

    created = sorted(after.keys() - before.keys())
    deleted = sorted(before.keys() - after.keys())
    modified = sorted(k for k in before.keys() & after.keys() if before[k][0] != after[k][0])
    added = removed = 0
    for key in created + deleted + modified:
        old, new = before.get(key, (None, []))[1], after.get(key, (None, []))[1]
        if old is None or new is None:
            continue
        for tag, i, j, x, y in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if tag in ("replace", "delete"):
                removed += j - i
            if tag in ("replace", "insert"):
                added += y - x
    return {
        "created": created,
        "modified": modified,
        "deleted": deleted,
        "added_lines": added,
        "removed_lines": removed,
        "scope": "project during this work interval; concurrent changes may be included",
    }
