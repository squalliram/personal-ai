"""Manual quote registration and a bounded, local plain-text extraction preview."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date

from . import models, profiles

QUOTE_REQUIRED = {"provider", "quote_date"}
QUOTE_OPTIONAL = {
    "rate_percent",
    "payment_pence",
    "fees_pence",
    "fixed_months",
    "product_expiry",
    "offer_valid_until",
    "conditions",
    "structure",
    "quoted_balance_pence",
    "quoted_term_months",
    "fees_treatment",
    "projection_method",
}
QUOTE_COLUMNS = tuple(sorted(QUOTE_REQUIRED | QUOTE_OPTIONAL))
INTEGER_LABELS = {"payment_pence", "fees_pence", "fixed_months", "quoted_balance_pence", "quoted_term_months"}


def _quote_fields(data: dict, today: date) -> dict:
    quote_date = models.day(data["quote_date"], latest=today)
    expiry = models.optional(data, "product_expiry", models.day)
    validity = models.optional(data, "offer_valid_until", models.day)
    if any(value < quote_date for value in (expiry, validity) if value is not None):
        raise models.InputError("expiry precedes quote")
    return {
        "provider": models.text(data["provider"], 100),
        "quote_date": quote_date.isoformat(),
        "rate_percent": models.optional(data, "rate_percent", models.rate),
        "payment_pence": models.optional(data, "payment_pence", models.pence),
        "fees_pence": models.optional(data, "fees_pence", models.pence),
        "fixed_months": models.optional(data, "fixed_months", models.months),
        "product_expiry": expiry.isoformat() if expiry else None,
        "offer_valid_until": validity.isoformat() if validity else None,
        "conditions": models.optional(data, "conditions", lambda item: models.text(item, 1200)),
        "structure": models.optional(data, "structure", lambda item: models.choice(item, models.FINANCING_STRUCTURES)),
        "quoted_balance_pence": models.optional(data, "quoted_balance_pence", models.pence),
        "quoted_term_months": models.optional(data, "quoted_term_months", models.months),
        "fees_treatment": models.optional(
            data, "fees_treatment", lambda item: models.choice(item, ("upfront", "financed"))
        ),
        "projection_method": models.optional(
            data, "projection_method", lambda item: models.choice(item, ("nominal_monthly",))
        ),
    }


def _source_ref(value: object) -> str:
    label = models.text(value, 160)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ._-]*", label):
        raise models.InputError("source reference must be a local document label")
    return label


def quote_input(body: object, today: date) -> dict:
    data = models.fields(
        body, QUOTE_REQUIRED | {"profile_id"}, QUOTE_OPTIONAL | {"source_ref", "confirmed", "entry_method"}
    )
    method = models.choice(data.get("entry_method", "manual"), ("manual", "extracted"))
    source = models.optional(data, "source_ref", _source_ref)
    if method == "extracted" and (data.get("confirmed") is not True or not source):
        raise models.InputError("extracted values and source must be confirmed")
    return {
        **_quote_fields(data, today),
        "profile_id": models.record_id(data["profile_id"]),
        "source_ref": source,
        "entry_method": method,
    }


def preview(body: object, today: date) -> dict:
    data = models.fields(body, {"source_ref", "document_text"})
    source = _source_ref(data["source_ref"])
    document = data["document_text"]
    if not isinstance(document, str) or len(document) > 3000:
        raise models.InputError("invalid document text")
    extracted = {}
    for line in document.split("\n"):
        if not line.strip():
            continue
        label, separator, raw = line.rstrip("\r").partition(":")
        label, raw = label.strip(), raw.strip()
        if not separator or label not in QUOTE_COLUMNS or label in extracted:
            raise models.InputError("unknown or repeated document label")
        if label in INTEGER_LABELS:
            if not re.fullmatch(r"[0-9]{1,12}", raw):
                raise models.InputError("invalid integer")
            extracted[label] = int(raw)
        else:
            extracted[label] = raw
    models.fields(extracted, QUOTE_REQUIRED, QUOTE_OPTIONAL)
    return {**_quote_fields(extracted, today), "source_ref": source, "entry_method": "extracted", "confirmed": False}


def add(conn: sqlite3.Connection, data: dict) -> dict:
    data = {**data, "profile_id": profiles.require_profile(conn, data["profile_id"])}
    identity = {key: data[key] for key in QUOTE_COLUMNS}
    for key in ("provider", "conditions"):
        if identity[key] is not None:
            identity[key] = " ".join(identity[key].casefold().split())
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    cursor = conn.execute(
        "INSERT INTO quotes(profile_id,provider,quote_date,rate_percent,payment_pence,fees_pence,fixed_months,"
        "product_expiry,offer_valid_until,conditions,structure,quoted_balance_pence,quoted_term_months,fees_treatment,"
        "projection_method,source_ref,entry_method,fingerprint) "
        "VALUES (:profile_id,:provider,:quote_date,:rate_percent,:payment_pence,:fees_pence,:fixed_months,"
        ":product_expiry,:offer_valid_until,:conditions,:structure,:quoted_balance_pence,:quoted_term_months,"
        ":fees_treatment,:projection_method,:source_ref,:entry_method,:fingerprint) "
        "ON CONFLICT(profile_id, fingerprint) DO NOTHING",
        {**data, "fingerprint": fingerprint},
    )
    if not cursor.rowcount:
        raise models.ConflictError("duplicate quote")
    return {"quote_id": cursor.lastrowid}


def dated(conn: sqlite3.Connection, profile_id: str, as_of: date) -> list[dict]:
    return [
        dict(row)
        for row in conn.execute(
            "SELECT id,provider,quote_date,rate_percent,payment_pence,fees_pence,fixed_months,product_expiry,"
            "offer_valid_until,conditions,structure,quoted_balance_pence,quoted_term_months,fees_treatment,"
            "projection_method,source_ref,entry_method,recorded_at FROM quotes "
            "WHERE profile_id=(SELECT id FROM profiles WHERE reminder_ref=?) AND quote_date<=? "
            "ORDER BY quote_date DESC,id DESC",
            (profile_id, as_of.isoformat()),
        )
    ]
