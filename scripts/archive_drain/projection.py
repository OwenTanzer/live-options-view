"""One rebuildable D1 row. SQLite is a local SQL fixture, never a live binding."""
from contextlib import closing
import json
import os
import sqlite3
import stat

from .core import Hold, require

DATABASE = "fixture-d1.sqlite"
CREATE = """
CREATE TABLE IF NOT EXISTS drain_receipts (
    profile TEXT NOT NULL,
    run_id TEXT NOT NULL,
    receipt_key TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    PRIMARY KEY (profile, run_id)
) WITHOUT ROWID
"""
LOOKUP = """
SELECT profile, run_id, receipt_key, manifest_sha256, committed_at
FROM drain_receipts WHERE profile = ? AND run_id = ?
"""
UPSERT = """
INSERT INTO drain_receipts (profile, run_id, receipt_key, manifest_sha256, committed_at)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(profile, run_id) DO UPDATE SET
    committed_at = excluded.committed_at
WHERE drain_receipts.receipt_key = excluded.receipt_key
  AND drain_receipts.manifest_sha256 = excluded.manifest_sha256
"""


def project(db, row, repair):
    current = db.execute(LOOKUP, row[:2]).fetchone()
    if current == row:
        return "current"
    if current is not None and current[2:4] != row[2:4]:
        return "conflict"
    if not repair:
        return "missing" if current is None else "stale"
    with db:
        db.execute(UPSERT, row)
    if db.execute(LOOKUP, row[:2]).fetchone() != row:
        return "conflict"
    return "repaired"


def reconcile(root, profile, key, receipt, repair):
    # Only called after the immutable bytes and archive reader agree. No
    # projection lookup is ever used to choose a key or authorize cleanup.
    record = json.loads(receipt)
    row = (profile.name, record["run_id"], key, record["manifest_sha256"], record["committed_at"])
    try:
        try:
            info = os.stat(DATABASE, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            if not repair:
                return "missing"
            fd = os.open(DATABASE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=root)
            info = os.fstat(fd)
            os.close(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 65536,
                "unsafe index file")
        # No attached databases, WAL recovery, or journal side effects during inspect.
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                os.stat(DATABASE + suffix, dir_fd=root, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise Hold("index busy")
        uri = f"file:/proc/self/fd/{root}/{DATABASE}?" + ("mode=rw" if repair else "mode=ro&immutable=1")
        with closing(sqlite3.connect(uri, timeout=0, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            if repair:
                db.execute("PRAGMA journal_mode=MEMORY")
                db.execute("PRAGMA max_page_count=16")
                if not info.st_size:
                    db.execute(CREATE)
            return project(db, row, repair)
    except (Hold, OSError, sqlite3.Error):
        return "unavailable"
