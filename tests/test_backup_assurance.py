import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backup_assurance import service
from backup_assurance.__main__ import main
from backup_assurance.inventory import AUDIT, CAREER, DATABASES, HOSTED_AUDIT
from command_centre import backup_adapter
from command_centre.audit import SCHEMA as AUDIT_SCHEMA
from command_centre.career import SCHEMA as CAREER_SCHEMA
from command_centre.career import CareerStore, NotFound

PROJECT = Path(__file__).resolve().parents[1]
BRIEFING = Path("data/daily_briefing.sqlite3")
DAILY_REPORT = Path("reports/daily/2026-01-01.md")


class BackupAssuranceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name).resolve()
        self.source = self.workspace / "source"
        self.source.mkdir()
        self.destination = self.workspace / "backups"
        home = patch("backup_assurance.service.Path.home", return_value=self.workspace / "home")
        home.start()
        self.addCleanup(home.stop)

    def seed(self, relative=AUDIT, schema=AUDIT_SCHEMA, *, source=None):
        path = (source or self.source) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript(schema)
        return path

    def write(self, relative, text):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_backup(self, **options):
        return self.destination / service.run(self.source, self.destination, **options)["backup_id"]

    def set_backup_times(self, *seconds):
        clock = patch.object(service, "datetime", wraps=datetime)
        clock.start().now.side_effect = [datetime(2026, 1, 1, 0, 0, second, tzinfo=timezone.utc) for second in seconds]
        self.addCleanup(clock.stop)

    def test_inventory_and_report_allowlist(self):
        self.set_backup_times(0, 1)
        career = Path.home() / ".local/share/personal-ai/career.sqlite3"
        for database in DATABASES:
            if database == AUDIT:
                self.seed()
            elif database == CAREER:
                self.seed(career, CAREER_SCHEMA).chmod(0o600)
            else:
                schema_path = "schema.sql"
                if "energy" in database.name:
                    schema_path = "octopus_energy/schema.sql"
                elif "instagram" in database.name:
                    schema_path = "instagram_agent/schema.sql"
                self.seed(database, (PROJECT / schema_path).read_text(encoding="utf-8"))
        expected_reports = {
            DAILY_REPORT,
            Path("reports/energy/2026-01-02.md"),
            Path("reports/energy/monthly-cost-analysis.md"),
            Path("reports/energy/dashboard/data.json"),
            Path("reports/energy/dashboard/status.json"),
        }
        for report in expected_reports:
            self.write(report, "{}" if report.suffix == ".json" else "generated report")
        ignored = (
            ".env",
            "credentials.json",
            "data/sessions.sqlite3",
            "data/passkeys.sqlite3",
            "reports/daily/2026-02-30.md",
            "reports/daily/notes.md",
            "reports/energy/dashboard/index.html",
            "reports/energy/dashboard/refresh.php",
            "reports/energy/dashboard/tokens.json",
        )
        for path in ignored:
            self.write(path, "excluded")
        ordinary = self.run_backup()
        self.assertFalse((ordinary / CAREER).exists())
        self.assertEqual(json.loads((ordinary / service.MANIFEST).read_text())["version"], 1)
        snapshot = self.run_backup(career_db=career)
        manifest = json.loads((snapshot / service.MANIFEST).read_text())
        self.assertEqual(manifest["version"], 2)
        expected = {*expected_reports, *DATABASES, service.REPORT}
        self.assertEqual(set(manifest["sha256"]), {path.as_posix() for path in expected})
        for entry in expected:
            self.assertEqual((snapshot / entry).stat().st_mode & 0o777, 0o600)
        self.assertEqual(snapshot.stat().st_mode & 0o777, 0o700)
        self.assertIn("no off-machine recovery protection verified", (snapshot / service.REPORT).read_text())
        self.assertEqual(service.status(self.destination)["missing_databases"], [])

    def test_hosted_audit_uses_explicit_app_root(self):
        hosted = self.workspace / "hosted"
        self.seed(HOSTED_AUDIT, source=hosted)
        snapshot = self.run_backup(hosted_app=hosted)
        self.assertTrue((snapshot / AUDIT).is_file())
        self.assertFalse((snapshot / HOSTED_AUDIT).exists())
        self.assertFalse((self.source / AUDIT).exists())

    def test_recovery_drill_covers_hosted_and_explicit_private_career_databases(self):
        self.set_backup_times(0, 1, 2)
        hosted = self.workspace / "hosted"
        career = self.seed(CAREER, CAREER_SCHEMA, source=hosted)
        career.chmod(0o600)
        with closing(sqlite3.connect(career)) as conn, conn:
            conn.execute("INSERT INTO portfolio VALUES ('api', 'done')")
        self.seed(HOSTED_AUDIT, source=hosted)
        audit_only = self.run_backup(hosted_app=hosted)
        self.assertFalse((audit_only / CAREER).exists())
        snapshot = self.run_backup(hosted_app=hosted, career_db=career)
        self.assertIn(CAREER.as_posix(), service.restore_drill(self.destination)["databases"])
        with closing(sqlite3.connect(snapshot / CAREER)) as conn:
            self.assertEqual(conn.execute("SELECT * FROM portfolio").fetchall(), [("api", "done")])
        custom = career.with_name("career override.sqlite3")
        career.rename(custom)
        snapshot = self.run_backup(hosted_app=hosted, career_db=custom)
        self.assertIn(CAREER.as_posix(), service.verify(self.destination, snapshot.name)["databases"])

    def test_rejected_first_career_write_does_not_block_other_backups(self):
        self.set_backup_times(0, 1)
        self.seed()
        career = self.workspace / "career.sqlite3"
        with self.assertRaises(NotFound):
            CareerStore(career).write("shelf-status", {"url": "https://example.org/", "status": "done"}, "now")
        self.assertTrue(career.exists())
        snapshot = self.run_backup(career_db=career)
        self.assertFalse((snapshot / CAREER).exists())
        self.assertIn(CAREER.as_posix(), service.verify(self.destination)["missing_databases"])

        self.seed(career.name, "CREATE TABLE malformed (value TEXT);", source=career.parent)
        with self.assertRaisesRegex(service.BackupError, "SQLite schema mismatch"):
            self.run_backup(career_db=career)

    def test_career_source_override_publishes_to_the_settings_default(self):
        self.set_backup_times(0)
        career = self.seed("career override.sqlite3", CAREER_SCHEMA, source=self.workspace)
        career.chmod(0o600)
        args = ["backup_assurance", "--source-root", str(self.source), "--career-db", str(career), "run"]
        with patch.object(sys, "argv", args), patch("builtins.print"):
            self.assertEqual(main(), 0)
        snapshot = backup_adapter.snapshot(self.source, None)
        self.assertEqual(snapshot["databases"], [CAREER.as_posix()])

    def test_career_retention_keeps_separate_source_histories(self):
        self.seed()
        sources = [
            self.seed(name, CAREER_SCHEMA, source=self.workspace) for name in ("first.sqlite3", "second.sqlite3")
        ]
        for career in sources:
            career.chmod(0o600)
        self.set_backup_times(0, 1, 2)
        first = self.run_backup(career_db=sources[0], keep=1)
        second = self.run_backup(career_db=sources[1], keep=1)
        self.assertTrue(first.exists())
        third = self.run_backup(career_db=sources[0], keep=1)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(service.verify(self.destination)["backup_id"], third.name)

    def test_online_wal_backup_contains_uncheckpointed_commit(self):
        source = self.seed()
        with closing(sqlite3.connect(source)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("INSERT INTO audit_log(at,actor,action,outcome) VALUES ('now','owner','login','success')")
            writer.commit()
            self.assertGreater(source.with_name(source.name + "-wal").stat().st_size, 0)
            snapshot = self.run_backup()
            with closing(sqlite3.connect(snapshot / AUDIT)) as restored:
                self.assertEqual(restored.execute("SELECT action FROM audit_log").fetchall(), [("login",)])
            self.assertTrue(source.with_name(source.name + "-wal").exists())
        self.assertEqual(list((snapshot / "data").iterdir()), [snapshot / AUDIT])

    def test_concurrent_wal_write_does_not_change_pinned_snapshot(self):
        self.check_concurrent_write("WAL", expected="old")

    def test_concurrent_delete_writer_can_commit_between_backup_steps(self):
        self.check_concurrent_write("DELETE", expected="new")

    def check_concurrent_write(self, journal_mode, *, expected):
        source = self.seed()
        with closing(sqlite3.connect(source)) as initial:
            self.assertEqual(initial.execute(f"PRAGMA journal_mode={journal_mode}").fetchone(), (journal_mode.lower(),))
            initial.executemany(
                "INSERT INTO audit_log(at,actor,action,outcome,detail) VALUES ('now','owner','login','old',?)",
                [("x" * 2000,)] * 700,
            )
            initial.commit()
        start, finished = threading.Event(), threading.Event()
        errors = []

        def writer():
            try:
                if start.wait(5):
                    with closing(sqlite3.connect(source, timeout=3)) as live, live:
                        live.execute("UPDATE audit_log SET outcome='new'")
            except sqlite3.Error as exc:
                errors.append(exc)
            finally:
                finished.set()

        worker = threading.Thread(target=writer)
        worker.start()
        real_monotonic = service.time.monotonic
        calls = 0

        def progress_clock():
            nonlocal calls
            calls += 1
            if calls == 2:
                start.set()
                self.assertTrue(finished.wait(5), "writer stalled during online backup")
            return real_monotonic()

        try:
            with patch("backup_assurance.service.time.monotonic", side_effect=progress_clock):
                snapshot = self.run_backup()
        finally:
            worker.join(timeout=6)
        self.assertGreater(calls, 2)
        self.assertEqual(errors, [])
        with closing(sqlite3.connect(source)) as live, closing(sqlite3.connect(snapshot / AUDIT)) as restored:
            query = "SELECT outcome, count(*) FROM audit_log GROUP BY outcome"
            self.assertEqual(live.execute(query).fetchall(), [("new", 700)])
            self.assertEqual(restored.execute(query).fetchall(), [(expected, 700)])

    def test_missing_databases_reported_and_empty_inventory_refused(self):
        self.assertEqual(service.status(self.destination)["state"], "no-backup")
        self.assertFalse(self.destination.exists())
        self.write(DAILY_REPORT, "report without any database")
        with self.assertRaisesRegex(service.BackupError, "No allowlisted SQLite"):
            self.run_backup()
        self.assertEqual(list(self.destination.iterdir()), [])
        self.seed()
        self.run_backup()
        status = service.status(self.destination)
        self.assertEqual(status["databases"], [AUDIT.as_posix()])
        self.assertEqual(set(status["missing_databases"]), {p.as_posix() for p in DATABASES if p != AUDIT})
        self.assertFalse(status["off_machine_verified"])

    def test_corrupt_source_or_wrong_schema_prevents_publication(self):
        source = self.write(AUDIT, "not SQLite")
        with self.assertRaises(sqlite3.DatabaseError):
            self.run_backup()
        source.unlink()
        self.seed(schema="CREATE TABLE audit_log(id INTEGER PRIMARY KEY)")
        with self.assertRaisesRegex(service.BackupError, "schema mismatch"):
            self.run_backup()
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_checksum_and_database_corruption_are_detected_independently(self):
        self.seed()
        self.write(DAILY_REPORT, "expected")
        snapshot = self.run_backup()
        report = snapshot / DAILY_REPORT
        report.write_text("tampered")
        with self.assertRaisesRegex(service.BackupError, "SHA-256 mismatch"):
            service.verify(self.destination)
        self.assertEqual(service.status(self.destination)["state"], "verification-failed")
        report.write_text("expected")
        corrupt = b"not a database"
        (snapshot / AUDIT).write_bytes(corrupt)
        manifest_path = snapshot / service.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        manifest["sha256"][AUDIT.as_posix()] = hashlib.sha256(corrupt).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaises(sqlite3.DatabaseError):
            service.verify(self.destination)

    def test_deeply_nested_manifest_fails_verification(self):
        self.seed()
        snapshot = self.run_backup()
        depth = sys.getrecursionlimit() * 2
        (snapshot / service.MANIFEST).write_text('{"sha256":' + "[" * depth + "0" + "]" * depth + "}")

        with self.assertRaisesRegex(service.BackupError, "Invalid backup manifest"):
            service.verify(self.destination)
        status = service.status(self.destination)
        self.assertEqual(status["state"], "verification-failed")
        self.assertEqual(status["backup_id"], snapshot.name)

    def test_private_permissions_required(self):
        self.seed()
        self.destination.mkdir(mode=0o755)
        with self.assertRaisesRegex(service.BackupError, "private"):
            self.run_backup()
        self.destination.chmod(0o700)
        snapshot = self.run_backup()
        (snapshot / AUDIT).chmod(0o644)
        with self.assertRaisesRegex(service.BackupError, "private"):
            service.verify(self.destination)

    def test_first_backup_syncs_parents_of_new_destination_directories(self):
        self.seed()
        self.set_backup_times(0)
        parent = self.workspace / "new"
        self.destination = parent / "backups"
        with patch.object(service, "_sync_directory", wraps=service._sync_directory) as sync:
            self.run_backup()
        self.assertEqual([call.args[0] for call in sync.call_args_list[:2]], [self.workspace, parent])

    @unittest.skipIf(os.geteuid() == 0, "root can traverse mode-000 directories")
    def test_status_reports_unreadable_latest_snapshot(self):
        self.seed()
        self.set_backup_times(0, 1)
        self.run_backup()
        latest = self.run_backup()
        latest.chmod(0o000)
        self.addCleanup(latest.chmod, 0o700)

        status = service.status(self.destination)
        self.assertEqual(status["state"], "verification-failed")
        self.assertEqual(status["backup_id"], latest.name)

    @unittest.skipIf(os.geteuid() == 0, "root can read mode-000 files")
    def test_unreadable_source_is_a_failure_not_missing(self):
        source = self.seed()
        source.chmod(0)
        with self.assertRaises(sqlite3.OperationalError):
            self.run_backup()
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_symlink_source_sidecar_report_and_destination_are_rejected(self):
        source = self.seed(BRIEFING, (PROJECT / "schema.sql").read_text())
        alias = self.source / AUDIT
        alias.symlink_to(source)
        with self.assertRaisesRegex(service.BackupError, "regular file"):
            self.run_backup()
        alias.unlink()
        wal = source.with_name(source.name + "-wal")
        wal.symlink_to(self.workspace / "missing")
        with self.assertRaisesRegex(service.BackupError, "regular file"):
            self.run_backup()
        wal.unlink()
        real_report = self.write(DAILY_REPORT, "test")
        report_alias = real_report.with_name("2026-01-02.md")
        report_alias.symlink_to(real_report)
        with self.assertRaises(OSError):
            self.run_backup()
        report_alias.unlink()
        self.destination.rmdir()
        self.destination.symlink_to(self.source)
        with self.assertRaisesRegex(service.BackupError, "real directory"):
            self.run_backup()

    def test_manifest_traversal_snapshot_symlink_and_source_overlap_rejected(self):
        self.seed()
        with self.assertRaisesRegex(service.BackupError, "separate"):
            service.run(self.source, self.source / "backup")
        with self.assertRaisesRegex(service.BackupError, "traversal"):
            service.run(self.source / ".." / "source", self.destination)
        snapshot = self.run_backup()
        with self.assertRaisesRegex(service.BackupError, "Invalid backup ID"):
            service.restore_drill(self.destination, "../source")
        manifest_path = snapshot / service.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        manifest["sha256"]["../outside"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(service.BackupError, "Invalid backup manifest entry"):
            service.verify(self.destination)
        original = snapshot.with_name("other")
        snapshot.rename(original)
        snapshot.symlink_to(original, target_is_directory=True)
        with self.assertRaisesRegex(service.BackupError, "real directory"):
            service.verify(self.destination, snapshot.name)

    def test_interrupted_run_and_failed_verification_do_not_prune(self):
        source = self.seed()
        first = self.run_backup(keep=1)
        with patch.object(service, "_drill", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_backup(keep=1)
        self.assertEqual(list(self.destination.iterdir()), [first])
        source.write_text("corrupt")
        with self.assertRaises(sqlite3.DatabaseError):
            self.run_backup(keep=1)
        self.assertEqual(list(self.destination.iterdir()), [first])
        self.assertEqual(service.verify(self.destination)["backup_id"], first.name)

    def test_partial_dashboard_json_prevents_publication_and_pruning(self):
        self.seed()
        self.set_backup_times(0, 1, 2, 3)
        relative = Path("reports/energy/dashboard/data.json")
        self.write(relative, '{"days": []}')
        first = self.run_backup(keep=1)
        invalid_reports = ('{"days": [', "[]", '{"days": ' + "[" * 10_000 + "]" * 10_000 + "}")
        for index, report in enumerate(invalid_reports):
            with self.subTest(index=index):
                self.write(relative, report)
                with self.assertRaisesRegex(service.BackupError, "Invalid JSON report: .*data.json"):
                    self.run_backup(keep=1)
                self.assertEqual(list(self.destination.iterdir()), [first])

    def test_clock_rollback_does_not_publish_an_out_of_order_snapshot(self):
        self.seed()
        self.set_backup_times(1, 0)
        first = self.run_backup(keep=1)
        with self.assertRaisesRegex(service.BackupError, "UTC clock is behind the latest backup"):
            self.run_backup(keep=1)
        self.assertEqual(list(self.destination.iterdir()), [first])
        self.assertEqual(service.status(self.destination)["backup_id"], first.name)

    def test_clock_ignores_future_entries_without_a_valid_manifest(self):
        self.seed()
        self.set_backup_times(0)
        self.destination.mkdir(mode=0o700)
        stray = self.destination / "29991231T235958.000000Z"
        stray.touch()
        orphan = self.destination / "29991231T235959.000000Z"
        orphan.mkdir(mode=0o700)
        snapshot = self.run_backup()
        self.assertEqual(set(self.destination.iterdir()), {snapshot, stray, orphan})
        self.assertEqual(service.verify(self.destination, snapshot.name)["backup_id"], snapshot.name)
        for operation in (service.verify, service.restore_drill, service.status):
            with self.subTest(operation=operation.__name__):
                self.assertEqual(operation(self.destination)["backup_id"], snapshot.name)

    def test_failed_publication_sync_returns_visible_id_without_pruning(self):
        self.seed()
        self.set_backup_times(0, 1)
        previous = self.run_backup(keep=1)
        current = self.destination / "20260101T000001.000000Z"
        real_sync = service._sync_directory

        def fail_after_rename(path):
            if path == self.destination and current.exists():
                raise OSError("simulated publication sync error")
            real_sync(path)

        with patch.object(service, "_sync_directory", side_effect=fail_after_rename):
            result = service.run(self.source, self.destination, keep=1)
        self.assertEqual(result["state"], "verified")
        self.assertEqual(result["backup_id"], current.name)
        self.assertIn("simulated publication sync error", result["publication_error"])
        self.assertNotIn("retention_error", result)
        self.assertEqual(set(self.destination.iterdir()), {previous, current})

    def test_retention_preserves_old_inventory_until_covered(self):
        self.seed()
        briefing = self.seed(BRIEFING, (PROJECT / "schema.sql").read_text())
        first = self.run_backup(keep=1)
        briefing.unlink()
        second = self.run_backup(keep=1)
        self.assertTrue(first.is_dir())
        self.assertTrue(second.is_dir())
        self.seed(BRIEFING, (PROJECT / "schema.sql").read_text())
        unrelated = self.destination / "unrelated"
        unrelated.mkdir()
        final = self.run_backup(keep=1)
        self.assertEqual(set(self.destination.iterdir()), {final, unrelated})

    def test_retention_does_not_count_stray_timestamped_entries(self):
        self.seed()
        self.set_backup_times(0, 1, 2)
        first = self.run_backup(keep=2)
        stray = self.destination / "29991231T235959.000000Z"
        stray.mkdir(mode=0o700)
        second = self.run_backup(keep=2)
        self.assertEqual(set(self.destination.iterdir()), {first, second, stray})
        third = self.run_backup(keep=2)
        self.assertEqual(set(self.destination.iterdir()), {second, third, stray})

    def test_retention_does_not_count_corrupt_snapshots(self):
        self.seed()
        self.set_backup_times(0, 1, 2)
        older = self.run_backup(keep=2)
        corrupt = self.run_backup(keep=2)
        (corrupt / service.REPORT).write_text("damaged")

        current = self.run_backup(keep=2)

        self.assertEqual(set(self.destination.iterdir()), {older, corrupt, current})
        self.assertEqual(service.verify(self.destination, older.name)["state"], "verified")

    def test_retention_failure_returns_published_id_and_hides_partial_deletion(self):
        self.seed()
        self.set_backup_times(0, 1)
        previous = self.run_backup(keep=1)
        retired = self.destination / f".retired-{previous.name}"
        real_rmtree = shutil.rmtree

        def fail_retirement(path, *args, **kwargs):
            if Path(path) == retired:
                (retired / service.MANIFEST).unlink()
                raise PermissionError("simulated partial retirement")
            return real_rmtree(path, *args, **kwargs)

        args = [
            "backup_assurance",
            "--source-root",
            str(self.source),
            "--backup-root",
            str(self.destination),
            "run",
            "--keep",
            "1",
        ]
        with (
            patch.object(shutil, "rmtree", side_effect=fail_retirement),
            patch.object(sys, "argv", args),
            patch("builtins.print") as output,
        ):
            self.assertEqual(main(), 1)
        output.assert_called_once()
        result = json.loads(output.call_args.args[0])
        self.assertEqual(result["state"], "verified")
        self.assertIn("simulated partial retirement", result["retention_error"])
        self.assertNotEqual(result["backup_id"], previous.name)
        self.assertEqual(service.verify(self.destination)["backup_id"], result["backup_id"])
        self.assertFalse(previous.exists())
        self.assertTrue(retired.is_dir())

    def test_isolated_restoration_stays_away_from_live_source(self):
        source = self.seed()
        snapshot = self.run_backup()
        with closing(sqlite3.connect(source)) as writer, writer:
            writer.execute("INSERT INTO audit_log(at,actor,action,outcome) VALUES ('now','owner','login','success')")
        live_before, snapshot_before = source.read_bytes(), (snapshot / AUDIT).read_bytes()
        real_validate = service._validate_database
        restored_paths = []

        def inspect_copy(path, schema):
            restored_paths.append(path)
            self.assertEqual(path.read_bytes(), snapshot_before)
            real_validate(path, schema)

        with patch.object(service, "_validate_database", side_effect=inspect_copy):
            drill = service.restore_drill(self.destination, snapshot.name)
        self.assertEqual(drill["state"], "restore-drill-passed")
        self.assertEqual(len(restored_paths), 1)
        self.assertTrue(restored_paths[0].relative_to(self.destination).parts[0].startswith(".restore-drill-"))
        self.assertFalse(restored_paths[0].exists())
        self.assertEqual(source.read_bytes(), live_before)
        self.assertEqual((snapshot / AUDIT).read_bytes(), snapshot_before)

    def test_exclusive_lock_prevents_concurrent_run(self):
        self.seed()
        self.destination.mkdir(mode=0o700)
        fd = os.open(self.destination, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(service.BackupError, "busy"):
                self.run_backup()
            self.assertEqual(list(self.destination.iterdir()), [])
        finally:
            os.close(fd)

    def test_cli_verifies_copied_snapshot_without_live_sources(self):
        self.seed()
        snapshot = self.run_backup()
        copied_root = self.workspace / "copied"
        copied_root.mkdir(mode=0o700)
        shutil.copytree(snapshot, copied_root / snapshot.name)
        shutil.rmtree(self.source)
        for command in ("status", "verify", "restore-drill"):
            with self.subTest(command=command):
                result = subprocess.run(
                    [sys.executable, "-m", "backup_assurance", "--backup-root", str(copied_root), command],
                    check=True,
                    capture_output=True,
                    text=True,
                    cwd=PROJECT,
                )
                self.assertEqual(json.loads(result.stdout)["backup_id"], snapshot.name)
                self.assertFalse(json.loads(result.stdout)["off_machine_verified"])
