"""One operational database. Project knowledge belongs to ordinary files."""

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

from .channels import access_sql
from .storage import prepare


def uid():
    return uuid.uuid4().hex[:16]


class Store:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        prepare(self.db, path)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, project TEXT NOT NULL,
                data TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS records_project ON records(project,kind,created);
            CREATE INDEX IF NOT EXISTS records_kind ON records(kind,created);
            CREATE INDEX IF NOT EXISTS job_attempt_lookup ON records(
                project,json_extract(data,'$.agent_id'),json_extract(data,'$.command'),
                COALESCE(json_extract(data,'$.cwd'),'.'),created
            ) WHERE kind='job';
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL,
                kind TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_project ON events(project,seq);
            CREATE TABLE IF NOT EXISTS deliveries (
                message TEXT NOT NULL, agent TEXT NOT NULL, consumed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(message,agent)
            );
            CREATE INDEX IF NOT EXISTS deliveries_inbox ON deliveries(agent,consumed);
            CREATE TABLE IF NOT EXISTS agent_payloads (
                agent TEXT PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
                data TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS human_message_request ON records(
                project,json_extract(data,'$.request_id')
            ) WHERE kind='message' AND json_extract(data,'$.sender')='human'
                AND json_extract(data,'$.request_id') IS NOT NULL;
        """)
        # Large working histories/snapshots must not travel with every status update.
        # Atomic, lossless migration; normal readers still receive the complete agent.
        with self.transaction():
            rows = self.db.execute(
                "SELECT id,data FROM records WHERE kind='agent' AND json_type(data,'$.history') IS NOT NULL"
            ).fetchall()
            for row in rows:
                value = json.loads(row["data"])
                payload = {k: value.pop(k) for k in ("history", "pending", "baseline") if k in value}
                self.db.execute(
                    "INSERT OR REPLACE INTO agent_payloads VALUES (?,?)",
                    (row["id"], json.dumps(payload)),
                )
                self.db.execute("UPDATE records SET data=? WHERE id=?", (json.dumps(value), row["id"]))

    @contextmanager
    def transaction(self):
        # A communication publication can contain several existing message writes.
        # Reuse savepoints so nested message transactions remain all-or-nothing.
        with self.atomic():
            yield

    def put(self, kind, project, data, key=None):
        value = {**data, "id": key or uid(), "project_id": project, "created": time.time()}
        with self.atomic():
            stored = dict(value)
            payload = (
                {k: stored.pop(k) for k in ("history", "pending", "baseline") if k in stored}
                if kind == "agent"
                else {}
            )
            self.db.execute(
                "INSERT INTO records VALUES (?,?,?,?,?)",
                (value["id"], kind, project, json.dumps(stored), value["created"]),
            )
            if kind == "agent":
                self.db.execute(
                    "INSERT INTO agent_payloads VALUES (?,?)", (value["id"], json.dumps(payload))
                )
        return value

    def get(self, key, kind=None, *, metadata_only=False):
        with self.lock:
            row = self.db.execute("SELECT kind,data FROM records WHERE id=?", (key,)).fetchone()
            if not row or kind and row["kind"] != kind:
                raise KeyError(key)
            payload = (
                self.db.execute("SELECT data FROM agent_payloads WHERE agent=?", (key,)).fetchone()
                if row and row["kind"] == "agent" and not metadata_only
                else None
            )
        value = json.loads(row["data"])
        if payload:
            value.update(json.loads(payload[0]))
        return value

    def patch(self, key, *, _metadata_only=False, **fields):
        with self.atomic():
            value = self.get(key, metadata_only=True)
            is_agent = self.db.execute("SELECT 1 FROM agent_payloads WHERE agent=?", (key,)).fetchone()
            payload = (
                {k: fields.pop(k) for k in ("history", "pending", "baseline") if k in fields}
                if is_agent
                else {}
            )
            value.update(fields)
            if fields:
                self.db.execute("UPDATE records SET data=? WHERE id=?", (json.dumps(value), key))
            if payload:
                updates, args = [], []
                for name, item in payload.items():
                    updates.append("?,json(?)")
                    args.extend(["$." + name, json.dumps(item)])
                self.db.execute(
                    "UPDATE agent_payloads SET data=json_set(data,"
                    + ",".join(updates)
                    + ") WHERE agent=?",
                    (*args, key),
                )
            return value if _metadata_only else self.get(key)

    @contextmanager
    def atomic(self):
        # A savepoint also works inside message/intake transactions.
        with self.lock:
            self.db.execute("SAVEPOINT record_write")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK TO record_write")
                raise
            finally:
                self.db.execute("RELEASE record_write")

    def list(self, kind, project=None, limit=500, *, metadata_only=False):
        sql = "SELECT data FROM records WHERE kind=?"
        args = [kind]
        if project is not None:
            sql += " AND project=?"
            args.append(project)
        sql += " ORDER BY created DESC LIMIT ?"
        with self.lock:
            rows = self.db.execute(sql, (*args, limit)).fetchall()
        values = [json.loads(r[0]) for r in reversed(rows)]
        return [self.get(v["id"]) for v in values] if kind == "agent" and not metadata_only else values

    def agents(self, project=None, limit=10000):
        return self.list("agent", project, limit, metadata_only=True)

    def questions(self, project, status=None, agent_id=None, quota_key=None):
        """Filter operational questions before pagination; old open questions stay visible."""
        clauses, args = ["kind='question'", "project=?"], [project]
        for field, value in (("status", status), ("agent_id", agent_id), ("quota_key", quota_key)):
            if value is not None:
                clauses.append("json_extract(data,'$." + field + "')=?")
                args.append(value)
        with self.lock:
            rows = self.db.execute("SELECT data FROM records WHERE " + " AND ".join(clauses)
                                   + " ORDER BY created,id", args).fetchall()
        return [json.loads(row[0]) for row in rows]

    def message_request(self, project, request_id):
        if not request_id:
            return None
        with self.lock:
            row = self.db.execute(
                "SELECT data FROM records WHERE project=? AND kind='message' "
                "AND json_extract(data,'$.sender')='human' AND json_extract(data,'$.request_id')=?",
                (project, request_id),
            ).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def compact_changes(changes, source=None):
        """A small view of an exact inventory; never mutate the stored evidence."""
        if not isinstance(changes, dict):
            return changes
        value = {k: v for k, v in changes.items() if k not in {"created", "modified", "deleted"}}
        for operation in ("created", "modified", "deleted"):
            paths = changes.get(operation)
            value[operation + "_files"] = len(paths) if isinstance(paths, list) else changes.get(operation + "_files", 0)
        if source and not value.get("source"):
            value["source"] = source
        return value

    @classmethod
    def wire_record(cls, value, source=None):
        """Project records for transport without rewriting legacy archives."""
        if not isinstance(value, dict) or not isinstance(value.get("changes"), dict):
            return value
        if source is None and value.get("id"):
            source = ("message_changes:" if "sender" in value else "agent_changes:") + value["id"]
        return {**value, "changes": cls.compact_changes(value["changes"], source)}

    def save_changes(self, project, agent_id, changes, channel="room"):
        """Store one immutable interval inventory, shared by agent/message receipts."""
        agent = self.get(agent_id, "agent", metadata_only=True)
        if agent["project_id"] != project:
            raise KeyError(agent_id)
        record = self.put("changes", project, {
            "agent_id": agent_id, "channel": channel, "changes": changes,
        })
        return self.compact_changes(changes, "changes:" + record["id"])

    def change_details(self, project, source):
        """Read original new/legacy evidence with project and source-kind checks."""
        kind, separator, ident = source.partition(":")
        if not separator or kind not in {"changes", "message_changes", "agent_changes", "event_changes"}:
            raise KeyError(source)
        if kind == "event_changes":
            if not ident.isdecimal():
                raise KeyError(source)
            with self.lock:
                row = self.db.execute("SELECT data FROM events WHERE project=? AND seq=?", (project, int(ident))).fetchone()
            if row is None:
                raise KeyError(source)
            record = json.loads(row[0])
        else:
            record = self.get(ident, {"changes": "changes", "message_changes": "message", "agent_changes": "agent"}[kind],
                              metadata_only=True)
            if record["project_id"] != project:
                raise KeyError(source)
        changes = record.get("changes")
        if not isinstance(changes, dict):
            raise KeyError(source)
        channels = [record.get("channel", "room")]
        reference = changes.get("source")
        if isinstance(reference, str) and reference.startswith("changes:"):
            # Only immutable inventory references may be followed. No arbitrary
            # source chains, filesystem access or cross-project references.
            target = self.get(reference.split(":", 1)[1], "changes")
            if target["project_id"] != project or target.get("changes", {}).get("source"):
                raise KeyError(source)
            changes = target["changes"]
            channels.append(target.get("channel", "room"))
        return {"source": source, "changes": changes,
                "agent_id": record.get("agent_id", record.get("sender", record.get("id"))),
                "channel": record.get("channel", "room"), "access_channels": list(dict.fromkeys(channels)),
                "created": record.get("created")}

    def active_jobs(self, project):
        with self.lock:
            rows = self.db.execute(
                "SELECT data FROM records WHERE project=? AND kind='job' AND "
                "json_extract(data,'$.status') IN ('starting','running') ORDER BY created",
                (project,),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def latest_event(self, project):
        with self.lock:
            return self.db.execute(
                "SELECT COALESCE(MAX(seq),0) FROM events WHERE project=?", (project,)
            ).fetchone()[0]

    @staticmethod
    def context_messages_sql(column):
        # Legacy ordinary messages remain eligible: their intended audience is unknown.
        # Filter by publication provenance, never by interpreting the message text.
        return (f"(json_extract({column},'$.sender')='human' OR "
                f"(COALESCE(json_extract({column},'$.kind'),'message')!='update' AND "
                f"COALESCE(json_extract({column},'$.purpose'),'conversation')!='progress'))")

    def conversation(self, project, channel="room", *, before=None, after=None, query="", limit=30,
                     thread=None, for_context=False):
        """Lossless message pages, with stable (created,id) cursors, never character slices."""
        if before and after:
            raise ValueError("Use before or after, not both")
        where = "kind='message' AND project=? AND json_extract(data,'$.channel')=? AND COALESCE(json_extract(data,'$.kind'),'message') NOT IN ('job','event')"
        args = [project, channel]
        if for_context:
            where += " AND " + self.context_messages_sql('data')
        if thread:
            root = self.get(thread, "message")
            if root["project_id"] != project or root["channel"] != channel:
                raise ValueError("Thread belongs to another conversation")
            thread = root.get("thread_id") or root["id"]
            # Traverse reply links as well, so pre-thread-ID discussions remain available.
            where += " AND id IN (WITH RECURSIVE replies(id) AS (SELECT id FROM records WHERE id=? UNION SELECT r.id FROM records r JOIN replies t ON json_extract(r.data,'$.reply_to')=t.id WHERE r.kind='message' AND r.project=?) SELECT id FROM replies)"
            args += [thread, project]
        cursor = before or after
        if cursor:
            m = self.get(cursor, "message")
            if m["project_id"] != project or m["channel"] != channel:
                raise ValueError("Conversation cursor belongs to another channel")
            where += " AND (created,id)" + (">" if after else "<") + "(?,?)"
            args += [m["created"], m["id"]]
        if query:
            where += " AND instr(lower(json_extract(data,'$.text')),lower(?))>0"
            args.append(query)
        limit = max(1, min(100, limit))
        with self.lock:
            rows = self.db.execute(
                "SELECT data FROM records WHERE "
                + where
                + " ORDER BY created "
                + ("ASC,id ASC" if after else "DESC,id DESC")
                + " LIMIT ?",
                (*args, limit + 1),
            ).fetchall()
        more = len(rows) > limit
        messages = [json.loads(r[0]) for r in rows[:limit]]
        if not after:
            messages.reverse()
        names = {a["id"]: a["name"] for a in self.agents(project)}
        for m in messages:
            m.setdefault("sender_name", names.get(m["sender"], m["sender"]))
        return {
            "messages": messages,
            "has_more": more,
            "next_before": messages[0]["id"] if messages and more and not after else None,
            "next_after": messages[-1]["id"] if messages and after else None,
            "channel": channel,
            "text_complete": True,
            "thread": thread,
        }

    def room_delta(self, agent, *, limit=20, char_budget=24000):
        """Complete, ordered messages since a durable cursor; no fan-out or model calls."""
        cursor = agent.get("room_cursor", 0)
        with self.lock:
            upper = self.db.execute('SELECT COALESCE(MAX(seq),0) FROM events WHERE project=?',
                                    (agent['project_id'],)).fetchone()[0]
            rows = self.db.execute(
                "SELECT e.seq,r.data FROM events e JOIN records r ON r.id=json_extract(e.data,'$.id') "
                "WHERE e.project=? AND e.seq>? AND e.seq<=? AND e.kind='message' AND r.created>=? "
                "AND json_extract(r.data,'$.channel')='room' "
                "AND COALESCE(json_extract(r.data,'$.kind'),'message') NOT IN ('job','event') "
                "AND " + self.context_messages_sql('r.data') + " "
                "AND json_extract(r.data,'$.sender')!=? "
                "AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.message=r.id AND d.agent=? AND d.consumed=1) "
                "ORDER BY e.seq LIMIT ?",
                (agent['project_id'], cursor, upper, agent['created'], agent['id'], agent['id'], limit+1),
            ).fetchall()
        messages, chars = [], 0
        for row in rows[:limit]:
            m = json.loads(row['data'])
            if messages and chars + len(m['text']) > char_budget:
                break
            messages.append(m)
            chars += len(m['text'])
            cursor = row['seq']
        more = len(rows) > len(messages)
        return {"messages": messages, "cursor": cursor if more else upper, "has_more": more}

    def event(self, project, kind, data):
        with self.lock:
            cursor = self.db.execute(
                "INSERT INTO events(project,kind,data,created) VALUES (?,?,?,?)",
                (project, kind, json.dumps(data), time.time()),
            )
        return cursor.lastrowid

    def chat_messages(self, project, limit=200, *, channel=None, for_context=False, for_forum=False):
        # Select the conversation before pagination: a busy room must not hide a DM.
        channel_filter = " AND json_extract(data,'$.channel')=? " if channel is not None else ""
        if for_context:
            channel_filter += " AND " + self.context_messages_sql('data') + " "
        if for_forum:
            channel_filter += " AND json_extract(data,'$.progress_ref') IS NULL "
        parameters = (project, channel, limit) if channel is not None else (project, limit)
        with self.lock:
            rows = self.db.execute(
                "SELECT data FROM records WHERE kind='message' AND project=? "
                "AND COALESCE(json_extract(data,'$.kind'),'message') NOT IN ('job','event') "
                + channel_filter + "ORDER BY created DESC, id DESC LIMIT ?",
                parameters,
            ).fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]

    def presentation_messages(self, messages):
        """Human-only action receipts, resolved by exact call ID, never inferred from speech.

        Old messages without a reference retain their original presentation. Fetch only
        compact execution fields; tool arguments and output do not belong in this view.
        """
        ids = list({m['action_call'] for m in messages if m.get('action_call')})
        actions = {}
        if ids:
            with self.lock:
                rows = self.db.execute(
                    "SELECT c.id,c.project,json_extract(c.data,'$.agent_id') AS agent, "
                    "json_extract(c.data,'$.name') AS tool,json_extract(c.data,'$.status') AS status, "
                    "json_extract(c.data,'$.result.error') IS NOT NULL AS failed, "
                    "json_extract(c.data,'$.result.interrupted') IS NOT NULL AS interrupted, "
                    "j.id AS job_id,json_extract(j.data,'$.status') AS job_status, "
                    "json_extract(j.data,'$.exit_code') AS exit_code "
                    "FROM records c LEFT JOIN records j ON j.kind='job' AND j.project=c.project "
                    "AND json_extract(j.data,'$.agent_id')=json_extract(c.data,'$.agent_id') "
                    "AND json_extract(c.data,'$.name') IN ('command','job') "
                    "AND j.id=COALESCE(json_extract(c.data,'$.result.job_id'),json_extract(c.data,'$.result.id')) "
                    "WHERE c.kind='call' AND c.id IN (" + ','.join('?' for _ in ids) + ')', ids,
                ).fetchall()
            actions = {r['id']: dict(r) for r in rows}
        result = []
        for message in messages:
            value = {**self.wire_record(message)}
            action = actions.get(message.get('action_call'))
            if (action and action['project'] == message['project_id']
                    and action['agent'] == message['sender'] and message.get('purpose') == 'progress'):
                status = ('interrupted' if action['interrupted'] else 'failed' if action['failed']
                          else 'returned' if action['status'] == 'done' else action['status'])
                value['observed_action'] = {
                    'call_id': action['id'], 'tool': action['tool'], 'status': status,
                    **({'job_id': action['job_id'], 'job_status': action['job_status'],
                        'exit_code': action['exit_code']} if action['job_id'] else {}),
                }
            result.append(value)
        return result

    def command_attempts(self, job, limit=5):
        """Distinct failed executions of this command since its last successful execution."""
        with self.lock:
            rows = self.db.execute(
                "SELECT data,COUNT(*) OVER () AS attempts FROM records WHERE kind='job' AND project=? "
                "AND json_extract(data,'$.agent_id')=? AND json_extract(data,'$.command')=? "
                "AND COALESCE(json_extract(data,'$.cwd'),'.')=? AND created<=? "
                "AND created>COALESCE((SELECT MAX(created) FROM records WHERE kind='job' AND project=? "
                "AND json_extract(data,'$.agent_id')=? AND json_extract(data,'$.command')=? "
                "AND COALESCE(json_extract(data,'$.cwd'),'.')=? AND created<? "
                "AND json_extract(data,'$.status')='completed' AND json_extract(data,'$.exit_code')=0),0) "
                "AND json_extract(data,'$.status')='failed' ORDER BY created DESC,id DESC LIMIT ?",
                (job['project_id'], job['agent_id'], job['command'], job.get('cwd', '.'), job['created']) * 2 + (limit,),
            ).fetchall()
        return {'attempts': rows[0]['attempts'] if rows else 0, 'recent': [
            {k: j.get(k) for k in ('id', 'exit_code', 'error', 'created', 'ended', 'output_bytes')}
            for row in rows[:limit] if (j := json.loads(row[0]))],
            'retrieve': 'Use job operation=inspect, id=<attempt id>, output_offset=0; follow output_page.next_offset.'}

    def recent_command_failures(self, project, agent, limit=6):
        with self.lock:
            rows = self.db.execute(
                "WITH latest AS (SELECT data,created,id,ROW_NUMBER() OVER (PARTITION BY "
                "json_extract(data,'$.command'),COALESCE(json_extract(data,'$.cwd'),'.') "
                "ORDER BY created DESC,id DESC) AS position FROM records WHERE kind='job' AND project=? "
                "AND json_extract(data,'$.agent_id')=? AND json_extract(data,'$.status') NOT IN ('starting','running')) "
                "SELECT data FROM latest WHERE position=1 AND json_extract(data,'$.status')='failed' "
                "ORDER BY created DESC,id DESC LIMIT ?", (project, agent, limit),
            ).fetchall()
        return [{**{k: j.get(k) for k in ('id', 'command', 'cwd', 'exit_code', 'error')},
                 **self.command_attempts(j)} for row in rows if (j := json.loads(row[0]))]

    def human_messages(self, project, agent, limit=40):
        """Original human sources, scoped like memory; independent of lossy handoffs."""
        scope, scoped_args = access_sql("json_extract(data,'$.channel')", agent)
        query = (
            "FROM records WHERE kind='message' AND project=? "
            "AND json_extract(data,'$.sender')='human' "
            f"AND {scope} "
            "AND COALESCE(json_extract(data,'$.kind'),'message') != 'memory' "
        )
        with self.lock:
            count = self.db.execute("SELECT COUNT(*) " + query, (project, *scoped_args)).fetchone()[0]
            first = self.db.execute(
                "SELECT data " + query + "ORDER BY created ASC, id ASC LIMIT 1", (project, *scoped_args)
            ).fetchone()
            recent = self.db.execute(
                "SELECT data " + query + "ORDER BY created DESC, id DESC LIMIT ?",
                (project, *scoped_args, limit),
            ).fetchall()
        messages = {
            m["id"]: m
            for row in ([first] if first else []) + list(reversed(recent))
            if (m := json.loads(row[0]))
        }
        return list(messages.values()), count

    def events(self, project, after=0, limit=200, *, compact=False):
        # Legacy status events can contain megabytes of dependency paths. Project
        # inside SQLite so replay does not deserialize/transfer those arrays. The
        # immutable original remains available through event_changes:<sequence>.
        projection = "data"
        if compact:
            projection = """CASE WHEN kind IN ('agent.updated','agent.created','message')
                AND json_type(data,'$.changes')='object' THEN json_set(
                    json_remove(data,'$.changes.created','$.changes.modified','$.changes.deleted',
                                     '$.history','$.pending','$.baseline'),
                    '$.changes.created_files',COALESCE(json_array_length(data,'$.changes.created'),json_extract(data,'$.changes.created_files'),0),
                    '$.changes.modified_files',COALESCE(json_array_length(data,'$.changes.modified'),json_extract(data,'$.changes.modified_files'),0),
                    '$.changes.deleted_files',COALESCE(json_array_length(data,'$.changes.deleted'),json_extract(data,'$.changes.deleted_files'),0),
                    '$.changes.source',COALESCE(json_extract(data,'$.changes.source'),'event_changes:'||seq)
                ) ELSE data END"""
        with self.lock:
            rows = self.db.execute(
                f"SELECT seq,project,kind,{projection} AS data,created FROM events WHERE project=? AND seq>? ORDER BY seq LIMIT ?",
                (project, after, limit),
            ).fetchall()
        return [{**dict(r), "data": json.loads(r["data"])} for r in rows]

    def parent_messages(self, project, agent, parent, limit=40):
        """Keep the parent's delivered instructions, including consumed messages."""
        scope, scoped_args = access_sql("json_extract(r.data,'$.channel')", agent)
        query = (
            "FROM records r JOIN deliveries d ON d.message=r.id "
            "WHERE r.kind='message' AND r.project=? AND d.agent=? "
            "AND json_extract(r.data,'$.sender')=? "
            f"AND {scope} "
            "AND json_extract(r.data,'$.kind') IN ('assignment','message','idea','decision') "
            "AND COALESCE(json_extract(r.data,'$.delivery'),'request')='request' "
        )
        args = (project, agent, parent, *scoped_args)
        with self.lock:
            count = self.db.execute("SELECT COUNT(*) " + query, args).fetchone()[0]
            first = self.db.execute(
                "SELECT r.data " + query + "ORDER BY r.created ASC, r.id ASC LIMIT 1", args
            ).fetchone()
            recent = self.db.execute(
                "SELECT r.data " + query + "ORDER BY r.created DESC, r.id DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        messages = {
            m["id"]: m
            for row in ([first] if first else []) + list(reversed(recent))
            if (m := json.loads(row[0]))
        }
        return list(messages.values()), count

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

    def conversation_queue(self, project):
        """Live unread conversation counts, without exposing message contents."""
        with self.lock:
            rows = self.db.execute(
                "SELECT d.agent,count(*) FROM deliveries d JOIN records r ON r.id=d.message "
                "WHERE r.project=? AND d.consumed=0 AND json_extract(r.data,'$.sender')!='system' "
                "AND COALESCE(json_extract(r.data,'$.purpose'),'conversation')!='progress' "
                "GROUP BY d.agent", (project,),
            ).fetchall()
        return dict(rows)

    def consume(self, agent, messages):
        with self.lock:
            self.db.executemany(
                "UPDATE deliveries SET consumed=1 WHERE agent=? AND message=?",
                [(agent, m["id"]) for m in messages],
            )

    def close(self):
        # Cancelled asyncio.to_thread jobs can still be using this connection.
        with self.lock:
            self.db.close()
