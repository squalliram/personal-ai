"""Prepare the three owner-requested pins without a posting slot or Instagram calls."""

import argparse
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from instagram_agent import cli, drafts, image_review, music, render, storage
from instagram_agent.cloudflare_client import CloudflareError
from instagram_agent.openai_client import AIError, image_extension
from octopus_energy.cli import load_env

CAMPAIGN = "searchtok-pins-2026-12-01"
MEDIA_MARKER = ".searchtok-draft"
PREVIEW_SLUGS = ("start-here", "budget-bowl")
RULES = (
    "Review this UK cosy weeknight cooking Reel, not a carousel. It has six three-second shots, "
    "shows the finished food immediately and uses food-only stills and instrumental audio. "
    "No price claims without evidence, no people, no hands, no floating objects. A good opening needs fewer than eight words."
)
BASE = (
    "Food photography in warm amber window light on the same rustic dark oak table, tactile British home cooking, "
    "natural portions and believable ceramic dishes. Frame for a full-screen mobile 9:16 centre crop. "
    "Keep food away from the bottom fifth, which is for an overlay. No text, logos or labels."
)
SHOTS = {
    "start-here": (
        "Start here",
        "Cold outside, cosy inside: a proper bowl and something sweet.\n"
        "Soup or crumble first? Save this for later and follow for cosy weeknight ideas.",
        "EastLondonFood CosyRecipes WeeknightDinners SoupSeason UKHomeCooking",
        (
            (
                "Dinner sorted. Cosy starts here.",
                "Overhead view of a cream bowl of leek and potato soup, a mushroom-cheddar toastie and a small apple crumble ramekin arranged vertically.",
            ),
            (
                "Seasonal UK staples",
                "Overhead still life of two whole leeks, three unpeeled potatoes and two apples on a dark wooden board.",
            ),
            (
                "A proper cosy bowl",
                "Close overhead view of pale leek and potato soup resting in a simple matte enamel pot. Clean rim, flat soup surface, oak tabletop.",
            ),
            (
                "Easy weeknight dinners",
                "Close view of two cut halves of a golden mushroom and melted cheddar toastie resting on a dark ceramic plate.",
            ),
            (
                "Small-batch bakes",
                "Single finished golden apple crumble in a cream ceramic ramekin on the oak table, with a few real crumbs at the edge.",
            ),
            (
                "Follow for cosy dinners",
                "Low overhead view of leek and potato soup, a crisp mushroom-cheddar toastie and a small finished crumble, all fully resting on the table.",
            ),
        ),
    ),
    "budget-bowl": (
        "Budget bowl",
        "Leek, potato and stock make a silky weeknight bowl.\n"
        "Would you top yours with chives or pepper? Save this for later.",
        "BudgetMealsUK LeekAndPotatoSoup SoupSeason CosyRecipes UKHomeCooking",
        (
            (
                "Can this feed four on a budget?",
                "Four small cream ceramic bowls of pale silky leek and potato soup on oak, one bowl in clear focus at the front.",
            ),
            (
                "300g leeks + 500g potatoes",
                "Chopped leeks and peeled diced potatoes in two neat piles on a wood board, with a single unwrapped stock cube at the rear.",
            ),
            (
                "Soften in 1 tbsp oil",
                "Close view of chopped pale green leeks just softening in an enamel pot on a hob, with natural sheen and a clear pot rim.",
            ),
            (
                "750ml stock · simmer until soft",
                "Top-down view of cubed potatoes and sliced leeks in pale simmering stock in a pot resting level on a hob.",
            ),
            (
                "Blend smooth · season to taste",
                "Glossy, silky leek and potato soup in one cream ceramic bowl, with a few chives and pepper resting on the soup surface.",
            ),
            (
                "Four cosy bowls",
                "Four full small off-white ceramic bowls of pale leek and potato soup in two neat rows, with finely chopped chives.",
            ),
        ),
    ),
    "pick-a-swirl": (
        "Pick a swirl",
        "Same cosy carrot soup, three very different finishes.\n"
        "Which one gets your vote: A, B or C? Save this for later.",
        "SoupSeason CarrotSoup CosyRecipes EastLondonFood UKHomeCooking",
        (
            (
                "Which swirl wins? Be honest.",
                "Three small identical bowls of smooth orange carrot soup in a vertical arrangement, with distinct cream garnishes: spiral, three dots and a thin circular ring.",
            ),
            (
                "Same carrot soup",
                "One clean white ceramic bowl of smooth orange carrot soup, completely plain without any garnish, centred directly overhead.",
            ),
            (
                "A · Spiral",
                "Single white ceramic bowl of orange carrot soup centred directly overhead. One thin white cream spiral curls in towards the centre; no other garnish.",
            ),
            (
                "B · Three dots",
                "Single white ceramic bowl of orange carrot soup centred directly overhead. Exactly three small separate white cream dots run in a gently curving line; no other garnish.",
            ),
            (
                "C · Halo",
                "Single white ceramic bowl of orange carrot soup centred directly overhead. One thin white cream line forms a closed circular ring near the middle; no other garnish.",
            ),
            (
                "A, B or C?",
                "Three identical white ceramic bowls of orange carrot soup arranged vertically. Top: a cream spiral. Middle: three white cream dots. Bottom: a single thin white cream ring.",
            ),
        ),
    ),
}


class DraftBlocked(RuntimeError):
    pass


def spec(slug):
    topic, caption, tags, shots = SHOTS[slug]
    return {
        "category": "food",
        "topic": topic,
        "caption": caption,
        "hashtags": [f"#{tag}" for tag in tags.split()],
        "slides": [{"text": text, "image_prompt": f"{scene} {BASE}"} for text, scene in shots],
        "kind": "reel",
    }


def candidate_id(slug):
    return hashlib.sha256(f"{CAMPAIGN}:{slug}".encode()).hexdigest()[:16]


def generate_slide(ai, reviewer, slide, folder, number):
    for _ in range(3):
        data = drafts._image(ai, slide)
        result = image_review.check(reviewer, data)
        if result["status"] == "passed":
            name = f"slide-{number}.{image_extension(data)}"
            (folder / name).write_bytes(data)
            return name, result
        if result["status"] == "unavailable":
            raise DraftBlocked(f"shot {number}: vision review unavailable")
    raise DraftBlocked(f"shot {number}: vision review did not pass")


MATTE_SAMPLE_WIDTH, MATTE_SAMPLE_HEIGHT = 96, 192


def bottom_matte_content_height(rgb):
    stride = MATTE_SAMPLE_WIDTH * 3
    if len(rgb) != stride * MATTE_SAMPLE_HEIGHT:
        raise DraftBlocked("could not inspect source framing")
    height = MATTE_SAMPLE_HEIGHT
    while height:
        row = rgb[(height - 1) * stride : height * stride]
        if max(row) > 40 or max(row) - min(row) > 10:
            break
        height -= 1
    if height < MATTE_SAMPLE_HEIGHT * 0.6:
        raise DraftBlocked("too much of the source image is flat dark matte")
    return height if MATTE_SAMPLE_HEIGHT - height >= 10 else MATTE_SAMPLE_HEIGHT


def copy_reviewed_slide(previous, folder, number, reviewer, ffmpeg):
    for extension in ("jpg", "png"):
        source = previous / f"slide-{number}.{extension}"
        if not source.is_symlink() and source.is_file():
            break
    else:
        raise DraftBlocked(f"old shot {number} not found")
    target = folder / source.name
    command = [ffmpeg, "-v", "error", "-i", str(source)]
    try:
        rgb = subprocess.check_output(
            [
                *command,
                "-vf",
                f"scale={MATTE_SAMPLE_WIDTH}:{MATTE_SAMPLE_HEIGHT}",
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-",
            ],
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        raise DraftBlocked(f"could not inspect old shot {number}") from None
    height = bottom_matte_content_height(rgb)
    trimmed = height != MATTE_SAMPLE_HEIGHT
    if trimmed:
        render._run(
            [
                *command,
                "-vf",
                f"crop=iw:trunc(ih*{height}/{MATTE_SAMPLE_HEIGHT * 2})*2:0:0",
                "-frames:v",
                "1",
                "-update",
                "1",
                str(target),
            ]
        )
    else:
        shutil.copyfile(source, target)
    result = image_review.check(reviewer, target.read_bytes())
    if result["status"] != "passed":
        raise DraftBlocked(f"old shot {number} visual review: {result['status']}")
    return target.name, result, trimmed


def rerender_shots(visual, count, each, *, crossfade):
    selected = set()
    for frame in visual["frames"]:
        if frame["status"] != "failed":
            continue
        seconds = frame["second"]
        shot = min(int(seconds / each), count - 1)
        selected.add(shot)
        if crossfade and shot and seconds - shot * each <= render.TRANSITION:
            selected.add(shot - 1)
    return sorted(selected)


def review_text(ai, context, draft):
    for attempt in range(1, 4):
        try:
            drafts.review(ai, context, [draft], rules=RULES)
            return
        except CloudflareError as exc:
            error = str(exc)
            http = re.search(r"\(HTTP (\d{3})\)$", error)
            status = int(http[1]) if http else None
            transient = status in (408, 425, 429) or (status is not None and 500 <= status < 600)
            transient |= error in (
                "Workers AI returned no result",
                "Workers AI returned no JSON reply",
                "Workers AI request failed (TimeoutError)",
            )
            if not transient or attempt == 3:
                raise DraftBlocked(f"text review: {error} (attempts: {attempt})") from None
            time.sleep(2**attempt)


def owns_media(folder):
    marker = folder / MEDIA_MARKER
    if folder.is_symlink() or marker.is_symlink() or not marker.is_file():
        return False
    try:
        return marker.read_text(encoding="utf-8") == f"{CAMPAIGN}:{folder.name}\n"
    except (OSError, ValueError):
        return False


def commit_draft(conn, folder, final, draft, previous, now):
    (folder / MEDIA_MARKER).write_text(f"{CAMPAIGN}:{final.name}\n", encoding="utf-8")
    day, stamp = now.astimezone(drafts.LONDON).date().isoformat(), now.isoformat()
    with (final.parent / f".{CAMPAIGN}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if conn.execute("SELECT 1 FROM drafts WHERE draft_id=?", (draft["draft_id"],)).fetchone():
            raise DraftBlocked("draft appeared during review; left untouched")
        if final.exists() or final.is_symlink():
            if not owns_media(final):
                raise DraftBlocked("draft directory already exists; left untouched")
            final.rename(folder.with_name(f"{final.name}.orphaned"))
        folder.rename(final)
        try:
            if previous is not None:
                if not storage.replace_unscheduled_draft(conn, previous, draft, day, stamp):
                    raise DraftBlocked("old draft changed during review; left untouched")
            else:
                with conn:
                    storage.insert_draft(conn, draft, day, stamp)
        except Exception:
            final.rename(folder)
            raise


def prepare(
    conn,
    media,
    scratch,
    slug,
    ai,
    reviewer,
    track,
    caps,
    now,
    *,
    retry_render=True,
    replace_pending=False,
    preview_only=False,
):
    previous_id = candidate_id(slug) if replace_pending or preview_only else None
    draft_id = candidate_id(f"{slug}:full-bleed") if replace_pending else candidate_id(slug)
    existing = (
        None
        if preview_only
        else conn.execute(
            "SELECT topic,kind,status,scheduled_for,review_score,reel FROM drafts WHERE draft_id=?", (draft_id,)
        ).fetchone()
    )
    final = media / draft_id
    if existing:
        try:
            reel = json.loads(existing["reel"])
            safe = (
                existing["status"] == "pending"
                and existing["scheduled_for"] is None
                and existing["kind"] == "reel"
                and existing["topic"] == SHOTS[slug][0]
                and existing["review_score"] >= drafts.PASS_SCORE
                and reel["pin_proposal"] == CAMPAIGN
                and reel["hold"] is True
                and reel["image_review"]["status"] == "passed"
                and reel["render"] == "done"
                and reel["file"] == "reel.mp4"
                and not final.is_symlink()
                and not (final / "reel.mp4").is_symlink()
                and (final / "reel.mp4").is_file()
            )
        except (KeyError, TypeError, ValueError):
            safe = False
        if not safe:
            raise DraftBlocked("existing draft changed; left untouched")
        return draft_id, existing["review_score"], reel
    if not preview_only and (final.exists() or final.is_symlink()) and not owns_media(final):
        raise DraftBlocked("draft directory already exists; left untouched")
    previous = None
    if previous_id:
        previous = conn.execute("SELECT * FROM drafts WHERE draft_id=?", (previous_id,)).fetchone()
        old_media = media / previous_id
        if (
            previous is None
            or previous["kind"] != "reel"
            or previous["topic"] != SHOTS[slug][0]
            or old_media.is_symlink()
            or not old_media.is_dir()
        ):
            raise DraftBlocked("source draft or media unavailable; left untouched")
        if not preview_only and (previous["status"] != "pending" or previous["scheduled_for"] is not None):
            raise DraftBlocked("old draft is no longer pending and unscheduled; left untouched")
        old_reel = json.loads(previous["reel"] or "{}")
        if old_reel.get("pin_proposal") != CAMPAIGN or (not preview_only and old_reel.get("hold") is not True):
            raise DraftBlocked("source draft is not an eligible campaign pin; left untouched")
    draft = spec(slug)
    review_text(ai, drafts.context(conn, now), draft)
    if draft["review_score"] < drafts.PASS_SCORE:
        raise DraftBlocked(f"text review did not pass ({draft['review_score']})")
    folder = scratch / draft_id
    folder.mkdir(mode=0o700)
    checks, trimmed_shots = [], []
    for number, slide in enumerate(draft["slides"], 1):
        if previous is not None:
            slide["file"], result, trimmed = copy_reviewed_slide(old_media, folder, number, reviewer, caps["ffmpeg"])
            if trimmed:
                trimmed_shots.append(number)
        else:
            slide["file"], result = generate_slide(ai, reviewer, slide, folder, number)
        checks.append({"slide": number, "attempts": [result]})
    count = len(draft["slides"])
    each = render.photo_seconds(count)
    reel = {
        "pin_proposal": CAMPAIGN,
        "source": "photos",
        "framing": "cover",
        "photos": count,
        "seconds": render.photo_duration(count),
        "hook": draft["slides"][0]["text"],
        "on_screen": [
            {"start": i * each, "end": (i + 1) * each, "text": slide["text"]} for i, slide in enumerate(draft["slides"])
        ],
        "hold": True,
        "music": {k: track[k] for k in ("track_id", "title", "licence")} | {"mix": "replace"},
    }
    if replace_pending or preview_only or slug == "start-here":
        reel["hard_cuts"] = True
    if replace_pending:
        reel.update(replaces=previous_id, trimmed_shots=trimmed_shots)
    if preview_only:
        reel.update(preview_source=previous_id, trimmed_shots=trimmed_shots)
    reel = render.render(conn, scratch, draft_id, reel, caps)
    visual = image_review.frames(folder / reel["file"], reel["seconds"], reviewer, caps["ffmpeg"], render._run)
    crossfade = reel.get("hard_cuts") is not True and bool(caps.get("xfade"))
    if (
        retry_render
        and not preview_only
        and visual["status"] == "failed"
        and (retry := rerender_shots(visual, count, each, crossfade=crossfade))
    ):
        for idx in retry:
            slide = draft["slides"][idx]
            (folder / slide["file"]).unlink()
            slide["file"], result = generate_slide(
                ai,
                reviewer,
                {
                    **slide,
                    "image_prompt": slide["image_prompt"]
                    + " Simplify the scene; use natural food texture, whole ceramic edges and a matte tabletop.",
                },
                folder,
                idx + 1,
            )
            checks[idx]["attempts"].append(result)
        reel = render.render(conn, scratch, draft_id, reel, caps)
        visual = image_review.frames(folder / reel["file"], reel["seconds"], reviewer, caps["ffmpeg"], render._run)
    if visual["status"] != "passed":
        details = [
            f"{frame['second']:g}s: {', '.join(frame['reasons'])}"
            for frame in visual.get("frames", [])
            if frame["status"] != "passed" and frame["reasons"]
        ]
        reasons = "; ".join(details or visual.get("reasons", []))[:750]
        raise DraftBlocked(f"rendered frame review: {visual['status']}" + (f" — {reasons}" if reasons else ""))
    reel["image_review"] = {"slides": checks, **visual}
    if preview_only:
        return draft_id, draft["review_score"], reel
    draft.update(draft_id=draft_id, reel=reel, scheduled_for=None)
    commit_draft(conn, folder, final, draft, previous, now)
    return draft_id, draft["review_score"], reel


def outputs(
    conn, media, scratch, ai, reviewer, track, caps, now, *, only=None, replace_pending=False, preview_only=False
):
    results, preview = [], []
    slugs = PREVIEW_SLUGS if preview_only else SHOTS
    for slug in (only,) if only else slugs:
        try:
            draft_id, score, reel = prepare(
                conn,
                media,
                scratch,
                slug,
                ai,
                reviewer,
                track,
                caps,
                now,
                retry_render=only is None and not replace_pending,
                replace_pending=replace_pending,
                preview_only=preview_only,
            )
        except DraftBlocked as exc:
            results.append({"slug": slug, "blocked": str(exc)})
            continue
        except (AIError, render.RenderError) as exc:
            results.append({"slug": slug, "blocked": type(exc).__name__})
            continue
        result = {
            "slug": slug,
            "review_score": score,
            "visual_review": reel["image_review"]["status"],
            "seconds": reel["seconds"],
            "music": reel["music"]["title"],
        }
        if preview_only:
            result.update(
                status="preview_only",
                source_draft_id=reel["preview_source"],
                trimmed_source_shots=reel["trimmed_shots"],
            )
        else:
            result.update(draft_id=draft_id, status="pending", scheduled_for=None)
        results.append(result)
        video = (scratch if preview_only else media) / draft_id / "reel.mp4"
        preview.append((video, f"{slug}/reel.mp4"))
        if replace_pending:
            result.update(replaced_draft_id=reel["replaces"], trimmed_source_shots=reel["trimmed_shots"])
        if replace_pending or preview_only:
            seconds = (*range(0, int(reel["seconds"]), 3), reel["seconds"] - 1.5 / render.FPS)
        else:
            seconds = (0.7, 7.0, reel["seconds"] - 1)
        for idx, second in enumerate(seconds, 1):
            frame = scratch / f"{slug}-{idx}.jpg"
            render._run(
                [caps["ffmpeg"], "-v", "error", "-ss", str(second), "-i", str(video), "-frames:v", "1", str(frame)]
            )
            preview.append((frame, f"{slug}/frame-{idx}.jpg"))
    return results, preview


def daily_snapshot(db, now):
    day = now.astimezone(drafts.LONDON).date().isoformat()
    with closing(storage.connect(db, read_only=True)) as conn:
        previous_count = conn.execute("SELECT COUNT(*) FROM drafts WHERE created_on=?", (day,)).fetchone()[0] - sum(
            storage.image_review_rejected(row)
            for row in conn.execute("SELECT status,reel FROM drafts WHERE created_on=? AND status='rejected'", (day,))
        )
        return {
            "day": day,
            "checked_at": now.isoformat(),
            "previous_count": previous_count,
            "regular_count": storage.drafts_on(conn, day),
            "daily_quota": cli.DAILY_DRAFTS,
            "start_hour_london": cli.DAILY_FROM_HOUR,
            "daily_runs": dict(
                conn.execute("SELECT outcome, COUNT(*) FROM daily_runs WHERE run_on=? GROUP BY outcome", (day,))
            ),
        }


def campaign_snapshot(conn):
    pins = []
    for row in conn.execute("SELECT draft_id,status,scheduled_for,media_id,reel FROM drafts WHERE kind='reel'"):
        try:
            if json.loads(row["reel"] or "{}").get("pin_proposal") == CAMPAIGN:
                pins.append(row)
        except (ValueError, AttributeError):
            continue
    return {
        "pending_ids": sorted(row["draft_id"] for row in pins if row["status"] == "pending"),
        "rejected_ids": sorted(row["draft_id"] for row in pins if row["status"] == "rejected"),
        "scheduled_count": sum(row["scheduled_for"] is not None for row in pins),
        "published_count": sum(row["status"] == "published" or row["media_id"] is not None for row in pins),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=SHOTS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replace-pending", action="store_true")
    mode.add_argument("--preview-only", action="store_true")
    args = parser.parse_args()
    if args.preview_only and args.only and args.only not in PREVIEW_SLUGS:
        parser.error("--preview-only supports Start here and Budget bowl")
    os.umask(0o077)
    db, media = Path("data/instagram.sqlite3"), Path("data/instagram/drafts")
    if not db.is_file() or db.is_symlink() or not media.is_dir() or media.is_symlink():
        raise SystemExit("Existing Instagram database and media directory required.")
    env = {**load_env(Path(".env")), **os.environ}
    ai, reviewer = cli.model_client(env), image_review.client(env)
    caps = render.capabilities()
    if not ai or not reviewer or not render.can_render("photos", caps):
        raise SystemExit("Existing image, review and photo render providers required.")
    db_mode = "ro" if args.preview_only else "rw"
    with (
        closing(sqlite3.connect(db.resolve().as_uri() + f"?mode={db_mode}", uri=True, timeout=5)) as conn,
        TemporaryDirectory(prefix=".pin-reels-", dir=None if args.preview_only else media) as working,
    ):
        conn.row_factory = sqlite3.Row
        choices = music.for_reel(conn, media)
        track = next((t for t in choices if t["title"] == "Morning Lap"), None)
        if not track:
            raise SystemExit("Licensed Morning Lap track not available.")
        scratch = Path(working)
        # The existing renderer looks up the licensed file relative to its draft staging root.
        original = music.usable_file(conn, media, track["track_id"])
        if not original:
            raise SystemExit("Licensed track disappeared before rendering.")
        copy = scratch / original.relative_to(media)
        copy.parent.mkdir(mode=0o700, parents=True)
        shutil.copyfile(original, copy)
        now = datetime.now(timezone.utc)
        before = daily_snapshot(db, now) if args.replace_pending else None
        campaign_before = campaign_snapshot(conn) if args.preview_only else None
        results, items = outputs(
            conn,
            media,
            scratch,
            ai,
            reviewer,
            track,
            caps,
            now,
            only=args.only,
            replace_pending=args.replace_pending,
            preview_only=args.preview_only,
        )
        receipt = results
        if args.replace_pending:
            receipt = {"daily_before_replacement": before, "drafts": results, "campaign_after": campaign_snapshot(conn)}
        elif args.preview_only:
            receipt = {
                "previews": results,
                "campaign_before": campaign_before,
                "campaign_after": campaign_snapshot(conn),
            }
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
            data = json.dumps(receipt, indent=2).encode()
            info = tarfile.TarInfo("results.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            for path, name in items:
                archive.add(path, arcname=name, recursive=False)


if __name__ == "__main__":
    main()
