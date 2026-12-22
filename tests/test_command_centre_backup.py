import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from command_centre_fixtures import Client, checksum, make_app, make_settings

from backup_assurance import service
from backup_assurance.inventory import AUDIT
from command_centre.audit import SCHEMA
from command_centre.config import load_settings
from command_centre.security import Permission

ROUTE = "/api/v1/backup-assurance"


class BackupAssuranceAPITests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        workspace = Path(temporary.name).resolve()
        self.source = workspace / "checkout"
        self.source.mkdir()
        self.destination = workspace / "private-backups"
        config = load_settings(self.source, {"COMMAND_CENTRE_BACKUP_ROOT": str(self.destination)})
        self.client = Client(
            make_app(make_settings(self.source, backup_root=config.backup_root, permission_ceiling=Permission.READ))
        )

    def test_requires_authentication_and_has_no_write_route(self):
        self.assertEqual(self.client.request("GET", ROUTE).status, 401)
        self.assertEqual(self.client.login().status, 200)
        self.assertEqual(self.client.request("POST", ROUTE).status, 405)
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["state"], "no-backup")
        self.assertFalse(self.destination.exists())

    def test_reports_latest_local_verification_without_writing_backups(self):
        source_db = self.source / AUDIT
        source_db.parent.mkdir()
        with closing(sqlite3.connect(source_db)) as db:
            db.executescript(SCHEMA)
        published = service.run(self.source, self.destination)
        backup_db = self.destination / published["backup_id"] / AUDIT
        before = checksum(backup_db)
        self.assertEqual(self.client.login().status, 200)
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 200)
        info = response.json()
        self.assertEqual(info, {**published, "state": "verified"})
        self.assertEqual(info["databases"], [AUDIT.as_posix()])
        self.assertEqual(info["location"], "local-only")
        self.assertIs(info["off_machine_verified"], False)
        self.assertNotIn(str(self.destination), response.body.decode())
        self.assertEqual(checksum(backup_db), before)

        backup_db.write_bytes(b"corrupted fixture")
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["state"], "verification-failed")
        self.assertEqual(response.json()["backup_id"], published["backup_id"])

    def test_unavailable_destination_does_not_leak_details(self):
        self.destination.touch()
        self.assertEqual(self.client.login().status, 200)
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 503)
        self.assertEqual(response.json(), {"error": "unavailable"})
