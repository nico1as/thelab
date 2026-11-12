"""Real SQLite migrations and reclamation, preserving live project evidence."""

import asyncio
import sqlite3
import time

import pytest

from the_lab import storage
from the_lab.config import Settings
from the_lab.runtime import Runtime
from the_lab.store import Store


def test_existing_database_migration_backs_up_and_preserves_memory_search(tmp_path):
    path = tmp_path / 'control.sqlite'
    db = sqlite3.connect(path, isolation_level=None)
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript('''
        CREATE TABLE memory_documents(project,source,title,body);
        CREATE VIRTUAL TABLE memory_search USING fts5(project,source,title,body);
        INSERT INTO memory_documents(rowid,project,source,title,body)
            VALUES(7,'keep','note:7','A finding','zebracamera evidence');
        INSERT INTO memory_search(rowid,project,source,title,body)
            SELECT rowid,project,source,title,body FROM memory_documents;
        CREATE TABLE discard(data);
    ''')
    db.executemany('INSERT INTO discard VALUES (?)', [('x' * 64000,) for _ in range(64)])
    db.execute('DELETE FROM discard')
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()
    before = path.stat().st_size
    assert db.execute('PRAGMA auto_vacuum').fetchone()[0] == 0
    storage.prepare(db, path)
    assert db.execute('PRAGMA auto_vacuum').fetchone()[0] == 2
    assert path.stat().st_size < before / 4
    backups = list((tmp_path / 'backups').glob('*/control.sqlite'))
    assert len(backups) == 1
    assert backups[0].stat().st_mode & 0o777 == 0o600
    for connection in [db, sqlite3.connect(backups[0])]:
        assert connection.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        assert connection.execute(
            "SELECT d.source FROM memory_documents d JOIN memory_search s ON s.rowid=d.rowid "
            "WHERE memory_search MATCH 'zebracamera'"
        ).fetchall() == [('note:7',)]
        if connection is not db:
            connection.close()
    # Recovery also repairs a mismatched search rowid even when the migration completed.
    expected_rowid = db.execute('SELECT rowid FROM memory_documents').fetchone()
    db.execute('UPDATE memory_search SET rowid=70')
    storage.prepare(db, path)
    assert db.execute('SELECT rowid FROM memory_search').fetchone() == expected_rowid
    assert len(list((tmp_path / 'backups').glob('*/control.sqlite'))) == 1
    db.close()


def test_deletion_returns_pages_to_disk_and_keeps_other_project(tmp_path):
    path = tmp_path / 'control.sqlite'
    store = Store(path)
    try:
        keep = store.put('project', 'keep', {'name': 'Keep'}, key='keep')
        store.put('project', 'remove', {'name': 'Remove'}, key='remove')
        with store.transaction():
            for i in range(64):
                store.put('message', 'remove', {'text': 'x' * 64000}, key=str(i))
        store.db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()
        before = path.stat().st_size
        with store.transaction():
            store.db.execute("DELETE FROM records WHERE project='remove'")
        free = store.db.execute('PRAGMA freelist_count').fetchone()[0]
        assert free > 32
        result = storage.reclaim(path, pages=32)
        assert result['status'] == 'ok'
        assert 0 < result['reclaimed_bytes'] <= 32 * 4096
        assert path.stat().st_size < before
        assert store.get('keep') == keep
        assert store.db.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        # A concurrent writer is never made to wait for maintenance.
        with store.transaction():
            store.db.execute("UPDATE records SET data=data WHERE id='keep'")
            assert storage.reclaim(path)['status'] == 'deferred'
        while store.db.execute('PRAGMA freelist_count').fetchone()[0]:
            storage.reclaim(path)
        assert path.stat().st_size < before / 4
    finally:
        store.close()


@pytest.mark.asyncio
async def test_runtime_defers_maintenance_until_idle(tmp_path):
    runtime = Runtime(Settings(_env_file=None, data_dir=tmp_path))
    pending = asyncio.create_task(asyncio.Event().wait())
    try:
        await runtime.maintain_storage()
        assert runtime.storage_maintenance is None
        runtime.last_activity = time.monotonic() - 60
        runtime.tasks['test-work'] = pending
        await runtime.maintain_storage()
        assert runtime.storage_maintenance is None
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await runtime.maintain_storage()
        assert runtime.storage_maintenance['status'] == 'ok'
    finally:
        pending.cancel()
        await runtime.close()
