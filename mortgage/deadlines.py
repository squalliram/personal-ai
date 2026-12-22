"""Confirmed local milestones and expiry reminders through the existing owner inbox."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import notifications

from . import models, profiles

REMINDER_DAYS = 30


def milestone_input(body: object, _today: date) -> dict:
    data = models.fields(body, {"profile_id", "title", "due_on", "confirmed"})
    if data["confirmed"] is not True:
        raise models.InputError("milestone must be confirmed")
    return {
        "profile_id": models.record_id(data["profile_id"]),
        "title": models.text(data["title"], 160),
        "due_on": models.day(data["due_on"]).isoformat(),
    }


def completion_input(body: object, today: date) -> dict:
    data = models.fields(body, {"milestone_id"}, {"completed_on"})
    value = data.get("completed_on")
    completed = today if value is None else models.day(value, latest=today)
    return {"milestone_id": models.record_id(data["milestone_id"]), "completed_on": completed.isoformat()}


def add(conn: sqlite3.Connection, data: dict) -> dict:
    profiles.require_profile(conn, data["profile_id"])
    cursor = conn.execute(
        "INSERT INTO milestones(profile_id,title,due_on) VALUES (:profile_id,:title,:due_on) "
        "ON CONFLICT(profile_id,title,due_on) DO NOTHING",
        data,
    )
    if not cursor.rowcount:
        raise models.ConflictError("duplicate milestone")
    return {"milestone_id": cursor.lastrowid}


def complete(conn: sqlite3.Connection, data: dict) -> dict:
    if conn.execute("SELECT id FROM milestones WHERE id=:milestone_id", data).fetchone() is None:
        raise models.NotFoundError("milestone")
    if not conn.execute(
        "INSERT INTO milestone_completions(milestone_id,completed_on) VALUES (:milestone_id,:completed_on) "
        "ON CONFLICT(milestone_id) DO NOTHING",
        data,
    ).rowcount:
        raise models.ConflictError("milestone already completed")
    return data


def _event(kind: str, due_on: str, as_of: date, **detail) -> dict:
    days = (date.fromisoformat(due_on) - as_of).days
    state = "overdue" if days < 0 else "due_today" if days == 0 else "upcoming"
    return {
        "kind": kind,
        "due_on": due_on,
        "days_remaining": days,
        "state": "completed" if detail.get("completed_on") else state,
        **detail,
    }


def timeline(conn: sqlite3.Connection, profile: dict, as_of: date, *, with_reminder_refs: bool = False) -> list[dict]:
    profile_id = profile["profile_id"]
    expiry = _event("product_expiry", profile["product_expiry"], as_of, profile_id=profile_id)
    if with_reminder_refs:
        expiry["reminder_ref"] = conn.execute("SELECT reminder_ref FROM profiles WHERE id=?", (profile_id,)).fetchone()[
            0
        ]
    events = [expiry]
    milestones = conn.execute(
        "SELECT m.id,m.title,m.due_on,m.reminder_ref,c.completed_on FROM milestones m "
        "LEFT JOIN milestone_completions c ON c.milestone_id=m.id AND c.completed_on<=? "
        "WHERE m.profile_id=? ORDER BY m.due_on,m.id",
        (as_of.isoformat(), profile_id),
    )
    for row in milestones:
        event = _event(
            "milestone",
            row["due_on"],
            as_of,
            profile_id=profile_id,
            milestone_id=row["id"],
            title=row["title"],
            completed_on=row["completed_on"],
        )
        if with_reminder_refs:
            event["reminder_ref"] = row["reminder_ref"]
        events.append(event)
    return sorted(events, key=lambda event: event["due_on"])


def candidates(conn: sqlite3.Connection, today: date) -> list[dict]:
    return [
        event
        for profile in profiles.current_profiles(conn, today)
        for event in timeline(conn, profile, today, with_reminder_refs=True)
        if event["state"] != "completed" and event["days_remaining"] <= REMINDER_DAYS
    ]


def notify_due(events: list[dict], inbox: Path, *, notify=notifications.notify) -> dict:
    stored = 0
    for event in events:
        phase = "overdue" if event["state"] == "overdue" else "due"
        identity = (
            f"expiry:{event['reminder_ref']}:{event['due_on']}"
            if event["kind"] == "product_expiry"
            else f"milestone:{event['reminder_ref']}"
        )
        if (
            notify(
                "mortgage",
                "info",
                "A mortgage deadline needs review in Command Centre.",
                key=f"mortgage:{identity}:{phase}",
                env={"COMMAND_CENTRE_NOTIFICATIONS_DB": str(inbox)},
            )
            is not None
        ):
            stored += 1
    return {"deadline_count": len(events), "inbox_reminders_available": stored}
