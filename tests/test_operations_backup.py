import os
import sqlite3
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


class OperationsBackupTests(unittest.TestCase):
    def setUp(self):
        doc = (Path(__file__).resolve().parents[1] / "docs/command-centre/operations.md").read_text()
        self.snippet = doc.split("## Back up your data", 1)[1].split("```sh\n", 1)[1].split("```", 1)[0]

    def destination(self, home, checkout):
        checkout = checkout.resolve()
        checksum = subprocess.check_output(["cksum"], input=str(checkout).encode()).decode().split()[0]
        return home / "personal-ai-backups" / f"{checkout.name}-{checksum}"

    def backup_env(self, home, environ=None):
        env = os.environ.copy()
        env.pop("COMMAND_CENTRE_AUDIT_DB", None)
        env.pop("AUDIT_DB_FOR_BACKUP", None)
        env.pop("COMMAND_CENTRE_CHECKOUT", None)
        env.pop("COMMAND_CENTRE_MORTGAGE_DB", None)
        env.pop("MORTGAGE_DB_FOR_BACKUP", None)
        env.pop("BACKUP_WITHOUT_MORTGAGE", None)
        env.pop("CAREER_DB_FOR_BACKUP", None)
        env.pop("COMMAND_CENTRE_CAREER_DB", None)
        return {**env, "HOME": str(home), **(environ or {})}

    def run_backup(self, home, checkout, environ=None, *, prefix=""):
        return subprocess.run(
            ["sh", "-c", prefix + self.snippet],
            cwd=checkout,
            env=self.backup_env(home, environ),
            capture_output=True,
            text=True,
        )

    def test_documented_backup_is_private_and_separate_per_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkouts = (("main/same checkout", 1), ("feature/same checkout", 2), ("O'Brien", 3))
            for name, value in checkouts:
                checkout = home / name
                (checkout / "data").mkdir(parents=True)
                with sqlite3.connect(checkout / "data/command_centre.sqlite3") as conn:
                    conn.execute("CREATE TABLE sample (value INTEGER)")
                    conn.execute("INSERT INTO sample VALUES (?)", (value,))
                result = subprocess.run(
                    ["sh", "-c", "umask 022\n" + self.snippet + '\nprintf "mask=%s" "$(umask)"'],
                    cwd=checkout,
                    env=self.backup_env(home, {"BACKUP_WITHOUT_MORTGAGE": "1"}),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(result.stdout, "mask=0022")
            for name, value in checkouts:
                destination = self.destination(home, home / name)
                backup = destination / "command_centre.sqlite3"
                self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
                with sqlite3.connect(backup) as conn:
                    self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), (value,))
            empty = home / "empty"
            empty.mkdir()
            self.assertEqual(self.run_backup(home, empty, {"BACKUP_WITHOUT_MORTGAGE": "1"}).returncode, 0)
            self.assertEqual(list(self.destination(home, empty).iterdir()), [])

    def test_documented_career_backup_requires_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkout = home / "checkout"
            checkout.mkdir()
            source = home / ".local/share/personal-ai/career.sqlite3"
            source.parent.mkdir(parents=True)
            with sqlite3.connect(source) as conn:
                conn.execute("CREATE TABLE sample (value TEXT)")
                conn.execute("INSERT INTO sample VALUES ('fixture')")
            source.chmod(0o600)
            env = {"BACKUP_WITHOUT_MORTGAGE": "1"}
            backup = self.destination(home, checkout) / "career.sqlite3"
            result = self.run_backup(home, checkout, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(backup.exists())
            result = self.run_backup(home, checkout, {**env, "COMMAND_CENTRE_CAREER_DB": str(source)})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(backup.exists())
            backup.unlink()
            missing = source.with_name("missing.sqlite3")
            result = self.run_backup(
                home,
                checkout,
                {**env, "CAREER_DB_FOR_BACKUP": str(source), "COMMAND_CENTRE_CAREER_DB": str(missing)},
                prefix="umask 022\n",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            result = self.run_backup(home, checkout, {**env, "CAREER_DB_FOR_BACKUP": str(missing)})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("The selected Career database does not exist.", result.stderr)
            self.assertTrue(backup.exists())
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            with sqlite3.connect(backup) as conn:
                self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), ("fixture",))

    def test_symlinked_checkout_uses_physical_path_for_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkout = home / "physical" / "checkout"
            (checkout / "data").mkdir(parents=True)
            with sqlite3.connect(checkout / "data/command_centre.sqlite3") as conn:
                conn.execute("CREATE TABLE sample (value INTEGER)")
            link = home / "linked"
            link.symlink_to(checkout.parent, target_is_directory=True)
            linked_checkout = link / checkout.name
            result = self.run_backup(
                home, linked_checkout, {"PWD": str(linked_checkout), "BACKUP_WITHOUT_MORTGAGE": "1"}
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.destination(home, linked_checkout), self.destination(home, checkout))
            with sqlite3.connect(self.destination(home, linked_checkout) / "command_centre.sqlite3") as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM sample").fetchone(), (0,))

    def test_documented_mortgage_backup_uses_default_and_configured_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkout = home / "checkout"
            (checkout / "data").mkdir(parents=True)
            local = checkout / "data/mortgage.sqlite3"
            hosted = home / "hosted mortgage.sqlite3"
            custom = home / "custom mortgage.sqlite3"
            for source, value in ((local, "local"), (hosted, "hosted"), (custom, "custom")):
                with sqlite3.connect(source) as conn:
                    conn.execute("CREATE TABLE sample (value TEXT)")
                    conn.execute("INSERT INTO sample VALUES (?)", (value,))
            local_audit = checkout / "data/command_centre.sqlite3"
            hosted_audit = home / "hosted audit.sqlite3"
            for source, value in ((local_audit, "local audit"), (hosted_audit, "hosted audit")):
                with sqlite3.connect(source) as conn:
                    conn.execute("CREATE TABLE sample (value TEXT)")
                    conn.execute("INSERT INTO sample VALUES (?)", (value,))

            pairs = []
            for env, value, audit_value in (
                ({}, "local", "local audit"),
                (
                    {
                        "COMMAND_CENTRE_CHECKOUT": str(checkout),
                        "MORTGAGE_DB_FOR_BACKUP": str(hosted),
                        "AUDIT_DB_FOR_BACKUP": str(hosted_audit),
                    },
                    "hosted",
                    "hosted audit",
                ),
                (
                    {
                        "COMMAND_CENTRE_MORTGAGE_DB": "~/custom mortgage.sqlite3",
                        "COMMAND_CENTRE_AUDIT_DB": "~/hosted audit.sqlite3",
                    },
                    "custom",
                    "hosted audit",
                ),
            ):
                result = self.run_backup(home, checkout, env)
                self.assertEqual(result.returncode, 0, result.stderr)
                pair = Path(result.stdout.strip())
                self.assertEqual(pair.parent, self.destination(home, checkout))
                self.assertTrue(pair.name.startswith("mortgage-pair."))
                self.assertEqual(stat.S_IMODE(pair.stat().st_mode), 0o700)
                pairs.append(pair)
                backup = pair / "mortgage.sqlite3"
                self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
                with sqlite3.connect(backup) as conn:
                    self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), (value,))
                with sqlite3.connect(backup.with_name("command_centre.sqlite3")) as conn:
                    self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), (audit_value,))
            self.assertEqual(len(set(pairs)), 3)

            local.unlink()
            with sqlite3.connect(local_audit) as conn:
                conn.execute("UPDATE sample SET value='new audit'")
            missing_default = self.run_backup(home, checkout)
            self.assertNotEqual(missing_default.returncode, 0)
            self.assertIn("The selected mortgage database does not exist.", missing_default.stderr)
            self.assertFalse((self.destination(home, checkout) / "command_centre.sqlite3").exists())
            audit_only = self.run_backup(home, checkout, {"BACKUP_WITHOUT_MORTGAGE": "1"})
            self.assertEqual(audit_only.returncode, 0, audit_only.stderr)
            with sqlite3.connect(self.destination(home, checkout) / "command_centre.sqlite3") as conn:
                self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), ("new audit",))
            with sqlite3.connect(pairs[0] / "command_centre.sqlite3") as conn:
                self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), ("local audit",))
            with sqlite3.connect(pairs[0] / "mortgage.sqlite3") as conn:
                self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), ("local",))

            missing = self.run_backup(home, checkout, {"MORTGAGE_DB_FOR_BACKUP": "missing.sqlite3"})
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("The selected mortgage database does not exist.", missing.stderr)
            missing_audit = self.run_backup(
                home, checkout, {"AUDIT_DB_FOR_BACKUP": "missing.sqlite3", "BACKUP_WITHOUT_MORTGAGE": "1"}
            )
            self.assertNotEqual(missing_audit.returncode, 0)
            self.assertIn("The selected audit database does not exist.", missing_audit.stderr)
            for overrides in ({}, {"AUDIT_DB_FOR_BACKUP": str(hosted_audit)}, {"MORTGAGE_DB_FOR_BACKUP": str(hosted)}):
                refused = self.run_backup(home, checkout, {"COMMAND_CENTRE_CHECKOUT": str(checkout), **overrides})
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("Hosted backups require explicit mortgage and audit paths.", refused.stderr)

    def test_hosted_backup_without_mortgage_preserves_other_stores(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkout = home / "checkout"
            (checkout / "data").mkdir(parents=True)
            audit = home / "live audit.sqlite3"
            for source, value in (
                (audit, "audit"),
                (checkout / "data/daily_briefing.sqlite3", "briefing"),
                (checkout / "data/octopus_energy.sqlite3", "energy"),
            ):
                with sqlite3.connect(source) as conn:
                    conn.execute("CREATE TABLE sample (value TEXT)")
                    conn.execute("INSERT INTO sample VALUES (?)", (value,))
            env = {
                "COMMAND_CENTRE_CHECKOUT": str(checkout),
                "MORTGAGE_DB_FOR_BACKUP": str(home / "not yet created.sqlite3"),
            }
            refused = self.run_backup(home, checkout, {**env, "BACKUP_WITHOUT_MORTGAGE": "1"})
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("require an explicit audit path", refused.stderr)
            env["AUDIT_DB_FOR_BACKUP"] = str(audit)
            refused = self.run_backup(home, checkout, env)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("The selected mortgage database does not exist.", refused.stderr)
            result = self.run_backup(home, checkout, {**env, "BACKUP_WITHOUT_MORTGAGE": "1"})
            self.assertEqual(result.returncode, 0, result.stderr)
            destination = self.destination(home, checkout)
            self.assertEqual(
                {item.name for item in destination.iterdir()},
                {"command_centre.sqlite3", "daily_briefing.sqlite3", "octopus_energy.sqlite3"},
            )
            for name, value in (
                ("command_centre", "audit"),
                ("daily_briefing", "briefing"),
                ("octopus_energy", "energy"),
            ):
                with sqlite3.connect(destination / f"{name}.sqlite3") as conn:
                    self.assertEqual(conn.execute("SELECT value FROM sample").fetchone(), (value,))

    def test_failed_or_empty_checksum_does_not_create_backup_directory(self):
        for output, status in (("12345 10", 1), ("", 0), ("", 1)):
            with self.subTest(output=output, status=status), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                checkout = home / "checkout"
                checkout.mkdir()
                bin_dir = home / "bin"
                bin_dir.mkdir()
                cksum = bin_dir / "cksum"
                cksum.write_text(f"#!/bin/sh\nprintf '%s' '{output}'\nexit {status}\n")
                cksum.chmod(0o700)
                result = self.run_backup(home, checkout, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((home / "personal-ai-backups").exists())

    def test_existing_directory_and_backups_are_made_private(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkout = home / "checkout"
            (checkout / "data").mkdir(parents=True)
            with sqlite3.connect(checkout / "data/command_centre.sqlite3") as conn:
                conn.execute("CREATE TABLE sample (value INTEGER)")
            destination = self.destination(home, checkout)
            destination.mkdir(parents=True)
            destination.chmod(0o755)
            for name in ("command_centre", "daily_briefing"):
                backup = destination / f"{name}.sqlite3"
                backup.touch()
                backup.chmod(0o644)
            self.assertEqual(self.run_backup(home, checkout, {"BACKUP_WITHOUT_MORTGAGE": "1"}).returncode, 0)
            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o700)
            for backup in destination.iterdir():
                self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)

    def test_failed_backup_stops_before_later_databases(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            checkout = home / "checkout"
            (checkout / "data").mkdir(parents=True)
            (checkout / "data/command_centre.sqlite3").write_bytes(b"not a sqlite database")
            with sqlite3.connect(checkout / "data/daily_briefing.sqlite3") as conn:
                conn.execute("CREATE TABLE sample (value INTEGER)")
            result = self.run_backup(home, checkout, {"BACKUP_WITHOUT_MORTGAGE": "1"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not a database", result.stderr)
            self.assertFalse((self.destination(home, checkout) / "daily_briefing.sqlite3").exists())
