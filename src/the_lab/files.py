import hashlib
import os
import shutil
import stat
import uuid
from contextlib import contextmanager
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


@contextmanager
def parent_fd(root, name, *, create=False, internal=False):
    """Walk from an anchored root without following replaced directory links."""
    root = Path(root).resolve()
    path = root / name if internal else safe_path(root, name)
    relative = path.relative_to(root)
    if not relative.parts or any(p in {"..", "."} for p in relative.parts):
        raise ValueError("A regular file path is required")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = following
        yield fd, relative.name
    finally:
        os.close(fd)


@contextmanager
def open_regular(root, name, *, internal=False):
    """No FIFO blocking, device reads or symlink races across a sandbox boundary."""
    with parent_fd(root, name, internal=internal) as (parent, leaf):
        fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Only regular files can be read")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


def read_bytes(root, name, limit=2_000_000, *, internal=False):
    with open_regular(root, name, internal=internal) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"File exceeds the {limit:,} byte read limit; use a terminal or a smaller artifact")
    return data


def read_text(root, name, limit=2_000_000, *, internal=False):
    return read_bytes(root, name, limit, internal=internal).decode("utf-8")


def write(root, name, content):
    write_bytes(root, name, content.encode("utf-8"))


def write_bytes(root, name, content):
    with parent_fd(root, name, create=True) as (parent, leaf):
        temporary = ".thelab-write-" + uuid.uuid4().hex
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            try:
                previous = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISREG(previous.st_mode):
                    raise ValueError("Only regular files can be replaced")
                os.fchmod(fd, stat.S_IMODE(previous.st_mode))
            except FileNotFoundError:
                os.fchmod(fd, 0o644)
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(content)
                stream.flush()
                os.fsync(fd)
            os.replace(temporary, leaf, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            os.close(fd)
            try:
                os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass


def operate(root, operation, name, destination=None, content="", recursive=False, previous_hash=None):
    """Explicit human explorer changes. Nonempty directories need explicit recursive deletion."""
    path = safe_path(root, name)
    relative = path.relative_to(Path(root).resolve()).as_posix()
    if not relative or relative == ".":
        raise ValueError("The project root cannot be changed through the explorer")
    if previous_hash and hashlib.sha256(read_bytes(root, name, 100_000_000)).hexdigest() != previous_hash:
        raise ValueError("File changed since it was opened; reload before changing it")
    with parent_fd(root, name, create=operation in {"create_file", "create_directory"}) as (parent, leaf):
        if operation == "create_file":
            data = content.encode("utf-8")
            if len(data) > 2_000_000:
                raise ValueError("File exceeds editor limit")
            fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=parent)
            with os.fdopen(fd, "wb") as output:
                output.write(data)
        elif operation == "create_directory":
            os.mkdir(leaf, dir_fd=parent)
        elif operation == "delete":
            info = os.stat(leaf, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                if recursive:
                    if not shutil.rmtree.avoids_symlink_attacks:
                        raise ValueError("Safe recursive deletion is unavailable on this platform")
                    shutil.rmtree(leaf, dir_fd=parent)
                else:
                    os.rmdir(leaf, dir_fd=parent)
            elif stat.S_ISREG(info.st_mode):
                os.unlink(leaf, dir_fd=parent)
            else:
                raise ValueError("Only regular files and directories can be changed")
        elif operation == "move":
            if not destination:
                raise ValueError("Choose a destination path")
            with parent_fd(root, destination, create=True) as (target, target_leaf):
                # Linux renameat2 makes no-clobber moves atomic even while agents write.
                import ctypes
                library = ctypes.CDLL(None, use_errno=True)
                rename = getattr(library, "renameat2", None)
                if rename is None:
                    raise ValueError("Atomic no-clobber moves are unavailable on this platform")
                if rename(parent, os.fsencode(leaf), target, os.fsencode(target_leaf), 1) != 0:
                    error = ctypes.get_errno()
                    raise OSError(error, os.strerror(error))
        else:
            raise ValueError("Unknown explorer operation")
    return {"path": relative, "operation": operation, "destination": destination}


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
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or name.startswith(".thelab-write-"):
                continue
            result.append({"path": str(path.relative_to(root)), "bytes": info.st_size})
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
        if item["bytes"] > 256_000:
            try:
                with open_regular(root, item["path"]) as stream:
                    result[item["path"]] = (str(os.fstat(stream.fileno()).st_mtime_ns), None)
            except (OSError, ValueError):
                continue
        else:
            try:
                data = read_bytes(root, item["path"], 256_000)
            except (OSError, ValueError):
                continue  # A concurrent replacement must not block/fail the whole inventory.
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
