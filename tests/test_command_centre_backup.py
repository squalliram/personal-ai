import fcntl
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from command_centre_fixtures import Client, Clock, checksum, make_app, make_settings

from backup_assurance import service
from backup_assurance.inventory import AUDIT
from command_centre.audit import SCHEMA
from command_centre.config import load_settings
from command_centre.security import Permission

ROUTE = "/api/v1/backup-assurance"
NOW = datetime(2027, 6, 9, 8, tzinfo=timezone.utc)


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
            make_app(
                make_settings(self.source, backup_root=config.backup_root, permission_ceiling=Permission.READ),
                clock=Clock(NOW.timestamp()),
            )
        )

    def test_requires_authentication_and_has_no_write_route(self):
        self.assertEqual(self.client.request("GET", ROUTE).status, 401)
        self.assertEqual(self.client.login().status, 200)
        self.assertEqual(self.client.request("POST", ROUTE).status, 405)
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["state"], "no-backup")
        self.assertFalse(self.destination.exists())

    def test_reads_published_manifest_without_locking_or_verifying_payloads(self):
        published = self.publish(NOW)
        backup_db = self.destination / published["backup_id"] / AUDIT
        before = checksum(backup_db)
        self.assertEqual(self.client.login().status, 200)
        lock = os.open(self.destination, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            response = self.client.request("GET", ROUTE)
        finally:
            os.close(lock)
        self.assertEqual(response.status, 200)
        info = response.json()
        self.assertEqual(info, {**published, "state": "published"})
        self.assertEqual(info["databases"], [AUDIT.as_posix()])
        self.assertEqual(info["location"], "local-only")
        self.assertIs(info["off_machine_verified"], False)
        self.assertNotIn(str(self.destination), response.body.decode())
        self.assertEqual(checksum(backup_db), before)

        backup_db.write_bytes(b"corrupted fixture")
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["state"], "published")
        self.assertEqual(response.json()["backup_id"], published["backup_id"])
        self.assertEqual(service.status(self.destination)["state"], "verification-failed")

        manifest = backup_db.parent.parent / service.MANIFEST
        with manifest.open("ab") as stream:
            stream.write(b" " * service.STATUS_MANIFEST_LIMIT)
        self.assertEqual(self.client.request("GET", ROUTE).status, 503)

    def publish(self, instant, *, keep=service.DEFAULT_KEEP):
        source_db = self.source / AUDIT
        source_db.parent.mkdir(exist_ok=True)
        if not source_db.exists():
            with closing(sqlite3.connect(source_db)) as db:
                db.executescript(SCHEMA)
        with patch.object(service, "datetime", wraps=datetime) as clock:
            clock.now.return_value = instant
            return service.run(
                self.source, self.destination, keep=keep, career_db=self.destination.parent / "career.sqlite3"
            )

    def test_retries_if_the_selected_snapshot_is_pruned(self):
        previous = self.publish(NOW)["backup_id"]
        latest = self.publish(NOW + timedelta(seconds=1), keep=1)["backup_id"]
        self.assertFalse((self.destination / previous).exists())
        self.assertEqual(self.client.login().status, 200)
        select = service._select
        with patch.object(service, "_select", side_effect=[previous, select(self.destination, None)]) as selected:
            response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["backup_id"], latest)
        self.assertEqual(selected.call_count, 2)

    def test_unavailable_destination_does_not_leak_details(self):
        self.destination.touch()
        self.assertEqual(self.client.login().status, 200)
        response = self.client.request("GET", ROUTE)
        self.assertEqual(response.status, 503)
        self.assertEqual(response.json(), {"error": "unavailable"})
