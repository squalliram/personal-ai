"""Private, append-only SQLite storage for the local training log."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .models import Measurement, RecordedSession, Session

DEFAULT_DATABASE = Path(__file__).resolve().parent.parent / "data" / "badminton.sqlite3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  session_date TEXT NOT NULL,
  session_type TEXT NOT NULL,
  duration_minutes INTEGER NOT NULL CHECK (duration_minutes BETWEEN 1 AND 1440),
  rpe INTEGER NOT NULL CHECK (rpe BETWEEN 1 AND 10),
  focus_areas TEXT NOT NULL,
  notes TEXT,
  fatigue INTEGER CHECK (fatigue BETWEEN 1 AND 10),
  soreness INTEGER CHECK (soreness BETWEEN 1 AND 10),
  started_at TEXT,
  recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_by_date ON sessions(session_date, started_at, id);
CREATE TABLE IF NOT EXISTS measurements (
  id INTEGER PRIMARY KEY,
  session_id INTEGER NOT NULL REFERENCES sessions(id),
  metric TEXT NOT NULL,
  drill TEXT NOT NULL,
  value REAL NOT NULL,
  unit TEXT NOT NULL,
  measured_at TEXT
);
CREATE INDEX IF NOT EXISTS measurements_by_session ON measurements(session_id, id);
"""


class DuplicateSessionError(ValueError):
    """The same session has already been recorded."""


def _fingerprint(session: Session) -> str:
    payload = asdict(session)
    payload["focus_areas"] = sorted(session.focus_areas)
    payload["measurements"] = sorted(json.dumps(item, sort_keys=True) for item in payload["measurements"])
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _open_writable(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise OSError("Badminton database must not be a symlink")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Badminton database must be a regular file")
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    return sqlite3.connect(path, timeout=5)


def connect_read_only(path: Path = DEFAULT_DATABASE) -> sqlite3.Connection:
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("Badminton database unavailable")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn


def insert_session(path: Path, session: Session, recorded_at: str) -> RecordedSession:
    with closing(_open_writable(path)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        cursor = conn.execute(
            """INSERT INTO sessions
               (fingerprint, session_date, session_type, duration_minutes, rpe,
                focus_areas, notes, fatigue, soreness, started_at, recorded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(fingerprint) DO NOTHING""",
            (
                _fingerprint(session),
                session.session_date,
                session.session_type,
                session.duration_minutes,
                session.rpe,
                json.dumps(session.focus_areas),
                session.notes,
                session.fatigue,
                session.soreness,
                session.started_at,
                recorded_at,
            ),
        )
        session_id = cursor.lastrowid
        if cursor.rowcount == 0 or session_id is None:
            raise DuplicateSessionError("Session already recorded")
        conn.executemany(
            "INSERT INTO measurements (session_id, metric, drill, value, unit, measured_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                (session_id, item.metric, item.drill, item.value, item.unit, item.measured_at)
                for item in session.measurements
            ),
        )
        return RecordedSession(session_id, recorded_at, session)


def latest_session_date(conn: sqlite3.Connection, through: date) -> date | None:
    row = conn.execute(
        "SELECT session_date FROM sessions WHERE session_date <= ? ORDER BY session_date DESC LIMIT 1",
        (through.isoformat(),),
    ).fetchone()
    return date.fromisoformat(row[0]) if row else None


def read_sessions(conn: sqlite3.Connection, start: date, end: date) -> list[RecordedSession]:
    rows = conn.execute(
        """SELECT s.*, m.id AS measurement_id, m.metric, m.drill, m.value, m.unit, m.measured_at
           FROM sessions s LEFT JOIN measurements m ON m.session_id = s.id
           WHERE s.session_date BETWEEN ? AND ?
           ORDER BY s.session_date DESC, s.started_at DESC, s.id DESC, m.id ASC""",
        (start.isoformat(), end.isoformat()),
    )
    sessions = {}
    for row in rows:
        session_id = row["id"]
        _, items = sessions.setdefault(session_id, (row, []))
        if row["measurement_id"] is not None:
            items.append(Measurement(row["metric"], row["drill"], row["value"], row["unit"], row["measured_at"]))
    records = []
    for session_id, (row, items) in sessions.items():
        focus_areas = json.loads(row["focus_areas"])
        if not isinstance(focus_areas, list):
            raise ValueError("focus_areas must be a JSON array")
        records.append(
            RecordedSession(
                session_id,
                row["recorded_at"],
                Session(
                    session_date=row["session_date"],
                    session_type=row["session_type"],
                    duration_minutes=row["duration_minutes"],
                    rpe=row["rpe"],
                    focus_areas=tuple(focus_areas),
                    notes=row["notes"],
                    fatigue=row["fatigue"],
                    soreness=row["soreness"],
                    measurements=tuple(items),
                    started_at=row["started_at"],
                ),
            )
        )
    return records
