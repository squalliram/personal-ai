"""The mortgage database is separate from other Command Centre modules."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

DATABASE = Path("data/mortgage.sqlite3")
SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY,
    reminder_ref TEXT NOT NULL UNIQUE DEFAULT (lower(hex(randomblob(16))))
);
CREATE TABLE IF NOT EXISTS profile_revisions (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    effective_date TEXT NOT NULL,
    property_value_pence INTEGER NOT NULL,
    term_months INTEGER NOT NULL,
    provider TEXT NOT NULL,
    product_type TEXT NOT NULL,
    payment_pence INTEGER NOT NULL,
    product_expiry TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS profile_revision_dates ON profile_revisions(profile_id, effective_date, id);
CREATE TABLE IF NOT EXISTS profile_creation_requests (
    request_id TEXT NOT NULL PRIMARY KEY,
    revision_id INTEGER NOT NULL REFERENCES profile_revisions(id)
);
CREATE TABLE IF NOT EXISTS profile_revision_requests (
    request_id TEXT NOT NULL PRIMARY KEY,
    revision_id INTEGER NOT NULL REFERENCES profile_revisions(id)
);
CREATE TABLE IF NOT EXISTS balance_snapshots (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    observed_on TEXT NOT NULL,
    balance_pence INTEGER NOT NULL,
    correction_reason TEXT,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS balance_dates ON balance_snapshots(profile_id, observed_on, id);
CREATE TABLE IF NOT EXISTS balance_write_requests (
    request_id TEXT NOT NULL PRIMARY KEY,
    snapshot_id INTEGER NOT NULL REFERENCES balance_snapshots(id)
);
CREATE TABLE IF NOT EXISTS quotes (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    provider TEXT NOT NULL,
    quote_date TEXT NOT NULL,
    rate_percent TEXT,
    payment_pence INTEGER,
    fees_pence INTEGER,
    fixed_months INTEGER,
    product_expiry TEXT,
    offer_valid_until TEXT,
    conditions TEXT,
    structure TEXT,
    quoted_balance_pence INTEGER,
    quoted_term_months INTEGER,
    fees_treatment TEXT,
    projection_method TEXT,
    source_ref TEXT,
    entry_method TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    fingerprint TEXT NOT NULL,
    UNIQUE(profile_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS milestones (
    id INTEGER PRIMARY KEY,
    reminder_ref TEXT NOT NULL UNIQUE DEFAULT (lower(hex(randomblob(16)))),
    profile_id INTEGER NOT NULL REFERENCES profiles(id),
    title TEXT NOT NULL,
    due_on TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(profile_id, title, due_on)
);
CREATE TABLE IF NOT EXISTS milestone_completions (
    milestone_id INTEGER PRIMARY KEY REFERENCES milestones(id),
    completed_on TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE IF NOT EXISTS write_receipts (
    id TEXT NOT NULL PRIMARY KEY,
    record_ids TEXT NOT NULL
);
"""


def record_receipt(conn: sqlite3.Connection, saved: dict) -> str:
    receipt_id = uuid4().hex
    record_ids = {key: value for key, value in saved.items() if key.endswith("_id")}
    conn.execute("INSERT INTO write_receipts(id,record_ids) VALUES(?,?)", (receipt_id, json.dumps(record_ids)))
    return receipt_id


@contextmanager
def write(path: Path, audit_path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise OSError("refusing a symlinked mortgage database")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not path.is_file() or path.is_symlink():
            raise OSError("invalid mortgage database") from None
    else:
        os.close(fd)
    if audit_path.is_symlink():
        raise OSError("refusing a symlinked audit database")
    with closing(sqlite3.connect(path.absolute().as_uri(), timeout=5, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        conn.execute("ATTACH DATABASE ? AS cc_audit", (audit_path.absolute().as_uri() + "?mode=rw",))
        conn.execute("PRAGMA main.synchronous=FULL")
        conn.execute("PRAGMA cc_audit.synchronous=FULL")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            # SQLite only guarantees crash-atomic commits across attached stores with disk rollback journals.
            modes = (
                conn.execute("PRAGMA main.journal_mode").fetchone()[0],
                conn.execute("PRAGMA cc_audit.journal_mode").fetchone()[0],
            )
            if any(mode not in ("delete", "truncate", "persist") for mode in modes):
                raise sqlite3.OperationalError("mortgage audit requires rollback journals")
            yield conn
