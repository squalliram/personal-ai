import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from command_centre_fixtures import HOST, Client, Clock, make_settings

from command_centre.app import CommandCentreApp
from command_centre.career import COMPENSATION, database_path
from command_centre.security import Permission

BASE = "/api/v1/career"
URL = "https://jobs.example/role"


def role(**values):
    return {"employer": "Example Employer", "title": "Example role", "url": URL, **values}


def edition(week, first=None):
    return {
        "week": week,
        "top_watch": {"development": "Example shift", "why": "Example evidence", "action": "Example action"},
        "snapshot": ["One", "Two", "Three"],
        "opportunities": [first or role(), *(role(url=f"{URL}/{i}") for i in range(1, 5))],
        "market_signals": ["Example market signal"],
        "skills": [{"name": "Example skill", "portfolio_task": "Write an example test"}],
    }


class CareerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "checkout"
        self.root.mkdir()
        self.path = Path(temp.name) / "private" / "career.sqlite3"
        self.clock = Clock(1_799_052_000)
        self.settings = make_settings(self.root, career_db=self.path)
        self.client = self.new_client()

    def new_client(self, settings=None, *, login=True):
        client = Client(
            CommandCentreApp(settings or self.settings, allowed_hosts=(HOST,), clock=self.clock, monotonic=self.clock)
        )
        if login:
            self.assertEqual(client.login().status, 200)
        return client

    def write(self, action, body, expected=200):
        response = self.client.request(
            "POST", f"{BASE}/{action}", body=body, headers={"X-CSRF-Token": self.client.csrf}
        )
        self.assertEqual(response.status, expected, response.body)
        return response.json()

    def read(self):
        response = self.client.request("GET", BASE)
        self.assertEqual(response.status, 200, response.body)
        self.assertEqual(response.header("Cache-Control"), "no-store")
        return response.json()

    def test_private_storage_and_permission_boundaries(self):
        anonymous = self.new_client(login=False)
        self.assertEqual(anonymous.request("GET", BASE).status, 401)
        self.assertEqual(anonymous.request("GET", "/career.sqlite3").status, 404)
        self.assertEqual(self.read()["opportunities"], [])
        self.assertEqual(len(self.read()["shelf"]), 9)
        self.assertFalse(self.path.exists())
        reader = self.new_client(make_settings(self.root, career_db=self.path, permission_ceiling=Permission.READ))
        self.assertEqual(reader.request("GET", BASE).status, 200)
        self.assertEqual(reader.request("POST", f"{BASE}/opportunities", body=[role()]).status, 403)
        self.assertEqual(self.client.request("POST", f"{BASE}/opportunities", body=[role()]).status, 403)
        self.assertFalse(self.path.exists())
        self.write("opportunities", [role(title="Synthetic private career datum")])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.path.is_relative_to(self.root))
        self.assertFalse(database_path(self.root, self.settings.audit_db, None).is_relative_to(self.root))
        with closing(sqlite3.connect(self.settings.audit_db)) as conn:
            self.assertNotIn("Synthetic private career datum", "\n".join(conn.iterdump()))
        on_checkout = self.new_client(make_settings(self.root, career_db=self.root / "career.sqlite3"))
        self.assertEqual(on_checkout.request("GET", BASE).status, 503)
        self.assertFalse((self.root / "career.sqlite3").exists())
        self.path.chmod(0o644)
        self.assertEqual(self.client.request("GET", BASE).status, 503)

    def test_offline_session_handle_is_stable_until_sign_in_again(self):
        session_url = "/api/v1/session"
        session = self.client.request("GET", session_url).json()
        handle = session["session_id"]
        self.assertEqual(self.read()["session_id"], handle)
        self.assertNotEqual(handle, session["csrf_token"])
        self.assertEqual(self.client.login().status, 200)
        self.assertNotEqual(self.read()["session_id"], handle)

    def test_interrupted_schema_initialization_is_empty_and_a_later_write_recovers(self):
        with patch("command_centre.career.SCHEMA", "CREATE TABLE interrupted (id INTEGER); INVALID;"):
            self.write("opportunities", [role()], 503)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.read()["opportunities"], [])
        self.assertEqual(len(self.read()["shelf"]), 9)
        self.write("opportunities", [role()])
        self.assertEqual(len(self.read()["opportunities"]), 1)

    def test_saved_record_reports_an_audit_failure_without_exposing_data(self):
        with patch.object(self.client.app.audit, "record", side_effect=OSError("private details")):
            response = self.write("opportunities", [role()])
        self.assertEqual(response, {"saved": True, "audit_recorded": False})
        self.assertEqual(len(self.read()["opportunities"]), 1)

    def test_dedupe_requisition_then_canonical_employer_url_and_status_history(self):
        self.write("opportunities", [role(url=URL + "/?utm_source=sample&job=1#section")])
        self.write("opportunities", [role(url=URL + "?job=1", requisition_id="REQ-1", vacancy="listing_live")])
        final = role(
            url=URL + "-new",
            requisition_id="REQ-1",
            employer="EXAMPLE EMPLOYER",
            vacancy="verified_open",
            last_verified_at="2027-01-04T09:30:00+00:00",
            role_type="engineering_fde",
            compensation={"base": "100–120", "currency": "GBP"},
        )
        self.write("opportunities", [final])
        self.write("opportunities", [final])
        self.write("opportunities", [{key: value for key, value in final.items() if key != "requisition_id"}])
        [current] = self.read()["opportunities"]
        self.assertEqual(current["requisition_id"], "REQ-1")
        self.assertEqual(current["url"], URL + "-new")
        self.assertEqual(current["role_type"], "engineering_fde")
        self.assertEqual(current["compensation"], {key: final["compensation"].get(key) for key in COMPENSATION})
        self.assertIsNone(current["work_eligibility"])
        self.assertEqual(
            [row["status"] for row in current["status_history"]], ["verified_open", "listing_live", "unknown"]
        )
        self.assertEqual(current["status_history"][0]["verified_at"], "2027-01-04T09:30:00+00:00")
        self.write("opportunities", [role(url=URL + "-new", requisition_id="OTHER")], 409)
        self.assertEqual(self.read()["opportunities"], [current])
        self.write("opportunities", [{**final, "url": URL + "?job=1", "requisition_id": None}])
        [same] = self.read()["opportunities"]
        self.assertEqual(same["id"], current["id"])
        self.assertEqual(same["status_history"], current["status_history"])
        self.write("opportunities", [role(vacancy="verified_open")], 400)

    def test_verification_timestamps_accept_utc_suffix_and_short_fraction(self):
        for value, normalized in (
            ("2027-01-04T09:30:00Z", "2027-01-04T09:30:00+00:00"),
            ("2027-01-04T10:30:00.1+01:00", "2027-01-04T09:30:00.100000+00:00"),
        ):
            with self.subTest(value=value):
                self.write("opportunities", [role(vacancy="verified_open", last_verified_at=value)])
                self.assertEqual(self.read()["opportunities"][0]["last_verified_at"], normalized)

    def test_archive_is_atomic_chronological_and_independent_of_the_live_pipeline(self):
        first = edition("2027-01-04")
        self.write("briefings", first)
        second = edition("2027-01-11", role(vacancy="closed_stale"))
        self.write("briefings", second)
        self.write("briefings", first)
        view = self.read()
        self.assertEqual([row["week"] for row in view["briefings"]], ["2027-01-11", "2027-01-04"])
        self.assertEqual([row["opportunities"][0]["vacancy"] for row in view["briefings"]], ["closed_stale", "unknown"])
        tracked = next(record for record in view["opportunities"] if record["url"] == URL)
        self.assertEqual(tracked["vacancy"], "closed_stale")
        invalid = edition("2027-01-18")
        invalid["opportunities"][-1] = role(vacancy="verified_open", last_verified_at="2027-01-18T09:00:00Z")
        self.write("briefings", invalid, 409)
        invalid["market_signals"] = ["A", "B", "C", "D"]
        self.write("briefings", invalid, 400)
        self.assertEqual(self.read()["briefings"], view["briefings"])
        self.assertEqual(self.read()["opportunities"], view["opportunities"])

    def test_editing_an_earlier_edition_does_not_reopen_a_live_opportunity(self):
        first = edition("2027-01-04", role(vacancy="verified_open", last_verified_at="2027-01-04T09:00:00+00:00"))
        self.write("briefings", first)
        self.write("briefings", edition("2027-01-11", role(vacancy="closed_stale")))
        live = self.read()["opportunities"]
        first["top_watch"]["development"] = "Corrected headline"
        self.write("briefings", first)
        first["opportunities"][0]["title"] = "Corrected archive title"
        self.write("briefings", first)
        view = self.read()
        self.assertEqual(view["opportunities"], live)
        self.assertEqual(view["briefings"][1]["top_watch"]["development"], "Corrected headline")
        self.assertEqual(view["briefings"][1]["opportunities"][0]["title"], "Corrected archive title")
        self.assertEqual(view["briefings"][1]["opportunities"][0]["vacancy"], "verified_open")

    def test_retrying_a_replaced_briefing_preserves_the_latest_correction(self):
        original = edition("2027-01-04")
        self.write("briefings", original)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DROP TABLE IF EXISTS briefing_intake_history")
        self.assertEqual(self.read()["briefings"][0]["top_watch"], original["top_watch"])
        correction = {**original, "top_watch": {**original["top_watch"], "development": "Correction"}}
        self.write("briefings", correction)
        latest = {**original, "top_watch": {**original["top_watch"], "development": "Latest correction"}}
        self.write("briefings", latest)
        expected = self.read()
        self.write("briefings", original)
        self.write("briefings", correction)
        actual = self.read()
        self.assertEqual(actual["briefings"], expected["briefings"])
        self.assertEqual(actual["briefings"][0]["top_watch"], latest["top_watch"])
        self.assertEqual(actual["opportunities"], expected["opportunities"])

    def test_reading_bookmarks_to_different_sections_keep_separate_progress(self):
        resource = {"title": "Example guide", "relevance": "Example practice", "related": "Testing"}
        self.write("shelf", {**resource, "url": URL + "#first"})
        self.write("shelf", {**resource, "url": URL + "#second"})
        self.write("shelf-status", {"url": URL + "?utm_source=sample#first", "status": "done"})
        self.assertEqual(
            {item["url"]: item["status"] for item in self.read()["shelf"] if item["url"].startswith(URL)},
            {URL + "#first": "done", URL + "#second": "to_read"},
        )

    def test_reading_bookmarks_treat_encoded_and_unencoded_anchors_as_one(self):
        resource = {"title": "Example guide", "relevance": "Example practice", "related": "Testing"}
        self.write("shelf", {**resource, "url": URL + "#café"})
        self.write("shelf-status", {"url": URL + "#caf%C3%A9", "status": "done"})
        self.write("shelf", {**resource, "url": URL + "#caf%c3%a9"})
        [bookmark] = [item for item in self.read()["shelf"] if item["url"].startswith(URL)]
        self.assertEqual(bookmark["status"], "done")

    def test_reading_progress_and_explicit_proposal_approval_do_not_trigger_external_work(self):
        resource = {
            "title": "Example guide",
            "url": URL,
            "relevance": "Example practice",
            "related": "Testing",
            "summary": "Example summary",
        }
        self.write("shelf", resource)
        self.write("shelf-status", {"url": URL + "?utm_campaign=shelf", "status": "in_progress"})
        self.write("shelf-status", {"url": URL, "status": "done"})
        self.write("shelf", resource)
        self.assertEqual(self.read()["shelf"][-1], {**resource, "status": "done"})
        self.write("shelf", {**resource, "url": "javascript:alert(1)"}, 400)
        self.write("portfolio", {"task": "api", "status": "in_progress"})
        self.assertEqual(self.read()["portfolio"][0]["status"], "in_progress")
        proposal = {
            "problem": "Example unmet requirement",
            "value": "Example outcome",
            "scope": "Example scope",
            "acceptance_criteria": "Example criterion",
            "dependencies": "None",
            "effort": "One day",
            "evidence_links": [URL],
            "tests": "Example test",
        }
        self.write("proposals", {**proposal, "approved_at": "2027-01-01"}, 400)
        self.write("proposals", proposal)
        self.write("proposals", proposal)
        [draft] = self.read()["proposals"]
        self.assertIsNone(draft["approved_at"])
        approval = {"id": draft["id"], "revision": draft["revision"]}
        self.write("proposal-approval", approval)
        [approved] = self.read()["proposals"]
        self.assertIsNotNone(approved["approved_at"])
        self.assertNotIn("ready", approved)
        self.clock.now += 1
        self.write("proposal-approval", approval)
        self.assertEqual(self.read()["proposals"], [approved])
        self.path.unlink()
        self.write("proposals", {**proposal, "problem": "Replacement proposal"})
        [replacement] = self.read()["proposals"]
        self.assertEqual(replacement["id"], draft["id"])
        self.write("proposal-approval", approval, 409)
        self.assertIsNone(self.read()["proposals"][0]["approved_at"])
