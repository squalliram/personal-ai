"""Private local SQLite storage; reads never initialise the database."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

DEFAULT_DATABASE = Path("data/family.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS family_events (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    title_key TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN (
        'school_activity', 'sport_club', 'appointment', 'family_outing', 'travel', 'household_commitment'
    )),
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL CHECK (ends_at > starts_at),
    all_day INTEGER NOT NULL CHECK (all_day IN (0, 1)),
    family_member TEXT NOT NULL DEFAULT '',
    source_ref TEXT,
    notes TEXT,
    UNIQUE (title_key, starts_at, family_member)
);
CREATE INDEX IF NOT EXISTS family_events_start ON family_events (starts_at, id);
CREATE INDEX IF NOT EXISTS family_events_category ON family_events (category, starts_at);
CREATE INDEX IF NOT EXISTS family_events_member ON family_events (family_member, starts_at);
CREATE TABLE IF NOT EXISTS family_checklist (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES family_events(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    deadline TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done'))
);
CREATE INDEX IF NOT EXISTS family_checklist_event ON family_checklist (event_id, id);
CREATE INDEX IF NOT EXISTS family_checklist_status_deadline ON family_checklist (status, deadline, id);
"""


def _checked_path(database: Path) -> Path:
    path = database.absolute()
    sidecars = (path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal"))
    if any(part.is_symlink() for part in (path, *path.parents, *sidecars)):
        raise OSError("Symlinked family database paths are not supported")
    return path


def connect_read_only(database: Path = DEFAULT_DATABASE) -> sqlite3.Connection:
    path = _checked_path(database)
    if not path.is_file():
        raise FileNotFoundError("Family database unavailable")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn


def initialize(database: Path = DEFAULT_DATABASE) -> None:
    with transaction(database):
        pass


@contextmanager
def transaction(database: Path = DEFAULT_DATABASE) -> Iterator[sqlite3.Connection]:
    path = _checked_path(database)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if not path.is_file() or path.is_symlink():
            raise OSError("Family database must be a regular file") from None
    else:
        os.close(fd)
    with closing(sqlite3.connect(path, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript("BEGIN;\n" + SCHEMA + "\nCOMMIT;")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn


@contextmanager
def read_transaction(database: Path = DEFAULT_DATABASE) -> Iterator[sqlite3.Connection]:
    with closing(connect_read_only(database)) as conn, conn:
        conn.execute("BEGIN")
        yield conn
