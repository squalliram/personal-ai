import fcntl
import importlib.util
import io
import json
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from instagram_agent import music, publish, storage

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "queue-owner-photo-reel.py"
SPEC = importlib.util.spec_from_file_location("queue_owner_photo_reel", SCRIPT)
job = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(job)
NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)
REVIEW_STILL = job.image_review.check
REVIEW_FRAMES = job.image_review.frames
REVIEW_TEXT = job.drafts.review


class OwnerPhotoReelTests(unittest.TestCase):
    def temp_dir(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def start_patch(self, target, name, **options):
        replacement = patch.object(target, name, **options)
        mock = replacement.start()
        self.addCleanup(replacement.stop)
        return mock

    def setUp(self):
        root = self.temp_dir()
        self.media = root / "media"
        self.media.mkdir()
        self.bundle = root / "inputs"
        self.bundle.mkdir()
        self.manifest = {
            "topic": "Restaurant review",
            "caption": "An honest review at @restaurant.",
            "owner_note": "Birthday dinner with good food, drinks were OK.",
            "hashtags": ["#LondonFood"],
            "beats": ["Birthday dinner?", "Great vibe", "Good food", "Drinks were OK"],
        }
        self.write_manifest()
        for i in range(1, 5):
            (self.bundle / f"slide-{i}.jpg").write_bytes(b"\xff\xd8\xff" + bytes([i]))
        self.conn = storage.connect(root / "test.sqlite3")
        self.addCleanup(self.conn.close)
        self.text = self.start_patch(job.drafts, "review", side_effect=self.score)
        self.slides = self.start_patch(job.image_review, "check", return_value={"status": "passed"})
        self.frames = self.start_patch(job.image_review, "frames", return_value={"status": "passed", "frames": []})
        self.encoder = self.start_patch(job.render, "render", side_effect=self.encode)

    def write_manifest(self):
        (self.bundle / "draft.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    @staticmethod
    def score(ai, context, candidates, *, rules, strict_response):
        candidates[0].update(review_score=84, review_notes="Accurate review")

    def encode(self, conn, scratch, draft_id, reel, caps, *, pass_fds):
        path = music.usable_file(conn, scratch, reel["music"]["track_id"])
        self.assertIsNotNone(path)
        (scratch / draft_id / "reel.mp4").write_bytes(b"test-video")
        return {**reel, "file": "reel.mp4", "render": "done", "seconds": 12}

    def add_track(self):
        return music.save(self.conn, self.media, "Morning Lap", "CC0 1.0", "", b"ID3test", NOW)

    def queue(self, *, bundle=None, reviewer=None, runtime=None):
        return job.queue(
            self.conn,
            self.media,
            bundle or self.bundle,
            NOW,
            runtime=runtime or (lambda: (None, reviewer, {"ffmpeg": "ffmpeg"})),
        )

    def assert_not_queued(self):
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0], 0)
        self.assertFalse(any(p.is_dir() and p.name != music.FOLDER for p in self.media.iterdir()))

    def test_queues_only_a_reviewed_licensed_pending_reel_without_a_slot(self):
        track_id = self.add_track()
        result = self.queue()
        self.assertEqual(result, self.queue())
        self.assertEqual(result["music"]["track_id"], track_id)
        self.assertEqual(result["text_review_score"], 84)
        self.assertEqual(result["image_review"], "passed")
        row = self.conn.execute("SELECT * FROM drafts").fetchone()
        self.assertEqual((row["status"], row["scheduled_for"], row["decided_at"]), ("pending", None, None))
        self.assertEqual(row["caption"], self.manifest["caption"])
        self.assertEqual(row["hashtags"], "#LondonFood")
        self.assertTrue(publish.held(row))
        self.assertEqual(Path(result["video"]).read_bytes(), b"test-video")
        self.text.assert_called_once()
        self.assertEqual(self.slides.call_count, 4)
        self.frames.assert_called_once()
        self.encoder.assert_called_once()

    def test_no_eligible_track_does_not_create_a_draft(self):
        with self.assertRaisesRegex(job.DraftBlocked, "No existing licensed track") as blocked:
            self.queue()
        self.assertEqual(blocked.exception.status, 81)
        self.assert_not_queued()
        self.text.assert_not_called()

    def test_retry_preserves_the_intake_receipt_and_current_owner_decisions(self):
        self.add_track()
        queued = self.queue()
        draft_id = queued["draft_id"]
        held = {"status": "pending", "scheduled_for": None, "hold": True}
        self.assertEqual(queued["intake"], held)

        def unavailable():
            raise job.DraftBlocked("Review and rendering unavailable.")

        storage.hold_reel(self.conn, draft_id, False)
        released = self.queue(runtime=unavailable)
        self.assertFalse(released["hold"])
        self.assertEqual(released["intake"], held)

        stamp = NOW.isoformat()
        for decision in ("approved", "rejected"):
            self.assertTrue(storage.decide_draft(self.conn, draft_id, decision, stamp))
            replay = self.queue(runtime=unavailable)
            self.assertEqual(replay["status"], decision)
            self.assertEqual(replay["scheduled_for"], storage.approved_slot(None, stamp))  # midnight: next peak
            self.assertFalse(replay["hold"])
            self.assertEqual(replay["intake"], held)
            self.assertEqual(replay["video"], queued["video"])
        self.encoder.assert_called_once()
        self.text.assert_called_once()

    def test_replay_reaps_only_abandoned_render_staging(self):
        self.add_track()
        queued = self.queue()
        prefix = job.RENDER_STAGING_PREFIX
        stale = self.media / f"{prefix}deadbeef"
        stale.mkdir()
        (stale / "slide-1.jpg").write_bytes(b"abandoned photo")
        final = Path(queued["video"]).parent
        link = self.media / f"{prefix}feedbeef"
        link.symlink_to(final, target_is_directory=True)
        unrelated = self.media / f"{prefix}keep"
        unrelated.mkdir()

        self.assertEqual(self.queue(), queued)
        self.assertFalse(stale.exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(unrelated.is_dir())
        self.assertTrue(Path(queued["video"]).is_file())
        self.encoder.assert_called_once()

    def test_media_worker_inherits_the_queue_lock(self):
        self.add_track()

        def encode(*args, pass_fds):
            self.assertEqual(len(pass_fds), 1)
            job.render._run(
                [
                    sys.executable,
                    "-c",
                    "import os, sys; os.fstat(int(sys.argv[1]))",
                    str(pass_fds[0]),
                ],
                pass_fds=pass_fds,
            )
            with (self.media / job.LOCK).open("r") as competing:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self.encode(*args, pass_fds=pass_fds)

        self.encoder.side_effect = encode
        self.assertEqual(self.queue()["status"], "pending")

    def test_busy_worker_prevents_staging_cleanup(self):
        stale = self.media / f"{job.RENDER_STAGING_PREFIX}deadbeef"
        stale.mkdir()
        with (self.media / job.LOCK).open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(job.DraftBlocked, "media is busy"):
                self.queue()
        self.assertTrue(stale.is_dir())
        self.text.assert_not_called()

    def test_media_worker_supervisor_enforces_the_deadline(self):
        with (self.media / job.LOCK).open("w") as lock:
            self.start_patch(job.render, "TIMEOUT", new=1)
            with self.assertRaisesRegex(job.render.RenderError, "took over"):
                job.render._run([sys.executable, "-c", "import time; time.sleep(60)"], pass_fds=(lock.fileno(),))

    def test_failed_frame_review_does_not_create_a_draft(self):
        self.add_track()
        self.frames.return_value = {"status": "failed"}
        with self.assertRaisesRegex(job.DraftBlocked, "Rendered frame review: failed") as blocked:
            self.queue()
        self.assertEqual(blocked.exception.status, 82)
        self.assert_not_queued()

    def test_edited_stills_and_rendered_frames_use_the_no_people_policy(self):
        self.add_track()
        seen = []
        test_case = self

        class Reviewer:
            def chat_json(self, prompt, request, *, images):
                test_case.assertIn("Reject any person or body part", prompt)
                surface = json.loads(request)["surface"]
                seen.append(surface)
                return (
                    {"pass": False, "reasons": ["Visible hand"]}
                    if surface == "reel frame"
                    else {"pass": True, "reasons": []}
                )

        self.slides.side_effect = REVIEW_STILL
        self.frames.side_effect = REVIEW_FRAMES
        self.start_patch(
            job.render, "_run", side_effect=lambda args, *, pass_fds: Path(args[-1]).write_bytes(b"\xff\xd8\xff")
        )
        with self.assertRaisesRegex(job.DraftBlocked, "Rendered frame review: failed"):
            self.queue(reviewer=Reviewer())
        self.assertEqual(seen, ["generated slide photo"] * 4 + ["reel frame"] * 3)
        self.assert_not_queued()

    def test_failed_text_review_does_not_render_or_create_a_draft(self):
        self.add_track()
        self.text.side_effect = lambda ai, context, candidates, **kwargs: candidates[0].update(review_score=30)
        with self.assertRaisesRegex(job.DraftBlocked, "Text review did not pass"):
            self.queue()
        self.encoder.assert_not_called()
        self.assert_not_queued()

    def test_caps_the_publishing_caption_at_five_hashtags(self):
        self.manifest["hashtags"] = [f"#tag{i}" for i in range(6)]
        self.write_manifest()
        with self.assertRaisesRegex(job.DraftBlocked, "up to five"):
            self.queue()
        self.assert_not_queued()

    def test_caption_limit_counts_separator_and_hashtags_before_review(self):
        maximum_caption = job.drafts.MAX_CAPTION - len("\n\n" + " ".join(self.manifest["hashtags"]))
        self.manifest["caption"] = "x" * maximum_caption
        self.write_manifest()
        self.assertEqual(job.load_bundle(self.bundle)[0]["caption"], self.manifest["caption"])

        self.manifest["caption"] += "x"
        self.write_manifest()
        with self.assertRaisesRegex(job.DraftBlocked, "Caption and hashtags exceed 2200"):
            self.queue()
        self.text.assert_not_called()
        self.assert_not_queued()

    def test_private_bundle_allows_only_named_draft_files(self):
        wire = self.bundle.parent / "input.zip"
        unpacked = self.bundle.parent / "unpacked"
        unpacked.mkdir()
        with ZipFile(wire, "w") as archive:
            for path in self.bundle.iterdir():
                archive.write(path, path.name)
        job.unpack_bundle(wire, unpacked)
        self.assertEqual(job.load_bundle(unpacked), job.load_bundle(self.bundle))

        with ZipFile(wire, "a") as archive:
            archive.writestr("../escaped", "unsafe")
        with self.assertRaisesRegex(job.DraftBlocked, "Invalid private bundle entry"):
            job.unpack_bundle(wire, unpacked)
        self.assertFalse((unpacked.parent / "escaped").exists())

    def test_private_bundle_rejects_an_extra_or_missing_photo(self):
        for slides in (range(1, 6), range(1, 4)):
            with self.subTest(slides=slides):
                root = self.temp_dir()
                wire = root / "input.zip"
                unpacked = root / "unpacked"
                unpacked.mkdir()
                with ZipFile(wire, "w") as archive:
                    archive.write(self.bundle / "draft.json", "draft.json")
                    for i in slides:
                        archive.writestr(f"slide-{i}.jpg", b"\xff\xd8\xff" + bytes([i]))
                with self.assertRaisesRegex(job.DraftBlocked, "private bundle contents|exactly one sequential JPEG"):
                    job.unpack_bundle(wire, unpacked)
                    self.queue(bundle=unpacked)
        self.text.assert_not_called()
        self.assert_not_queued()

    def test_private_host_artifact_contains_readback_and_the_rendered_mp4(self):
        self.add_track()
        result = self.queue()
        output = io.BytesIO()
        job.write_artifact(result, output)
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            self.assertEqual(archive.getnames(), ["results.json", "reel.mp4"])
            self.assertEqual(json.load(archive.extractfile("results.json")), result)
            self.assertEqual(archive.extractfile("reel.mp4").read(), b"test-video")

    def test_review_failures_return_private_artifacts_without_inserting_a_draft(self):
        track_id = self.add_track()
        self.text.side_effect = REVIEW_TEXT
        self.slides.side_effect = REVIEW_STILL
        self.frames.side_effect = REVIEW_FRAMES
        self.start_patch(
            job.render, "_run", side_effect=lambda args, *, pass_fds: Path(args[-1]).write_bytes(b"\xff\xd8\xff")
        )
        cases = [
            ("text", "rejection", {"reviews": [{"score": 27, "notes": "Weak hook"}]}, "Weak hook"),
            ("text", "provider_error", job.AIError("Text API unavailable"), "Text API unavailable"),
            ("text", "provider_error", {"reviews": []}, "Text review provider did not return a valid score."),
            ("still", "rejection", {"pass": False, "reasons": ["Visible hand"]}, "Visible hand"),
            ("still", "provider_error", job.AIError("Vision API unavailable"), "Vision API unavailable"),
            ("rendered_frame", "rejection", {"pass": False, "reasons": ["Bad overlay"]}, "Bad overlay"),
            ("rendered_frame", "provider_error", job.AIError("Frame API unavailable"), "Frame API unavailable"),
            (
                "rendered_frame",
                "rejection",
                (
                    {"pass": False, "reasons": ["Visible reflection"]},
                    job.AIError("Frame provider timeout"),
                    {"pass": True, "reasons": []},
                ),
                "Visible reflection",
            ),
        ]
        paths = {"data/instagram.sqlite3": self.bundle.parent / "test.sqlite3", "data/instagram/drafts": self.media}
        for stage, kind, verdict, reason in cases:
            with self.subTest(stage=stage, kind=kind):
                replies = iter(verdict) if isinstance(verdict, tuple) else None

                def reply(prompt, request, *, images=None, stage=stage, verdict=verdict, replies=replies):
                    surface = None if images is None else json.loads(request)["surface"]
                    selected = {None: "text", "generated slide photo": "still", "reel frame": "rendered_frame"}
                    if selected[surface] == stage:
                        result = next(replies) if replies is not None else verdict
                        if isinstance(result, Exception):
                            raise result
                        return result
                    return {"reviews": [{"score": 90}]} if images is None else {"pass": True, "reasons": []}

                with (
                    io.TextIOWrapper(io.BytesIO(), encoding="utf-8") as stdout,
                    patch.object(sys, "argv", [str(SCRIPT), "--artifact", str(self.bundle)]),
                    patch.object(sys, "stdout", stdout),
                    patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
                    patch.object(job, "Path", side_effect=lambda path: paths.get(path, Path(path))),
                    patch.object(job, "creation_runtime", return_value=(self, self, {"ffmpeg": "ffmpeg"})),
                    patch.object(self, "chat_json", side_effect=reply, create=True),
                    patch.object(job.os, "umask"),
                ):
                    with self.assertRaises(SystemExit) as raised:
                        job.main()
                    self.assertEqual(raised.exception.code, 87)
                    self.assertEqual(stderr.getvalue(), "")
                    stdout.buffer.seek(0)
                    with tarfile.open(fileobj=stdout.buffer, mode="r:gz") as archive:
                        result = json.load(archive.extractfile("results.json"))
                        if stage == "rendered_frame":
                            self.assertEqual(result["video"], "reel.mp4")
                            self.assertEqual(archive.getnames(), ["results.json", "reel.mp4"])
                            self.assertEqual(archive.extractfile("reel.mp4").read(), b"test-video")
                            self.assertEqual(len(result["review"]["frames"]), 3)
                        else:
                            self.assertIsNone(result["video"])
                            self.assertEqual(archive.getnames(), ["results.json"])
                self.assertEqual(result["status"], "review_failed")
                self.assertFalse(result["inserted"])
                self.assertIsNone(result["scheduled_for"])
                self.assertEqual(result["music"], {"track_id": track_id, "title": "Morning Lap", "licence": "CC0 1.0"})
                self.assertEqual(result["review"]["stage"], stage)
                self.assertEqual(result["review"]["failure"], kind)
                self.assertIn(reason, result["review"]["reasons"])
                if isinstance(verdict, tuple):
                    error = result["review"]["frames"][1]
                    self.assertEqual(error["failure"], "provider_error")
                    self.assertEqual(error["reasons"], ["Frame provider timeout"])
                if stage == "text":
                    self.assertEqual(result["review"]["score"], 27 if kind == "rejection" else None)
                if stage == "still":
                    self.assertEqual(result["review"]["slide"], 1)
                self.assert_not_queued()

    def test_artifact_mode_uses_only_fixed_exit_codes(self):
        private = "private provider response"
        cases = [
            (job.DraftBlocked(private), 85),
            *((job.DraftBlocked(private, status=status), status) for status in (80, 81, 82, 84)),
            (job.AIError(private), 82),
            (job.render.RenderError(private), 83),
            (RuntimeError(private), 86),
        ]
        with (
            patch.object(sys, "argv", [str(SCRIPT), "--artifact", str(self.bundle)]),
            patch.object(Path, "is_file", return_value=True),
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "is_symlink", return_value=False),
            patch.object(job.sqlite3, "connect"),
            patch.object(job.os, "umask"),
            patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
            patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
        ):
            for error, status in cases:
                with (
                    self.subTest(status=status),
                    patch.object(job, "queue", side_effect=error),
                    self.assertRaises(SystemExit) as raised,
                ):
                    job.main()
                self.assertEqual(raised.exception.code, status)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")

    def test_artifact_setup_manifest_and_write_failures_are_silent(self):
        root = self.temp_dir()
        db = root / "data/instagram.sqlite3"
        output = io.BytesIO()
        with (
            patch.object(sys, "argv", [str(SCRIPT), "--artifact", str(self.bundle)]),
            patch.object(job, "Path", side_effect=lambda path: root / path),
            patch.object(job.sqlite3, "connect"),
            patch.object(job.os, "umask"),
            patch.object(sys, "stdout", io.TextIOWrapper(output, encoding="utf-8")) as stdout,
            patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
        ):
            with self.assertRaises(SystemExit) as setup:
                job.main()
            self.assertEqual(setup.exception.code, 80)

            (root / "data/instagram/drafts").mkdir(parents=True)
            db.touch()
            (self.bundle / "draft.json").write_text('{"owner_note": "private incomplete JSON"', encoding="utf-8")
            with self.assertRaises(SystemExit) as manifest:
                job.main()
            self.assertEqual(manifest.exception.code, 85)

            with (
                patch.object(job, "queue", return_value={}),
                patch.object(job, "write_artifact", side_effect=OSError("private preview path")) as writer,
                self.assertRaises(SystemExit) as artifact,
            ):
                job.main()
            self.assertEqual(artifact.exception.code, 84)
            writer.assert_called_once_with({}, output)
            stdout.flush()
            self.assertEqual(output.getvalue(), b"")
            self.assertEqual(stderr.getvalue(), "")
