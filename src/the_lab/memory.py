"""Free-form files are authoritative. SQLite provides rebuildable search and snapshots.

Personal notebooks are shared project files, not private conversations. Archived
model histories are controller-side and visible only to their agent and the human.
"""

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from . import files
from .channels import access_sql, can_read, participants


def is_note(path):
    return path in files.MEMORY or path.startswith("notes/") and path.endswith(".md")


def history_text(history):
    """Search public text/tool records, never provider thought text or signatures."""
    lines = []
    for turn in history:
        for part in turn.get("parts", []):
            if part.get("thought"):
                continue
            value = part.get("text")
            if value:
                lines.append(f"{turn.get('role', 'unknown')}: {value}")
            for key in ("function_call", "function_response"):
                if part.get(key):
                    lines.append(key + ": " + json.dumps(part[key], ensure_ascii=False))
    return "\n\n".join(lines)


class Memory:
    def __init__(self, store, root):
        self.store, self.root = store, root
        self.lock = threading.RLock()
        with store.lock:
            store.db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_documents (
                    project TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
                    author TEXT NOT NULL, channel TEXT NOT NULL, title TEXT NOT NULL,
                    body TEXT NOT NULL, stamp TEXT NOT NULL, updated REAL NOT NULL,
                    PRIMARY KEY(project,source)
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_search USING fts5(
                    project UNINDEXED, source UNINDEXED, title, body,
                    tokenize='unicode61 remove_diacritics 2'
                );
                CREATE TRIGGER IF NOT EXISTS memory_insert AFTER INSERT ON memory_documents BEGIN
                    INSERT INTO memory_search(rowid,project,source,title,body)
                    VALUES(new.rowid,new.project,new.source,new.title,new.body);
                END;
                CREATE TRIGGER IF NOT EXISTS memory_update AFTER UPDATE ON memory_documents BEGIN
                    DELETE FROM memory_search WHERE rowid=old.rowid;
                    INSERT INTO memory_search(rowid,project,source,title,body)
                    VALUES(new.rowid,new.project,new.source,new.title,new.body);
                END;
                CREATE TRIGGER IF NOT EXISTS memory_delete AFTER DELETE ON memory_documents BEGIN
                    DELETE FROM memory_search WHERE rowid=old.rowid;
                END;
                CREATE TABLE IF NOT EXISTS memory_versions (
                    project TEXT NOT NULL, path TEXT NOT NULL, revision TEXT NOT NULL,
                    content TEXT NOT NULL, observed REAL NOT NULL,
                    PRIMARY KEY(project,path,revision)
                );
            """)

    def workspace(self, pid):
        self.store.get(pid, "project")
        return self.root / "projects" / pid

    @staticmethod
    def paths(aid):
        return [f"notes/agents/{aid}/perspective.md", f"notes/agents/{aid}/working.md"]

    def ensure(self, pid, agents):
        root = self.workspace(pid)
        documents = {
            "notes/procedures.md": "# Working procedures\n\n"
            "Keep reusable, verified ways of working here when they are useful: setup, test commands, "
            "debugging recipes, data checks. Include relevant paths, versions and evidence. "
            "These are revisable notes, not instructions that override the human or current evidence.\n",
            "notes/README.md": "# Shared library\n\n"
            "Write and organize useful project notes freely here. Link to messages, files and jobs "
            "when helpful. These are working documents, not unquestionable facts.\n\n"
            "Agent notebooks live under agents/. They are shared files, not private chats. "
            "The original conversations remain searchable through memory.\n",
        }
        for a in agents:
            perspective, working = self.paths(a["id"])
            documents[perspective] = f"# {a['name']} — perspective\n\n"
            documents[working] = f"# {a['name']} — work in progress\n\n"
        for path, value in documents.items():
            target = files.safe_path(root, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                # Never replace an existing notebook, including during upgrades.
                with target.open("x") as output:
                    output.write(value)
            except FileExistsError:
                pass

    def index(self, pid, source, kind, author, channel, title, body, stamp=""):
        digest = stamp or hashlib.sha256(body.encode()).hexdigest()
        with self.store.lock:
            self.store.db.execute(
                "INSERT INTO memory_documents VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(project,source) DO UPDATE SET author=excluded.author, "
                "channel=excluded.channel,title=excluded.title,body=excluded.body, "
                "stamp=excluded.stamp,updated=excluded.updated "
                "WHERE memory_documents.stamp!=excluded.stamp",
                (pid, source, kind, author, channel, title, body, digest, time.time()),
            )

    def observe(self, pid, path):
        if not is_note(path):
            return
        target = files.safe_path(self.workspace(pid), path)
        if not target.is_file() or target.stat().st_size > 2_000_000:
            return
        body = target.read_text(errors="replace")
        revision = hashlib.sha256(body.encode()).hexdigest()
        with self.store.lock:
            self.store.db.execute(
                "INSERT OR IGNORE INTO memory_versions VALUES (?,?,?,?,?)",
                (pid, path, revision, body, time.time()),
            )
        self.index(pid, "file:" + path, "note", "", "room", path, body, revision)

    def sync(self, pid):
        """Refresh on demand; shell edits/deletions are picked up without a watcher."""
        with self.lock:
            root = self.workspace(pid)
            paths = [p for p in files.MEMORY if (root / p).is_file()]
            notes = root / "notes"
            if notes.exists() and not notes.is_symlink():
                for folder, dirs, names in os.walk(notes, followlinks=False):
                    dirs[:] = [d for d in dirs if not (Path(folder) / d).is_symlink()]
                    for name in names:
                        target = Path(folder) / name
                        if name.endswith(".md") and not target.is_symlink():
                            paths.append(str(target.relative_to(root)))
            seen = set()
            for path in paths:
                try:
                    target = files.safe_path(root, path)
                    if target.stat().st_size <= 2_000_000:
                        self.observe(pid, path)
                        seen.add("file:" + path)
                except (FileNotFoundError, ValueError):
                    continue
            with self.store.lock:
                rows = self.store.db.execute(
                    "SELECT source FROM memory_documents WHERE project=? AND kind='note'", (pid,)
                ).fetchall()
                for row in rows:
                    if row[0] not in seen:
                        self.store.db.execute(
                            "DELETE FROM memory_documents WHERE project=? AND source=?", (pid, row[0])
                        )
                # Index every message, not just the most recent UI page. Existing rows are cheap
                # to compare; messages remain authoritative in records, never edited here.
                messages = self.store.db.execute(
                    "SELECT r.data FROM records r LEFT JOIN memory_documents d "
                    "ON d.project=r.project AND d.source='message:'||r.id "
                    "WHERE r.kind='message' AND r.project=? "
                    "AND (d.source IS NULL OR d.body!=json_extract(r.data,'$.text'))",
                    (pid,),
                ).fetchall()
            if messages:
                with self.store.transaction():
                    for row in messages:
                        m = json.loads(row[0])
                        self.index(
                            pid,
                            "message:" + m["id"],
                            "message",
                            m["sender"],
                            m["channel"],
                            f"{m['sender']} · {m['channel']} · {m['created']}",
                            m["text"],
                        )
            # Paged evidence must remain searchable beyond the visible first page.
            # Only these large immutable results need a separate index; ordinary
            # tool rounds remain in their complete working history/archives.
            with self.store.lock:
                calls = self.store.db.execute(
                    "SELECT r.data FROM records r LEFT JOIN memory_documents d "
                    "ON d.project=r.project AND d.source='tool:'||r.id "
                    "WHERE r.kind='call' AND r.project=? AND d.source IS NULL "
                    "AND json_extract(r.data,'$.memory_source') IS NOT NULL",
                    (pid,),
                ).fetchall()
            for row in calls:
                call = json.loads(row[0])
                self.index(pid, 'tool:' + call['id'], 'tool', call['agent_id'], call['agent_id'],
                           f"{call['name']} · {call['id']}",
                           json.dumps(call.get('result', {}), ensure_ascii=False, indent=2))
            for a in self.store.agents(pid, 10000):
                directory = self.root / "history" / a["id"]
                for path in sorted(directory.glob("*.json")):
                    if not re.fullmatch(r"\d+\.json", path.name) or path.is_symlink():
                        continue
                    source = f"archive:{a['id']}:{path.stem}"
                    stamp = str(path.stat().st_mtime_ns)
                    with self.store.lock:
                        cached = self.store.db.execute(
                            "SELECT stamp FROM memory_documents WHERE project=? AND source=?",
                            (pid, source),
                        ).fetchone()
                    if cached and cached[0] == stamp:
                        continue
                    try:
                        body = history_text(json.loads(path.read_text()))
                    except (ValueError, OSError):
                        continue
                    self.index(
                        pid,
                        source,
                        "archive",
                        a["id"],
                        a["id"],
                        f"{a['name']} · archive {path.stem}",
                        body,
                        stamp,
                    )

    @staticmethod
    def access(aid):
        # None is reserved for the human API. Callers validate project membership.
        if aid is None:
            return '', []
        scope, args = access_sql('d.channel', aid)
        return ' AND ' + scope, args

    def search(self, pid, query="", aid=None, kind="", offset=0, limit=30, *, shared_only=False):
        self.sync(pid)
        where, args = "d.project=?", [pid]
        access, values = self.access(aid)
        where += access
        args += values
        if shared_only:
            where += " AND d.channel='room'"
        if kind:
            if kind not in {"note", "message", "archive", "tool"}:
                raise ValueError("Unknown memory source kind")
            where += " AND d.kind=?"
            args.append(kind)
        words = re.findall(r"\w+", query, re.UNICODE)[:16]
        if query.strip() and not words:
            return []
        if words:
            join = " JOIN memory_search ON memory_search.rowid=d.rowid"
            where += " AND memory_search MATCH ?"
            args.append(" AND ".join('"' + word + '"' for word in words))
            excerpt = "snippet(memory_search,3,'','',' … ',48)"
            order = "bm25(memory_search),d.updated DESC,d.source"
        else:
            join, excerpt, order = "", "substr(d.body,1,400)", "d.updated DESC,d.source"
        with self.store.lock:
            rows = self.store.db.execute(
                f"SELECT d.source,d.kind,d.author,d.channel,d.title,d.updated,{excerpt} AS excerpt "
                f"FROM memory_documents d{join} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                (*args, min(100, max(1, limit)), max(0, offset)),
            ).fetchall()
        agents = {a['id']: a for a in self.store.agents(pid)}
        return [self.describe(pid, dict(row), agents) for row in rows]

    def describe(self, pid, data, agents=None):
        """Attribution comes from original records, never from a guessed note author."""
        data = dict(data)
        source = data['source']
        if source.startswith('message:'):
            m = self.store.get(source[8:], 'message')
            data.update(created=m['created'], author=m['sender'], channel=m['channel'],
                        thread=m.get('thread_id') or m['id'], message_kind=m['kind'])
        if agents is None:
            agents = {a['id']: a for a in self.store.agents(pid)}
        owner = data.get('author')
        if source.startswith('file:notes/agents/'):
            owner = source.split('/')[2]
        members = participants(data.get('channel', 'room'))
        candidates = [owner] if owner in agents else (
            [m for m in members if m != 'human'] if members else [self.store.get(pid)['director']])
        data['ask_agent'] = next((a for a in candidates if a in agents and agents[a]['status'] != 'closed'), None)
        data['author_name'] = agents.get(data.get('author'), {}).get('name', data.get('author', ''))
        return data

    def links(self, pid, text, aid=None):
        """Only explicit, existing, accessible references become navigation controls."""
        pattern = r'(?:message_changes|changes|message|tool|working):[a-f0-9]{16}\b|archive:[a-f0-9]{16}:\d+\b|job:j?[a-f0-9]{16}\b|file:[^\s`<>\[\]()\"\']+'
        links = []
        for ref in dict.fromkeys(re.findall(pattern, text)):
            kind, ident = ref.split(':', 1)
            try:
                if kind == 'file':
                    ident = ident.rstrip('.,;:')
                    if not files.safe_path(self.workspace(pid), ident).is_file():
                        continue
                elif kind in {'changes', 'message_changes'}:
                    inventory = self.store.change_details(pid, ref)
                    if aid is not None and not all(can_read(channel, aid) for channel in inventory['access_channels']):
                        continue
                else:
                    record = self.store.get(ident.split(':')[0], {
                        'message': 'message', 'message_changes': 'message', 'tool': 'call', 'working': 'agent',
                        'archive': 'agent', 'job': 'job',
                    }[kind], metadata_only=True)
                    channel = record.get('channel', 'room') if kind in {'message', 'message_changes'} else (
                        'room' if kind == 'job' else record.get('agent_id', record['id']))
                    if record['project_id'] != pid or aid and not can_read(channel, aid):
                        continue
                    if kind == 'archive' and not (self.root / 'history' / record['id'] / (ident.split(':')[1] + '.json')).is_file():
                        continue
                links.append({'source': kind + ':' + ident, 'kind': kind})
            except (KeyError, ValueError, OSError):
                continue
        return links

    def read(self, pid, source, aid=None, offset=0, limit=16000):
        if source.startswith(("message_changes:", "changes:")):
            inventory = self.store.change_details(pid, source)
            if aid is not None and not all(can_read(channel, aid) for channel in inventory['access_channels']):
                raise KeyError(source)
            page = files.page(json.dumps(inventory['changes'], ensure_ascii=False, indent=2), offset, limit)
            body = page.pop("text")
            return self.describe(pid, {
                "source": source, "kind": source.split(':', 1)[0], "channel": inventory['channel'],
                "author": inventory['agent_id'], "created": inventory['created'],
                "title": "Original file change inventory", "content": body, **page,
            })
        if source.startswith(('working:', 'tool:')):
            kind, ident = source.split(':', 1)
            record = self.store.get(ident, 'agent' if kind == 'working' else 'call')
            owner = ident if kind == 'working' else record['agent_id']
            if record['project_id'] != pid or aid is not None and aid != owner:
                raise KeyError(source)
            body = history_text(record['history']) if kind == 'working' else json.dumps(
                record.get('result', {}), ensure_ascii=False, indent=2)
            page = files.page(body, offset, limit)
            visible = page.pop('text')
            return self.describe(pid, {'source': source, 'kind': kind, 'channel': owner, 'author': owner,
                    'title': 'Working context' if kind == 'working' else 'Original tool result',
                    'content': visible, 'links': self.links(pid, visible, aid), **page})
        self.sync(pid)
        access, args = self.access(aid)
        with self.store.lock:
            row = self.store.db.execute(
                "SELECT d.* FROM memory_documents d WHERE d.project=? AND d.source=?" + access,
                (pid, source, *args),
            ).fetchone()
        if not row:
            raise KeyError(source)
        data = dict(row)
        body = data.pop("body")
        page = files.page(body, offset, limit)
        body = page.pop("text")
        data.update(page, content=body, links=self.links(pid, body, aid))
        if data["kind"] == "message":
            m = self.store.get(source.removeprefix("message:"), "message")
            with self.store.lock:
                # Surrounding messages stay in the same channel, including old discussions.
                before = self.store.db.execute(
                    "SELECT data FROM records WHERE project=? AND kind='message' "
                    "AND json_extract(data,'$.channel')=? AND created<=? ORDER BY created DESC LIMIT 4",
                    (pid, m["channel"], m["created"]),
                ).fetchall()
                after = self.store.db.execute(
                    "SELECT data FROM records WHERE project=? AND kind='message' "
                    "AND json_extract(data,'$.channel')=? AND created>? ORDER BY created LIMIT 3",
                    (pid, m["channel"], m["created"]),
                ).fetchall()
            data["conversation"] = [
                {k: m[k] for k in ("id", "sender", "channel", "created", "text")}
                for m in [json.loads(r[0]) for r in [*reversed(before), *after]]
            ]
        return self.describe(pid, data)

    def versions(self, pid, path):
        self.sync(pid)
        with self.store.lock:
            rows = self.store.db.execute(
                "SELECT revision,observed,length(content) AS chars FROM memory_versions "
                "WHERE project=? AND path=? ORDER BY observed DESC",
                (pid, path),
            ).fetchall()
        return [dict(r) for r in rows]

    def version(self, pid, path, revision):
        self.workspace(pid)
        with self.store.lock:
            row = self.store.db.execute(
                "SELECT content FROM memory_versions WHERE project=? AND path=? AND revision=?",
                (pid, path, revision),
            ).fetchone()
        if not row:
            raise KeyError(revision)
        return {"path": path, "revision": revision, "content": row[0]}

    def delete(self, pid):
        # Called inside the project's deletion transaction.
        self.store.db.execute("DELETE FROM memory_documents WHERE project=?", (pid,))
        self.store.db.execute("DELETE FROM memory_versions WHERE project=?", (pid,))
