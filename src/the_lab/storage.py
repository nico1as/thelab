"""Return unused SQLite pages to disk without rebuilding a live database."""

import logging
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

log = logging.getLogger(__name__)


def repair_memory_index(db):
    """VACUUM may change implicit rowids; memory search joins on those rowids."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_search'").fetchone():
        return
    mismatch = db.execute(
        "SELECT 1 FROM memory_documents d LEFT JOIN memory_search s ON s.rowid=d.rowid "
        "WHERE s.rowid IS NULL OR s.project!=d.project OR s.source!=d.source LIMIT 1"
    ).fetchone()
    extra = db.execute(
        "SELECT 1 FROM memory_search s LEFT JOIN memory_documents d ON d.rowid=s.rowid "
        "WHERE d.rowid IS NULL LIMIT 1"
    ).fetchone()
    if mismatch or extra:
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('DELETE FROM memory_search')
            db.execute('INSERT INTO memory_search(rowid,project,source,title,body) '
                       'SELECT rowid,project,source,title,body FROM memory_documents')
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise


def prepare(db, path):
    """One-time migration before any controller tasks start, with a compact backup."""
    mode = db.execute('PRAGMA auto_vacuum').fetchone()[0]
    existing = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
    if mode == 0 and existing:
        backups = Path(path).parent / 'backups'
        backups.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix='before-sqlite-compaction-', dir=backups))
        backup = directory / 'control.sqlite'
        # Reserve restrictive permissions before SQLite opens the backup.
        backup.touch(mode=0o600)
        db.execute('VACUUM INTO ?', (str(backup),))
        with closing(sqlite3.connect(backup, isolation_level=None)) as copy:
            repair_memory_index(copy)
            if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('SQLite backup verification failed; original database left intact')
        log.info('SQLite backup verified at %s', backup)
        db.execute('PRAGMA auto_vacuum=INCREMENTAL')
        db.execute('VACUUM')
    elif mode != 2:
        # New databases, and FULL -> INCREMENTAL, need no reconstruction.
        db.execute('PRAGMA auto_vacuum=INCREMENTAL')
    repair_memory_index(db)
    if mode != 2:
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()


def reclaim(path, pages=1024):
    """One bounded batch, on a separate connection; never wait for a busy writer."""
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw', uri=True,
                         timeout=0, isolation_level=None)
    try:
        if db.execute('PRAGMA auto_vacuum').fetchone()[0] != 2:
            return {'status': 'migration_required'}
        before = db.execute('PRAGMA freelist_count').fetchone()[0]
        if before:
            db.execute(f'PRAGMA incremental_vacuum({max(1, min(int(pages), 1024))})').fetchall()
        after = db.execute('PRAGMA freelist_count').fetchone()[0]
        # WAL must be checkpointed for the main file's physical size to shrink.
        # A reader can defer this step; the next idle batch retries it.
        busy, _, _ = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        size = db.execute('PRAGMA page_size').fetchone()[0]
        return {'status': 'deferred' if busy else 'ok', 'reclaimed_bytes': (before - after) * size,
                'remaining_free_bytes': after * size}
    except sqlite3.OperationalError as exc:
        if getattr(exc, 'sqlite_errorcode', 0) & 0xff in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            return {'status': 'deferred'}
        raise
    finally:
        db.close()
