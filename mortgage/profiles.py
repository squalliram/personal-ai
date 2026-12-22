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


def require_profile(conn: sqlite3.Connection, profile_id: int) -> None:
    if conn.execute("SELECT id FROM profiles WHERE id=?", (profile_id,)).fetchone() is None:
        raise models.NotFoundError("profile")


def add_revision(conn: sqlite3.Connection, data: dict) -> dict:
    profile_id = data["profile_id"]
    if profile_id is None:
        profile_id = conn.execute("INSERT INTO profiles DEFAULT VALUES").lastrowid
    else:
        require_profile(conn, profile_id)
    cursor = conn.execute(
        "INSERT INTO profile_revisions(profile_id,effective_date,property_value_pence,term_months,provider,"
        "product_type,payment_pence,product_expiry) VALUES (:profile_id,:effective_date,:property_value_pence,"
        ":term_months,:provider,:product_type,:payment_pence,:product_expiry)",
        {**data, "profile_id": profile_id},
    )
    return {"profile_id": profile_id, "revision_id": cursor.lastrowid}


def add_balance(conn: sqlite3.Connection, data: dict) -> dict:
    require_profile(conn, data["profile_id"])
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


def current_profiles(conn: sqlite3.Connection, as_of: date) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT revision.* FROM profiles p JOIN profile_revisions revision ON revision.id=("
            "SELECT id FROM profile_revisions WHERE profile_id=p.id AND effective_date<=? "
            "ORDER BY effective_date DESC,id DESC LIMIT 1) ORDER BY p.id",
            (as_of.isoformat(),),
        )
    ]


def history(conn: sqlite3.Connection, profile_id: int, as_of: date) -> tuple[list[dict], list[dict]]:
    params = (profile_id, as_of.isoformat())
    balances = conn.execute(
        "SELECT * FROM balance_snapshots WHERE profile_id=? AND observed_on<=? ORDER BY observed_on DESC,id DESC",
        params,
    )
    revisions = conn.execute(
        "SELECT * FROM profile_revisions WHERE profile_id=? AND effective_date<=? ORDER BY effective_date DESC,id DESC",
        params,
    )
    return [dict(row) for row in balances], [dict(row) for row in revisions]
