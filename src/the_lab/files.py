import hashlib
import os
from pathlib import Path

MEMORY = ("OBJECTIVE.md", "STATE.md", "DECISIONS.md")
IGNORED = {".git", ".thelab", "node_modules", "__pycache__", ".venv", ".pytest_cache"}


def safe_path(root, name):
    root = Path(root).resolve()
    # /project is the actual sandbox mount advertised to agents. Translate it
    # before applying the same host-side containment and symlink checks.
    virtual = Path(name)
    if virtual.is_relative_to("/project"):
        name = virtual.relative_to("/project")
    path = (root / name).resolve()
    if not path.is_relative_to(root) or any(
        p in {".git", ".thelab"} for p in path.relative_to(root).parts
    ):
        raise ValueError("Path must stay inside the project, outside internal directories. "
                         "Use a relative path or /project/...; use cwd='.' or cwd='/project' for its root.")
    return path


def write(root, name, content):
    path = safe_path(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".thelab-write")
    temp.write_text(content)
    temp.replace(path)


def apply_edits(text, edits):
    """Resolve all exact edits in memory; a failed batch never partially writes."""
    if not isinstance(edits, list) or not edits:
        raise ValueError("Supply a non-empty edits list or one old/new pair.")
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict) or not isinstance(edit.get('old'), str) or not isinstance(edit.get('new'), str):
            raise ValueError(f"Edit {index} requires string old and new fields. No changes made.")
        old = edit['old']
        if not old:
            raise ValueError("Empty old text is not an edit. Use append_file instead. No changes made.")
        count = text.count(old)
        if count == 0:
            raise ValueError(f"Edit {index}: old text was not found (0 matches). No changes made. "
                             "Read the affected region and copy its exact text, including whitespace.")
        if count > 1:
            raise ValueError(f"Ambiguous edit {index}: {count} matches. No changes made. "
                             "Include surrounding context to identify one occurrence.")
        text = text.replace(old, edit['new'], 1)
    return text

def fingerprint(path):
    stat = path.stat()
    return [stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def change_details(root, name, existed, before=None):
    path = safe_path(root, name)
    return {"path": path.relative_to(Path(root).resolve()).as_posix(),
            "operation": "modified" if existed else "created",
            "before_fingerprint": before, "fingerprint": fingerprint(path)}


def listing(root):
    result = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        # Virtual environments are identified by their standard marker, not their
        # chosen directory name. Explicit reads still use safe_path, independently
        # of this project-source inventory. Never follow a directory/marker link.
        dirs[:] = sorted(d for d in dirs if d not in IGNORED
                         and not (Path(folder) / d).is_symlink()
                         and not python_environment(Path(folder) / d))
        for name in sorted(names):
            path = Path(folder) / name
            if path.is_symlink():
                continue
            result.append({"path": str(path.relative_to(root)), "bytes": path.stat().st_size})
    return result


def python_environment(path):
    marker = Path(path) / "pyvenv.cfg"
    return not marker.is_symlink() and marker.is_file()


def page(text, offset=0, limit=16000):
    """Explicit, recoverable character pagination; never pretend an excerpt is the file."""
    offset, limit = max(0, offset), min(24000, max(1, limit))
    body = text[offset : offset + limit]
    end = offset + len(body)
    return {
        "text": body,
        "offset": offset,
        "end_offset": end,
        "total_chars": len(text),
        "truncated": end < len(text),
        "next_offset": end if end < len(text) else None,
        "complete": offset == 0 and end == len(text),
        "notice": (
            f"PARTIAL READ. Continue at offset={end}. Do not replace the file using this excerpt."
            if end < len(text)
            else "End of content."
        ),
        "revision": hashlib.sha256(text.encode()).hexdigest(),
    }


def line_page(text, start_line=1, line_count=200):
    """Line navigation with character receipts, including a lossless long-line fallback."""
    if start_line < 1 or line_count < 1:
        raise ValueError("start_line and line_count must be positive")
    lines = text.splitlines(keepends=True)
    first = min(start_line - 1, len(lines))
    offset = sum(map(len, lines[:first]))
    length = sum(map(len, lines[first:first + line_count]))
    result = page(text, offset, max(1, length))
    end = offset
    following = first
    while following < len(lines) and end + len(lines[following]) <= result["end_offset"]:
        end += len(lines[following])
        following += 1
    boundary = end == result["end_offset"]
    result.update(start_line=first + 1, total_lines=len(lines),
                  next_line=following + 1 if boundary and result["truncated"] else None)
    if result["truncated"]:
        continuation = (f"start_line={result['next_line']}" if boundary
                        else f"character offset={result['next_offset']} (page ends inside a line)")
        result["notice"] = f"PARTIAL READ. Continue at {continuation}. Do not replace the file using this excerpt."
    return result


def snapshot(root):
    result = {}
    for item in listing(root):
        path = Path(root) / item["path"]
        if item["bytes"] > 256_000:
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
        for tag, i, j, x, y in difflib.SequenceMatcher(None, old, new, autojunk=True).get_opcodes():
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
        "line_counts_partial": any(
            before.get(k, (None, []))[1] is None or after.get(k, (None, []))[1] is None
            for k in created + deleted + modified
        ),
        "scope": "project during this work interval; concurrent changes may be included",
    }
