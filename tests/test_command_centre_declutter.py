import io
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from command_centre_fixtures import Client, Clock, make_app, make_settings
from test_declutter import FIELDS, photo

from command_centre.audit import AuditLog
from command_centre.config import load_settings
from command_centre.security import Permission

PATH = "/api/v1/declutter"


class DeclutterFrontendTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for Declutter frontend regressions")
    def test_declutter_frontend(self):
        script = Path(__file__).with_name("declutter.test.js")
        result = subprocess.run(["node", "--test", str(script)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


TOKEN = "ab" * 32


class DeclutterShortcutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = self.make(declutter_shortcut_token=TOKEN)
        self.ai = Mock()
        self.ai.chat_json.return_value = FIELDS
        patcher = patch("command_centre.declutter.vision_client", return_value=self.ai)
        self.vision = patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, **settings):
        return Client(make_app(make_settings(self.root, **settings), clock=Clock(1_795_000_000)))

    def send(self, client=None, *, token=TOKEN, image=None, note="Toe scuff"):
        raw = (
            b'--f\r\nContent-Disposition: form-data; name="photo"; filename="a.jpg"\r\n\r\n'
            + (photo() if image is None else image)
            + b'\r\n--f\r\nContent-Disposition: form-data; name="note"\r\n\r\n'
            + note.encode()
            + b"\r\n--f--\r\n"
        )
        return (client or self.client).request(
            "POST",
            PATH + "/shortcut",
            raw=raw,
            content_type="multipart/form-data; boundary=f",
            headers={"Authorization": f"Bearer {token}"},
            origin=False,
        )

    def test_returns_both_packs_without_storing(self):
        response = self.send()
        self.assertEqual(response.status, 200)
        result = response.json()
        self.assertEqual(result["price"], "22.00")
        vinted, facebook = result["text"].split("FACEBOOK MARKETPLACE")
        self.assertIn("Blue trainers\nEstimated price: £22.00\n", vinted)
        self.assertIn("Postage: Evri, InPost or Royal Mail. No Yodel.", vinted)
        self.assertNotIn("Collection only", vinted)
        self.assertIn("Blue trainers\nEstimated price: £22.00\n", facebook)
        self.assertIn("Collection only.", facebook)
        self.assertNotIn("Postage", facebook)
        self.assertFalse((self.root / "declutter.sqlite3").exists())
        self.assertFalse((self.root / "declutter-media").exists())
        sent = self.ai.chat_json.call_args
        self.assertIn("Toe scuff", sent.args[1])
        self.assertNotIn(b"Private original metadata", sent.kwargs["images"][0])

    def test_missing_price_is_stated(self):
        self.ai.chat_json.return_value = {**FIELDS, "listing_price": "", "minimum_price": ""}
        result = self.send().json()
        self.assertEqual(result["price"], "")
        self.assertEqual(result["text"].count("Price: add your own"), 2)
        self.assertNotIn("£", result["text"])

    def test_refuses_bad_token_unconfigured_bad_photo_and_no_vision(self):
        self.assertEqual(self.send(token="cd" * 32).status, 401)
        self.assertEqual(self.send(token="").status, 401)
        self.assertEqual(self.send(self.make(), token="").json(), {"error": "not_configured"})
        self.ai.chat_json.assert_not_called()
        self.assertEqual(self.send(image=b"nope").json(), {"error": "unsupported_photo"})
        self.ai.chat_json.return_value = {}
        self.assertEqual(self.send().json(), {"error": "vision_unavailable"})
        self.vision.return_value = None
        response = self.send()
        self.assertEqual((response.status, response.json()), (503, {"error": "vision_not_configured"}))

    def test_token_setting_must_be_64_hex_and_is_hidden(self):
        for value, expected in ((TOKEN, TOKEN), ("short", None), ("", None)):
            settings = load_settings(self.root, {"COMMAND_CENTRE_DECLUTTER_SHORTCUT_TOKEN": value})
            self.assertEqual(settings.declutter_shortcut_token, expected)
        self.assertNotIn(TOKEN, repr(make_settings(self.root, declutter_shortcut_token=TOKEN)))

    def audited(self):
        with sqlite3.connect(self.root / "audit.sqlite3") as conn:
            return conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='declutter_shortcut'").fetchone()[0]

    def test_bad_tokens_are_bounded_and_do_not_spend_the_owner_budget(self):
        statuses = [self.send(token="bad").status for _ in range(25)]
        self.assertEqual(statuses, [401] * 10 + [429] * 15)
        self.assertEqual(self.audited(), 10)
        self.assertEqual(self.send().status, 200)

    def test_budget_is_shared_across_addresses(self):
        app = self.client.app
        other = Client(lambda environ, start: app({**environ, "REMOTE_ADDR": "203.0.113.9"}, start))
        for _ in range(20):
            self.assertEqual(self.send().status, 200)
        self.assertEqual(self.send(other).status, 429)
        self.assertEqual(self.ai.chat_json.call_count, 20)
        self.assertEqual(self.audited(), 20)

    def test_audit_failure_still_returns_the_listing(self):
        failure = sqlite3.OperationalError("database is locked")
        with patch.object(AuditLog, "record", side_effect=failure), patch("sys.stderr"):
            self.assertEqual(self.send().status, 200)

    def test_unconfigured_route_writes_no_audit_rows(self):
        client = self.make()
        for _ in range(3):
            self.assertEqual(self.send(client).status, 503)
        self.assertEqual(self.audited(), 0)


class DeclutterAPITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = make_settings(self.root, notifications_db=self.root / "notifications.sqlite3")
        self.client = Client(make_app(self.settings))
        self.client.login()

    def post(self, action, ident, **fields):
        return self.client.request(
            "POST", f"{PATH}/{action}", body={"id": ident, **fields}, headers={"X-CSRF-Token": self.client.csrf}
        )

    def intake(self, client=None, *, csrf=True, main=None):
        client = client or self.client
        raw = (
            b'--fixture\r\nContent-Disposition: form-data; name="main"; filename="camera.jpg"\r\n'
            b"Content-Type: image/jpeg\r\n\r\n" + (photo() if main is None else main) + b"\r\n--fixture--\r\n"
        )
        return client.request(
            "POST",
            PATH + "/intake",
            raw=raw,
            content_type="multipart/form-data; boundary=fixture",
            headers={"X-CSRF-Token": client.csrf} if csrf else {},
        )

    def test_settings_auth_csrf_and_private_photo(self):
        config = load_settings(self.root, {"COMMAND_CENTRE_AUDIT_DB": "private/audit.sqlite3"})
        self.assertEqual(config.declutter_db, self.root / "private/declutter.sqlite3")
        self.assertEqual(config.declutter_media, self.root / "private/declutter-media")
        config = load_settings(
            self.root, {"COMMAND_CENTRE_DECLUTTER_DB": "other/db", "COMMAND_CENTRE_DECLUTTER_MEDIA": "other/photos"}
        )
        self.assertEqual(
            (config.declutter_db, config.declutter_media), (self.root / "other/db", self.root / "other/photos")
        )
        anon = Client(self.client.app)
        self.assertEqual(anon.request("GET", PATH).status, 401)
        self.assertEqual(self.client.request("GET", PATH).json(), {"items": []})
        self.assertEqual(self.intake(csrf=False).status, 403)
        reader = Client(make_app(make_settings(self.root, permission_ceiling=Permission.READ)))
        reader.login()
        self.assertEqual(self.intake(reader).status, 403)
        self.assertEqual(self.intake(main=b"").json(), {"error": "unsupported_photo"})
        created = self.intake()
        self.assertEqual(created.status, 201)
        item = created.json()["item"]
        self.assertEqual(item["vision"], "not_configured")
        self.assertEqual(item["photos"], 1)
        query = f"id={item['id']}&n=0&variant=raw"
        self.assertEqual(anon.request("GET", PATH + "/photo", query=query).status, 401)
        raw = reader.request("GET", PATH + "/photo", query=query)
        self.assertEqual(raw.body, photo())
        self.assertEqual(raw.header("Cache-Control"), "no-store")
        bad = reader.request("GET", PATH + "/photo", query="id=../../audit&n=0&variant=raw")
        self.assertEqual(bad.status, 400)

    def listed_item(self, *platforms):
        ident = self.intake().json()["item"]["id"]
        saved = self.post("save", ident, revision=0, draft=FIELDS)
        self.assertEqual(saved.status, 200)
        approved = self.post("approve", ident, revision=saved.json()["item"]["revision"])
        self.assertEqual(approved.status, 200)
        for platform in platforms:
            self.assertEqual(self.post("listed", ident, platform=platform).status, 200)
        return ident

    def test_vinted_sale_creates_one_task_and_reminder_then_can_be_fulfilled(self):
        ident = self.listed_item("vinted", "facebook")
        fields = {"platform": "vinted", "sold_price": "18.25", "due_date": "2027-01-15"}
        self.assertEqual(
            self.post("sold", ident, method="Yodel", **fields).json(), {"error": "invalid_fulfilment_method"}
        )
        self.assertEqual(self.post("sold", ident, method="Evri", **{**fields, "due_date": "2027-02-30"}).status, 400)
        sold = self.post("sold", ident, method="InPost", **fields).json()
        self.assertTrue(sold["reminder_stored"])
        task = sold["item"]["fulfilment"]
        self.assertEqual(
            (task["status"], task["method"], task["sold_price"], task["due_date"]),
            ("open", "InPost", "18.25", "2027-01-15"),
        )
        self.assertEqual(self.post("sold", ident, method="InPost", **fields).status, 409)
        self.assertEqual(self.client.request("GET", "/api/v1/notifications").json()["total"], 1)
        self.assertTrue(self.post("remind", ident).json()["reminder_stored"])
        inbox = self.client.request("GET", "/api/v1/notifications").json()
        self.assertEqual(inbox["total"], 2)
        self.assertEqual(
            [entry["title"] for entry in inbox["entries"]],
            ["Declutter fulfilment — Blue trainers: Send with InPost by 2027-01-15."] * 2,
        )
        completed = self.post("complete", ident).json()["item"]["fulfilment"]
        self.assertEqual(completed["status"], "complete")
        self.assertEqual(self.post("remind", ident).status, 409)

    def test_facebook_collection_and_notification_failure_keep_sale(self):
        ident = self.listed_item("facebook")
        fields = {"platform": "facebook", "sold_price": "14"}
        self.assertEqual(self.post("sold", ident, method="Royal Mail", **fields).status, 400)
        with patch("command_centre.app.notifications.notify", return_value=None) as notify:
            sold = self.post("sold", ident, method="Collection", **fields).json()
        self.assertNotIn("now", notify.call_args.kwargs)
        self.assertFalse(sold["reminder_stored"])
        task = self.client.request("GET", PATH).json()["items"][0]["fulfilment"]
        self.assertEqual((task["method"], task["due_date"], task["status"]), ("Collection", "", "open"))

    def test_audit_failure_preserves_successful_writes_and_validation_errors(self):
        ident = self.listed_item("facebook")
        with (
            patch.object(self.client.app.audit, "record", side_effect=sqlite3.OperationalError("private path")),
            redirect_stderr(io.StringIO()) as log,
        ):
            self.assertEqual(self.intake(main=b"bad photo").json(), {"error": "unsupported_photo"})
            created = self.intake()
            self.assertEqual(created.status, 201)
            self.assertFalse(created.json()["audit_recorded"])
            self.assertEqual(self.post("listed", ident, platform="facebook").status, 409)
            sold = self.post("sold", ident, platform="facebook", sold_price="14", method="Collection")
        self.assertEqual(sold.status, 200)
        self.assertFalse(sold.json()["audit_recorded"])
        self.assertTrue(sold.json()["reminder_stored"])
        self.assertEqual(len(self.client.request("GET", PATH).json()["items"]), 2)
        self.assertIn("declutter_audit_unavailable OperationalError", log.getvalue())
        self.assertNotIn("private path", log.getvalue())
