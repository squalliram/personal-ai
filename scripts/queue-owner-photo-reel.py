"""Queue privately transferred, edited owner photos without an Instagram call or a posting slot."""

import argparse
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
from contextlib import closing
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from instagram_agent import cli, drafts, image_review, music, render, storage
from instagram_agent.openai_client import AIError
from octopus_energy.cli import load_env

RULES = (
    "Review a UK restaurant Reel based on the owner's own photo review. Prioritise a first-frame hook, the "
    "owner's exact opinions and a clear question. Do not expect home cooking or add unsupported claims."
)
LOCK = ".owner-photo-reel.lock"
RENDER_STAGING_PREFIX = ".owner-photo-reel-"
INTAKE_STATE = {"status": "pending", "scheduled_for": None, "hold": True}


class DraftBlocked(RuntimeError):
    def __init__(self, message, *, status=85):
        super().__init__(message)
        self.status = status


def unpack_bundle(source, folder):
    try:
        with ZipFile(source) as archive:
            items = archive.infolist()
            names = {item.filename for item in items}
            if len(items) != len(names) or not 5 <= len(items) <= 7 or "draft.json" not in names:
                raise DraftBlocked("Invalid private bundle contents.")
            for item in items:
                name = item.filename
                limit = 16_384 if name == "draft.json" else 10_000_000
                if (
                    name != "draft.json" and not re.fullmatch(r"slide-[1-6]\.jpg", name)
                ) or not 0 < item.file_size <= limit:
                    raise DraftBlocked("Invalid private bundle entry.")
                (folder / name).write_bytes(archive.read(item))
    except (BadZipFile, NotImplementedError, RuntimeError) as exc:
        if isinstance(exc, DraftBlocked):
            raise
        raise DraftBlocked("Unreadable private ZIP bundle.") from None


def write_artifact(result, stream, *, preview=None):
    payload = json.dumps(result, indent=2).encode()
    video = preview or result.get("video")
    with tarfile.open(fileobj=stream, mode="w|gz") as archive:
        receipt_info = tarfile.TarInfo("results.json")
        receipt_info.size = len(payload)
        receipt_info.mode = 0o600
        archive.addfile(receipt_info, io.BytesIO(payload))
        if video:
            archive.add(video, arcname="reel.mp4", recursive=False)


def send_artifact(result, *, preview=None):
    try:
        if preview is None:
            write_artifact(result, sys.stdout.buffer)
        else:
            write_artifact(result, sys.stdout.buffer, preview=preview)
    except (OSError, tarfile.TarError) as exc:
        raise DraftBlocked("Could not write the private preview.", status=84) from exc


def load_bundle(bundle):
    raw = (bundle / "draft.json").read_bytes()
    try:
        spec = json.loads(raw)
    except ValueError:
        raise DraftBlocked("Invalid private bundle manifest.") from None
    keys = {"topic", "owner_note", "caption", "hashtags", "beats"}
    if not isinstance(spec, dict) or spec.keys() != keys:
        raise DraftBlocked("Invalid draft manifest fields.")
    for name in ("topic", "owner_note", "caption"):
        if not isinstance(spec[name], str) or not spec[name].strip() or len(spec[name]) > 2200:
            raise DraftBlocked("Invalid draft text.")
    tags, beats = spec["hashtags"], spec["beats"]
    if (
        not isinstance(tags, list)
        or not 1 <= len(tags) <= 5
        or not all(isinstance(tag, str) and tag.startswith("#") and tag[1:].isalnum() for tag in tags)
        or len(set(tag.lower() for tag in tags)) != len(tags)
        or "#" in spec["caption"]
    ):
        raise DraftBlocked("Provide the Reel caption and up to five separate hashtags.")
    if len(spec["caption"]) + 2 + len(" ".join(tags)) > drafts.MAX_CAPTION:
        raise DraftBlocked(f"Caption and hashtags exceed {drafts.MAX_CAPTION} characters.")
    if (
        not isinstance(beats, list)
        or not 4 <= len(beats) <= 6
        or any(not isinstance(beat, str) or not render.clean_text(beat) or len(beat) > 60 for beat in beats)
    ):
        raise DraftBlocked("Provide four to six short on-screen beats.")
    expected = {f"slide-{i}.jpg" for i in range(1, len(beats) + 1)}
    present = {path.name for path in bundle.glob("slide-*.jpg")}
    if present != expected:
        raise DraftBlocked("Provide exactly one sequential JPEG for each on-screen beat.")
    photos = []
    digest = hashlib.sha256(b"owner-photo-reel\0" + raw)
    for i in range(1, len(beats) + 1):
        path = bundle / f"slide-{i}.jpg"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 10_000_000:
            raise DraftBlocked(f"Missing or invalid managed JPEG: slide {i}.")
        photo = path.read_bytes()
        if not photo.startswith(b"\xff\xd8\xff"):
            raise DraftBlocked(f"Not a JPEG: slide {i}.")
        digest.update(photo)
        photos.append(photo)
    return spec, photos, digest.hexdigest()[:16]


def receipt(conn, media, draft_id):
    row = conn.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
    if row is None:
        return None
    reel = json.loads(row["reel"] or "{}")
    if (
        row["kind"] != "reel"
        or reel.get("owner_photo_intake") != INTAKE_STATE
        or reel.get("render") != "done"
        or reel.get("image_review", {}).get("status") != "passed"
        or (row["review_score"] or 0) < drafts.PASS_SCORE
        or not reel.get("music", {}).get("licence")
        or reel.get("file") != render.OUT
        or not (media / draft_id / render.OUT).is_file()
        or (media / draft_id).is_symlink()
        or (media / draft_id / render.OUT).is_symlink()
    ):
        raise DraftBlocked("Existing draft is not a verified owner-photo intake with a retained Reel; left untouched.")
    return {
        "draft_id": draft_id,
        "status": row["status"],
        "scheduled_for": row["scheduled_for"],
        "hold": reel["hold"],
        "intake": reel["owner_photo_intake"],
        "video": str(media / draft_id / render.OUT),
        "music": reel["music"],
        "text_review_score": row["review_score"],
        "image_review": reel["image_review"]["status"],
        "story": "same video after owner-approved Reel is published",
    }


def queue(conn, media, bundle, now, *, runtime, on_review_failure=None):
    spec, photos, draft_id = load_bundle(bundle)
    with (media / LOCK).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DraftBlocked("Owner-photo media is busy; retry after the previous worker exits.") from None
        worker_fds = (lock.fileno(),)
        for stage in media.glob(f"{RENDER_STAGING_PREFIX}*"):
            suffix = stage.name.removeprefix(RENDER_STAGING_PREFIX)
            if re.fullmatch(r"[a-z0-9_]{8}", suffix) and not stage.is_symlink() and stage.is_dir():
                shutil.rmtree(stage)
        existing = receipt(conn, media, draft_id)
        if existing:
            return existing
        final = media / draft_id
        if final.exists() or final.is_symlink():
            raise DraftBlocked("Draft media already exists without a matching row; left untouched.")
        ai, reviewer, caps = runtime()
        choices = music.for_reel(conn, media)
        if not choices:
            raise DraftBlocked("No existing licensed track with a usable media file.", status=81)
        track = next((t for t in choices if t["title"] == "Morning Lap"), choices[0])
        source = music.usable_file(conn, media, track["track_id"])
        if source is None:
            raise DraftBlocked("Chosen licensed track no longer available.", status=81)
        track_info = {k: track[k] for k in ("track_id", "title", "licence")}

        def reject(stage, message, verdict, *, preview=None):
            if on_review_failure is not None:
                frames = verdict.get("frames", [])
                rejected = verdict["status"] == "failed" or any(frame["status"] == "failed" for frame in frames)
                provider_error = verdict.get("failure") == "provider_error" or any(
                    frame.get("failure") == "provider_error" for frame in frames
                )
                failure = "rejection" if rejected else "provider_error" if provider_error else "review_unavailable"
                on_review_failure(
                    {
                        "draft_id": draft_id,
                        "status": "review_failed",
                        "inserted": False,
                        "scheduled_for": None,
                        "review": {"stage": stage, **verdict, "failure": failure},
                        "music": track_info,
                        "video": "reel.mp4" if preview else None,
                    },
                    preview=preview,
                )
                raise DraftBlocked(message, status=87)
            raise DraftBlocked(message, status=82)

        name = lambda i: f"slide-{i}.jpg"  # noqa: E731
        draft = {
            "draft_id": draft_id,
            "category": "restaurant",
            "topic": spec["topic"],
            "kind": "reel",
            "caption": spec["caption"],
            "hashtags": spec["hashtags"],
            "slides": [{"text": text, "file": name(i)} for i, text in enumerate(spec["beats"], 1)],
            "scheduled_for": None,
        }
        review_context = {**drafts.context(conn, now), "owner_note": spec["owner_note"]}
        try:
            drafts.review(ai, review_context, [draft], rules=RULES, strict_response=True)
        except (AIError, OSError, ValueError, TypeError) as exc:
            reason = str(exc)[:300] if isinstance(exc, AIError) else ""
            reject(
                "text",
                "Text review provider failed.",
                {
                    "status": "unavailable",
                    "failure": "provider_error",
                    "score": None,
                    "reasons": [reason or "Text review provider returned no valid verdict."],
                },
            )
        if draft["review_score"] < drafts.PASS_SCORE:
            reject(
                "text",
                f"Text review did not pass ({draft['review_score']}).",
                {
                    "status": "failed",
                    "score": draft["review_score"],
                    "minimum_score": drafts.PASS_SCORE,
                    "reasons": [draft["review_notes"]] if draft.get("review_notes") else [],
                },
            )

        with TemporaryDirectory(prefix=RENDER_STAGING_PREFIX, dir=media) as working:
            scratch = Path(working)
            folder = scratch / draft_id
            folder.mkdir(mode=0o700)
            copy = scratch / source.relative_to(media)
            copy.parent.mkdir(parents=True, mode=0o700)
            shutil.copyfile(source, copy)
            checks = []
            for i, photo in enumerate(photos, 1):
                check = image_review.check(reviewer, photo, diagnostics=True)
                if check["status"] != "passed":
                    reject("still", f"Slide {i} image review: {check['status']}.", {"slide": i, **check})
                checks.append({"slide": i, "attempts": [check]})
                (folder / name(i)).write_bytes(photo)
            each = render.photo_seconds(len(photos))
            reel = render.render(
                conn,
                scratch,
                draft_id,
                {
                    "source": "photos",
                    "framing": "cover",
                    "hard_cuts": True,
                    "photos": len(photos),
                    "cover_ms": 0,
                    "hook": spec["beats"][0],
                    "on_screen": [
                        {"start": i * each, "end": (i + 1) * each, "text": text} for i, text in enumerate(spec["beats"])
                    ],
                    "music": track_info | {"mix": "replace"},
                },
                caps,
                pass_fds=worker_fds,
            )
            preview = folder / reel["file"]
            visual = image_review.frames(
                preview,
                reel["seconds"],
                reviewer,
                caps["ffmpeg"],
                partial(render._run, pass_fds=worker_fds),
                diagnostics=True,
            )
            if visual["status"] != "passed":
                reject(
                    "rendered_frame",
                    f"Rendered frame review: {visual['status']}.",
                    visual,
                    preview=preview if preview.is_file() else None,
                )
            draft["reel"] = {
                **reel,
                "image_review": {"slides": checks, **visual},
                "owner_photo_intake": INTAKE_STATE,
            }
            folder.rename(final)
            try:
                with conn:
                    storage.insert_draft(conn, draft, now.astimezone(drafts.LONDON).date().isoformat(), now.isoformat())
            except Exception:
                final.rename(folder)
                raise
        return receipt(conn, media, draft_id)


def creation_runtime():
    env = {**load_env(Path(".env")), **os.environ}
    ai, reviewer, caps = cli.model_client(env), image_review.client(env), render.capabilities()
    if not ai or not reviewer or not render.can_render("photos", caps) or not caps.get("loudnorm"):
        raise DraftBlocked("Text review, vision review and licensed-audio rendering must all be configured.", status=80)
    return ai, reviewer, caps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="store_true", help="Read a private ZIP instead of a directory.")
    parser.add_argument("--artifact", action="store_true", help="Write a receipt and any MP4 as a gzip tar to stdout.")
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    db, media = Path("data/instagram.sqlite3"), Path("data/instagram/drafts")
    try:
        if not db.is_file() or db.is_symlink() or not media.is_dir() or media.is_symlink():
            raise DraftBlocked("Existing Instagram database and media directory required.", status=80)
        with (
            closing(sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)) as conn,
            TemporaryDirectory(prefix=".owner-photo-input-") as working,
        ):
            conn.row_factory = sqlite3.Row
            bundle = args.bundle
            if args.archive:
                bundle = Path(working)
                unpack_bundle(args.bundle, bundle)
            result = queue(
                conn,
                media,
                bundle,
                datetime.now(timezone.utc),
                runtime=creation_runtime,
                on_review_failure=send_artifact if args.artifact else None,
            )
        if args.artifact:
            send_artifact(result)
        else:
            print(json.dumps(result, indent=2))
    except (AIError, DraftBlocked, render.RenderError) as exc:
        if not args.artifact:
            raise SystemExit(str(exc)) from None
        status = exc.status if isinstance(exc, DraftBlocked) else 83 if isinstance(exc, render.RenderError) else 82
        raise SystemExit(status) from None
    except Exception:
        if not args.artifact:
            raise
        raise SystemExit(86) from None


if __name__ == "__main__":
    main()
