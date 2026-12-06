import importlib.util
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from instagram_agent import analysis, publish, storage

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "searchtok-pin-drafts.py"
SPEC = importlib.util.spec_from_file_location("searchtok_pin_drafts", SCRIPT)
pin = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pin)
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
TRACK = {"track_id": "1e2c3695319c705c", "title": "Morning Lap", "licence": "CC0 1.0 Universal"}


class SearchTokPinDraftsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.media = self.root / "media"
        self.media.mkdir()
        self.scratch = self.media / ".staging"
        self.scratch.mkdir()
        self.conn = self.start(closing(storage.connect(self.root / "test.sqlite3")))
        self.review = self.start(patch.object(pin.drafts, "review", side_effect=self.score))
        self.slides = self.start(patch.object(pin, "generate_slide", side_effect=self.slide))
        self.encoder = self.start(patch.object(pin.render, "render", side_effect=self.encode))
        self.vision = self.start(
            patch.object(pin.image_review, "frames", return_value={"status": "passed", "reasons": [], "frames": []})
        )

    def start(self, manager):
        entered = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return entered

    @staticmethod
    def score(ai, context, drafts, *, rules):
        drafts[0].update(review_score=86, review_notes="Clear recipe and cover.")

    @staticmethod
    def slide(ai, reviewer, spec, folder, number):
        name = f"slide-{number}.jpg"
        (folder / name).write_bytes(b"photo")
        return name, {"status": "passed"}

    @staticmethod
    def encode(conn, scratch, draft_id, reel, caps):
        (scratch / draft_id / "reel.mp4").write_bytes(b"preview")
        return {**reel, "file": "reel.mp4", "render": "done"}

    def prepare(self, slug, *, xfade=True):
        return pin.prepare(
            self.conn, self.media, self.scratch, slug, None, None, TRACK, {"ffmpeg": "ffmpeg", "xfade": xfade}, NOW
        )

    def test_creates_three_reviewed_unscheduled_reels_and_reuses_them(self):
        for slug in pin.SHOTS:
            draft_id, score, reel = self.prepare(slug)
            self.assertEqual((draft_id, score, reel), self.prepare(slug))
            self.assertTrue((self.media / draft_id / "reel.mp4").is_file())
        self.assertEqual(self.review.call_count, 3)
        self.assertEqual(self.encoder.call_count, 3)
        rows = self.conn.execute("SELECT * FROM drafts").fetchall()
        self.assertEqual(len(rows), 3)
        for row in rows:
            reel = json.loads(row["reel"])
            self.assertEqual((row["kind"], row["status"], row["scheduled_for"]), ("reel", "pending", None))
            self.assertTrue(publish.held(row))
            self.assertFalse(publish.will_post(row["status"], row["review_score"], publish.held(row)))
            self.assertTrue(publish.rendered(row))
            self.assertEqual(reel["music"]["track_id"], TRACK["track_id"])
            self.assertEqual(reel["music"]["licence"], TRACK["licence"])
            self.assertEqual([b["start"] for b in reel["on_screen"]], [0, 3, 6, 9, 12, 15])
            self.assertEqual(reel["seconds"], 18)
        self.assertEqual(pin.spec("budget-bowl")["slides"][0]["text"], "Can this feed four on a budget?")

    def test_failed_frame_review_creates_no_reviewable_row_or_live_media(self):
        self.vision.return_value = {"status": "unavailable"}
        with self.assertRaisesRegex(pin.DraftBlocked, "rendered frame review"):
            self.prepare("start-here")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0], 0)
        self.assertFalse((self.media / pin.candidate_id("start-here")).exists())

    def test_replaces_both_shots_around_a_failed_transition_and_reviews_again(self):
        self.vision.side_effect = [
            {"status": "failed", "frames": [{"status": "failed", "second": 9.0}]},
            {"status": "passed", "frames": [], "reasons": []},
        ]
        _, _, reel = self.prepare("pick-a-swirl")
        self.assertEqual([c.args[-1] for c in self.slides.call_args_list], [1, 2, 3, 4, 5, 6, 3, 4])
        self.assertEqual(self.encoder.call_count, 2)
        self.assertEqual(reel["image_review"]["status"], "passed")

    def test_replaces_only_the_current_shot_when_the_render_does_not_crossfade(self):
        self.vision.side_effect = [
            {"status": "failed", "frames": [{"status": "failed", "second": 9.0}]},
            {"status": "passed", "frames": [], "reasons": []},
        ] * 2
        for slug, xfade in (("start-here", True), ("pick-a-swirl", False)):
            with self.subTest(slug=slug):
                self.slides.reset_mock()
                self.encoder.reset_mock()
                self.vision.reset_mock()
                _, _, reel = self.prepare(slug, xfade=xfade)
                self.assertEqual([c.args[-1] for c in self.slides.call_args_list], [1, 2, 3, 4, 5, 6, 4])
                self.assertEqual(self.encoder.call_count, 2)
                self.assertEqual(self.vision.call_count, 2)
                self.assertEqual(reel["image_review"]["status"], "passed")

    def test_single_start_here_run_does_not_touch_other_drafts_or_retry_a_failed_render(self):
        existing = [self.prepare(slug)[0] for slug in ("budget-bowl", "pick-a-swirl")]
        before = [dict(row) for row in self.conn.execute("SELECT * FROM drafts ORDER BY draft_id")]
        files = [(self.media / draft_id / "reel.mp4").stat() for draft_id in existing]
        self.encoder.reset_mock()
        self.vision.reset_mock()
        self.vision.return_value = {
            "status": "failed",
            "frames": [{"status": "failed", "second": 9.0, "reasons": ["black background"]}],
        }
        results, previews = pin.outputs(
            self.conn, self.media, self.scratch, None, None, TRACK, {"ffmpeg": "ffmpeg"}, NOW, only="start-here"
        )
        self.assertEqual(
            results, [{"slug": "start-here", "blocked": "rendered frame review: failed — 9s: black background"}]
        )
        self.assertEqual(previews, [])
        self.encoder.assert_called_once()
        self.assertTrue(self.encoder.call_args.args[3]["hard_cuts"])
        self.vision.assert_called_once()
        self.assertEqual(before, [dict(row) for row in self.conn.execute("SELECT * FROM drafts ORDER BY draft_id")])
        self.assertEqual(files, [(self.media / draft_id / "reel.mp4").stat() for draft_id in existing])
        self.assertFalse((self.media / pin.candidate_id("start-here")).exists())

    def test_preexisting_decision_is_untouched(self):
        draft_id, _, _ = self.prepare("start-here")
        with self.conn:
            self.conn.execute("UPDATE drafts SET status='rejected' WHERE draft_id=?", (draft_id,))
        with self.assertRaisesRegex(pin.DraftBlocked, "existing draft changed"):
            self.prepare("start-here")
        self.assertEqual(self.conn.execute("SELECT status FROM drafts").fetchone()[0], "rejected")

    def test_retries_interrupted_creates_and_replacements_without_using_orphaned_media(self):
        old, _, _ = self.prepare("start-here")
        insert = storage.insert_draft

        def interrupt(*args, **kwargs):
            insert(*args, **kwargs)
            raise SystemExit("interrupted before commit")

        def reuse(previous, folder, number, reviewer, ffmpeg):
            name, result = self.slide(None, None, None, folder, number)
            return name, result, False

        def replace():
            return pin.prepare(
                self.conn,
                self.media,
                self.scratch,
                "start-here",
                None,
                None,
                TRACK,
                {"ffmpeg": "ffmpeg"},
                NOW,
                replace_pending=True,
            )

        for draft_id, prepare in (
            (pin.candidate_id("budget-bowl"), lambda: self.prepare("budget-bowl")),
            (pin.candidate_id("start-here:full-bleed"), replace),
        ):
            with (
                self.subTest(draft_id=draft_id),
                patch.object(pin, "copy_reviewed_slide", side_effect=reuse),
            ):
                before = [tuple(row) for row in self.conn.execute("SELECT * FROM drafts ORDER BY draft_id")]
                with patch.object(storage, "insert_draft", side_effect=interrupt):
                    with self.assertRaisesRegex(SystemExit, "interrupted before commit"):
                        prepare()
                self.assertEqual(
                    before, [tuple(row) for row in self.conn.execute("SELECT * FROM drafts ORDER BY draft_id")]
                )
                orphan = self.media / draft_id / "reel.mp4"
                orphan.write_bytes(b"stale render")
                self.vision.reset_mock()
                self.assertEqual(prepare()[0], draft_id)
                self.vision.assert_called_once()
                self.assertEqual(orphan.read_bytes(), b"preview")
                self.assertEqual(
                    tuple(
                        self.conn.execute(
                            "SELECT status, scheduled_for FROM drafts WHERE draft_id=?", (draft_id,)
                        ).fetchone()
                    ),
                    ("pending", None),
                )
        self.assertEqual(
            self.conn.execute("SELECT status FROM drafts WHERE draft_id=?", (old,)).fetchone()[0], "rejected"
        )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM examples").fetchone()[0], 0)

    def test_does_not_reclaim_unmarked_media(self):
        final = self.media / pin.candidate_id("start-here")
        final.mkdir()
        media = final / "reel.mp4"
        media.write_bytes(b"unknown media")
        with self.assertRaisesRegex(pin.DraftBlocked, "draft directory already exists"):
            self.prepare("start-here")
        self.review.assert_not_called()
        self.assertEqual(media.read_bytes(), b"unknown media")

    def test_flat_bottom_matte_is_removed_but_textured_shadows_are_not(self):
        row = bytes([220, 150, 90] * pin.MATTE_SAMPLE_WIDTH)
        matte = bytes([23] * len(row))
        textured = bytes([10, 23, 32] * pin.MATTE_SAMPLE_WIDTH)
        self.assertEqual(pin.bottom_matte_content_height(row * 150 + matte * 42), 150)
        self.assertEqual(pin.bottom_matte_content_height(row * 150 + textured * 42), 192)

    def test_replacement_only_rejects_the_old_pin_after_review_and_insert(self):
        old, _, _ = self.prepare("start-here")
        self.prepare("budget-bowl")
        self.prepare("pick-a-swirl")
        new = pin.candidate_id("start-here:full-bleed")

        def reuse(previous, folder, number, reviewer, ffmpeg):
            name, result = self.slide(None, None, None, folder, number)
            return name, result, number == 1

        def replace():
            return pin.prepare(
                self.conn,
                self.media,
                self.scratch,
                "start-here",
                None,
                None,
                TRACK,
                {"ffmpeg": "ffmpeg"},
                NOW,
                retry_render=False,
                replace_pending=True,
            )

        def verify_old():
            self.assertFalse((self.media / new).exists())
            row = self.conn.execute("SELECT status,scheduled_for FROM drafts WHERE draft_id=?", (old,)).fetchone()
            self.assertEqual(tuple(row), ("pending", None))
            self.assertIsNone(self.conn.execute("SELECT decision FROM examples WHERE draft_id=?", (old,)).fetchone())

        with patch.object(pin, "copy_reviewed_slide", side_effect=reuse) as copy:
            self.vision.return_value = {"status": "failed"}
            with self.assertRaisesRegex(pin.DraftBlocked, "rendered frame review"):
                replace()
            verify_old()
            (self.scratch / new).rename(self.scratch / "failed-review")
            self.vision.return_value = {"status": "passed", "reasons": [], "frames": []}
            with patch.object(storage, "insert_draft", side_effect=RuntimeError("insert failed")):
                with self.assertRaisesRegex(RuntimeError, "insert failed"):
                    replace()
            verify_old()
            (self.scratch / new).rename(self.scratch / "failed-insert")
            draft_id, _, reel = replace()
            self.assertEqual(copy.call_count, 18)

        self.assertEqual((draft_id, reel["replaces"], reel["trimmed_shots"]), (new, old, [1]))
        rows = dict(self.conn.execute("SELECT draft_id, status FROM drafts"))
        self.assertEqual(
            rows,
            {
                old: "rejected",
                new: "pending",
                **{pin.candidate_id(slug): "pending" for slug in ("budget-bowl", "pick-a-swirl")},
            },
        )
        self.assertEqual(
            self.conn.execute("SELECT scheduled_for FROM drafts WHERE draft_id=?", (new,)).fetchone()[0], None
        )
        self.assertIsNone(self.conn.execute("SELECT decision FROM examples WHERE draft_id=?", (old,)).fetchone())
        self.assertEqual(analysis.learned_examples(self.conn)["rejected"], [])
        self.assertTrue(storage.decide_draft(self.conn, new, "rejected", NOW.isoformat()))
        self.assertEqual([example["draft_id"] for example in analysis.learned_examples(self.conn)["rejected"]], [new])

    def test_weak_text_review_never_renders_or_queues(self):
        self.review.side_effect = lambda ai, ctx, drafts, **kwargs: drafts[0].update(review_score=69)
        with self.assertRaisesRegex(pin.DraftBlocked, "text review did not pass"):
            self.prepare("start-here")
        self.encoder.assert_not_called()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0], 0)

    def test_all_replacements_reuse_slides_and_leave_only_three_pending_pins(self):
        originals = {slug: self.prepare(slug)[0] for slug in pin.SHOTS}
        self.encoder.reset_mock()
        self.vision.reset_mock()
        self.slides.reset_mock()

        def reuse(previous, folder, number, reviewer, ffmpeg):
            self.assertIn(previous.name, originals.values())
            name, result = self.slide(None, None, None, folder, number)
            return name, result, False

        def extract(argv):
            Path(argv[-1]).write_bytes(b"frame")

        with (
            patch.object(pin, "copy_reviewed_slide", side_effect=reuse) as copy,
            patch.object(pin.render, "_run", side_effect=extract),
        ):
            results, previews = pin.outputs(
                self.conn,
                self.media,
                self.scratch,
                None,
                None,
                TRACK,
                {"ffmpeg": "ffmpeg"},
                NOW,
                replace_pending=True,
            )

        replacement_ids = [result["draft_id"] for result in results]
        self.assertEqual([result["replaced_draft_id"] for result in results], list(originals.values()))
        self.assertEqual(len(previews), 3 * 8)
        self.assertEqual(copy.call_count, 18)
        self.slides.assert_not_called()
        self.assertEqual(self.encoder.call_count, 3)
        self.assertTrue(all(call.args[3]["hard_cuts"] for call in self.encoder.call_args_list))
        self.assertEqual(self.vision.call_count, 3)
        self.assertEqual(
            pin.campaign_snapshot(self.conn),
            {
                "pending_ids": sorted(replacement_ids),
                "rejected_ids": sorted(originals.values()),
                "scheduled_count": 0,
                "published_count": 0,
            },
        )

    def test_transient_text_review_retries_then_accepts_a_pass(self):
        error = pin.CloudflareError("Workers AI request failed (HTTP 503)")
        self.review.side_effect = [error, error, None]
        with patch.object(pin.time, "sleep") as backoff:
            pin.review_text(None, {}, {})
        self.assertEqual(self.review.call_count, 3)
        self.assertEqual([call.args[0] for call in backoff.call_args_list], [2, 4])

    def test_previews_read_the_scheduled_source_without_changing_rows_or_production_files(self):
        originals = {slug: self.prepare(slug)[0] for slug in pin.SHOTS}
        start = originals["start-here"]
        self.assertTrue(storage.decide_draft(self.conn, start, "approved", NOW.isoformat()))
        self.assertTrue(storage.decide_draft(self.conn, originals["pick-a-swirl"], "rejected", NOW.isoformat()))
        rows_before = list(self.conn.execute("SELECT * FROM drafts ORDER BY draft_id"))
        examples_before = list(self.conn.execute("SELECT * FROM examples ORDER BY draft_id"))
        mtimes_before = {path: path.stat().st_mtime_ns for path in self.media.glob("*/reel.mp4")}
        self.encoder.reset_mock()
        self.vision.reset_mock()
        self.slides.reset_mock()

        def reuse(previous, folder, number, reviewer, ffmpeg):
            name, result = self.slide(None, None, None, folder, number)
            return name, result, False

        with (
            closing(storage.connect(self.root / "test.sqlite3", read_only=True)) as read_only,
            tempfile.TemporaryDirectory(dir=self.root) as working,
            patch.object(pin, "copy_reviewed_slide", side_effect=reuse) as copy,
            patch.object(pin.render, "_run", side_effect=lambda argv: Path(argv[-1]).write_bytes(b"frame")),
        ):
            before = pin.campaign_snapshot(read_only)
            results, previews = pin.outputs(
                read_only,
                self.media,
                Path(working),
                None,
                None,
                TRACK,
                {"ffmpeg": "ffmpeg"},
                NOW,
                preview_only=True,
            )
            self.assertEqual(before, pin.campaign_snapshot(read_only))
            self.assertEqual(
                [(item["slug"], item["status"]) for item in results],
                [
                    ("start-here", "preview_only"),
                    ("budget-bowl", "preview_only"),
                ],
            )
            self.assertEqual([item["source_draft_id"] for item in results], [start, originals["budget-bowl"]])
            self.assertEqual(len(previews), 16)
            self.assertTrue(all(path.is_relative_to(working) and path.is_file() for path, _ in previews))
            self.assertEqual(copy.call_count, 12)
        self.assertEqual(rows_before, list(self.conn.execute("SELECT * FROM drafts ORDER BY draft_id")))
        self.assertEqual(examples_before, list(self.conn.execute("SELECT * FROM examples ORDER BY draft_id")))
        self.assertEqual(mtimes_before, {path: path.stat().st_mtime_ns for path in self.media.glob("*/reel.mp4")})
        self.slides.assert_not_called()
        self.assertEqual(self.encoder.call_count, 2)
        self.assertEqual(self.vision.call_count, 2)

    def test_text_review_stops_after_three_transient_attempts_or_one_permanent_failure(self):
        for message, attempts in (
            ("Workers AI returned no JSON reply", 3),
            ("Workers AI request failed (HTTP 403)", 1),
        ):
            with self.subTest(message=message), patch.object(pin.time, "sleep") as backoff:
                self.review.reset_mock()
                self.review.side_effect = pin.CloudflareError(message)
                with self.assertRaisesRegex(pin.DraftBlocked, f"attempts: {attempts}"):
                    self.prepare("start-here")
                self.assertEqual(self.review.call_count, attempts)
                self.assertEqual(backoff.call_count, attempts - 1)
                self.encoder.assert_not_called()
                self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0], 0)
