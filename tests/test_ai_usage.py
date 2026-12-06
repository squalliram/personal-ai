import json
import runpy
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from instagram_agent import ai_usage, env_install

PROBE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "deploy/command-centre/probe_host.py"))


class AIUsageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / ai_usage.DB_NAME

    def test_stores_counts_only_and_probe_reports_aggregates(self):
        with ai_usage.capture(self.db, "assistant"):
            ai_usage.record(
                "openai",
                "chat",
                {
                    "content": "private response",
                    "usage": {
                        "prompt_tokens": 300,
                        "completion_tokens": 25,
                        "prompt_tokens_details": {"cached_tokens": 128},
                        "untrusted_field": "secret",
                    },
                },
                model="gpt-5-mini",
            )
            ai_usage.record("openai", "chat", {"usage": {"prompt_tokens": 20}}, model="gpt-5-mini")
        with ai_usage.capture(self.db, "instagram"):
            ai_usage.record(
                "cloudflare",
                "image",
                {"usage": {"input_tokens": 10, "output_tokens": 40, "total_tokens": 70}},
                model="@cf/image-test",
            )
        ai_usage.record("openai", "chat", {"usage": {"total_tokens": 150}}, model="gpt-5-mini")
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute(
                "SELECT caller,provider,operation,model,prompt_tokens,completion_tokens,total_tokens,"
                "cached_prompt_tokens FROM usage ORDER BY rowid"
            ).fetchall()
        self.assertEqual(
            rows,
            [
                ("assistant", "openai", "chat", "gpt-5-mini", 300, 25, 325, 128),
                ("assistant", "openai", "chat", "gpt-5-mini", 20, None, None, None),
                ("instagram", "cloudflare", "image", "@cf/image-test", 10, 40, 70, None),
            ],
        )
        self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)
        self.assertNotIn(b"private response", self.db.read_bytes())
        summary = PROBE["ai_usage_summary"](self.db)
        self.assertEqual(summary["status"], "available")
        self.assertEqual(summary["days"]["7"], summary["days"]["30"])
        assistant, instagram = summary["days"]["7"]
        self.assertEqual(
            assistant,
            {
                "caller": "assistant",
                "provider": "openai",
                "calls_with_usage": 2,
                "prompt_tokens": 320,
                "completion_tokens": 25,
                "total_tokens": 325,
                "calls_with_total": 1,
                "cached_prompt_tokens": 128,
            },
        )
        self.assertEqual((instagram["caller"], instagram["total_tokens"]), ("instagram", 70))
        self.assertNotIn("gpt-5-mini", json.dumps(summary))
        self.assertNotIn("recorded_at", json.dumps(summary))

    def test_prunes_old_records_and_never_creates_store_for_missing_usage(self):
        now = 1_795_000_000
        with ai_usage.capture(self.db, "instagram"):
            ai_usage.record("openai", "image", {"usage": {"prompt_tokens": True, "total_tokens": "private"}})
            self.assertEqual(PROBE["ai_usage_summary"](self.db), {"status": "not_recorded"})
            with patch.object(ai_usage.time, "time", return_value=now - ai_usage.RETENTION_SECONDS - 1):
                ai_usage.record("openai", "image", {"usage": {"total_tokens": 100}})
            with patch.object(ai_usage.time, "time", return_value=now):
                ai_usage.record("openai", "image", {"usage": {"total_tokens": 20}})
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT total_tokens FROM usage").fetchall(), [(20,)])

    def test_maintenance_prunes_both_callers_when_capture_is_off_and_does_not_create_store(self):
        day = 86400
        start = 1_795_000_000
        ai_usage.maintain(self.db)
        self.assertFalse(self.db.exists())
        for caller, at in (("assistant", start), ("instagram", start + 1), ("assistant", start + day)):
            with ai_usage.capture(self.db, caller), patch.object(ai_usage.time, "time", return_value=at):
                ai_usage.record("openai", "chat", {"usage": {"total_tokens": 10}})
        with patch.object(ai_usage.time, "time", return_value=start + ai_usage.RETENTION_SECONDS + 2):
            ai_usage.maintain(self.db)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(
                db.execute("SELECT caller,recorded_at FROM usage").fetchall(), [("assistant", start + day)]
            )

    def test_refuses_symlink_and_does_not_raise_storage_errors_to_provider(self):
        target = self.db.with_suffix(".txt")
        target.write_text("unchanged")
        self.db.symlink_to(target)
        with ai_usage.capture(self.db, "assistant"):
            ai_usage.record("openai", "chat", {"usage": {"total_tokens": 10}})
        ai_usage.maintain(self.db)
        self.assertEqual(PROBE["ai_usage_summary"](self.db), {"status": "not_recorded"})
        self.assertEqual(target.read_text(), "unchanged")

    def test_deployment_upsert_accepts_only_boolean_usage_setting(self):
        self.assertEqual(env_install.parse("JARVIS_AI_USAGE_STORE=1\n"), {"JARVIS_AI_USAGE_STORE": "1"})
        with self.assertRaises(ValueError):
            env_install.parse("JARVIS_AI_USAGE_STORE=/tmp/unexpected\n")
