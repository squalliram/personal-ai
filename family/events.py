"""Create, update and list local events and explicitly approve notice candidates."""

import sqlite3
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path

from . import checklists
from .models import EVENT_CATEGORIES, LONDON, CandidateEvent, CandidateTask, ChecklistItem, FamilyEvent, instant
from .storage import DEFAULT_DATABASE, read_transaction, transaction


class DuplicateEventError(ValueError):
    """An update would collide with an existing family event."""


def _fields(event: FamilyEvent) -> tuple:
    title = " ".join(event.title.split())
    all_day = not isinstance(event.starts_at, datetime)
    if not title or event.category not in EVENT_CATEGORIES:
        raise ValueError("Family events require a title and a valid category")
    if all_day == isinstance(event.ends_at, datetime):
        raise ValueError("Use either dates or aware datetimes for both event boundaries")
    start, end = instant(event.starts_at), instant(event.ends_at)
    if end <= start:
        raise ValueError("Event end must follow its start")
    return (
        title,
        title.casefold(),
        event.category,
        start.isoformat(timespec="microseconds"),
        end.isoformat(timespec="microseconds"),
        all_day,
        (event.family_member or "").strip(),
        event.source_ref,
        event.notes,
    )


def _insert(conn: sqlite3.Connection, event: FamilyEvent) -> int:
    values = _fields(event)
    cursor = conn.execute(
        """INSERT INTO family_events (title, title_key, category, starts_at, ends_at, all_day, family_member,
                                     source_ref, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (title_key, starts_at, family_member) DO NOTHING""",
        values,
    )
    if cursor.rowcount:
        return cursor.lastrowid
    row = conn.execute(
        "SELECT id FROM family_events WHERE title_key = ? AND starts_at = ? AND family_member = ?",
        (values[1], values[3], values[6]),
    ).fetchone()
    return row["id"]


def create_event(event: FamilyEvent, *, database: Path = DEFAULT_DATABASE) -> int:
    """Insert an event or return the existing ID for the same title, start and alias."""
    with transaction(database) as conn:
        return _insert(conn, event)


def update_event(event_id: int, event: FamilyEvent, *, database: Path = DEFAULT_DATABASE) -> None:
    values = _fields(event)
    with transaction(database) as conn:
        if not conn.execute("SELECT 1 FROM family_events WHERE id = ?", (event_id,)).fetchone():
            raise LookupError("Family event not found")
        if conn.execute(
            "SELECT 1 FROM family_events WHERE title_key = ? AND starts_at = ? AND family_member = ? AND id != ?",
            (values[1], values[3], values[6], event_id),
        ).fetchone():
            raise DuplicateEventError("Another family event has the same title, start and alias")
        conn.execute(
            """UPDATE family_events SET title = ?, title_key = ?, category = ?, starts_at = ?, ends_at = ?,
               all_day = ?, family_member = ?, source_ref = ?, notes = ? WHERE id = ?""",
            (*values, event_id),
        )


def _boundary(value: str, all_day: bool) -> date | datetime:
    local = datetime.fromisoformat(value).astimezone(LONDON)
    return local.date() if all_day else local


def read_events(
    conn: sqlite3.Connection,
    *,
    start: date | datetime | None = None,
    end: date | datetime | None = None,
    category: str | None = None,
    family_member: str | None = None,
) -> list[FamilyEvent]:
    lower = instant(start).isoformat(timespec="microseconds") if start is not None else None
    upper = instant(end).isoformat(timespec="microseconds") if end is not None else None
    if lower is not None and upper is not None and lower >= upper:
        raise ValueError("Event range end must follow its start")
    member = family_member.strip() if family_member is not None else None
    rows = conn.execute(
        """SELECT * FROM family_events
           WHERE (? IS NULL OR starts_at < ?) AND (? IS NULL OR ends_at > ?)
             AND (? IS NULL OR category = ?) AND (? IS NULL OR family_member = ?)
           ORDER BY starts_at, id""",
        (upper, upper, lower, lower, category, category, member, member),
    )
    return [
        FamilyEvent(
            title=row["title"],
            category=row["category"],
            starts_at=_boundary(row["starts_at"], row["all_day"]),
            ends_at=_boundary(row["ends_at"], row["all_day"]),
            family_member=row["family_member"] or None,
            source_ref=row["source_ref"],
            notes=row["notes"],
            id=row["id"],
        )
        for row in rows
    ]


def list_events(
    *,
    start: date | datetime | None = None,
    end: date | datetime | None = None,
    category: str | None = None,
    family_member: str | None = None,
    database: Path = DEFAULT_DATABASE,
) -> list[FamilyEvent]:
    try:
        with read_transaction(database) as conn:
            return read_events(conn, start=start, end=end, category=category, family_member=family_member)
    except FileNotFoundError:
        return []


def confirm_notice(
    candidate: CandidateEvent,
    *,
    title: str,
    tasks: Iterable[CandidateTask] = (),
    source_ref: str | None = None,
    family_member: str | None = None,
    confirmed: bool = False,
    database: Path = DEFAULT_DATABASE,
) -> int:
    """Persist only the reviewed date and tasks explicitly selected for it."""
    if confirmed is not True:
        raise PermissionError("Human confirmation is required to import a notice")
    event = FamilyEvent(
        title, "school_activity", candidate.day, candidate.day + timedelta(days=1), family_member, source_ref
    )
    with transaction(database) as conn:
        event_id = _insert(conn, event)
        for task in tasks:
            checklists._insert(conn, ChecklistItem(event_id, task.action, task.deadline), reuse=True)
        return event_id
