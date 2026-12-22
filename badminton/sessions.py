"""Log and query recorded sessions, without importing calendar activity."""

from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from .models import LONDON, RecordedSession, Session, ValidationError
from .storage import DEFAULT_DATABASE, connect_read_only, insert_session, read_sessions


def log_session(session: Session, *, path: Path = DEFAULT_DATABASE, now: datetime | None = None) -> RecordedSession:
    now = datetime.now(timezone.utc) if now is None else now
    if now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    if date.fromisoformat(session.session_date) > now.astimezone(LONDON).date():
        raise ValidationError("session_date")
    if session.started_at and datetime.fromisoformat(session.started_at) > now:
        raise ValidationError("started_at")
    if any(item.measured_at and datetime.fromisoformat(item.measured_at) > now for item in session.measurements):
        raise ValidationError("measured_at")
    return insert_session(path, session, now.astimezone(timezone.utc).isoformat())


def list_sessions(start: date, end: date, *, path: Path = DEFAULT_DATABASE) -> list[RecordedSession]:
    if start > end:
        raise ValueError("start must not be after end")
    try:
        with closing(connect_read_only(path)) as conn:
            return read_sessions(conn, start, end)
    except FileNotFoundError:
        return []
