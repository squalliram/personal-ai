import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from command_centre_fixtures import Client, Clock, make_app, make_settings

from command_centre import sources
from command_centre.security import Permission
from instagram_agent import post_report, storage, trending_audio
from instagram_agent.graph import GraphClient

POSTED = datetime(2026, 12, 11, 16, 0, tzinfo=timezone.utc)
DRAFT = "0123456789abcdef"
SOUNDS = [
    {
        "title": "Last Christmas (Instrumental)",
        "artist": "Wham!",
        "trend": "My coffee sounded weird this morning",
        "fits": ["coffee", "winter"],
        "source": "https://later.com/blog/instagram-reels-trends/",
        "seen_on": "2026-11-27",
    },
    {
        "title": "Time",
        "artist": "Pink Floyd",
        "trend": "The sun is the same",
        "fits": ["throwback", "coffee", "winter"],
        "source": "https://later.com/blog/instagram-reels-trends/",
        "seen_on": "2026-10-01",
    },
]


class TrendingAudioTests(unittest.TestCase):
    def test_picks_the_freshest_best_match_and_never_a_stale_or_unrelated_sound(self):
        pick = trending_audio.pick("coffee Winter flat white", POSTED, SOUNDS)
        self.assertEqual((pick["title"], pick["artist"]), ("Last Christmas (Instrumental)", "Wham!"))
        self.assertNotIn("fits", pick)
        self.assertIsNone(trending_audio.pick("ramen", POSTED, SOUNDS))
        self.assertIsNone(trending_audio.pick("coffee", POSTED + timedelta(days=60), SOUNDS))

    def test_shipped_list_is_valid_and_sourced(self):
        entries = trending_audio.load()
        self.assertTrue(entries)
        raw = json.loads(trending_audio.FILE.read_text())
        self.assertEqual(len(entries), len(raw))
        refreshed_on = datetime(2026, 12, 23, tzinfo=timezone.utc)
        for entry in entries:
            self.assertIsNotNone(trending_audio.pick(entry["fits"][0], refreshed_on, [entry]))
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "t.json"
            bad.write_text(json.dumps([{**SOUNDS[0], "source": "http://x"}, {**SOUNDS[0], "seen_on": "soon"}, "x"]))
            self.assertEqual(trending_audio.load(bad), [])


class ApprovedSlotTests(unittest.TestCase):
    def test_late_approvals_wait_for_the_next_uk_peak(self):
        self.assertEqual(storage.approved_slot(None, "2026-12-11T14:00:00+00:00"), "2026-12-11T18:00+00:00")
        self.assertEqual(storage.approved_slot(None, "2026-12-11T00:30:00+00:00"), "2026-12-11T18:00+00:00")
        late = storage.approved_slot("2026-12-10T19:00+00:00", "2026-12-10T22:30:00+00:00")
        self.assertEqual(late, "2026-12-11T19:00+00:00")  # the slot's own peak hour, the next day
        self.assertEqual(storage.approved_slot(None, "2026-12-11T11:15:00+00:00"), "2026-12-11T18:00+00:00")
        self.assertEqual(storage.approved_slot(None, "2026-12-11T20:45:00+00:00"), "2026-12-12T18:00+00:00")
        made = "2026-12-11T19:45:00+00:00"  # the veto hour runs to 20:45, too close to the 21:00 close
        self.assertEqual(storage.approved_slot(None, "2026-12-11T20:00:00+00:00", made), "2026-12-12T18:00+00:00")
        early = "2026-12-11T14:30:00+00:00"
        self.assertEqual(storage.approved_slot(None, "2026-12-11T15:00:00+00:00", early), "2026-12-11T18:00+00:00")
        self.assertEqual(storage.approved_slot(None, "2026-03-28T21:00:00+00:00"), "2026-03-29T18:00+01:00")
        self.assertEqual(storage.approved_slot(None, "t1"), "t1")


class AppGraph(GraphClient):
    def __init__(self, media):
        super().__init__("IGtoken-secret", "17841408862128347")
        self.media, self.views = media, 120

    def get(self, path_or_url, params=None):
        if path_or_url.endswith("/media"):
            return {"data": self.media}
        if path_or_url.endswith("/insights"):
            names = params["metric"].split(",")
            values = {"views": self.views, "reach": 90, "likes": 6, "shares": 2, "saved": 1}
            return {"data": [{"name": n, "values": [{"value": v}]} for n, v in values.items() if n in names]}
        item = next(m for m in self.media if m["id"] == path_or_url)
        return {**item, "permalink": f"https://www.instagram.com/reel/{item['id']}/"}

    def post(self, path, params, *, retry=True):
        raise AssertionError("watching posts must never write to Instagram")


def reel(media_id, caption, at=POSTED, product="REELS"):
    stamp = at.strftime("%Y-%m-%dT%H:%M:%S+0000")
    return {
        "id": media_id,
        "caption": caption,
        "timestamp": stamp,
        "media_type": "VIDEO",
        "media_product_type": product,
    }


class AppPostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.conn = storage.connect(self.root / "instagram.sqlite3")
        self.addCleanup(self.conn.close)
        self.env = {"COMMAND_CENTRE_NOTIFICATIONS_DB": str(self.root / "notifications.sqlite3")}
        with self.conn:
            for draft_id, caption in ((DRAFT, "Cold night menu, sorted.\nThree bowls."), ("f" * 16, "Other one")):
                storage.insert_draft(
                    self.conn,
                    {
                        "draft_id": draft_id,
                        "category": "food",
                        "topic": "Cold night menu",
                        "slides": [{"text": "a"}, {"text": "b"}, {"text": "c"}],
                        "caption": caption,
                        "hashtags": ["#food"],
                        "review_score": 80,
                        "scheduled_for": "2026-12-11T16:00+00:00",
                        "kind": "reel",
                        "reel": {"render": "done", "file": "reel.mp4"},
                    },
                    "2026-12-11",
                    "2026-12-11T09:00:00+00:00",
                )
            self.conn.execute(
                "INSERT INTO publish_runs(draft_id,started_at,outcome,media_id) VALUES(?,?,?,?)",
                ("f" * 16, "2026-12-09T16:00:00+00:00", "published", "300"),
            )
            self.conn.execute("UPDATE drafts SET status='published', media_id='300' WHERE draft_id=?", ("f" * 16,))

    def test_app_posted_reel_is_linked_to_its_draft_and_tracked(self):
        graph = AppGraph(
            [
                reel("100", "Cold night menu, sorted!\nThree bowls. #food #cosy\nEdited further down in the app"),
                reel("200", "Something else entirely"),
                reel(
                    "250", "Cold night menu, sorted.\nThree bowls.", at=POSTED - timedelta(days=1)
                ),  # before the draft
                reel("260", "Cold night menu, sorted.\nA different reel."),  # same opening line only
                reel("300", "Ours, posted by the API"),
                reel("400", "Old reel", at=POSTED - timedelta(days=30)),
                reel("500", "A photo", product="FEED"),
            ]
        )
        self.assertEqual(post_report.discover(self.conn, graph, POSTED + timedelta(hours=1)), "app posts 4")
        row = self.conn.execute("SELECT status, media_id FROM drafts WHERE draft_id=?", (DRAFT,)).fetchone()
        self.assertEqual(tuple(row), ("published", "100"))
        flagged = [r[0] for r in self.conn.execute("SELECT media_id FROM posts WHERE app_posted=1 ORDER BY 1")]
        self.assertEqual(flagged, ["100", "200", "250", "260"])
        tracked = {r["media_id"]: (r["draft_id"], r["topic"]) for r in post_report.published(self.conn)}
        self.assertEqual(tracked["100"], (DRAFT, "Cold night menu"))
        self.assertEqual(tracked["200"], (None, "Reel posted from the app"))
        self.assertNotIn("400", tracked)
        self.assertEqual(sum(media_id == "300" for media_id in tracked), 1)
        self.assertEqual(post_report.discover(self.conn, graph, POSTED + timedelta(hours=2)), "app posts 0")

    def test_app_post_goes_to_the_draft_whose_whole_caption_matches(self):
        opening = "Cold night menu, sorted. " * 4
        with self.conn:
            for draft_id, rest, made in (("1" * 16, "Older one.", "08:00"), ("2" * 16, "Newer one.", "08:30")):
                storage.insert_draft(
                    self.conn,
                    {
                        "draft_id": draft_id,
                        "category": "food",
                        "topic": "Shared opening",
                        "slides": [{"text": "a"}, {"text": "b"}, {"text": "c"}],
                        "caption": opening + rest,
                        "hashtags": ["#food"],
                        "review_score": 80,
                        "scheduled_for": "2026-12-11T16:00+00:00",
                        "kind": "reel",
                        "reel": {"render": "done", "file": "reel.mp4"},
                    },
                    "2026-12-11",
                    f"2026-12-11T{made}:00+00:00",
                )
        post_report.discover(self.conn, AppGraph([reel("100", opening + "Older one. #food")]), POSTED)
        status = dict(
            self.conn.execute("SELECT draft_id, status FROM drafts WHERE draft_id IN (?,?)", ("1" * 16, "2" * 16))
        )
        self.assertEqual(status, {"1" * 16: "published", "2" * 16: "pending"})

    def test_a_draft_whose_api_attempt_failed_before_posting_still_links(self):
        draft = self.conn.execute("SELECT draft_id FROM drafts WHERE kind='reel'").fetchone()[0]
        with self.conn:
            self.conn.execute(
                "INSERT INTO publish_runs(draft_id,started_at,outcome,error) VALUES(?,?,'failed','upload')",
                (draft, "2026-12-11T15:00:00+00:00"),
            )
        post_report.discover(self.conn, AppGraph([reel("100", "Cold night menu, sorted!\nThree bowls. #food")]), POSTED)
        row = self.conn.execute("SELECT status, media_id FROM drafts WHERE draft_id=?", (draft,)).fetchone()
        self.assertEqual(tuple(row), ("published", "100"))

    def test_a_failed_early_check_does_not_fail_the_app_post_check(self):
        graph = AppGraph([reel("100", "Cold night menu, sorted!\nThree bowls.")])
        with patch.object(post_report, "pulses", side_effect=sqlite3.OperationalError("locked")):
            self.assertEqual(
                post_report.watch(self.conn, self.env, POSTED, graph), "app posts 1, pulses failed (OperationalError)"
            )

    def test_a_pulse_note_that_failed_to_store_is_sent_later_from_the_kept_check(self):
        graph = AppGraph([reel("100", "Cold night menu, sorted!\nThree bowls.")])
        post_report.discover(self.conn, graph, POSTED + timedelta(minutes=30))
        with patch.object(post_report, "notify", return_value=None):
            self.assertEqual(
                post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=4, minutes=45)), "pulses 0"
            )
        self.assertEqual(
            post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=5, minutes=15)), "pulses 1"
        )
        self.assertEqual(
            post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=5, minutes=30)), "pulses 0"
        )
        rows = self.conn.execute("SELECT checkpoint, views, notified FROM post_pulses").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("2h", 120, 1)])
        self.assertEqual(self.conn.execute("SELECT age_seconds FROM post_pulses").fetchone()[0], 17_100)
        with sqlite3.connect(self.root / "notifications.sqlite3") as notes:
            self.assertIn("Measured at 4h 45m 0s", notes.execute("SELECT title FROM notifications").fetchone()[0])

    def test_live_watch_measures_pulse_age_after_fetch_and_reuses_it_on_notification_retry(self):
        graph = AppGraph([reel("100", "Cold night menu, sorted!\nThree bowls.")])
        started = POSTED + timedelta(hours=2)
        finished = started + timedelta(seconds=17)
        current = started
        real_fetch = post_report.fetch

        def fetch(client, media_id):
            nonlocal current
            result = real_fetch(client, media_id)
            current = finished
            return result

        with (
            patch.object(post_report, "datetime", wraps=datetime) as clock,
            patch.object(post_report, "fetch", side_effect=fetch) as fetched,
        ):
            clock.now.side_effect = lambda _: current
            with patch.object(post_report, "notify", return_value=None):
                self.assertTrue(post_report.watch(self.conn, self.env, client=graph).endswith("pulses 0"))
            current = started + timedelta(minutes=15)
            graph.views = 999
            self.assertTrue(post_report.watch(self.conn, self.env, client=graph).endswith("pulses 1"))
            fetched.assert_called_once()
        stored = self.conn.execute("SELECT age_seconds, captured_at, views, notified FROM post_pulses").fetchone()
        self.assertEqual(tuple(stored), (7_217, finished.isoformat(), 120, 1))
        with sqlite3.connect(self.root / "notifications.sqlite3") as notes:
            self.assertIn("Measured at 2h 0m 17s", notes.execute("SELECT title FROM notifications").fetchone()[0])

    def test_pulses_report_each_new_reel_once_at_two_and_six_hours(self):
        graph = AppGraph([reel("100", "Cold night menu, sorted!\nThree bowls.")])
        post_report.discover(self.conn, graph, POSTED + timedelta(minutes=30))
        self.assertEqual(post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=1)), "pulses 0")
        self.assertEqual(post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=2)), "pulses 1")
        self.assertEqual(post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=3)), "pulses 0")
        self.assertEqual(post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=7)), "pulses 1")
        rows = self.conn.execute("SELECT media_id, checkpoint, views, shares FROM post_pulses ORDER BY 2").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("100", "2h", 120, 2), ("100", "6h", 120, 2)])
        with sqlite3.connect(self.root / "notifications.sqlite3") as notes:
            titles = [r[0] for r in notes.execute("SELECT title FROM notifications ORDER BY id")]
        self.assertTrue(titles[0].startswith("2h check: Cold night menu (reel, posted 11 Dec 16:00): 120 views"))
        self.assertIn("comparisons start", titles[0])

    def test_pulse_compares_with_earlier_reels_at_the_same_age(self):
        with self.conn:
            for media_id, views in (("1", 40), ("2", 60)):
                self.conn.execute(
                    "INSERT INTO post_pulses(media_id,checkpoint,captured_at,views) VALUES(?,?,?,?)",
                    (media_id, "2h", "2026-12-01T00:00:00+00:00", views),
                )
        graph = AppGraph([reel("100", "Cold night menu, sorted!")])
        post_report.discover(self.conn, graph, POSTED)
        post_report.pulses(self.conn, graph, self.env, POSTED + timedelta(hours=2))
        with sqlite3.connect(self.root / "notifications.sqlite3") as notes:
            title = notes.execute("SELECT title FROM notifications").fetchone()[0]
        self.assertIn("2.4x your usual views at 2h: ahead of your recent reels.", title)

    def test_watch_is_off_without_the_instagram_token(self):
        self.assertEqual(post_report.watch(self.conn, {}, POSTED), "watch off")


class AppVideoRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.media = self.root / "drafts"
        (self.media / DRAFT).mkdir(parents=True)
        self.add_draft(DRAFT)
        settings = make_settings(
            self.root, permission_ceiling=Permission.READ, instagram_db=self.root / "instagram.sqlite3",
            instagram_media=self.media,
        )  # fmt: skip
        self.client = Client(make_app(settings, clock=Clock(POSTED.timestamp())))
        self.client.login()

    def add_draft(self, draft_id, review="passed"):
        with closing(storage.connect(self.root / "instagram.sqlite3")) as conn, conn:
            storage.insert_draft(
                conn,
                {
                    "draft_id": draft_id,
                    "category": "food",
                    "topic": "Take",
                    "slides": [{"text": "a"}, {"text": "b"}, {"text": "c"}],
                    "caption": "Cosy.",
                    "hashtags": [],
                    "review_score": 80,
                    "kind": "reel",
                    "reel": {
                        "render": "done", "file": "reel.mp4", "app_file": "app.mp4",
                        "image_review": {"status": review},
                    },
                },
                "2026-12-11",
                "2026-12-11T08:00:00+00:00",
            )  # fmt: skip

    def get(self, draft=DRAFT):
        return self.client.request("GET", "/api/v1/instagram/app-video", query=f"draft={draft}")

    def test_serves_the_music_free_reel_then_the_plain_reel_by_id_only(self):
        self.assertEqual(self.get().status, 404)
        (self.media / DRAFT / "reel.mp4").write_bytes(b"with-music")
        self.assertEqual((self.get().status, self.get().body), (200, b"with-music"))
        (self.media / DRAFT / "app.mp4").write_bytes(b"music-free")
        response = self.get()
        self.assertEqual(
            (response.status, response.header("Content-Type"), response.body), (200, "video/mp4", b"music-free")
        )
        self.assertIn(self.get("../../etc").status, (400, 404))
        self.assertIn(self.get("zz").status, (400, 404))

    def test_the_kit_is_offered_only_for_a_reviewed_render(self):
        reel = {"render": "done", "file": "reel.mp4", "app_file": "app.mp4", "image_review": {"status": "pending"}}
        self.assertFalse(sources._reel(reel, POSTED)["app_video"])
        reel["image_review"]["status"] = "passed"
        self.assertTrue(sources._reel(reel, POSTED)["app_video"])

    def test_an_unreviewed_reel_is_never_handed_out(self):
        unreviewed = "fedcba9876543210"
        self.add_draft(unreviewed, review="pending")
        (self.media / unreviewed).mkdir()
        (self.media / unreviewed / "app.mp4").write_bytes(b"unreviewed")
        self.assertEqual(self.get(unreviewed).status, 404)
        with closing(storage.connect(self.root / "instagram.sqlite3")) as conn:
            self.assertEqual(storage.take_for_app(conn, unreviewed, POSTED.isoformat()), "not_reviewed")

    def test_taking_a_reel_for_the_app_marks_it_so_the_publisher_skips_it(self):
        settings = make_settings(
            self.root, permission_ceiling=Permission.RECOMMEND, instagram_db=self.root / "instagram.sqlite3",
            instagram_media=self.media,
        )  # fmt: skip
        client = Client(make_app(settings, clock=Clock(POSTED.timestamp())))
        client.login()
        take = lambda draft: client.request(  # noqa: E731
            "POST", "/api/v1/instagram/app-take", body={"draft_id": draft}, headers={"X-CSRF-Token": client.csrf}
        )
        first = take(DRAFT)
        self.assertEqual((first.status, first.json()), (200, {"draft_id": DRAFT, "manual": True}))
        self.assertEqual(take(DRAFT).status, 200)
        self.assertEqual(take("f" * 16).status, 404)
        self.assertEqual(take("../x").status, 400)
        with closing(sqlite3.connect(self.root / "instagram.sqlite3")) as conn:
            reel = json.loads(conn.execute("SELECT reel FROM drafts WHERE draft_id=?", (DRAFT,)).fetchone()[0])
        self.assertEqual(reel["manual_at"], "2026-12-11T16:00:00+00:00")
        self.assertEqual(
            self.client.request(
                "POST",
                "/api/v1/instagram/app-take",
                body={"draft_id": DRAFT},
                headers={"X-CSRF-Token": self.client.csrf},
            ).status,
            403,
        )

    def test_needs_a_session(self):
        anonymous = Client(
            make_app(make_settings(self.root, instagram_media=self.media), clock=Clock(POSTED.timestamp()))
        )
        self.assertEqual(anonymous.request("GET", "/api/v1/instagram/app-video", query=f"draft={DRAFT}").status, 401)

    def test_low_scoring_video_can_be_retrieved_only_for_an_existing_handoff(self):
        (self.media / DRAFT / "app.mp4").write_bytes(b"reviewed")
        stamp = POSTED.isoformat()
        with closing(storage.connect(self.root / "instagram.sqlite3")) as conn:
            with conn:
                conn.execute("UPDATE drafts SET review_score=69 WHERE draft_id=?", (DRAFT,))
            self.assertEqual(storage.take_for_app(conn, DRAFT, stamp), "not_reviewed")
            self.assertEqual(self.get().status, 404)
            with conn:
                conn.execute("UPDATE drafts SET review_score=80 WHERE draft_id=?", (DRAFT,))
            self.assertEqual(storage.take_for_app(conn, DRAFT, stamp), "ok")
            with conn:
                conn.execute("UPDATE drafts SET review_score=69 WHERE draft_id=?", (DRAFT,))
            self.assertEqual(
                storage.take_for_app(conn, DRAFT, (POSTED + timedelta(minutes=1)).isoformat()), "unchanged"
            )
        self.assertEqual((self.get().status, self.get().body), (200, b"reviewed"))

    def test_symlinked_video_is_not_served(self):
        (self.root / "secret.mp4").write_bytes(b"secret")
        (self.media / DRAFT / "app.mp4").symlink_to(self.root / "secret.mp4")
        self.assertEqual(self.get().status, 404)


if __name__ == "__main__":
    unittest.main()
