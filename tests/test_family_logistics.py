import json
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from command_centre_fixtures import Client, Clock, checksum, make_app, make_settings

from command_centre.assistant import build_context
from command_centre.config import load_settings
from command_centre.security import Permission
from command_centre.sources import family_snapshot
from family.checklists import add_item, deadlines, list_items, set_status
from family.document_parser import MAX_BYTES, NoticeError, parse_notice
from family.events import DuplicateEventError, confirm_notice, create_event, list_events, update_event
from family.models import LONDON, CandidateTask, ChecklistItem, FamilyEvent
from family.reports import notify_weekly_summary, render_markdown, weekly_summary
from family.storage import connect_read_only, initialize

TODAY = date(2027, 6, 7)
NOW = datetime(2027, 6, 6, 23, 30, tzinfo=timezone.utc)


class FamilyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "family.sqlite3"

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def event(self, title="Sports day", start=TODAY, end=TODAY + timedelta(days=1), **kwargs):
        return FamilyEvent(title, "school_activity", start, end, **kwargs)

    def test_notice_dates_permissions_payment_and_preparation(self):
        path = self.write(
            "notice.md",
            "Trip on 2027-06-08; Sports day 10/06/2027. Rehearsal 15th Sept 2027.\n"
            "Pay by 4 June 2027 and return permission slip by 5 June 2027.\n"
            "Please bring trainers.\n"
            "Deadline: 6 June 2027\nInvalid: 31/02/2027\n",
        )
        notice = parse_notice(path)
        self.assertEqual(
            [event.day for event in notice.events], [date(2027, 6, 8), date(2027, 6, 10), date(2027, 9, 15)]
        )
        self.assertEqual(
            [(task.action, task.deadline) for task in notice.tasks],
            [
                ("Make payment", date(2027, 6, 4)),
                ("Handle permission requirement", date(2027, 6, 5)),
                ("Review preparation action", None),
                ("Review deadline", date(2027, 6, 6)),
            ],
        )
        self.assertEqual(notice.tasks[2].excerpt, "Please bring trainers.")
        self.assertIn("Ignored 1 invalid date(s).", notice.warnings)
        self.assertFalse(self.db.exists())

    def test_notice_html_ignores_hidden_content_and_resources(self):
        path = self.write(
            "notice.html",
            "<head><title>2000-01-01</title></head><p>Trip on <b>8 June</b> 2027</p>"
            "<script>2027-06-25</script><style>2027-06-26</style><template>2027-06-27</template>"
            "<img src='https://example.invalid/2027-06-28'><p>Pay by 5&nbsp;June 2027</p>",
        )
        notice = parse_notice(path)
        self.assertEqual([item.day for item in notice.events], [date(2027, 6, 8)])
        self.assertEqual([item.deadline for item in notice.tasks], [date(2027, 6, 5)])

    def test_notice_html_body_closes_an_unclosed_head(self):
        path = self.write(
            "notice.html",
            "<html><head><title>2000-01-01</title>"
            "<body><p>Trip on 8 June 2027</p><p>Pay by 5 June 2027</p>"
            "<script>2027-06-25</script></body></html>",
        )
        notice = parse_notice(path)
        self.assertEqual([item.day for item in notice.events], [date(2027, 6, 8)])
        self.assertEqual([item.deadline for item in notice.tasks], [date(2027, 6, 5)])
        self.assertEqual(notice.warnings, ())

    def test_notice_rejects_unsupported_malformed_oversized_and_symlinked_files(self):
        real = self.write("real.txt", "2027-06-08")
        link = self.root / "link.txt"
        link.symlink_to(real)
        binary = self.root / "binary.txt"
        binary.write_bytes(b"\xff")
        for path in (
            link,
            binary,
            self.write("control.txt", "\0"),
            self.write("unsupported.pdf", ""),
            self.write("big.txt", " " * (MAX_BYTES + 1)),
            self.root / "missing.txt",
        ):
            with self.subTest(path=path.name), self.assertRaises(NoticeError):
                parse_notice(path)
        empty = parse_notice(self.write("empty.txt", ""))
        self.assertEqual((empty.events, empty.tasks), ((), ()))
        self.assertTrue(empty.warnings)

    def test_confirmation_saves_only_selected_and_is_atomic(self):
        path = self.write("notice.txt", "2027-06-08; 2027-06-10\nPay by 5 June 2027\nBring trainers")
        notice = parse_notice(path)
        choice = dict(title="School activity", database=self.db)
        for flag in (False, 1):
            with self.assertRaises(PermissionError):
                confirm_notice(notice.events[0], tasks=notice.tasks, confirmed=flag, **choice)
        self.assertFalse(self.db.exists())
        with self.assertRaises(ValueError):
            confirm_notice(
                notice.events[0], tasks=[notice.tasks[0], CandidateTask("", TODAY, 0)], confirmed=True, **choice
            )
        self.assertEqual(list_events(database=self.db), [])
        self.assertEqual(list_items(database=self.db), [])
        reviewed_task = replace(notice.tasks[1], action="Pack trainers")
        event_id = confirm_notice(notice.events[1], tasks=[reviewed_task], confirmed=True, **choice)
        self.assertEqual([event.starts_at for event in list_events(database=self.db)], [date(2027, 6, 10)])
        (item,) = list_items(database=self.db)
        self.assertEqual((item.title, item.event_id), ("Pack trainers", event_id))
        set_status(item.id, "done", database=self.db)
        self.assertEqual(confirm_notice(notice.events[1], tasks=[reviewed_task], confirmed=True, **choice), event_id)
        self.assertEqual(list_items(database=self.db), [replace(item, status="done")])
        self.assertNotIn(b"Bring trainers", self.db.read_bytes())

    def test_event_deduplication_update_and_filters(self):
        event = self.event(family_member="A", source_ref="local:01", notes="Pack spare kit")
        event_id = create_event(event, database=self.db)
        self.assertEqual(
            create_event(replace(event, title="  SPORTS  day ", notes="changed"), database=self.db), event_id
        )
        other = create_event(replace(event, family_member="B"), database=self.db)
        self.assertNotEqual(other, event_id)
        found = list_events(
            start=TODAY, end=TODAY + timedelta(days=1), category=event.category, family_member="A", database=self.db
        )
        self.assertEqual(found, [replace(event, id=event_id)])
        self.assertEqual(list_events(start=event.ends_at, database=self.db), [])
        with self.assertRaises(DuplicateEventError):
            update_event(other, event, database=self.db)
        with self.assertRaises(LookupError):
            update_event(99, event, database=self.db)
        update_event(event_id, replace(event, category="sport_club"), database=self.db)
        self.assertEqual(list_events(category="sport_club", database=self.db)[0].id, event_id)

    def test_family_member_filter_trims_alias_and_preserves_unassigned(self):
        assigned = create_event(self.event(family_member=" A "), database=self.db)
        unassigned = create_event(self.event(), database=self.db)
        self.assertEqual([event.id for event in list_events(family_member=" A ", database=self.db)], [assigned])
        for alias in ("", " "):
            with self.subTest(alias=alias):
                self.assertEqual(
                    [event.id for event in list_events(family_member=alias, database=self.db)], [unassigned]
                )
        self.assertEqual([event.id for event in list_events(database=self.db)], [assigned, unassigned])

    def test_equivalent_instants_and_invalid_boundaries(self):
        start = datetime(2027, 6, 7, 12, tzinfo=LONDON)
        end = start + timedelta(hours=1)
        event = self.event(start=start, end=end)
        event_id = create_event(event, database=self.db)
        self.assertEqual(
            create_event(
                replace(event, starts_at=start.astimezone(timezone.utc), ends_at=end.astimezone(timezone.utc)),
                database=self.db,
            ),
            event_id,
        )
        for invalid in (
            replace(event, starts_at=start.replace(tzinfo=None)),
            replace(event, ends_at=start),
            replace(event, ends_at=TODAY),
            replace(event, category="unknown"),
        ):
            with self.subTest(event=invalid), self.assertRaises(ValueError):
                create_event(invalid, database=self.db)

    def test_checklists_deadlines_status_and_integrity(self):
        event_id = create_event(self.event(), database=self.db)
        end = TODAY + timedelta(days=7)
        for title, day in (
            ("Late", TODAY - timedelta(days=1)),
            ("Today", TODAY),
            ("Last day", end - timedelta(days=1)),
            ("Future", end),
            ("Undated", None),
            ("Finished", TODAY),
        ):
            item_id = add_item(ChecklistItem(event_id, title, day), database=self.db)
        set_status(item_id, "done", database=self.db)
        pending = list_items(event_id=event_id, outstanding_only=True, database=self.db)
        self.assertEqual([item.title for item in pending], ["Late", "Today", "Last day", "Future", "Undated"])
        all_items = list_items(database=self.db)
        overdue, approaching = deadlines(all_items, TODAY, end)
        self.assertEqual([item.title for item in overdue], ["Late"])
        self.assertEqual([item.title for item in approaching], ["Today", "Last day"])
        with self.assertRaises(LookupError):
            add_item(ChecklistItem(99, "Invalid parent"), database=self.db)
        with self.assertRaises(LookupError):
            set_status(99, "done", database=self.db)
        with self.assertRaises(ValueError):
            set_status(item_id, "invalid", database=self.db)
        set_status(item_id, "pending", database=self.db)
        self.assertEqual(len(list_items(outstanding_only=True, database=self.db)), 6)

    def test_storage_works_in_read_only_mode_and_rejects_symlinks(self):
        initialize(self.db)
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        with closing(connect_read_only(self.db)) as conn, self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM family_events")
        link = self.root / "link.sqlite3"
        link.symlink_to(self.db)
        with self.assertRaises(OSError):
            connect_read_only(link)
        with self.assertRaises(OSError):
            initialize(link)
        sidecar = self.db.with_name("family.sqlite3-journal")
        sidecar.symlink_to(self.root / "missing")
        with self.assertRaises(OSError):
            connect_read_only(self.db)

    def test_report_calendar_clashes_and_read_only_notion_deadlines(self):
        morning = datetime(2027, 6, 7, 10, tzinfo=LONDON)
        base = create_event(
            self.event("Sports day", morning, morning + timedelta(hours=2), source_ref="self"), database=self.db
        )
        create_event(
            self.event("Appointment", morning + timedelta(hours=1), morning + timedelta(hours=3)), database=self.db
        )
        create_event(self.event("Travel", TODAY + timedelta(days=1), TODAY + timedelta(days=2)), database=self.db)
        add_item(ChecklistItem(base, "Pack kit", TODAY), database=self.db)
        calendar = [
            dict(id="self", title="Same sports day", start="2027-06-07T10:00+01:00", end="2027-06-07T12:00+01:00"),
            dict(
                id="one",
                title="Calendar booking",
                start="2027-06-07T08:30Z",
                end="2027-06-07T09:30Z",
                url="https://example.invalid/booking",
            ),
            dict(title="Adjacent", start="2027-06-07T13:00+01:00", end="2027-06-07T14:00+01:00"),
            dict(title="All-day calendar trip", start="2027-06-08"),
            dict(title="Inverted", start="2027-06-07T11:30+01:00", end="2027-06-07T11:00+01:00"),
            dict(title="Unknown end", start="2027-06-07T11:30+01:00"),
        ]
        snapshot = self.write(
            "connector.json",
            json.dumps(
                {
                    "events": [*calendar, calendar[1]],
                    "tasks": [
                        {"title": "<img src=external>", "due": "2027-06-06T23:30:00Z", "priority": "high"},
                        {"title": "Later work", "due": "2027-06-15"},
                    ],
                }
            ),
        )
        before = checksum(snapshot), checksum(self.db)
        report = weekly_summary(database=self.db, snapshot_path=snapshot, today=TODAY)
        self.assertEqual(report.source_warnings, ())
        self.assertEqual(
            [(item.event_title, item.other_title, item.other_source) for item in report.clashes],
            [
                ("Sports day", "Calendar booking", "calendar"),
                ("Sports day", "Appointment", "family"),
                ("Travel", "All-day calendar trip", "calendar"),
            ],
        )
        self.assertEqual(report.clashes[0].other_ref, "https://example.invalid/booking")
        self.assertEqual([item.title for item in report.approaching], ["Pack kit"])
        self.assertEqual({entry.source for entry in report.suggestions}, {"family", "calendar", "notion"})
        body = render_markdown(report)
        for section in (
            "Upcoming commitments",
            "Outstanding preparation",
            "Approaching deadlines",
            "Calendar conflicts",
            "Suggested next actions (not commitments)",
        ):
            self.assertIn(f"## {section}", body)
        self.assertIn("2027-06-07T10:00+01:00", body)
        self.assertIn("&lt;img src=external&gt;", body)
        self.assertNotIn("<img", body)
        self.assertNotIn("Later work", body)
        self.assertEqual((checksum(snapshot), checksum(self.db)), before)

    def test_missing_or_invalid_sources_and_empty_initialised_database(self):
        self.assertEqual(list_events(database=self.db), [])
        self.assertEqual(list_items(database=self.db), [])
        absent = weekly_summary(database=self.db, today=TODAY)
        self.assertEqual(absent.commitments, ())
        self.assertEqual(len(absent.source_warnings), 2)
        self.assertFalse(self.db.exists())
        self.assertIn("None detected from available data.", render_markdown(absent))
        initialize(self.db)
        empty = self.write("empty.json", '{"events":[],"tasks":[]}')
        self.assertEqual(weekly_summary(database=self.db, snapshot_path=empty, today=TODAY).source_warnings, ())
        create_event(self.event(), database=self.db)
        for path in (
            self.root / "missing.json",
            self.write("malformed.json", "{"),
            self.write("partial.json", '{"errors":["Untrusted diagnostic"], "tasks":42}'),
        ):
            with self.subTest(path=path.name):
                partial = weekly_summary(database=self.db, snapshot_path=path, today=TODAY)
                self.assertEqual(len(partial.commitments), 1)
                self.assertEqual(len(partial.source_warnings), 1)
                self.assertNotIn("Untrusted diagnostic", render_markdown(partial))

    def test_notification_requires_approval_and_only_stores_metadata(self):
        create_event(self.event("Private fixture title"), database=self.db)
        summary = weekly_summary(database=self.db, today=TODAY)
        inbox = self.root / "notifications.sqlite3"
        env = {"COMMAND_CENTRE_NOTIFICATIONS_DB": str(inbox)}
        with self.assertRaises(PermissionError):
            notify_weekly_summary(summary, env=env, now=NOW)
        self.assertFalse(inbox.exists())
        sent = notify_weekly_summary(summary, approved=True, env=env, now=NOW)
        self.assertIsNotNone(sent)
        self.assertEqual(notify_weekly_summary(summary, approved=True, env=env, now=NOW), sent)
        with closing(sqlite3.connect(inbox)) as conn:
            self.assertEqual(
                conn.execute("SELECT source, title, link, delivery FROM notifications").fetchall(),
                [("family", "Family summary ready for 2027-06-07", None, "none")],
            )

    def test_command_centre_adapter_auth_privacy_and_read_only(self):
        self.assertEqual(load_settings(self.root, {}).family_db, self.root / "data" / "family.sqlite3")
        self.assertEqual(load_settings(self.root, {"COMMAND_CENTRE_FAMILY_DB": str(self.db)}).family_db, self.db)
        settings = make_settings(self.root, family_db=self.db, permission_ceiling=Permission.READ)
        client = Client(make_app(settings, clock=Clock(NOW.timestamp())))
        self.assertEqual(client.request("GET", "/api/v1/family").status, 401)
        self.assertEqual(family_snapshot(settings, NOW)["state"], "not_configured")
        self.assertFalse(self.db.exists())
        self.assertEqual(client.login().status, 200)
        empty = client.request("GET", "/api/v1/family").json()
        self.assertEqual((empty["state"], empty["commitments"]), ("not_configured", []))
        self.db.write_text("not a database", encoding="utf-8")
        broken = client.request("GET", "/api/v1/family").json()
        self.assertEqual((broken["state"], broken["health"]["status"]), ("unavailable", "failed"))
        self.db.unlink()
        event_id = create_event(
            self.event(notes="Internal note", family_member="Local alias", source_ref="Local ref"), database=self.db
        )
        add_item(ChecklistItem(event_id, "Pack kit", TODAY), database=self.db)
        add_item(ChecklistItem(event_id, "Done", TODAY, "done"), database=self.db)
        before = checksum(self.db)
        response = client.request("GET", "/api/v1/family")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.header("Cache-Control"), "no-store")
        record = response.json()
        self.assertEqual(record["start"], "2027-06-07")
        self.assertEqual(record["health"]["status"], "operational")
        self.assertEqual([event["id"] for event in record["commitments"]], [event_id])
        self.assertEqual([item["title"] for item in record["outstanding"]], ["Pack kit"])
        self.assertNotIn(b"Internal note", response.body)
        self.assertNotIn(b"Local alias", response.body)
        self.assertNotIn(b"Local ref", response.body)
        dashboard_health = client.request("GET", "/api/v1/integrations").json()["integrations"]
        self.assertIn("family", {item["id"] for item in dashboard_health})
        context = build_context(
            now=NOW,
            data={"integrations": dashboard_health, "energy": {}, "briefing": {}, "automations": []},
            instagram={},
            agents=[],
        )
        self.assertNotIn("Family Logistics", context)
        self.assertIn("Calendar (connector snapshot)", context)
        self.assertNotEqual(client.request("POST", "/api/v1/family", body={}).status, 200)
        self.assertEqual(checksum(self.db), before)

    def test_command_centre_checklist_names_commitments_even_outside_the_week(self):
        upcoming = create_event(self.event("Fixture sports day"), database=self.db)
        later = create_event(
            self.event("Fixture camping trip", TODAY + timedelta(days=14), TODAY + timedelta(days=15)),
            database=self.db,
        )
        for event_id in (upcoming, later):
            add_item(ChecklistItem(event_id, "Pack kit", TODAY), database=self.db)
        settings = make_settings(self.root, family_db=self.db, permission_ceiling=Permission.READ)
        snapshot = family_snapshot(settings, NOW)
        self.assertEqual([event["id"] for event in snapshot["commitments"]], [upcoming])
        self.assertEqual(
            [(item["title"], item["deadline"], item["event_title"]) for item in snapshot["outstanding"]],
            [
                ("Pack kit", TODAY.isoformat(), "Fixture sports day"),
                ("Pack kit", TODAY.isoformat(), "Fixture camping trip"),
            ],
        )
