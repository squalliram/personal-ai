import io
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from command_centre_fixtures import Client, Clock, make_app, make_settings
from test_instagram_reels import REEL, Case, ReelAI
from test_instagram_uploads import Fixture, form, photo

from command_centre.security import Permission
from instagram_agent import drafts, music, publish, render, storage, uploads, video

NOW = datetime(2026, 11, 12, 10, 0, tzinfo=timezone.utc)
CAPS = {"ffmpeg": "/usr/bin/ffmpeg", "zoompan": True, "drawtext": True, "libx264": True, "aac": True}
CAPS.update(loudnorm=True, pillow=True)
MP3 = b"ID3\x04\0\0\0\0\0\0" + b"\xff\xfb" + b"\0" * 400
BEATS = [{"start": 0, "end": 2, "text": "Best espresso in Soho?"}, {"start": 2, "end": 6, "text": "Bar Italia, 9/10"}]


def photo_reel(**overrides):
    return {"source": "photos", "photos": 3, "seconds": 9.0, "hook": "Best espresso in Soho?", "on_screen": BEATS,
            "cover_ms": 500, "render": "pending", **overrides}  # fmt: skip


PROBE = render.capabilities.__wrapped__


def has_ffmpeg() -> bool:
    caps = PROBE()
    return render.can_render("photos", caps) and render.can_render("clip", caps)


class CapabilityTests(unittest.TestCase):
    def test_lists_filters_and_encoders_from_ffmpeg_output(self):
        filters = " T.. zoompan  V->V  Apply Zoom & Pan effect.\n ... drawtext  V->V  Draw text\n ... xfade VV->V Transition\n"
        encoders = " V..... libx264  libx264 H.264\n A..... aac  AAC (Advanced Audio Coding)\n"
        outputs = {"-filters": filters, "-encoders": encoders}
        run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, outputs[argv[2]], "")  # noqa: E731
        with patch.object(render, "find_tool", return_value="/usr/bin/ffmpeg"), patch.object(subprocess, "run", run):
            caps = render.capabilities.__wrapped__()
        self.assertTrue(caps["zoompan"] and caps["drawtext"] and caps["libx264"] and caps["aac"])
        self.assertTrue(caps["xfade"])
        self.assertFalse(caps["loudnorm"])

    def test_render_needs_x264_aac_text_and_zoompan_for_photos(self):
        self.assertTrue(render.can_render("photos", CAPS))
        self.assertFalse(render.can_render("photos", {**CAPS, "zoompan": False}))
        self.assertTrue(render.can_render("clip", {**CAPS, "zoompan": False}))
        self.assertTrue(render.can_render("clip", {**CAPS, "drawtext": False}))  # Pillow draws the text
        self.assertFalse(render.can_render("clip", {**CAPS, "drawtext": False, "pillow": False}))
        self.assertFalse(render.can_render("clip", {**CAPS, "libx264": False}))
        self.assertFalse(render.can_render("clip", {**CAPS, "ffmpeg": None}))

    def test_host_probe_reports_reel_features(self):
        from instagram_agent import host_probe

        with patch.object(render, "capabilities", return_value={**CAPS, "drawtext": False}):
            line = host_probe.reel_features()
        self.assertEqual(line, "reel render: zoompan yes, drawtext no, loudnorm yes, libx264 yes, aac yes, pillow yes")
        with patch.object(render, "capabilities", return_value={**CAPS, "ffmpeg": None}):
            self.assertEqual(host_probe.reel_features(), "reel render: no ffmpeg")


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.work = self.dir / ".render"
        self.work.mkdir()

    def test_photo_lengths_stay_between_7_and_30_seconds(self):
        self.assertEqual(render.photo_seconds(1), 3.0)
        self.assertEqual(render.photo_seconds(2), 3.0)
        self.assertEqual(render.photo_duration(1), 9.0)
        self.assertEqual(render.photo_duration(2), 9.0)
        self.assertEqual(render.photo_duration(0), 0.0)
        self.assertEqual(render.photo_seconds(10) * 10, 30.0)

    def test_ai_png_slides_and_owner_jpegs_use_the_same_photo_reel_path(self):
        (self.dir / "slide-1.png").write_bytes(b"png")
        (self.dir / "slide-2.jpg").write_bytes(b"jpeg")
        argv, _ = render.command(self.dir, photo_reel(photos=2), self.work, CAPS, None)
        self.assertIn(str(self.dir / "slide-1.png"), argv)
        self.assertIn(str(self.dir / "slide-2.jpg"), argv)

    def test_cycling_uses_three_second_segments_and_different_motion(self):
        for photos in (1, 2):
            argv, seconds = render.command(self.dir, photo_reel(photos=photos), self.work, CAPS, None)
            graph = argv[argv.index("-filter_complex") + 1]
            self.assertEqual(seconds, 9.0)
            self.assertEqual(graph.count("zoompan="), 3)
            self.assertIn(f"z='max({1 + render.ZOOM}-", graph)
            self.assertIn("z='min(1+", graph)
            self.assertEqual(argv.count(str(self.dir / "slide-1.png")), 3 if photos == 1 else 2)

    def test_xfade_rotates_transitions_at_three_second_offsets(self):
        argv, seconds = render.command(self.dir, photo_reel(photos=6), self.work, {**CAPS, "xfade": True}, None)
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertEqual(seconds, 18)
        self.assertEqual(graph.count("xfade="), 5)
        self.assertIn("transition=fade:duration=0.35:offset=3.0", graph)
        self.assertIn("transition=slideleft:duration=0.35:offset=6.0", graph)
        self.assertIn("transition=smoothup:duration=0.35:offset=9.0", graph)
        self.assertNotIn("concat=", graph)
        self.assertNotIn("fade=t=in", graph)
        self.assertIn("alpha='max(0.15,min(1,(t-0)/0.25))'", graph)

    def test_missing_xfade_layers_crossfades_and_slides_without_black_or_shortening(self):
        for photos in (1, 2, 6):
            with self.subTest(photos=photos):
                argv, seconds = render.command(self.dir, photo_reel(photos=photos), self.work, CAPS, None)
                graph = argv[argv.index("-filter_complex") + 1]
                count = render.photo_segments(photos)
                self.assertEqual(seconds, count * 3)
                self.assertIn(f"color=c=black:s=1080x1920:r=30:d={count * 3.0}", graph)
                self.assertEqual(graph.count("eof_action=pass"), count)
                self.assertNotIn("fade=t=out", graph)
                self.assertNotIn("xfade=", graph)
                self.assertNotIn("concat=", graph)
                segments = [part for part in graph.split(";") if "zoompan=" in part]
                self.assertNotIn("format=yuva420p", segments[0])
                for n in range(1, count):
                    self.assertIn(f"setpts=PTS-STARTPTS+{n * 3.0}/TB[v{n}]", graph)
                    entry = render.TRANSITIONS[(n - 1) % 3]
                    self.assertEqual("fade=t=in:st=0:d=0.35:alpha=1" in segments[n], entry == "fade")
                if count >= 4:
                    self.assertIn("overlay=x='main_w*pow(1-min(max((t-6.0)/0.35,0),1),3)':y=0", graph)
                    self.assertIn("overlay=x=0:y='main_h*pow(1-min(max((t-9.0)/0.35,0),1),3)'", graph)

    def test_only_explicit_ai_cover_framing_crops_photos(self):
        for framing, cropped in ((None, False), ("cover", True)):
            with self.subTest(framing=framing):
                reel = photo_reel()
                if framing:
                    reel["framing"] = framing
                argv, _ = render.command(self.dir, reel, self.work, CAPS, None)
                graph = argv[argv.index("-filter_complex") + 1]
                self.assertEqual("boxblur=" not in graph, cropped)
                self.assertEqual("overlay=(W-w)/2" not in graph, cropped)
                self.assertIn("crop=1080:1920", graph)
                self.assertIn("x=(w-text_w)/2", graph)
                self.assertIn("y=460", graph)

    def test_photo_reel_is_ken_burns_9_16_h264_aac_with_moov_first(self):
        argv, seconds = render.command(self.dir, photo_reel(), self.work, CAPS, None)
        self.assertEqual(seconds, 9.0)
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertEqual(graph.count("zoompan="), 3)
        self.assertIn("[canvas][v0]overlay=x=0:y=0", graph)
        self.assertIn("s=1080x1920", graph)
        self.assertEqual(graph.count("drawtext="), 3)  # the hook wraps to two lines
        self.assertIn("expansion=none", graph)
        for flag in ("libx264", "+faststart", "yuv420p", "-an"):
            self.assertIn(flag, argv)
        self.assertEqual((self.work / "text-0-0.txt").read_text(), "Best espresso in")

    def test_text_falls_back_to_pillow_pngs_without_drawtext(self):
        argv, _ = render.command(self.dir, photo_reel(), self.work, {**CAPS, "drawtext": False}, None)
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertNotIn("drawtext", graph)
        self.assertIn("[base][ink0]overlay=0:0:enable='between(t,0,2)'", graph)
        self.assertIn("fade=t=in:st=0:d=0.25:alpha=1", graph)
        self.assertTrue((self.work / "text-1.png").is_file())

    def test_clip_is_trimmed_with_beats_in_reel_time_and_music_mixed_under(self):
        reel = {**photo_reel(), "source": "clip", "source_file": "source.mp4", "seconds": 20.0}
        reel.update(trim={"in": 4.0, "out": 14.0}, music={"track_id": "a" * 16, "mix": "under"}, audio=True)
        reel["on_screen"] = [{"start": 4, "end": 6, "text": "Hook"}, {"start": 12, "end": 18, "text": "Late"}]
        argv, seconds = render.command(self.dir, reel, self.work, CAPS, self.dir / "track.mp3")
        self.assertEqual(seconds, 10.0)
        self.assertEqual(argv[argv.index("-ss") + 1 : argv.index("-ss") + 4], ["4.0", "-t", "10.0"])
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertIn("between(t,0.0,2.0)", graph)
        self.assertIn("between(t,8.0,10.0)", graph)  # cut at the trim's end
        self.assertIn("amix=inputs=2", graph)
        self.assertIn("loudnorm", graph)
        self.assertIn("afade=t=out:st=8.5", graph)
        self.assertEqual(argv[argv.index("-stream_loop") + 1], "-1")
        self.assertIn("aac", argv)

    def test_music_can_replace_the_audio_and_clips_keep_their_own_otherwise(self):
        reel = {**photo_reel(), "source": "clip", "source_file": "source.mp4", "seconds": 10.0, "audio": True}
        graph = render.command(self.dir, reel, self.work, CAPS, None)[0]
        self.assertIn("[0:a]aresample", ";".join(graph))
        reel["music"] = {"track_id": "a" * 16, "mix": "replace"}
        argv, _ = render.command(self.dir, reel, self.work, CAPS, self.dir / "t.mp3")
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertNotIn("[0:a]", graph)
        self.assertNotIn("amix", graph)

    def test_music_skips_loudnorm_when_ffmpeg_lacks_it(self):
        argv, _ = render.command(self.dir, photo_reel(), self.work, {**CAPS, "loudnorm": False}, self.dir / "t.mp3")
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertNotIn("loudnorm", graph)
        self.assertIn("afade", graph)

    def test_unsafe_paths_and_missing_hook_beat(self):
        with self.assertRaises(render.RenderError):
            render.command(self.dir / "it's", photo_reel(), self.dir / "it's", CAPS, None)
        beats = render._beats({**photo_reel(), "on_screen": [{"start": 3, "end": 5, "text": "Later"}]})
        self.assertEqual(beats[0], {"start": 0.0, "end": 2.0, "text": "Best espresso in Soho?"})


@unittest.skipUnless(has_ffmpeg(), "needs ffmpeg with libx264, aac, zoompan and a text renderer")
class RealRenderTests(Case):
    def test_hard_cut_captions_switch_on_the_same_frame_in_both_render_paths(self):
        folder = self.media / "d1"
        folder.mkdir(parents=True)
        for number in range(1, 4):
            (folder / f"slide-{number}.jpg").write_bytes(photo((600, 800)))
        beats = [{"start": 0, "end": 3, "text": "First caption"}, {"start": 3, "end": 6, "text": "Second caption"}]
        reel = photo_reel(photos=3, hard_cuts=True, on_screen=beats)
        caps = PROBE()
        for drawtext in (True, False):
            if not caps["drawtext" if drawtext else "pillow"]:
                continue
            with self.subTest(drawtext=drawtext):
                result = render.render(self.conn, self.media, "d1", reel, {**caps, "drawtext": drawtext})
                grey = subprocess.check_output(
                    [
                        caps["ffmpeg"],
                        "-v",
                        "error",
                        "-i",
                        str(folder / result["file"]),
                        "-vf",
                        "select=eq(n\\,89)+eq(n\\,90),scale=180:320,format=gray",
                        "-frames:v",
                        "2",
                        "-threads",
                        "1",
                        "-f",
                        "rawvideo",
                        "-",
                    ]
                )
                size = 180 * 320
                self.assertEqual(len(grey), 2 * size)
                for number, upper_visible in enumerate((True, False)):
                    frame = grey[number * size : (number + 1) * size]
                    upper = max(frame[: 180 * 140])
                    lower = max(frame[180 * 140 :])
                    self.assertEqual((upper > 210, lower > 210), (upper_visible, not upper_visible))

    def test_hard_cuts_keep_the_photo_visible_at_the_rendered_midpoint(self):
        folder = self.media / "d1"
        folder.mkdir(parents=True)
        source = photo((600, 800))
        for number in range(1, 7):
            (folder / f"slide-{number}.jpg").write_bytes(source)
        caps = {**PROBE(), "xfade": False}
        for hard_cuts in (False, True):
            reel = photo_reel(
                photos=6,
                hard_cuts=hard_cuts,
                on_screen=[{"start": 9, "end": 12, "text": "Caption over photo"}],
            )
            result = render.render(self.conn, self.media, "d1", reel, caps)
            rgb = subprocess.check_output(
                [
                    caps["ffmpeg"],
                    "-v",
                    "error",
                    "-ss",
                    "9",
                    "-i",
                    str(folder / result["file"]),
                    "-vf",
                    "scale=1:1",
                    "-frames:v",
                    "1",
                    "-pix_fmt",
                    "rgb24",
                    "-threads",
                    "1",
                    "-f",
                    "rawvideo",
                    "-",
                ]
            )
            self.assertEqual(len(rgb), 3)
            self.assertGreater(max(rgb), 150)  # a photo, never a black frame, at the cut or transition

    def test_default_photo_music_is_baked_into_the_reusable_reel_file(self):
        audio = io.BytesIO()
        with wave.open(audio, "wb") as track:
            track.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            track.writeframes(b"\0\0" * 44100)
        track_id = music.save(self.conn, self.media, "Test audio", "CC0", "", audio.getvalue(), NOW)
        jpeg = photo((600, 800))
        uploads.save(self.conn, self.media, "Coffee", [(jpeg, jpeg)], NOW, reel=True)
        upload = uploads.oldest(self.conn)
        draft = drafts.generate_from_upload(
            self.conn, ReelAI({**REEL, "music_track": track_id}), NOW, upload, self.media
        )
        draft_id = drafts.store_upload_draft(self.conn, draft, upload, self.media, NOW)
        reel = render.render(self.conn, self.media, draft_id, draft["reel"], PROBE())
        self.assertEqual((reel["render"], reel["file"], reel["music"]["mix"]), ("done", "reel.mp4", "replace"))
        facts, problems = video.check(self.media / draft_id / "reel.mp4")
        self.assertEqual(problems, [])
        self.assertEqual(facts["audio_codec"], "aac")
        self.assertIs(reel["has_audio"], False)  # an AAC stream filled with zeroes is still silent
        self.assertEqual(reel["app_file"], "app.mp4")
        facts, problems = video.check(self.media / draft_id / "app.mp4")
        self.assertEqual(problems, [])
        self.assertIsNone(facts.get("audio_codec"))
        self.assertEqual(facts["width"], 1080)
        with patch.object(render, "_audible", side_effect=render.RenderError("probe failed")) as probe:
            unverified = render.render(self.conn, self.media, draft_id, draft["reel"], PROBE())
        probe.assert_called_once()
        self.assertEqual(unverified["render"], "done")
        self.assertIsNone(unverified["has_audio"])
        self.assertTrue((self.media / draft_id / "reel.mp4").is_file())

    def test_renders_a_reel_that_meets_meta_spec(self):
        folder = self.media / "d1"
        folder.mkdir(parents=True)
        (folder / "slide-1.jpg").write_bytes(photo((600, 800)))
        caps = PROBE()
        for text_caps in (caps, {**caps, "drawtext": False}):
            reel = render.render(self.conn, self.media, "d1", photo_reel(photos=1, seconds=7.0), text_caps)
            self.assertEqual((reel["render"], reel["file"], reel["seconds"]), ("done", "reel.mp4", 9.0))
            self.assertEqual(reel["app_file"], "reel.mp4")  # no library music, so the same file posts from the app
            self.assertIs(reel["has_audio"], False)
            self.assertFalse((folder / "app.mp4").exists())
            facts, problems = video.check(folder / "reel.mp4")
            self.assertEqual(problems, [])
            self.assertEqual((facts["width"], facts["height"]), (1080, 1920))
            self.assertFalse((folder / ".render").exists())


class RenderDueTests(Case):
    def setUp(self):
        super().setUp()
        review = patch.object(
            render.image_review, "frames", return_value={"status": "passed", "frames": [], "reasons": []}
        )
        review.start()
        self.addCleanup(review.stop)

    def add_reel(self, reel):
        draft = {"kind": "reel", "category": "coffee", "topic": "Bar Italia", "angle": "", "caption": "Hi",
                 "slides": [], "hashtags": [], "reel": reel, "draft_id": "d" * 16,
                 "scheduled_for": "2026-11-12T18:00:00+00:00"}  # fmt: skip
        with self.conn:
            storage.insert_draft(self.conn, draft, "2026-11-12", NOW.isoformat())

    def reel(self):
        return json.loads(self.conn.execute("SELECT reel FROM drafts").fetchone()[0])

    def test_a_failing_render_retries_then_holds_the_reel(self):
        self.add_reel(photo_reel())
        told = []
        failing = patch.object(render, "render", side_effect=render.RenderError("ffmpeg failed (exit 1)"))
        with failing:
            for _ in range(render.ATTEMPTS):
                render.render_due(self.conn, self.media, lambda row, error, final: told.append((error, final)))
        self.assertEqual(self.reel()["render"], "failed")
        self.assertEqual(told[-1], ("ffmpeg failed (exit 1)", True))
        self.assertEqual([final for _, final in told], [False, False, True])
        [row] = self.conn.execute("SELECT * FROM drafts").fetchall()
        self.assertFalse(publish.rendered(row))

    def test_done_render_is_stored_and_postable_and_only_one_runs_at_once(self):
        self.add_reel(photo_reel())
        [row] = self.conn.execute("SELECT * FROM drafts").fetchall()
        self.assertFalse(publish.rendered(row))
        with patch.object(
            render, "render", side_effect=lambda c, m, d, reel: {**reel, "render": "done", "file": "reel.mp4"}
        ):
            self.assertEqual(render.render_due(self.conn, self.media, now=NOW), "rendered 1, failed 0")
        [row] = self.conn.execute("SELECT * FROM drafts").fetchall()
        self.assertTrue(publish.rendered(row))
        import fcntl

        with open(self.media / render.LOCK, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(render.render_due(self.conn, self.media), "render busy")

    def test_a_reel_made_after_its_window_posts_now_that_day_or_not_at_all(self):
        self.add_reel(photo_reel())
        told = []
        late = datetime(2026, 11, 12, 22, 0, tzinfo=timezone.utc)
        with patch.object(
            render, "render", side_effect=lambda c, m, d, reel: {**reel, "render": "done", "file": "reel.mp4"}
        ):
            render.render_due(self.conn, self.media, lambda row, error, final: told.append(error), now=late)
        self.assertEqual(self.conn.execute("SELECT scheduled_for FROM drafts").fetchone()[0], late.isoformat())
        self.assertEqual(told, [])
        with self.conn:
            self.conn.execute(
                "UPDATE drafts SET reel=?, scheduled_for=?", (json.dumps(photo_reel()), "2026-11-12T18:00:00+00:00")
            )
        with patch.object(
            render, "render", side_effect=lambda c, m, d, reel: {**reel, "render": "done", "file": "reel.mp4"}
        ):
            render.render_due(
                self.conn, self.media, lambda row, error, final: told.append(error), now=late + timedelta(hours=3)
            )
        self.assertIsNone(self.conn.execute("SELECT scheduled_for FROM drafts").fetchone()[0])
        self.assertEqual(told, ["it was made after its posting day ended"])

    def test_a_deleted_or_unlicensed_track_fails_the_render(self):
        (self.media / "x").mkdir(parents=True)
        with self.assertRaisesRegex(render.RenderError, "licence"):
            render.render(self.conn, self.media, "x", photo_reel(music={"track_id": "a" * 16}), CAPS)


class MusicTests(Case):
    def test_only_tracks_with_a_licence_are_saved_and_used(self):
        with self.assertRaises(music.MusicError) as caught:
            music.save(self.conn, self.media, "Song", "  ", "", MP3, NOW)
        self.assertEqual(caught.exception.code, "licence_required")
        with self.assertRaises(music.MusicError):
            music.save(self.conn, self.media, "Song", "CC0", "", b"not audio", NOW)
        track_id = music.save(self.conn, self.media, "Song", "Pixabay Content License", "pixabay.com", MP3, NOW)
        self.assertEqual([t["track_id"] for t in music.tracks(self.conn)], [track_id])
        self.assertEqual(music.usable_file(self.conn, self.media, track_id).name, "track.mp3")
        self.assertEqual(music.choice(track_id, "under", self.conn)["track_id"], track_id)
        self.assertEqual(music.choice("agents", "replace"), {"pick": "agents", "mix": "replace"})
        self.assertEqual(music.choice("", "under"), {"pick": "agents", "mix": "under"})
        self.assertEqual(music.choice(None, "replace"), {"pick": "agents", "mix": "replace"})
        self.assertEqual(music.choice("off", "under"), {"pick": "off"})
        for bad in (("f" * 16, "under"), (track_id, "loud"), ("../x", "under")):
            with self.assertRaises(music.MusicError):
                music.choice(*bad, conn=self.conn)
        self.assertTrue(music.delete(self.conn, self.media, track_id))
        self.assertIsNone(music.usable_file(self.conn, self.media, track_id))
        self.assertEqual(music.kind(b"RIFF\0\0\0\0WAVEfmt "), "wav")
        self.assertEqual(music.kind(b"\0\0\0\x20ftypM4A "), "m4a")


class ReelDraftRenderTests(Case):
    def test_fallback_keeps_24h_measurements_when_72h_has_no_measurements(self):
        tracks = [
            {
                "track_id": "a" * 16,
                "title": "Lo-fi",
                "licence": "CC0",
                "performance": {
                    "24h": {"mean_views": 1000, "mean_reach": 800},
                    "72h": {"mean_views": None, "mean_reach": None},
                },
            },
            {
                "track_id": "b" * 16,
                "title": "Acoustic",
                "licence": "CC0",
                "performance": {
                    "24h": {"mean_views": 100, "mean_reach": 80},
                },
            },
        ]
        draft = drafts._with_render({"reel": {}}, {}, {}, {"pick": "agents", "mix": "under"}, tracks)
        self.assertEqual(draft["reel"]["music"]["track_id"], "a" * 16)
        tracks[0]["performance"]["24h"] = {"mean_views": 0, "mean_reach": 0}
        tracks[0]["performance"]["72h"] = {"mean_views": 10000, "mean_reach": 8000}
        draft = drafts._with_render({"reel": {}}, {}, {}, {"pick": "agents", "mix": "under"}, tracks)
        self.assertEqual(draft["reel"]["music"]["track_id"], "b" * 16)

    def test_fallback_prefers_24h_and_uses_72h_only_when_24h_is_missing(self):
        tracks = [
            {
                "track_id": "a" * 16,
                "title": "Lo-fi",
                "licence": "CC0",
                "performance": {
                    "24h": {"mean_views": 100, "mean_reach": 80},
                    "72h": {"mean_views": 1000, "mean_reach": 800},
                },
            },
            {
                "track_id": "b" * 16,
                "title": "Acoustic",
                "licence": "CC0",
                "performance": {
                    "24h": {"mean_views": 200, "mean_reach": 160},
                },
            },
        ]
        for expected in ("b" * 16, "a" * 16):
            draft = drafts._with_render({"reel": {}}, {}, {}, {"pick": "agents", "mix": "under"}, tracks)
            self.assertEqual(draft["reel"]["music"]["track_id"], expected)
            tracks[0]["performance"].pop("24h", None)

    def test_missing_photo_choice_defaults_to_agents_and_replace(self):
        track_id = music.save(self.conn, self.media, "Warm coffee lo-fi", "CC0", "", MP3, NOW)
        jpeg = photo()
        uploads.save(self.conn, self.media, "Coffee", [(jpeg, jpeg)], NOW, reel=True)
        ai = ReelAI({**REEL, "music_track": track_id})
        with patch.object(ai, "chat_json", wraps=ai.chat_json) as chat:
            draft = drafts.generate_from_upload(self.conn, ai, NOW, uploads.oldest(self.conn), self.media)
        self.assertEqual(
            draft["reel"]["music"],
            {"track_id": track_id, "mix": "replace", "title": "Warm coffee lo-fi", "licence": "CC0"},
        )
        payload = json.loads(chat.call_args_list[0].args[1])
        self.assertEqual(
            payload["music_tracks"], [{"track_id": track_id, "title": "Warm coffee lo-fi", "performance": {}}]
        )
        self.assertIn("upbeat, energetic, catchy", ai.calls[0])
        self.assertIn("strongest past reel views/reach", ai.calls[0])

    def test_clips_default_to_agents_under_and_explicit_off_survives(self):
        track_id = music.save(self.conn, self.media, "Lo-fi", "CC0", "", MP3, NOW)
        clip_id = self.waiting_clip()
        for choice in (None, music.choice("off", "under")):
            with self.subTest(choice=choice):
                self.conn.execute("UPDATE clips SET music=?", (json.dumps(choice) if choice else None,))
                clip = self.conn.execute("SELECT * FROM clips WHERE clip_id=?", (clip_id,)).fetchone()
                ai = ReelAI({**REEL, "music_track": track_id})
                draft = drafts.generate_from_clip(self.conn, ai, NOW, clip, rendered=True, media_dir=self.media)
                if choice:
                    self.assertNotIn("music", draft["reel"])
                    self.assertNotIn("music_tracks", ai.calls[0])
                else:
                    self.assertEqual(draft["reel"]["music"]["mix"], "under")
                    self.assertEqual(draft["reel"]["music"]["track_id"], track_id)

    def test_photo_off_empty_library_and_unusable_tracks_do_not_add_music(self):
        jpeg = photo()
        upload_id = uploads.save(self.conn, self.media, "Coffee", [(jpeg, jpeg)], NOW, reel=True)
        track_id = None
        for scenario in ("empty", "off", "missing_file", "malformed_choice"):
            with self.subTest(scenario=scenario):
                if scenario == "off":
                    track_id = music.save(self.conn, self.media, "Lo-fi", "CC0", "", MP3, NOW)
                    self.conn.execute("UPDATE uploads SET music=?", (json.dumps(music.choice("off", "replace")),))
                elif scenario == "missing_file":
                    music.usable_file(self.conn, self.media, track_id).unlink()
                    self.conn.execute("UPDATE uploads SET music=NULL")
                elif scenario == "malformed_choice":
                    self.conn.execute("UPDATE uploads SET music='not json'")
                upload = self.conn.execute("SELECT * FROM uploads WHERE upload_id=?", (upload_id,)).fetchone()
                ai = ReelAI({**REEL, "music_track": track_id})
                draft = drafts.generate_from_upload(self.conn, ai, NOW, upload, self.media)
                self.assertNotIn("framing", draft["reel"])
                self.assertNotIn("music", draft["reel"])
                self.assertNotIn("music_tracks are", ai.calls[0])

    def test_performance_is_track_specific_and_separated_by_checkpoint(self):
        track_id = music.save(self.conn, self.media, "Lo-fi", "CC0", "", MP3, NOW)
        other_id = music.save(self.conn, self.media, "Acoustic", "CC0", "", MP3, NOW)
        for number, (track, views, reach, checkpoint, captured) in enumerate(
            [
                (track_id, 100, 80, "24h", "today"),
                (track_id, 300, None, "24h", "today"),
                (track_id, 900, 700, "72h", "today"),
                (other_id, 0, 0, "24h", "today"),
                (track_id, 9999, 9999, "24h", None),
            ]
        ):
            draft = drafts.normalise_reel_draft(REEL, 10)
            draft.update(draft_id=f"{number:016x}", reel={"music": {"track_id": track}})
            storage.insert_draft(self.conn, draft, "2026-11-12", NOW.isoformat())
            self.conn.execute(
                "INSERT INTO post_reports(media_id,checkpoint,draft_id,views,reach,captured_at) VALUES(?,?,?,?,?,?)",
                (str(number), checkpoint, draft["draft_id"], views, reach, captured),
            )
        by_id = {t["track_id"]: t for t in music.for_reel(self.conn, self.media)}
        self.assertEqual(
            by_id[track_id]["performance"]["24h"],
            {"reels": 2, "mean_views": 200, "views_samples": 2, "mean_reach": 80, "reach_samples": 1},
        )
        self.assertEqual(by_id[track_id]["performance"]["72h"]["mean_views"], 900)
        self.assertEqual(by_id[other_id]["performance"]["24h"]["mean_views"], 0)
        clip_id = self.waiting_clip()
        clip = self.conn.execute("SELECT * FROM clips WHERE clip_id=?", (clip_id,)).fetchone()
        ai = ReelAI({**REEL, "music_track": other_id})
        with patch.object(ai, "chat_json", wraps=ai.chat_json) as chat:
            draft = drafts.generate_from_clip(self.conn, ai, NOW, clip, rendered=True, media_dir=self.media)
        payload = json.loads(chat.call_args_list[0].args[1])
        self.assertEqual(
            {t["track_id"]: t for t in payload["music_tracks"]}[track_id]["performance"], by_id[track_id]["performance"]
        )
        self.assertEqual(draft["reel"]["music"]["track_id"], other_id)
        for invalid in (None, "f" * 16, [track_id]):
            draft = drafts.generate_from_clip(
                self.conn, ReelAI({**REEL, "music_track": invalid}), NOW, clip, rendered=True, media_dir=self.media
            )
            self.assertEqual(draft["reel"]["music"]["track_id"], track_id)

    def test_photos_marked_as_a_reel_become_a_rendered_reel_with_the_agents_music_pick(self):
        track_id = music.save(self.conn, self.media, "Lo-fi", "YouTube Audio Library: no attribution", "", MP3, NOW)
        jpeg = photo()
        upload_id = uploads.save(self.conn, self.media, "Bar Italia, 9/10", [(jpeg, jpeg)] * 3, NOW,
                                 reel=True, music={"pick": "agents", "mix": "under"})  # fmt: skip
        upload = uploads.oldest(self.conn)
        ai = ReelAI({**REEL, "music_track": track_id})
        draft = drafts.generate_from_upload(self.conn, ai, NOW, upload, self.media)
        self.assertIn("9-second reel", ai.calls[0])
        self.assertIn("music_track", ai.calls[0])
        self.assertEqual(draft["kind"], "reel")
        reel = draft["reel"]
        self.assertEqual((reel["source"], reel["photos"], reel["render"], reel["seconds"]), ("photos", 3, "pending", 9))
        self.assertEqual(reel["music"]["track_id"], track_id)
        draft_id = drafts.store_upload_draft(self.conn, draft, upload, self.media, NOW)
        self.assertTrue((self.media / draft_id / "slide-3.jpg").is_file())
        self.assertFalse(uploads.is_waiting(self.conn, upload_id))

    def test_agents_cannot_pick_a_track_outside_the_library(self):
        jpeg = photo()
        uploads.save(
            self.conn, self.media, "x", [(jpeg, jpeg)], NOW, reel=True, music={"pick": "agents", "mix": "under"}
        )
        draft = drafts.generate_from_upload(
            self.conn,
            ReelAI({**REEL, "music_track": "f" * 16}),
            NOW,
            uploads.oldest(self.conn),
            self.media,
        )
        self.assertNotIn("music", draft["reel"])
        odd = drafts.generate_from_upload(
            self.conn, ReelAI({**REEL, "music_track": ["x"]}), NOW, uploads.oldest(self.conn), self.media
        )
        self.assertNotIn("music", odd["reel"])

    def test_a_rendered_clip_keeps_its_source_and_gets_the_agents_trim(self):
        clip_id = self.waiting_clip()
        clip = self.conn.execute("SELECT * FROM clips WHERE clip_id=?", (clip_id,)).fetchone()
        ai = ReelAI({**REEL, "in_seconds": 1, "out_seconds": 8})
        draft = drafts.generate_from_clip(self.conn, ai, NOW, clip, rendered=True)
        self.assertIn("burned into", ai.calls[0])
        self.assertEqual(draft["reel"]["trim"], {"in": 1.0, "out": 8.0})
        self.assertEqual(drafts._trim({"in_seconds": 5, "out_seconds": 6}, 10.0), {"in": 0.0, "out": 10.0})
        draft_id = drafts.store_clip_draft(self.conn, draft, clip, self.media, NOW + timedelta(minutes=1))
        reel = json.loads(self.conn.execute("SELECT reel FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()[0])
        self.assertEqual((reel["source_file"], reel["render"]), ("source.mp4", "pending"))
        self.assertNotIn("file", reel)
        self.assertTrue((self.media / draft_id / "source.mp4").is_file())


class MusicApiTests(Fixture):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for export checks")
    def test_photo_reels_keep_slide_exports_when_posting_is_manual(self):
        script = (Path(__file__).resolve().parents[1] / "command_centre/static/app.js").read_text()
        function = script[script.index("  function postKit(") : script.index("  function publishNote(")]
        harness = (
            """
const assert = require('node:assert/strict');
function el(tag, attrs, ...children) { return {tag, attrs, children:children.flat().filter(Boolean), addEventListener(){}}; }
const slideUrl = (draft, n) => `slide/${n}`;
function links(node) { return !node || typeof node !== 'object' ? [] :
  [...(node.tag === 'a' ? [node] : []), ...node.children.flatMap(links)]; }
"""
            + function
            + """
const draft = {kind:'reel', reel:{source:'photos'}, slides:[{format:'jpg'}, {format:'png'}]};
assert.deepEqual(links(postKit(draft)).map(link => link.attrs.href), ['slide/1', 'slide/2']);
assert.equal(links(postKit({...draft, reel:{source:'clip'}})).length, 0);
"""
        )
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for card checks")
    def test_photo_reel_cards_show_each_slide_and_keep_the_reel_script(self):
        script = (Path(__file__).resolve().parents[1] / "command_centre/static/app.js").read_text()
        function = script[script.index("  function visualReview(") : script.index("  const MAX_PHOTOS")]
        harness = (
            """
const assert = require('node:assert/strict');
function el(tag, attrs, ...children) { return {tag, attrs, children: children.flat().filter(Boolean), addEventListener() {}}; }
const card = (title, ...children) => el('card', {title}, ...children);
const reelScript = () => el('script', {});
const slideUrl = (draft, n) => `slide/${draft.draft_id}/${n}`;
const keyValues = () => null, when = x => x, publishNote = () => null;
const muted = text => el('p', {}, text), DRAFT_STATUS = {};
function nodes(node, tag) { return !node || typeof node !== 'object' ? [] :
  [...(node.tag === tag ? [node] : []), ...node.children.flatMap(child => nodes(child, tag))]; }
"""
            + function
            + """
const base = {draft_id:'abc', kind:'reel', status:'published', hashtags:[],
  slides:[{text:'First'}, {text:'Second'}], reel:{source:'photos'}};
for (const note of [undefined, 'Owner note']) {
  const tree = draftCard({...base, note}, false, true);
  assert.deepEqual(nodes(tree, 'img').map(n => n.attrs.src), ['slide/abc/1', 'slide/abc/2']);
  assert.deepEqual(nodes(tree, 'img').map(n => n.attrs.alt), ['First', 'Second']);
  assert.equal(nodes(tree, 'script').length, 1);
}
assert.equal(nodes(draftCard({...base, reel:{source:'clip'}}, false, true), 'img').length, 0);
assert.equal(nodes(draftCard({...base, slides:[]}, false, true), 'img').length, 0);
assert.equal(nodes(draftCard({...base, kind:'carousel', reel:null}, false, true), 'img').length, 2);
for (const status of ['pending', 'passed', 'failed', 'unavailable']) {
  const review = {status, slides:[{slide:1, attempts:[{status:'failed', reasons:['floating spoon']}]}],
    frames:[{second:4.5, status:'passed', reasons:[]}]};
  const tree = draftCard({...base, status:'pending', reel:{source:'photos', image_review:review}}, true, true);
  const approve = nodes(tree, 'button').find(n => n.children[0] === 'Approve');
  assert.equal(Boolean(approve.disabled), status !== 'passed');
  assert.ok(JSON.stringify(tree).includes('floating spoon'));
  assert.ok(JSON.stringify(tree).includes('Frame 4.5 s: passed'));
}
assert.equal(nodes(visualReview({status:'unavailable'}), 'summary')[0].children[0], 'Image sanity review: unavailable');
"""
        )
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_photo_reel_control_is_always_on_and_approval_hold_remains(self):
        script = (Path(__file__).resolve().parents[1] / "command_centre/static/app.js").read_text()
        self.assertIn('name: "reel", checked: "", disabled: ""', script)
        self.assertIn("Always a reel + Story", script)
        self.assertIn("Hold for my approval", script)
        self.assertNotIn("One carousel draft", script)
        self.assertNotIn("Make it a reel", script)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for form checks")
    def test_background_refresh_preserves_changed_music_choices(self):
        script = (Path(__file__).resolve().parents[1] / "command_centre/static/app.js").read_text()
        check = script[
            script.index("    const unsent = ") : script.index("    if (background && (editing || unsent)) return;")
        ]
        harness = (
            """
const assert = require('node:assert/strict');
function hasUnsent(fields) {
  const $ = () => ({querySelectorAll(selector) {
    assert.ok(selector.includes('form.ig-upload select'));
    return fields;
  }});
"""
            + check
            + """
  return unsent;
}
function select(value, options) { return {value, options, matches: () => true}; }
const music = [{value: 'off', defaultSelected: false}, {value: 'agents', defaultSelected: true}, {value: 'track', defaultSelected: false}];
assert.equal(hasUnsent([]), false);
assert.equal(hasUnsent([select('agents', music)]), false);
assert.equal(hasUnsent([select('off', music)]), true);
assert.equal(hasUnsent([select('track', music)]), true);
const mix = [{value: 'under', defaultSelected: false}, {value: 'replace', defaultSelected: false}];
assert.equal(hasUnsent([select('under', mix)]), false);
assert.equal(hasUnsent([select('replace', mix)]), true);
assert.equal(hasUnsent([{files: [], matches: () => false}]), false);
assert.equal(hasUnsent([{files: ['photo'], matches: () => false}]), true);
assert.equal(hasUnsent([{value: '', matches: () => false}]), false);
assert.equal(hasUnsent([{value: 'Coffee', matches: () => false}]), true);
"""
        )
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_form_defaults_and_off_are_stored_for_photos_and_clips(self):
        client = self.client()
        for choice in (None, "off"):
            with self.subTest(choice=choice):
                raw, content_type = form(files=[photo()])
                fields = [("reel", "1")] + ([("music", choice)] if choice else [])
                extra = "".join(
                    f'--XyZ\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields
                ).encode()
                response = self.post(client, "/api/v1/instagram/uploads", extra + raw, content_type)
                self.assertEqual(response.status, 200, response.body)
                with sqlite3.connect(self.db) as conn:
                    picked = json.loads(
                        conn.execute(
                            "SELECT music FROM uploads WHERE upload_id=?", (response.json()["upload_id"],)
                        ).fetchone()[0]
                    )
                self.assertEqual(picked, {"pick": "off"} if choice else {"pick": "agents", "mix": "replace"})
                body = {"note": "Coffee", "size": 10000, **({"music": choice} if choice else {})}
                response = client.request(
                    "POST", "/api/v1/instagram/clips", body=body, headers={"X-CSRF-Token": client.csrf}
                )
                self.assertEqual(response.status, 200, response.body)
                with sqlite3.connect(self.db) as conn:
                    picked = json.loads(
                        conn.execute(
                            "SELECT music FROM clips WHERE clip_id=?", (response.json()["clip_id"],)
                        ).fetchone()[0]
                    )
                self.assertEqual(picked, {"pick": "off"} if choice else {"pick": "agents", "mix": "under"})

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for form checks")
    def test_forms_preselect_agents_and_submit_explicit_off(self):
        script = (Path(__file__).resolve().parents[1] / "command_centre/static/app.js").read_text()
        function = script[script.index("  function musicChoice(") : script.index("  function uploadCard(")]
        harness = (
            """
const assert = require('node:assert/strict');
function el(tag, attrs, ...children) {
  const node = {tag, attrs, children};
  if (tag === 'select') node.value = (children.find(c => c && 'selected' in c.attrs) || children[0]).attrs.value;
  return node;
}
"""
            + function
            + """
for (const music of [[], [{track_id: '123', title: 'Lo-fi'}]]) {
  for (const clips of [false, true]) {
    const form = musicChoice({music}, 'test', clips);
    assert.deepEqual(form.values(), {music: 'agents', mix: clips ? 'under' : 'replace'});
    const select = form.node.children.find(c => c && c.tag === 'select');
    select.value = 'off';
    assert.equal(form.values().music, 'off');
  }
}
"""
        )
        result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def client(self):
        settings = make_settings(
            self.root, permission_ceiling=Permission.RECOMMEND, instagram_db=self.db, instagram_media=self.media
        )
        client = Client(make_app(settings, clock=Clock()))
        client.login()
        return client

    def track_form(self, licence="CC0", data=MP3, boundary="XyZ"):
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in (("title", "Lo-fi"), ("licence", licence), ("source", "pixabay.com"))
        ]
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="track"; filename="t.mp3"\r\n\r\n'
        parts.append(head.encode() + data + b"\r\n")
        return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"

    def post(self, client, path, raw, content_type):
        headers = {"X-CSRF-Token": client.csrf}
        return client.request("POST", path, raw=raw, content_type=content_type, headers=headers)

    def test_owner_adds_lists_uses_and_deletes_a_licensed_track(self):
        client = self.client()
        refused = self.post(client, "/api/v1/instagram/music", *self.track_form(licence=""))
        self.assertEqual((refused.status, refused.json()["error"]), (400, "licence_required"))
        added = self.post(client, "/api/v1/instagram/music", *self.track_form())
        self.assertEqual(added.status, 200, added.body)
        track_id = added.json()["track_id"]
        data = client.request("GET", "/api/v1/instagram/drafts").json()
        self.assertEqual([(t["track_id"], t["licence"]) for t in data["music"]], [(track_id, "CC0")])
        raw, content_type = form(files=[photo()])
        extra = "".join(
            f'--XyZ\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in
            (("reel", "1"), ("music", track_id), ("mix", "under"))
        ).encode()  # fmt: skip
        response = self.post(client, "/api/v1/instagram/uploads", extra + raw, content_type)
        self.assertEqual(response.status, 200, response.body)
        self.assertTrue(response.json()["reel"])
        row = sqlite3.connect(self.db).execute("SELECT reel, music FROM uploads").fetchone()
        self.assertEqual((row[0], json.loads(row[1])["track_id"]), (1, track_id))
        unknown = extra.replace(track_id.encode(), b"f" * 16) + raw
        self.assertEqual(self.post(client, "/api/v1/instagram/uploads", unknown, content_type).status, 400)
        gone = client.request(
            "POST", "/api/v1/instagram/music/delete", body={"track_id": track_id}, headers={"X-CSRF-Token": client.csrf}
        )
        self.assertEqual(gone.status, 200, gone.body)
        self.assertEqual(client.request("GET", "/api/v1/instagram/drafts").json()["music"], [])
