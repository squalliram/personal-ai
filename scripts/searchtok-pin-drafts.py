"""Prepare the three owner-requested pins without a posting slot or Instagram calls."""

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tarfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from instagram_agent import cli, drafts, image_review, music, render, storage
from instagram_agent.openai_client import AIError, image_extension
from octopus_energy.cli import load_env

CAMPAIGN = "searchtok-pins-2026-12-01"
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


def rerender_shots(visual, count, each):
    selected = set()
    for frame in visual["frames"]:
        if frame["status"] != "failed":
            continue
        seconds = frame["second"]
        shot = min(int(seconds / each), count - 1)
        selected.add(shot)
        if shot and seconds - shot * each <= render.TRANSITION:
            selected.add(shot - 1)
    return sorted(selected)


def prepare(conn, media, scratch, slug, ai, reviewer, track, caps, now, *, retry_render=True):
    draft_id = candidate_id(slug)
    existing = conn.execute(
        "SELECT topic,kind,status,scheduled_for,review_score,reel FROM drafts WHERE draft_id=?", (draft_id,)
    ).fetchone()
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
    if final.exists() or final.is_symlink():
        raise DraftBlocked("draft directory already exists; left untouched")
    draft = spec(slug)
    drafts.review(ai, drafts.context(conn, now), [draft], rules=RULES)
    if draft["review_score"] < drafts.PASS_SCORE:
        raise DraftBlocked(f"text review did not pass ({draft['review_score']})")
    folder = scratch / draft_id
    folder.mkdir(mode=0o700)
    checks = []
    for number, slide in enumerate(draft["slides"], 1):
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
    if slug == "start-here":
        reel["hard_cuts"] = True
    reel = render.render(conn, scratch, draft_id, reel, caps)
    visual = image_review.frames(folder / reel["file"], reel["seconds"], reviewer, caps["ffmpeg"], render._run)
    if retry_render and visual["status"] == "failed" and (retry := rerender_shots(visual, count, each)):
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
    draft.update(draft_id=draft_id, reel=reel, scheduled_for=None)
    folder.rename(final)
    try:
        with conn:
            storage.insert_draft(conn, draft, now.astimezone(drafts.LONDON).date().isoformat(), now.isoformat())
    except Exception:
        final.rename(folder)
        raise
    return draft_id, draft["review_score"], reel


def outputs(conn, media, scratch, ai, reviewer, track, caps, now, *, only=None):
    results, preview = [], []
    for slug in (only,) if only else SHOTS:
        try:
            draft_id, score, reel = prepare(
                conn, media, scratch, slug, ai, reviewer, track, caps, now, retry_render=only is None
            )
        except DraftBlocked as exc:
            results.append({"slug": slug, "blocked": str(exc)})
            continue
        except (AIError, render.RenderError) as exc:
            results.append({"slug": slug, "blocked": type(exc).__name__})
            continue
        results.append(
            {
                "slug": slug,
                "draft_id": draft_id,
                "review_score": score,
                "visual_review": reel["image_review"]["status"],
                "seconds": reel["seconds"],
                "music": reel["music"]["title"],
                "status": "pending",
                "scheduled_for": None,
            }
        )
        video = media / draft_id / "reel.mp4"
        preview.append((video, f"{slug}/reel.mp4"))
        for idx, second in enumerate((0.7, 7.0, reel["seconds"] - 1), 1):
            frame = scratch / f"{slug}-{idx}.jpg"
            render._run(
                [caps["ffmpeg"], "-v", "error", "-ss", str(second), "-i", str(video), "-frames:v", "1", str(frame)]
            )
            preview.append((frame, f"{slug}/frame-{idx}.jpg"))
    return results, preview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=SHOTS)
    args = parser.parse_args()
    os.umask(0o077)
    db, media = Path("data/instagram.sqlite3"), Path("data/instagram/drafts")
    if not db.is_file() or db.is_symlink() or not media.is_dir() or media.is_symlink():
        raise SystemExit("Existing Instagram database and media directory required.")
    env = {**load_env(Path(".env")), **os.environ}
    ai, reviewer = cli.model_client(env), image_review.client(env)
    caps = render.capabilities()
    if not ai or not reviewer or not render.can_render("photos", caps):
        raise SystemExit("Existing image, review and photo render providers required.")
    with (
        closing(sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)) as conn,
        TemporaryDirectory(prefix=".pin-reels-", dir=media) as working,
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
        results, items = outputs(
            conn, media, scratch, ai, reviewer, track, caps, datetime.now(timezone.utc), only=args.only
        )
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
            data = json.dumps(results, indent=2).encode()
            info = tarfile.TarInfo("results.json")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            for path, name in items:
                archive.add(path, arcname=name, recursive=False)


if __name__ == "__main__":
    main()
