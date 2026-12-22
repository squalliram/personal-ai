"""Mortgage domain and Command Centre integration checks with isolated databases."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from command_centre_fixtures import PASSWORD_HASH, Client, Clock, checksum, make_app, make_settings

from command_centre.config import load_settings
from command_centre.security import Permission
from mortgage.calculator import compare, ltv_percent

PROFILE = {
    "effective_date": "2026-06-15",
    "property_value_pence": 12_000_000,
    "term_months": 120,
    "provider": "Current provider",
    "product_type": "Existing fixed",
    "payment_pence": 70_000,
    "product_expiry": "2026-07-15",
}
QUOTE = {
    "provider": "Example lender",
    "quote_date": "2026-06-10",
    "payment_pence": 50_000,
    "rate_percent": "0.00",
    "fees_pence": 2_000,
    "fees_treatment": "upfront",
    "fixed_months": 24,
    "product_expiry": "2028-06-15",
    "offer_valid_until": "2026-06-30",
    "conditions": "No overpayments in the first year",
    "structure": "repayment",
    "projection_method": "nominal_monthly",
    "quoted_balance_pence": 6_000_000,
    "quoted_term_months": 120,
}


class MortgageCalculatorTests(unittest.TestCase):
    def test_ltv_rounding_and_negative_equity(self):
        self.assertEqual(ltv_percent(1, 3), "33.33")
        self.assertEqual(ltv_percent(120_000, 100_000), "120.00")
        self.assertEqual(ltv_percent(0, 100_000), "0.00")

    def test_positive_rate_repayment_uses_payment_and_monthly_interest(self):
        quote = {
            **QUOTE,
            "id": 1,
            "rate_percent": "12",
            "payment_pence": 507_512,
            "quoted_balance_pence": 1_000_000,
            "quoted_term_months": 2,
        }
        result = compare(quote, date(2026, 6, 15), 1_000_000, 2, 1)
        self.assertEqual(result["estimated_end_balance_pence"], 502_488)
        result = compare({**quote, "payment_pence": 500_000}, date(2026, 6, 15), 1_000_000, 2, 1)
        self.assertIsNone(result["estimated_end_balance_pence"])
        self.assertEqual(result["projection_limit"], "payment_does_not_match_projection_terms")

    def test_interest_only_financed_fee_and_maturity_balloon(self):
        quote = {
            **QUOTE,
            "id": 1,
            "rate_percent": "6",
            "structure": "interest_only",
            "payment_pence": 50_500,
            "fees_pence": 100_000,
            "fees_treatment": "financed",
            "fixed_months": 120,
            "quoted_balance_pence": 10_000_000,
            "product_expiry": None,
        }
        result = compare(quote, date(2026, 6, 15), 10_000_000, 120, 12)
        self.assertEqual(result["estimated_scheduled_payment_total_pence"], 606_000)
        self.assertEqual(result["estimated_end_balance_pence"], 10_100_000)
        matured = compare(quote, date(2026, 6, 15), 10_000_000, 120, 120)
        self.assertIsNone(matured["estimated_end_balance_pence"])
        self.assertIsNone(matured["estimated_scheduled_payment_total_pence"])
        self.assertIn("maturity_payment_unknown", matured["comparison_flags"])


class MortgageAPITests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.database = self.root / "data/mortgage.sqlite3"
        self.clock = Clock(datetime(2026, 6, 15, 12, tzinfo=timezone.utc).timestamp())
        self.settings = make_settings(
            self.root,
            notifications_db=self.root / "inbox.sqlite3",
            telegram_bot_token="12345:aaaaaaaaaaaaaaaaaaaa",
            telegram_chat_id="12345",
        )
        self.client = Client(make_app(self.settings, clock=self.clock))
        self.assertEqual(self.client.login().status, 200)

    def post(self, path, body=None, *, headers=None, **kwargs):
        return self.client.request(
            "POST",
            f"/api/v1/mortgage{path}",
            body=body,
            headers={"X-CSRF-Token": self.client.csrf, **(headers or {})},
            **kwargs,
        )

    def read(self, query=""):
        response = self.client.request("GET", "/api/v1/mortgage", query=query)
        self.assertEqual(response.status, 200)
        return response.json()

    def profile(self):
        response = self.post("/profiles", PROFILE, headers={"Idempotency-Key": uuid4().hex})
        self.assertEqual(response.status, 201)
        return response.json()["profile_id"]

    def balance(self, profile_id, value=6_000_000, observed="2026-06-15", **extra):
        return self.post(
            "/balances",
            {"profile_id": profile_id, "observed_on": observed, "balance_pence": value, **extra},
            headers={"Idempotency-Key": uuid4().hex},
        )

    def quote(self, profile_id, **overrides):
        return self.post("/quotes", {**QUOTE, "profile_id": profile_id, **overrides})

    def test_hosted_release_uses_private_persistent_mortgage_database(self):
        releases = self.root / "releases"
        first, second = releases / "first", releases / "second"
        audit = self.root / "private" / "data" / "audit.sqlite3"

        def settings(release, **overrides):
            return load_settings(
                release,
                {
                    "COMMAND_CENTRE_CHECKOUT": str(release),
                    "COMMAND_CENTRE_AUDIT_DB": str(audit),
                    "COMMAND_CENTRE_NOTIFICATIONS_DB": str(self.settings.notifications_db),
                    "COMMAND_CENTRE_PASSWORD_HASH": PASSWORD_HASH,
                    **overrides,
                },
            )

        self.assertEqual(load_settings(self.root, {}).mortgage_db, self.database)
        self.assertEqual(
            settings(first, COMMAND_CENTRE_MORTGAGE_DB=str(self.database)).mortgage_db,
            self.database,
        )
        self.client = Client(make_app(settings(first), clock=self.clock))
        self.assertEqual(self.client.login().status, 200)
        profile_id = self.profile()
        self.assertTrue(audit.with_name("mortgage.sqlite3").is_file())
        self.assertFalse((first / "data" / "mortgage.sqlite3").exists())

        self.client = Client(make_app(settings(second), clock=self.clock))
        self.assertEqual(self.client.login().status, 200)
        self.assertEqual(self.read()["profiles"][0]["profile"]["profile_id"], profile_id)
        self.assertEqual(self.post("/deadlines/check").json()["deadline_count"], 1)

    def test_permissions_and_read_only_unconfigured(self):
        app = self.client.app
        anonymous = Client(app)
        self.assertEqual(anonymous.request("GET", "/api/v1/mortgage").status, 401)
        paths = (
            "/profiles",
            "/balances",
            "/quotes",
            "/quotes/preview",
            "/milestones",
            "/milestones/complete",
            "/deadlines/check",
        )
        reader = Client(make_app(make_settings(self.root, permission_ceiling=Permission.READ), clock=self.clock))
        self.assertEqual(reader.login().status, 200)
        for route in paths:
            with self.subTest(route=route):
                path = f"/api/v1/mortgage{route}"
                self.assertEqual(anonymous.request("POST", path).status, 401)
                self.assertEqual(self.client.request("POST", path).json()["error"], "csrf_rejected")
                self.assertEqual(self.post(route, origin=False).json()["error"], "cross_origin_rejected")
                self.assertEqual(
                    reader.request("POST", path, headers={"X-CSRF-Token": reader.csrf}).json()["error"],
                    "insufficient_permission",
                )
        self.assertEqual(self.read()["state"], "not_configured")
        missing = self.post("/deadlines/check")
        self.assertEqual((missing.status, missing.json()["error"]), (503, "not_configured"))
        self.assertEqual(self.client.app.audit.recent(1)[0]["outcome"], "not_configured")
        self.assertFalse(self.settings.notifications_db.exists())
        self.assertFalse(self.database.exists())
        for query in ("horizon_months=0", "horizon_months=12&horizon_months=6", "as_of=2026-06-16"):
            self.assertEqual(self.client.request("GET", "/api/v1/mortgage", query=query).status, 400)

    def test_audit_failure_rolls_back_profile_write(self):
        audit = self.client.app.audit
        previous = audit.recent()
        with closing(sqlite3.connect(audit.path)) as conn, conn:
            conn.execute(
                "CREATE TRIGGER refuse_mortgage_audit BEFORE INSERT ON audit_log "
                "WHEN NEW.action='mortgage_write' BEGIN SELECT RAISE(ABORT, 'audit failure'); END"
            )
        failed = self.post("/profiles", PROFILE, headers={"Idempotency-Key": "9" * 32})
        self.assertEqual((failed.status, failed.json()), (503, {"error": "unavailable"}))
        self.assertEqual(self.read()["profiles"], [])
        with closing(sqlite3.connect(self.database)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM write_receipts").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM profile_creation_requests").fetchone()[0], 0)
        self.assertEqual(audit.recent(), previous)
        with closing(sqlite3.connect(audit.path)) as conn, conn:
            conn.execute("DROP TRIGGER refuse_mortgage_audit")
        identifier = self.profile()
        profiles = self.read()["profiles"]
        self.assertEqual([entry["profile"]["profile_id"] for entry in profiles], [identifier])
        detail = audit.recent(1)[0]["detail"]
        self.assertEqual(set(detail), {"path", "receipt_id"})
        with closing(sqlite3.connect(self.database)) as conn:
            (record_ids,) = conn.execute(
                "SELECT record_ids FROM write_receipts WHERE id=?", (detail["receipt_id"],)
            ).fetchone()
        self.assertEqual(json.loads(record_ids)["profile_id"], identifier)

    def test_profile_creation_requires_a_valid_idempotency_key(self):
        for body, headers in (
            (PROFILE, {}),
            ({**PROFILE, "profile_id": None}, {}),
            (PROFILE, {"Idempotency-Key": "invalid"}),
        ):
            with self.subTest(body=body, headers=headers):
                response = self.post("/profiles", body, headers=headers)
                self.assertEqual((response.status, response.json()["error"]), (400, "invalid_parameters"))
        self.assertFalse(self.database.exists())

    def test_profile_creation_can_be_retried_with_same_key(self):
        key = {"Idempotency-Key": "a" * 32}
        first = self.post("/profiles", PROFILE, headers=key)
        self.assertEqual(first.status, 201)
        audit = self.client.app.audit.recent()
        replay = self.post("/profiles", PROFILE, headers=key)
        self.assertEqual((replay.status, replay.json()), (201, first.json()))
        different = self.post("/profiles", {**PROFILE, "term_months": 42}, headers=key)
        self.assertEqual(different.status, 409)
        revision = self.post("/profiles", {**PROFILE, "profile_id": first.json()["profile_id"]}, headers=key)
        self.assertEqual(revision.status, 409)
        self.assertEqual(self.client.app.audit.recent(), audit)
        self.assertEqual(len(self.read()["profiles"]), 1)

    def test_replaying_a_profile_revision_or_balance_correction_keeps_the_latest_values(self):
        identifier = self.profile()
        self.assertEqual(self.balance(identifier).status, 201)
        for path, first, changed in (
            (
                "/profiles",
                {**PROFILE, "profile_id": identifier, "property_value_pence": 11_000_000},
                {"property_value_pence": 10_000_000},
            ),
            (
                "/balances",
                {
                    "profile_id": identifier,
                    "observed_on": "2026-06-15",
                    "balance_pence": 5_900_000,
                    "correction_reason": "Corrected statement",
                },
                {"balance_pence": 5_800_000},
            ),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.post(path, first).status, 400)
                self.assertEqual(self.post(path, first, headers={"Idempotency-Key": "invalid"}).status, 400)
                key = {"Idempotency-Key": uuid4().hex}
                original = self.post(path, first, headers=key)
                self.assertEqual(original.status, 201)
                latest = {**first, **changed}
                self.assertEqual(self.post(path, latest, headers={"Idempotency-Key": uuid4().hex}).status, 201)
                audit = self.client.app.audit.recent()
                replay = self.post(path, first, headers=key)
                self.assertEqual((replay.status, replay.json()), (201, original.json()))
                self.assertEqual(self.post(path, latest, headers=key).status, 409)
                self.assertEqual(self.client.app.audit.recent(), audit)
        profile = self.read()["profiles"][0]
        self.assertEqual(
            [row["property_value_pence"] for row in profile["profile_history"]], [10_000_000, 11_000_000, 12_000_000]
        )
        self.assertEqual(
            [row["balance_pence"] for row in profile["balance_history"]], [5_800_000, 5_900_000, 6_000_000]
        )

    def test_mortgage_only_restore_does_not_reuse_audit_receipt(self):
        profile_id = self.profile()
        audit = self.client.app.audit
        saved = self.root / "pre-balance.sqlite3"
        with closing(sqlite3.connect(self.database)) as source, closing(sqlite3.connect(saved)) as backup:
            source.backup(backup)
        first = self.balance(profile_id)
        self.assertEqual(first.status, 201)
        first_receipt = audit.recent(1)[0]["detail"]["receipt_id"]
        with closing(sqlite3.connect(saved)) as backup, closing(sqlite3.connect(self.database)) as target:
            backup.backup(target)
        second = self.balance(profile_id, 6_100_000)
        self.assertEqual(second.status, 201)
        self.assertEqual(second.json()["snapshot_id"], first.json()["snapshot_id"])
        second_entry, first_entry = audit.recent(2)
        self.assertEqual(first_entry["detail"]["receipt_id"], first_receipt)
        second_receipt = second_entry["detail"]["receipt_id"]
        self.assertNotEqual(second_receipt, first_receipt)
        with closing(sqlite3.connect(self.database)) as conn:
            self.assertIsNone(conn.execute("SELECT id FROM write_receipts WHERE id=?", (first_receipt,)).fetchone())
            (record_ids,) = conn.execute(
                "SELECT record_ids FROM write_receipts WHERE id=?", (second_receipt,)
            ).fetchone()
        self.assertEqual(json.loads(record_ids), second.json())

    def test_wal_audit_cannot_accept_mortgage_writes(self):
        audit = self.client.app.audit
        with closing(sqlite3.connect(audit.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        failed = self.post("/profiles", PROFILE, headers={"Idempotency-Key": uuid4().hex})
        self.assertEqual((failed.status, failed.json()), (503, {"error": "unavailable"}))
        self.assertEqual(self.read()["profiles"], [])

    def test_dated_snapshots_and_profile_revisions_retain_history(self):
        identifier = self.profile()
        self.assertEqual(self.balance(identifier).status, 201)
        self.assertEqual(self.balance(identifier, 6_100_000, "2026-05-15").status, 201)
        self.assertEqual(self.balance(identifier, 5_900_000).status, 400)
        self.assertEqual(self.balance(identifier, 5_900_000, correction_reason="Statement corrected").status, 201)
        self.assertEqual(self.balance(identifier, 5_900_000).status, 409)
        self.assertEqual(self.balance(identifier, observed="2026-06-16").status, 400)
        revised = {**PROFILE, "profile_id": identifier, "property_value_pence": 10_000_000}
        self.assertEqual(self.post("/profiles", revised, headers={"Idempotency-Key": uuid4().hex}).status, 201)
        before = checksum(self.database)
        profile = self.read()["profiles"][0]
        self.assertEqual(profile["basis"]["estimated_ltv_percent"], "59.00")
        self.assertEqual(
            [row["balance_pence"] for row in profile["balance_history"]], [5_900_000, 6_000_000, 6_100_000]
        )
        self.assertEqual(profile["balance_history"][0]["correction_reason"], "Statement corrected")
        self.assertTrue(all(row["recorded_at"] for row in profile["balance_history"]))
        for record in [profile["profile"], *profile["profile_history"], *profile["balance_history"]]:
            self.assertEqual(record["profile_id"], identifier)
        self.assertEqual([row["property_value_pence"] for row in profile["profile_history"]], [10_000_000, 12_000_000])
        self.assertEqual(checksum(self.database), before)
        self.assertEqual(self.database.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.settings.energy_db.exists())

    def test_comparison_refuses_mismatched_basis_and_unknown_terms(self):
        identifier = self.profile()
        self.assertEqual(self.balance(identifier).status, 201)
        for overrides in (
            {},
            {"provider": "Different term", "quoted_term_months": 119},
            {"provider": "Different balance", "quoted_balance_pence": 7_000_000},
            {"provider": "Short fix", "fixed_months": 6},
            {"provider": "Near expiry", "product_expiry": "2027-01-01"},
            {"provider": "Missing values", "payment_pence": None, "fees_pence": None},
            {"provider": "Unknown fee", "fees_pence": None},
            {"provider": "Different structure", "structure": "other"},
            {"provider": "Expired", "offer_valid_until": "2026-06-14"},
        ):
            self.assertEqual(self.quote(identifier, **overrides).status, 201)
        comparisons = {row["provider"]: row for row in self.read()["profiles"][0]["comparisons"]}
        normal = comparisons["Example lender"]
        self.assertEqual(normal["quoted_monthly_payment_pence"], 50_000)
        self.assertEqual(normal["estimated_scheduled_payment_total_pence"], 600_000)
        self.assertEqual(normal["quoted_fees_pence"], 2_000)
        self.assertEqual(normal["estimated_end_balance_pence"], 5_400_000)
        for provider, flag in {
            "Different term": "quote_basis_differs",
            "Different balance": "quote_basis_differs",
            "Short fix": "horizon_exceeds_fixed_period",
            "Near expiry": "horizon_exceeds_product_expiry",
            "Missing values": "monthly_payment_unknown",
            "Expired": "offer_expired",
        }.items():
            row = comparisons[provider]
            self.assertIn(flag, row["comparison_flags"])
            self.assertIsNone(row["estimated_scheduled_payment_total_pence"])
            self.assertIsNone(row["estimated_end_balance_pence"])
        self.assertIsNone(comparisons["Missing values"]["quoted_fees_pence"])
        self.assertEqual(comparisons["Unknown fee"]["projection_limit"], "missing_projection_inputs")
        self.assertEqual(comparisons["Different structure"]["projection_limit"], "unsupported_projection_terms")

    def test_stale_dates_and_historical_common_term(self):
        identifier = self.profile()
        self.assertEqual(self.read()["profiles"][0]["basis"]["balance_state"], "missing")
        self.assertEqual(self.balance(identifier, observed="2026-04-15").status, 201)
        self.assertEqual(self.quote(identifier, quote_date="2026-04-20", offer_valid_until=None).status, 201)
        current = self.read()["profiles"][0]
        self.assertEqual(current["basis"]["balance_state"], "stale")
        self.assertEqual(current["basis"]["balance_observed_on"], "2026-04-15")
        self.assertEqual(current["comparisons"][0]["comparison_flags"], ["stale_quote", "offer_validity_unknown"])
        self.clock.now += 31 * 86400
        self.assertEqual(self.client.login().status, 200)
        future = self.read()["profiles"][0]
        self.assertEqual(future["basis"]["remaining_term_months"], 119)
        self.assertIn("quote_basis_differs", future["comparisons"][0]["comparison_flags"])
        self.assertEqual(self.read("as_of=2026-06-15")["profiles"][0]["basis"], current["basis"])

    def test_quote_duplicate_is_canonical_per_profile(self):
        identifier = self.profile()
        self.assertEqual(self.quote(identifier, source_ref="quote-01.txt").status, 201)
        self.assertEqual(
            self.quote(identifier, provider="example   LENDER", rate_percent="0", source_ref="quote-02.txt").status,
            409,
        )
        self.assertEqual(self.quote(identifier, fees_pence=900).status, 201)
        self.assertEqual(self.quote(self.profile()).status, 201)
        original = self.read()["profiles"][0]["quotes"][-1]
        self.assertEqual(original["source_ref"], "quote-01.txt")
        self.assertEqual(original["conditions"], QUOTE["conditions"])

    def test_extraction_requires_confirmation_and_never_stores_document(self):
        path = "/quotes/preview"
        body = {
            "source_ref": "quote-01.txt",
            "document_text": "provider: Extracted lender\nquote_date: 2026-06-10\nfees_pence: 4200",
        }
        for invalid in (
            {"source_ref": "../quote.txt"},
            {"source_ref": "https://example.test/quote"},
            {"document_text": body["document_text"] + "\nunknown: field"},
            {"document_text": body["document_text"] + "\nfees_pence: 100"},
            {"document_text": body["document_text"] + "\nconditions: hidden\u0000text"},
        ):
            self.assertEqual(self.post(path, {**body, **invalid}).status, 400)
        response = self.post(path, body)
        self.assertEqual(response.status, 200)
        self.assertFalse(self.database.exists())
        proposal = {**response.json(), "profile_id": self.profile()}
        self.assertIs(proposal["confirmed"], False)
        self.assertEqual(self.post("/quotes", proposal).status, 400)
        self.assertEqual(self.post("/quotes", {**proposal, "confirmed": "true"}).status, 400)
        self.assertEqual(self.post("/quotes", {**proposal, "confirmed": True, "source_ref": None}).status, 400)
        self.assertEqual(self.post("/quotes", {**proposal, "confirmed": True}).status, 201)
        stored = self.read()["profiles"][0]["quotes"][0]
        self.assertEqual(
            (stored["entry_method"], stored["source_ref"], stored["fees_pence"]), ("extracted", "quote-01.txt", 4200)
        )
        self.assertNotIn("document_text", stored)
        self.assertNotIn("Extracted lender", str(self.client.app.audit.recent()))

    def test_null_milestone_completion_date_defaults_to_today(self):
        identifier = self.profile()
        created = self.post(
            "/milestones",
            {"profile_id": identifier, "title": "Check status", "due_on": "2026-06-15", "confirmed": True},
        )
        self.assertEqual(created.status, 201)
        payload = created.json()
        self.assertEqual(self.post("/milestones/complete", {**payload, "completed_on": ""}).status, 400)
        completed = self.post("/milestones/complete", {**payload, "completed_on": None})
        self.assertEqual(completed.status, 201)
        self.assertEqual(completed.json()["completed_on"], "2026-06-15")

    def test_deadlines_use_local_inbox_and_dedupe(self):
        identifier = self.profile()
        milestone = {"profile_id": identifier, "title": "Private note", "due_on": "2026-06-15"}
        self.assertEqual(self.post("/milestones", {**milestone, "confirmed": False}).status, 400)
        created = self.post("/milestones", {**milestone, "confirmed": True})
        self.assertEqual(created.status, 201)
        events = self.read()["profiles"][0]["deadlines"]
        self.assertEqual(
            [(row["kind"], row["state"]) for row in events],
            [("milestone", "due_today"), ("product_expiry", "upcoming")],
        )
        self.assertFalse(self.settings.notifications_db.exists())
        for _ in range(2):
            check = self.post("/deadlines/check")
            self.assertEqual(check.json(), {"deadline_count": 2, "inbox_reminders_available": 2})
        self.clock.now += 86400
        self.assertEqual(self.client.login().status, 200)
        self.assertEqual(self.post("/deadlines/check").json()["deadline_count"], 2)
        completed = self.post("/milestones/complete", created.json())
        self.assertEqual(completed.status, 201)
        self.assertEqual(self.read()["profiles"][0]["deadlines"][0]["state"], "completed")
        self.assertEqual(self.post("/deadlines/check").json()["deadline_count"], 1)
        inbox = self.client.request("GET", "/api/v1/notifications").json()
        self.assertEqual(inbox["total"], 3)
        self.assertTrue(all(row["source"] == "mortgage" and row["delivery"] == "none" for row in inbox["entries"]))
        self.assertNotIn("Private note", str(inbox))

    def test_zero_balance_disables_expiry_reminders_without_disabling_milestones(self):
        created = self.post(
            "/profiles", {**PROFILE, "effective_date": "2026-06-14"}, headers={"Idempotency-Key": uuid4().hex}
        )
        self.assertEqual(created.status, 201)
        identifier = created.json()["profile_id"]
        milestone = {"profile_id": identifier, "title": "Confirm closure", "due_on": "2026-06-15", "confirmed": True}
        self.assertEqual(self.post("/milestones", milestone).status, 201)
        self.assertEqual(self.balance(identifier, 0).status, 201)
        events = self.read()["profiles"][0]["deadlines"]
        self.assertEqual(
            [(row["kind"], row["state"]) for row in events],
            [("milestone", "due_today"), ("product_expiry", "inactive")],
        )
        earlier = self.read("as_of=2026-06-14")["profiles"][0]["deadlines"]
        self.assertEqual(next(row["state"] for row in earlier if row["kind"] == "product_expiry"), "upcoming")
        self.assertEqual(self.post("/deadlines/check").json(), {"deadline_count": 1, "inbox_reminders_available": 1})

    def test_restored_database_does_not_reuse_reminder_identity(self):
        self.profile()
        saved = self.root / "backup.sqlite3"
        with closing(sqlite3.connect(self.database)) as source, closing(sqlite3.connect(saved)) as backup:
            source.backup(backup)

        def record_events(title):
            profile_id = self.profile()
            result = self.post(
                "/milestones",
                {"profile_id": profile_id, "title": title, "due_on": "2026-06-15", "confirmed": True},
            )
            self.assertEqual(result.status, 201)
            reminders = self.post("/deadlines/check")
            self.assertEqual(reminders.json(), {"deadline_count": 3, "inbox_reminders_available": 3})
            return profile_id, result.json()["milestone_id"]

        old_ids = record_events("Old milestone")
        with closing(sqlite3.connect(saved)) as backup, closing(sqlite3.connect(self.database)) as target:
            backup.backup(target)
        new_ids = record_events("Different milestone")
        self.assertNotEqual(new_ids[0], old_ids[0])
        self.assertNotEqual(new_ids[1], old_ids[1])
        stale_profile, stale_milestone = old_ids
        self.assertEqual(
            self.post(
                "/profiles", {**PROFILE, "profile_id": stale_profile}, headers={"Idempotency-Key": uuid4().hex}
            ).status,
            404,
        )
        self.assertEqual(self.balance(stale_profile).status, 404)
        self.assertEqual(self.quote(stale_profile).status, 404)
        self.assertEqual(
            self.post(
                "/milestones",
                {"profile_id": stale_profile, "title": "Stale", "due_on": "2026-06-15", "confirmed": True},
            ).status,
            404,
        )
        self.assertEqual(self.post("/milestones/complete", {"milestone_id": stale_milestone}).status, 404)
        self.assertEqual(self.post("/milestones/complete", {"milestone_id": new_ids[1]}).status, 201)
        self.assertEqual(self.client.request("GET", "/api/v1/notifications").json()["total"], 5)
