"""Preparation belonging to a family event, not a Notion task mirror."""

import sqlite3
from datetime import date, datetime
from pathlib import Path

from .models import CHECKLIST_STATES, ChecklistItem
from .storage import DEFAULT_DATABASE, read_transaction, transaction


def _fields(item: ChecklistItem) -> tuple[int, str, str | None, str]:
    title = item.title.strip()
    if not title or item.status not in CHECKLIST_STATES:
        raise ValueError("Checklist items require a title and a valid status")
    if item.deadline is not None and (not isinstance(item.deadline, date) or isinstance(item.deadline, datetime)):
        raise ValueError("Checklist deadlines must be dates")
    return item.event_id, title, item.deadline.isoformat() if item.deadline else None, item.status


def _insert(conn: sqlite3.Connection, item: ChecklistItem, *, reuse: bool = False) -> int:
    fields = _fields(item)
    if not conn.execute("SELECT 1 FROM family_events WHERE id = ?", (item.event_id,)).fetchone():
        raise LookupError("Family event not found")
    if reuse:
        row = conn.execute(
            "SELECT id FROM family_checklist WHERE event_id = ? AND title = ? AND deadline IS ? ORDER BY id LIMIT 1",
            fields[:3],
        ).fetchone()
        if row:
            return row["id"]
    return conn.execute(
        "INSERT INTO family_checklist (event_id, title, deadline, status) VALUES (?, ?, ?, ?)", fields
    ).lastrowid


def add_item(item: ChecklistItem, *, database: Path = DEFAULT_DATABASE) -> int:
    with transaction(database) as conn:
        return _insert(conn, item)


def set_status(item_id: int, status: str, *, database: Path = DEFAULT_DATABASE) -> None:
    if status not in CHECKLIST_STATES:
        raise ValueError("Invalid checklist status")
    with transaction(database) as conn:
        if not conn.execute("UPDATE family_checklist SET status = ? WHERE id = ?", (status, item_id)).rowcount:
            raise LookupError("Checklist item not found")


def read_items(
    conn: sqlite3.Connection, *, event_id: int | None = None, outstanding_only: bool = False
) -> list[ChecklistItem]:
    rows = conn.execute(
        "SELECT * FROM family_checklist WHERE (? IS NULL OR event_id = ?) AND (? = 0 OR status = 'pending') "
        "ORDER BY deadline IS NULL, deadline, id",
        (event_id, event_id, outstanding_only),
    )
    return [
        ChecklistItem(
            row["event_id"],
            row["title"],
            date.fromisoformat(row["deadline"]) if row["deadline"] else None,
            row["status"],
            row["id"],
        )
        for row in rows
    ]


def list_items(
    *, event_id: int | None = None, outstanding_only: bool = False, database: Path = DEFAULT_DATABASE
) -> list[ChecklistItem]:
    try:
        with read_transaction(database) as conn:
            return read_items(conn, event_id=event_id, outstanding_only=outstanding_only)
    except FileNotFoundError:
        return []


def deadlines(
    items: list[ChecklistItem], today: date, end: date
) -> tuple[tuple[ChecklistItem, ...], tuple[ChecklistItem, ...]]:
    """Return overdue and approaching pending items; end is exclusive."""
    pending = [item for item in items if item.status == "pending" and item.deadline is not None]
    return (
        tuple(item for item in pending if item.deadline < today),
        tuple(item for item in pending if today <= item.deadline < end),
    )
