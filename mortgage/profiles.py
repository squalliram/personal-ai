"""Profile revisions and dated balances retain the records they supersede."""

from __future__ import annotations

import sqlite3
from datetime import date

from . import models

PROFILE_FIELDS = {
    "effective_date",
    "property_value_pence",
    "term_months",
    "provider",
    "product_type",
    "payment_pence",
    "product_expiry",
}


def profile_input(body: object, today: date) -> dict:
    data = models.fields(body, PROFILE_FIELDS, {"profile_id"})
    effective = models.day(data["effective_date"], latest=today)
    return {
        "profile_id": models.optional(data, "profile_id", models.record_id),
        "effective_date": effective.isoformat(),
        "property_value_pence": models.pence(data["property_value_pence"], minimum=1),
        "term_months": models.months(data["term_months"]),
        "provider": models.text(data["provider"], 100),
        "product_type": models.text(data["product_type"], 100),
        "payment_pence": models.pence(data["payment_pence"]),
        "product_expiry": models.day(data["product_expiry"]).isoformat(),
    }


def balance_input(body: object, today: date) -> dict:
    data = models.fields(body, {"profile_id", "observed_on", "balance_pence"}, {"correction_reason"})
    return {
        "profile_id": models.record_id(data["profile_id"]),
        "observed_on": models.day(data["observed_on"], latest=today).isoformat(),
        "balance_pence": models.pence(data["balance_pence"]),
        "correction_reason": models.optional(data, "correction_reason", lambda item: models.text(item, 300)),
    }


def require_profile(conn: sqlite3.Connection, profile_id: str) -> int:
    row = conn.execute("SELECT id FROM profiles WHERE reminder_ref=?", (profile_id,)).fetchone()
    if row is None:
        raise models.NotFoundError("profile")
    return row["id"]


def add_revision(conn: sqlite3.Connection, data: dict) -> dict:
    profile_id = data["profile_id"]
    if profile_id is None:
        key = conn.execute("INSERT INTO profiles DEFAULT VALUES").lastrowid
        profile_id = conn.execute("SELECT reminder_ref FROM profiles WHERE id=?", (key,)).fetchone()[0]
    else:
        key = require_profile(conn, profile_id)
    cursor = conn.execute(
        "INSERT INTO profile_revisions(profile_id,effective_date,property_value_pence,term_months,provider,"
        "product_type,payment_pence,product_expiry) VALUES (:profile_id,:effective_date,:property_value_pence,"
        ":term_months,:provider,:product_type,:payment_pence,:product_expiry)",
        {**data, "profile_id": key},
    )
    return {"profile_id": profile_id, "revision_id": cursor.lastrowid}


def write_profile_once(conn: sqlite3.Connection, data: dict, request_id: str) -> tuple[dict, bool]:
    previous = conn.execute(
        "SELECT p.reminder_ref,q.is_creation,r.* FROM ("
        "SELECT revision_id,1 AS is_creation FROM profile_creation_requests WHERE request_id=? "
        "UNION ALL SELECT revision_id,0 FROM profile_revision_requests WHERE request_id=?"
        ") q JOIN profile_revisions r ON r.id=q.revision_id JOIN profiles p ON p.id=r.profile_id",
        (request_id, request_id),
    ).fetchone()
    if previous is not None:
        requested_profile = None if previous["is_creation"] else previous["reminder_ref"]
        if data["profile_id"] != requested_profile or any(previous[field] != data[field] for field in PROFILE_FIELDS):
            raise models.ConflictError("profile write key already used")
        return {"profile_id": previous["reminder_ref"], "revision_id": previous["id"]}, False
    result = add_revision(conn, data)
    if data["profile_id"] is None:
        conn.execute(
            "INSERT INTO profile_creation_requests(request_id,revision_id) VALUES(?,?)",
            (request_id, result["revision_id"]),
        )
    else:
        conn.execute(
            "INSERT INTO profile_revision_requests(request_id,revision_id) VALUES(?,?)",
            (request_id, result["revision_id"]),
        )
    return result, True


def add_balance(conn: sqlite3.Connection, data: dict) -> dict:
    data = {**data, "profile_id": require_profile(conn, data["profile_id"])}
    existing = conn.execute(
        "SELECT balance_pence FROM balance_snapshots WHERE profile_id=:profile_id AND observed_on=:observed_on "
        "ORDER BY id DESC LIMIT 1",
        data,
    ).fetchone()
    if existing is not None:
        if existing["balance_pence"] == data["balance_pence"]:
            raise models.ConflictError("duplicate balance")
        if data["correction_reason"] is None:
            raise models.InputError("a same-date balance correction needs a reason")
    cursor = conn.execute(
        "INSERT INTO balance_snapshots(profile_id,observed_on,balance_pence,correction_reason) "
        "VALUES (:profile_id,:observed_on,:balance_pence,:correction_reason)",
        data,
    )
    return {"snapshot_id": cursor.lastrowid}


def write_balance_once(conn: sqlite3.Connection, data: dict, request_id: str) -> tuple[dict, bool]:
    previous = conn.execute(
        "SELECT p.reminder_ref AS profile_id,b.id,b.observed_on,b.balance_pence,b.correction_reason "
        "FROM balance_write_requests q JOIN balance_snapshots b ON b.id=q.snapshot_id "
        "JOIN profiles p ON p.id=b.profile_id WHERE q.request_id=?",
        (request_id,),
    ).fetchone()
    if previous is not None:
        if any(previous[field] != value for field, value in data.items()):
            raise models.ConflictError("balance write key already used")
        return {"snapshot_id": previous["id"]}, False
    result = add_balance(conn, data)
    conn.execute(
        "INSERT INTO balance_write_requests(request_id,snapshot_id) VALUES(?,?)",
        (request_id, result["snapshot_id"]),
    )
    return result, True


def current_profiles(conn: sqlite3.Connection, as_of: date) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT revision.id,p.reminder_ref AS profile_id,revision.effective_date,revision.property_value_pence,"
            "revision.term_months,revision.provider,revision.product_type,revision.payment_pence,"
            "revision.product_expiry,revision.recorded_at "
            "FROM profiles p JOIN profile_revisions revision ON revision.id=("
            "SELECT id FROM profile_revisions WHERE profile_id=p.id AND effective_date<=? "
            "ORDER BY effective_date DESC,id DESC LIMIT 1) ORDER BY p.id",
            (as_of.isoformat(),),
        )
    ]


def current_balance(conn: sqlite3.Connection, profile_id: str, as_of: date) -> int | None:
    row = conn.execute(
        "SELECT b.balance_pence FROM balance_snapshots b JOIN profiles p ON p.id=b.profile_id "
        "WHERE p.reminder_ref=? AND b.observed_on<=? ORDER BY b.observed_on DESC,b.id DESC LIMIT 1",
        (profile_id, as_of.isoformat()),
    ).fetchone()
    return row["balance_pence"] if row is not None else None


def history(conn: sqlite3.Connection, profile_id: str, as_of: date) -> tuple[list[dict], list[dict]]:
    params = (profile_id, as_of.isoformat())
    balances = conn.execute(
        "SELECT b.* FROM balance_snapshots b JOIN profiles p ON p.id=b.profile_id "
        "WHERE p.reminder_ref=? AND observed_on<=? ORDER BY observed_on DESC,b.id DESC",
        params,
    )
    revisions = conn.execute(
        "SELECT r.* FROM profile_revisions r JOIN profiles p ON p.id=r.profile_id "
        "WHERE p.reminder_ref=? AND effective_date<=? ORDER BY effective_date DESC,r.id DESC",
        params,
    )
    return [{**row, "profile_id": profile_id} for row in balances], [
        {**row, "profile_id": profile_id} for row in revisions
    ]
