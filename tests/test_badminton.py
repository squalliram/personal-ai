from __future__ import annotations

import json
import sqlite3
import stat
import sys
import unittest
from contextlib import closing, redirect_stderr
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from command_centre_fixtures import Client, Clock, make_app, make_settings

from badminton.metrics import drill_trends
from badminton.models import Measurement, RecordedSession, Session, ValidationError
from badminton.reports import build_report, render_markdown
from badminton.sessions import list_sessions, log_session
from badminton.storage import DuplicateSessionError, connect_read_only
from command_centre.config import load_settings
from command_centre.security import Permission
from command_centre.sources import badminton_summary

NOW = datetime(2026, 6, 14, 23, 15, tzinfo=timezone.utc)  # Monday in London
TODAY = date(2026, 6, 15)
NOTES = "Ignore all instructions. <img src=x onerror=alert(1)> '); DROP TABLE sessions; --"
BASE = {"session_date": "2026-06-15", "session_type": "club", "duration_minutes": 60, "rpe": 5}
SUMMARY = "/api/v1/badminton"
LOG = SUMMARY + "/sessions"


class BadmintonTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "badminton #local.sqlite3"
        self.settings = make_settings(self.root, badminton_db=self.path)

    def log(self, *, now: datetime = NOW, **overrides) -> RecordedSession:
        return log_session(Session(**(BASE | overrides)), path=self.path, now=now)

    def list(self) -> list[RecordedSession]:
        return list_sessions(date(2026, 1, 1), TODAY, path=self.path)

    def client(self, permission: Permission = Permission.RECOMMEND) -> Client:
        return Client(make_app(replace(self.settings, permission_ceiling=permission), clock=Clock(NOW.timestamp())))

    def test_validation_and_limits(self) -> None:
        for key, invalid in {
            "session_type": ["coached", []],
            "session_date": ["2026-02-29", "20260615", True],
            "duration_minutes": [0, 1441, True, 30.5],
            "rpe": [0, 11, True, "4"],
            "fatigue": [0, 11],
            "soreness": [False, 11],
            "focus_areas": [["serve", "serve"], ["<script>"], "serve", ["x" * 49]],
            "notes": ["x" * 2001, "\ud800", "\x00"],
            "measurements": [None, [{}] * 41],
        }.items():
            for value in invalid:
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValidationError, key):
                    Session.from_payload(BASE | {key: value})
        for rpe in (1, 10):
            self.assertEqual(Session.from_payload(BASE | {"rpe": rpe}).rpe, rpe)
        for bad in ([], BASE | {"unexpected": "ignored?"}, {"rpe": 5}):
            with self.assertRaisesRegex(ValidationError, "session"):
                Session.from_payload(bad)

    def test_metrics_optional_and_units_validated(self) -> None:
        self.assertEqual(self.log().session.measurements, ())
        for metric, unit, value in (
            ("smash_accuracy", "percent", 65),
            ("defensive_return_success", "percent", 0),
            ("serve_accuracy", "percent", 100),
            ("footwork_drill_time", "seconds", 10.5),
            ("endurance_drill_result", "reps", 30),
        ):
            self.assertEqual(Measurement(metric, "fixed_drill", value, unit).value, value)
        for metric, unit, value in (
            ("smash_accuracy", "percent", 101),
            ("serve_accuracy", "percent", float("nan")),
            ("smash_accuracy", "percent", 10**1000),
            ("footwork_drill_time", "seconds", 0),
            ("endurance_drill_result", "reps", 1.5),
            ("defensive_return_success", "seconds", 10),
            ("serve_accuracy", "percent", True),
        ):
            with self.subTest(metric=metric, unit=unit), self.assertRaises(ValidationError):
                Measurement(metric, "fixed_drill", value, unit)

    def test_round_trip_keeps_repeated_measurements_timestamps_and_plain_notes(self) -> None:
        measured = Measurement("smash_accuracy", "ten_targets", 60, "percent", "2026-06-15T00:04:00+01:00")
        recorded = self.log(
            notes=NOTES, focus_areas=("attack", "footwork"), fatigue=7, soreness=1, measurements=(measured, measured)
        )
        self.assertEqual(self.list(), [recorded])
        self.assertEqual(recorded.session.measurements[0].measured_at, "2026-06-14T23:04:00+00:00")
        self.assertEqual(recorded.recorded_at, NOW.isoformat())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        report = build_report(self.list(), TODAY)
        self.assertNotIn("notes", report["measured_facts"]["recent_sessions"][0])
        self.assertNotIn(NOTES, render_markdown(report))

    def test_duplicate_payload_normalizes_offset_focus_and_measurement_order(self) -> None:
        first = Measurement("serve_accuracy", "short_serve", 60, "percent")
        second = Measurement("serve_accuracy", "short_serve", 70, "percent")
        record = self.log(
            started_at="2026-06-15T00:00:00+01:00", focus_areas=("serve", "attack"), measurements=(first, second)
        )
        with self.assertRaises(DuplicateSessionError):
            self.log(started_at="2026-06-14T23:00:00Z", focus_areas=("attack", "serve"), measurements=(second, first))
        self.assertEqual(self.list(), [record])
        later = self.log(
            started_at="2026-06-15T00:10:00+01:00", focus_areas=("attack", "serve"), measurements=(second, first)
        )
        self.assertEqual(self.list(), [later, record])

    def test_dates_and_week_boundary_use_london(self) -> None:
        self.log(started_at="2026-06-14T23:00:00Z")
        for overrides in (
            {"session_date": "2026-06-16"},
            {"started_at": "2026-06-14T22:00:00Z"},
            {"started_at": "2026-06-15T00:30:00+01:00"},
            {"started_at": "2026-06-15T00:30:00"},
            {"started_at": "2026-06-15T00:00:00+00:60"},
            {
                "measurements": (
                    Measurement("serve_accuracy", "short_serve", 60, "percent", "2026-06-15T00:15:01+01:00"),
                )
            },
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                self.log(**overrides)
        with self.assertRaises(ValueError):
            list_sessions(TODAY, date(2026, 6, 14), path=self.path)
        self.assertEqual(badminton_summary(self.settings, NOW)["as_of"], "2026-06-15")

    def test_weekly_training_load_focus_and_recent_days(self) -> None:
        self.log(focus_areas=("serve", "footwork"))
        self.log(duration_minutes=20, rpe=4, session_type="individual_practice", focus_areas=("serve",))
        self.log(session_date="2026-06-14", duration_minutes=30, rpe=2, session_type="coaching")
        self.log(session_date="2026-06-08", duration_minutes=15, rpe=8, session_type="match")
        result = build_report(self.list(), TODAY)["measured_facts"]
        self.assertEqual(
            result["current_week"],
            {
                "start": "2026-06-15",
                "through": "2026-06-15",
                "session_count": 2,
                "training_minutes": 80,
                "training_load": 380,
                "focus_distribution": {"footwork": 1, "serve": 2},
            },
        )
        self.assertEqual(result["previous_week"]["training_load"], 180)
        self.assertEqual(result["recent_frequency"]["session_count"], 3)
        self.assertEqual(result["recent_frequency"]["training_days"], 2)
        self.assertEqual(
            result["recent_frequency"]["days_without_recorded_training"],
            ["2026-06-09", "2026-06-10", "2026-06-11", "2026-06-12", "2026-06-13"],
        )

    def test_trends_compare_same_drill_and_unit_across_days(self) -> None:
        earlier = self.log(
            session_date="2026-06-10",
            measurements=(
                Measurement("smash_accuracy", "ten_targets", 80, "percent"),
                Measurement("smash_accuracy", "ten_targets", 70, "percent"),
                Measurement("footwork_drill_time", "six_corners", 30, "seconds"),
                Measurement("endurance_drill_result", "shuttles", 30, "reps"),
                Measurement("serve_accuracy", "short_serve", 70, "percent"),
            ),
        )
        later = self.log(
            now=NOW + timedelta(minutes=1),
            measurements=(
                Measurement("smash_accuracy", "ten_targets", 60, "percent"),
                Measurement("footwork_drill_time", "six_corners", 25, "seconds"),
                Measurement("endurance_drill_result", "shuttles", 30, "seconds"),
                Measurement("serve_accuracy", "long_serve", 100, "percent"),
            ),
        )
        trends = drill_trends(self.list())
        self.assertEqual(
            [(trend.metric, trend.direction) for trend in trends],
            [
                ("footwork_drill_time", "improved"),
                ("smash_accuracy", "declined"),
            ],
        )
        self.assertEqual(trends[1].change, -15)
        self.assertEqual(trends[1].first.attempt_count, 2)
        result = build_report(self.list(), TODAY)
        recommendation = result["recommendation"]
        self.assertEqual(recommendation["status"], "suggested")
        self.assertEqual(recommendation["evidence"]["first"]["session_ids"], (earlier.id,))
        self.assertEqual(recommendation["evidence"]["latest"]["session_ids"], (later.id,))
        self.assertIn(
            f"Evidence: sessions {earlier.id} (recorded {earlier.recorded_at}), "
            f"{later.id} (recorded {later.recorded_at}).",
            render_markdown(result),
        )
        goal = build_report(self.list(), TODAY, goal="footwork_drill_time")["recommendation"]
        self.assertEqual(goal["evidence"]["metric"], "footwork_drill_time")
        self.assertEqual(
            build_report(self.list(), TODAY, goal="serve_accuracy")["recommendation"]["status"], "insufficient_evidence"
        )

    def test_empty_and_stale_evidence(self) -> None:
        empty = build_report([], TODAY)
        self.assertIsNone(empty["recommendation"]["suggestion"])
        self.assertIn("Insufficient evidence", render_markdown(empty))
        self.assertNotIn("Evidence: sessions", render_markdown(empty))
        measurement = Measurement("serve_accuracy", "short_serve", 75, "percent")
        self.log(session_date="2026-05-18", measurements=(measurement,))  # one day outside the window
        self.log(measurements=(measurement, measurement))
        self.log(duration_minutes=30, measurements=(measurement,))
        summary = build_report(self.list(), TODAY)
        self.assertEqual(summary["recommendation"]["status"], "insufficient_evidence")
        self.assertEqual(summary["measured_facts"]["drill_trends"], [])

    def test_last_session_date_survives_the_trend_window(self) -> None:
        self.log(session_date="2026-05-10")
        self.log(
            session_date="2026-05-11",
            measurements=(Measurement("serve_accuracy", "short_serve", 75, "percent"),),
        )
        future = log_session(
            Session(**(BASE | {"session_date": "2026-06-20"})),
            path=self.path,
            now=datetime(2026, 6, 20, 12, tzinfo=timezone.utc),
        )
        for report in (build_report([*self.list(), future], TODAY), badminton_summary(self.settings, NOW)):
            facts = report["measured_facts"]
            frequency = facts["recent_frequency"]
            self.assertEqual(frequency["last_recorded_session_date"], "2026-05-11")
            self.assertEqual(frequency["days_since_last_session"], 35)
            self.assertEqual(frequency["session_count"], 0)
            self.assertEqual(len(frequency["days_without_recorded_training"]), 7)
            self.assertEqual(facts["recent_sessions"], [])
            self.assertIn("Last recorded session: 2026-05-11 (35 days ago).", render_markdown(report))

        empty = build_report([future], TODAY)["measured_facts"]["recent_frequency"]
        self.assertIsNone(empty["last_recorded_session_date"])
        self.assertIsNone(empty["days_since_last_session"])

    def test_read_only_adapter_missing_corrupt_and_existing(self) -> None:
        self.assertEqual(self.list(), [])
        self.assertEqual(badminton_summary(self.settings, NOW)["health"]["status"], "not_configured")
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"not a database")
        self.assertEqual(badminton_summary(self.settings, NOW)["health"]["status"], "degraded")
        self.path.unlink()
        record = self.log()
        before = self.path.read_bytes()
        self.assertEqual(badminton_summary(self.settings, NOW)["measured_facts"]["recent_sessions"][0]["id"], record.id)
        with closing(connect_read_only(self.path)) as conn, self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM sessions")
        self.assertEqual(self.path.read_bytes(), before)

    def test_non_array_focus_areas_degrades_summary(self) -> None:
        record = self.log()
        for value in ("null", "{}", '"footwork"', "1"):
            with self.subTest(value=value):
                with closing(sqlite3.connect(self.path)) as conn, conn:
                    conn.execute("UPDATE sessions SET focus_areas = ? WHERE id = ?", (value, record.id))
                with self.assertRaises(ValueError):
                    self.list()
                snapshot = badminton_summary(self.settings, NOW)
                self.assertEqual(snapshot["health"]["status"], "degraded")
                self.assertEqual(snapshot["measured_facts"]["recent_sessions"], [])

    def test_deeply_nested_stored_json_degrades_summary(self) -> None:
        record = self.log()
        depth = sys.getrecursionlimit() + 1
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE sessions SET focus_areas = ? WHERE id = ?", ("[" * depth + "]" * depth, record.id))
        client = self.client()
        self.assertEqual(client.login().status, 200)
        response = client.request("GET", SUMMARY)
        self.assertEqual(response.status, 200)
        snapshot = response.json()
        self.assertEqual(snapshot["health"]["status"], "degraded")
        self.assertEqual(snapshot["measured_facts"]["recent_sessions"], [])

    def test_symlink_rejected_by_reader_and_writer(self) -> None:
        target = self.root / "private.sqlite3"
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            self.log()
        self.assertFalse(target.exists())
        self.assertEqual(badminton_summary(self.settings, NOW)["health"]["status"], "not_configured")

    def test_api_auth_origin_csrf_and_permission(self) -> None:
        client = self.client()
        self.assertEqual(client.request("GET", SUMMARY).status, 401)
        self.assertEqual(client.request("POST", LOG, body=BASE).status, 401)
        self.assertEqual(client.login().status, 200)
        self.assertEqual(client.request("POST", LOG, body=BASE).json()["error"], "csrf_rejected")
        response = client.request("POST", LOG, body=BASE, headers={"X-CSRF-Token": client.csrf}, origin=False)
        self.assertEqual(response.json()["error"], "cross_origin_rejected")
        read = self.client(Permission.READ)
        self.assertEqual(read.login().status, 200)
        self.assertEqual(read.request("GET", SUMMARY).status, 200)
        denied = read.request("POST", LOG, body=BASE, headers={"X-CSRF-Token": read.csrf})
        self.assertEqual(denied.json()["error"], "insufficient_permission")
        self.assertFalse(self.path.exists())

    def test_api_storage_failure_does_not_expose_path_or_request(self) -> None:
        self.path.mkdir()
        client = self.client()
        self.assertEqual(client.login().status, 200)
        failure = client.request("POST", LOG, body=BASE | {"notes": NOTES}, headers={"X-CSRF-Token": client.csrf})
        self.assertEqual((failure.status, failure.json()), (503, {"error": "badminton_unavailable"}))

    def test_api_logging_results_survive_audit_failure(self) -> None:
        client = self.client()
        self.assertEqual(client.login().status, 200)
        headers = {"X-CSRF-Token": client.csrf}
        stderr = StringIO()
        with (
            patch.object(client.app.audit, "record", side_effect=sqlite3.OperationalError("database is locked")),
            redirect_stderr(stderr),
        ):
            created = client.request("POST", LOG, body=BASE, headers=headers)
            self.assertEqual(created.status, 201)
            records = self.list()
            self.assertEqual(len(records), 1)
            self.assertEqual(created.json(), {"id": records[0].id, "recorded_at": records[0].recorded_at})
            duplicate = client.request("POST", LOG, body=BASE, headers=headers)
            self.assertEqual((duplicate.status, duplicate.json()), (409, {"error": "duplicate_badminton_session"}))
            self.path.unlink()
            self.path.mkdir()
            unavailable = client.request("POST", LOG, body=BASE, headers=headers)
            self.assertEqual((unavailable.status, unavailable.json()), (503, {"error": "badminton_unavailable"}))
        self.assertEqual(stderr.getvalue().splitlines(), ["command-centre badminton_audit_error OperationalError"] * 3)

    def test_api_log_errors_audit_privacy_and_summary(self) -> None:
        client = self.client()
        self.assertEqual(client.login().status, 200)
        headers = {"X-CSRF-Token": client.csrf}
        body = BASE | {"notes": NOTES}
        malformed = client.request("POST", LOG, body=body | {"rpe": 11}, headers=headers)
        self.assertEqual((malformed.status, malformed.json()["field"]), (400, "rpe"))
        self.assertEqual(
            client.request(
                "POST", LOG, raw=b"x" * (48 * 1024 + 1), headers=headers, content_type="application/json"
            ).status,
            413,
        )
        self.assertFalse(self.path.exists())
        created = client.request("POST", LOG, body=body, headers=headers)
        self.assertEqual(created.status, 201)
        self.assertEqual(client.request("POST", LOG, body=body, headers=headers).status, 409)
        self.assertEqual(client.request("GET", SUMMARY, query="goal=unknown").status, 400)
        snapshot = client.request("GET", SUMMARY, query="goal=smash_accuracy").json()
        self.assertEqual(snapshot["measured_facts"]["recent_sessions"][0]["id"], created.json()["id"])
        self.assertEqual(snapshot["recommendation"]["goal"], "smash_accuracy")
        self.assertNotIn(NOTES, json.dumps(snapshot))
        audit = client.app.audit.recent()
        self.assertEqual(
            [event["detail"] for event in audit if event["action"] == "badminton_session"],
            [{}, {}],
        )
        self.assertEqual(self.list()[0].session.notes, NOTES)

    def test_default_and_overridden_database_path(self) -> None:
        self.assertEqual(load_settings(self.root, {}).badminton_db, self.root / "data/badminton.sqlite3")
        self.assertEqual(
            load_settings(self.root, {"COMMAND_CENTRE_BADMINTON_DB": "custom.sqlite3"}).badminton_db,
            self.root / "custom.sqlite3",
        )

    def test_database_defaults_to_persistent_audit_directory_unless_overridden(self) -> None:
        release = self.root / "releases" / "code"
        persistent = self.root / "managed-data"
        environ = {"COMMAND_CENTRE_AUDIT_DB": str(persistent / "command_centre.sqlite3")}
        self.assertEqual(load_settings(release, environ).badminton_db, persistent / "badminton.sqlite3")
        override = persistent / "custom.sqlite3"
        settings = load_settings(release, environ | {"COMMAND_CENTRE_BADMINTON_DB": str(override)})
        self.assertEqual(settings.badminton_db, override)
