"""One operational database. Project knowledge belongs to ordinary files."""

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager


def uid():
    return uuid.uuid4().hex[:16]


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, project TEXT NOT NULL,
                data TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS records_project ON records(project,kind,created);
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,
                kind TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_project ON events(project,seq);
            CREATE TABLE IF NOT EXISTS deliveries (
                message TEXT NOT NULL, agent TEXT NOT NULL, consumed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(message,agent)
            );
        """)

    @contextmanager
    def transaction(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def put(self, kind, project, data, key=None):
        value = {**data, "id": key or uid(), "project_id": project, "created": time.time()}
        with self.lock:
            self.db.execute(
                "INSERT INTO records VALUES (?,?,?,?,?)",
                (value["id"], kind, project, json.dumps(value), value["created"]),
            )
        return value

    def get(self, key, kind=None):
        with self.lock:
            row = self.db.execute("SELECT kind,data FROM records WHERE id=?", (key,)).fetchone()
        if not row or kind and row["kind"] != kind:
            raise KeyError(key)
        return json.loads(row["data"])

    def patch(self, key, **fields):
        with self.lock:
            value = {**self.get(key), **fields}
            self.db.execute("UPDATE records SET data=? WHERE id=?", (json.dumps(value), key))
        return value

    def list(self, kind, project=None, limit=500):
        sql = "SELECT data FROM records WHERE kind=?"
        args = [kind]
        if project is not None:
            sql += " AND project=?"
            args.append(project)
        sql += " ORDER BY created DESC LIMIT ?"
        with self.lock:
            rows = self.db.execute(sql, (*args, limit)).fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]

    def event(self, project, kind, data):
        with self.lock:
            cursor = self.db.execute(
                "INSERT INTO events(project,kind,data,created) VALUES (?,?,?,?)",
                (project, kind, json.dumps(data), time.time()),
            )
        return cursor.lastrowid

    def events(self, project, after=0, limit=200):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM events WHERE project=? AND seq>? ORDER BY seq LIMIT ?",
                (project, after, limit),
            ).fetchall()
        return [{**dict(r), "data": json.loads(r["data"])} for r in rows]

    def deliver(self, message, agents):
        with self.lock:
            self.db.executemany(
                "INSERT OR IGNORE INTO deliveries(message,agent) VALUES (?,?)",
                [(message, a) for a in agents],
            )

    def inbox(self, agent):
        with self.lock:
            rows = self.db.execute(
                "SELECT r.data FROM deliveries d JOIN records r ON r.id=d.message "
                "WHERE d.agent=? AND d.consumed=0 ORDER BY r.created",
                (agent,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def consume(self, agent, messages):
        with self.lock:
            self.db.executemany(
                "UPDATE deliveries SET consumed=1 WHERE agent=? AND message=?",
                [(agent, m["id"]) for m in messages],
            )

    def close(self):
        self.db.close()
