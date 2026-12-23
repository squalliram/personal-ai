"""Turn a reel draft into the MP4 Meta gets: the owner's photos (Ken Burns) or their trimmed clip, on-screen text
burned in, and optional licensed music, all with the host's ffmpeg.

1080x1920 H.264/AAC 48 kHz with `moov` first. Text is drawn by ffmpeg's `drawtext` when it has libfreetype, else
rendered to PNG with Pillow and overlaid. One render runs at a time, niced and under a time limit; a failed render
holds the reel (it never posts the original instead) and is retried on the next daily ticks.
"""

from __future__ import annotations

import fcntl
import functools
import json
import math
import os
import re
import shutil
import subprocess
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import image_review, music, trending_audio, video
from .host_probe import find_tool

WIDTH, HEIGHT, FPS = 1080, 1920, 30
PHOTO_SECONDS, MIN_TOTAL, MAX_TOTAL = 3.0, 7.0, 30.0
ZOOM = 0.14
TRANSITION = 0.35
TRANSITIONS = ("fade", "slideleft", "smoothup")
TIMEOUT = 600
AUDIO_PROBE_TIMEOUT = 30
NICE = 10
THREADS = "4"
ATTEMPTS = 3
FONT = Path(__file__).with_name("assets") / "Poppins-Bold.ttf"
SAFE_PATH = re.compile(r"[A-Za-z0-9_./-]+")
LOCK = ".render.lock"
OUT = "reel.mp4"
APP_OUT = "app.mp4"
TEXT = re.compile(r"[^\x20-\x7e\u00a0-\u024f\u2010-\u2027\u20ac\u2122]")  # what the bundled font draws
MUSIC_UNDER = 0.3
LOUDNESS = "loudnorm=I=-14:TP=-1.5:LRA=11"


class RenderError(RuntimeError):
    """A render that didn't produce a postable reel; the message is safe to show the owner."""


@functools.lru_cache(maxsize=1)
def capabilities() -> dict:
    """What this host's ffmpeg (and Python) can do for reels."""
    found = {"ffmpeg": find_tool("ffmpeg"), "zoompan": False, "drawtext": False, "libx264": False, "aac": False}
    found.update(loudnorm=False, xfade=False, volumedetect=False, pillow=_pillow())
    if found["ffmpeg"]:
        filters, encoders = _list(found["ffmpeg"], "-filters"), _list(found["ffmpeg"], "-encoders")
        for name in ("zoompan", "drawtext", "loudnorm", "xfade", "volumedetect"):
            found[name] = name in filters
        found["libx264"], found["aac"] = "libx264" in encoders, "aac" in encoders
    return found


def _pillow() -> bool:
    try:
        import PIL.ImageDraw  # noqa: F401
        import PIL.ImageFont  # noqa: F401
    except ImportError:
        return False
    return True


def _list(ffmpeg: str, flag: str) -> set[str]:
    try:
        result = subprocess.run([ffmpeg, "-hide_banner", flag], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    names = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[A-Z.|]{2,6}", parts[0]):
            names.add(parts[1])
    return names


def can_render(source: str, caps: dict | None = None) -> bool:
    """`source` is 'photos' or 'clip'. Needs ffmpeg with libx264 and aac, a way to draw text and, for photos, zoompan."""
    caps = caps or capabilities()
    ready = bool(caps["ffmpeg"] and caps["libx264"] and caps["aac"] and (caps["drawtext"] or caps["pillow"]))
    return ready and (source != "photos" or caps["zoompan"])


def photo_seconds(count: int) -> float:
    """Every visual segment lasts three seconds, including repeated photos."""
    return PHOTO_SECONDS if count else 0.0


def photo_segments(count: int) -> int:
    return max(count, math.ceil(MIN_TOTAL / PHOTO_SECONDS)) if count else 0


def photo_duration(count: int) -> float:
    return photo_segments(count) * PHOTO_SECONDS


def _safe(path: Path) -> str:
    text = str(path)
    if not SAFE_PATH.fullmatch(text):
        raise RenderError("a render file path has characters ffmpeg's filters can't take")
    return text


def clean_text(text: str) -> str:
    return " ".join(TEXT.sub("", text).split())


def lines(text: str, hook: bool) -> list[str]:
    return textwrap.wrap(clean_text(text), 18 if hook else 22)[:3]


def _layout(beat: dict, index: int) -> tuple[list[str], int, int]:
    """Lines, font size and top y for one beat: the hook high up, later beats in the middle (clear of the UI)."""
    hook = index == 0
    size = 76 if hook else 62
    return lines(beat["text"], hook), size, int(HEIGHT * (0.24 if hook else 0.56))


def _beat_window(beat: dict, hard_cuts: bool) -> str:
    start, end = beat["start"], beat["end"]
    if hard_cuts:
        return f"gte(t,{start})*lt(t,{end})"
    return f"between(t,{start},{end})"


def _drawtext(beats: list[dict], work: Path, *, hard_cuts: bool = False) -> list[str]:
    filters = []
    for index, beat in enumerate(beats):
        rows, size, top = _layout(beat, index)
        for row, line in enumerate(rows):
            file = work / f"text-{index}-{row}.txt"
            file.write_text(line, encoding="utf-8")
            filters.append(
                f"drawtext=fontfile={_safe(FONT)}:textfile={_safe(file)}:expansion=none:fontsize={size}:"
                f"fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=18:x=(w-text_w)/2:"
                + ("" if hard_cuts else f"alpha='max(0.15,min(1,(t-{beat['start']})/0.25))':")
                + f"y={top + row * int(size * 1.45)}:enable='{_beat_window(beat, hard_cuts)}'"
            )
    return filters


def _pngs(beats: list[dict], work: Path) -> list[Path]:
    """One transparent full-frame PNG per beat, laid out like the drawtext version."""
    from PIL import Image, ImageDraw, ImageFont

    files = []
    for index, beat in enumerate(beats):
        rows, size, top = _layout(beat, index)
        font = ImageFont.truetype(str(FONT), size)
        image = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        for row, line in enumerate(rows):
            left, upper, right, lower = draw.textbbox((0, 0), line, font=font)
            x, y = (WIDTH - (right - left)) // 2, top + row * int(size * 1.45)
            draw.rectangle((x - 18, y + upper - 18, x + right - left + 18, y + lower + 18), fill=(0, 0, 0, 140))
            draw.text((x - left, y), line, font=font, fill=(255, 255, 255, 255))
        files.append(work / f"text-{index}.png")
        image.save(files[-1])
    return files


def _frame(label_in: str, label_out: str, *, cover: bool = False) -> str:
    """Cover 9:16 for AI slides, or preserve owner content over a blurred background."""
    if cover:
        return f"[{label_in}]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT}"
    return (
        f"[{label_in}]split[{label_out}a][{label_out}b];"
        f"[{label_out}a]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
        f"boxblur=24:3[{label_out}bg];"
        f"[{label_out}b]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease[{label_out}fg];"
        f"[{label_out}bg][{label_out}fg]overlay=(W-w)/2:(H-h)/2"
    )


def _transition(index: int) -> str:
    return TRANSITIONS[(index - 1) % len(TRANSITIONS)]


def _slide_in(index: int, start: float) -> str:
    """Where photo `index` sits as it enters over the previous one: a crossfade stays put, a slide eases in
    from the right or from below (cubic ease-out), so the frame is never black between photos."""
    if index == 0 or _transition(index) == "fade":
        return "x=0:y=0"
    rest = f"pow(1-min(max((t-{start})/{TRANSITION},0),1),3)"
    return (
        f"x='main_w*{rest}':y=0:eval=frame"
        if _transition(index) == "slideleft"
        else f"x=0:y='main_h*{rest}':eval=frame"
    )


def _ken_burns(index: int, seconds: float) -> str:
    """Slow zoom in on even photos and out on odd ones, drifting a little sideways, without zoompan's jitter."""
    frames = max(int(round(seconds * FPS)), 1)
    step = ZOOM / frames
    zoom = f"min(1+{step:.6f}*on,{1 + ZOOM})" if index % 2 == 0 else f"max({1 + ZOOM}-{step:.6f}*on,1)"
    drift = "+" if index % 4 < 2 else "-"
    return (
        f",scale={WIDTH * 2}:{HEIGHT * 2},zoompan=z='{zoom}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}:"
        f"x='iw/2-(iw/zoom/2){drift}on*0.6':y='ih/2-(ih/zoom/2)',setsar=1"
    )


def _audio(
    source_audio: str | None, track: int | None, mix: str, seconds: float, loudnorm: bool = True
) -> tuple[str, str | None]:
    """The audio filter chain and its output label, or ('', None) for silence."""
    fade = max(seconds - 1.5, 0)
    tail = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    level = f"{LOUDNESS}," if loudnorm else ""
    if track is not None:
        song = f"[{track}:a]atrim=0:{seconds},asetpts=N/SR/TB,{tail},afade=t=in:d=0.5,afade=t=out:st={fade}:d=1.5"
        if source_audio and mix == "under":
            return (
                f"[{source_audio}]{tail}[orig];{song},volume={MUSIC_UNDER}[song];"
                f"[orig][song]amix=inputs=2:duration=first:dropout_transition=0,{level}{tail}[aout]"
            ), "aout"
        return f"{song},{level}{tail}[aout]", "aout"
    if source_audio:
        return f"[{source_audio}]{tail}[aout]", "aout"
    return "", None


def command(draft_dir: Path, reel: dict, work: Path, caps: dict, track: Path | None) -> tuple[list[str], float]:
    """The ffmpeg argv for this reel, and its length in seconds."""
    _safe(work), _safe(draft_dir), _safe(FONT)
    beats = _beats(reel)
    inputs: list[str] = []
    graph: list[str] = []
    hard_cuts = reel.get("source") == "photos" and reel.get("hard_cuts") is True
    if reel.get("source") == "photos":
        photos = int(reel["photos"])
        count = photo_segments(photos)
        each = photo_seconds(photos)
        transitions = not hard_cuts and bool(caps.get("xfade"))
        layered = not hard_cuts and not transitions
        for n in range(count):
            number = n % photos + 1
            image = draft_dir / f"slide-{number}.jpg"
            if not image.exists():
                image = draft_dir / f"slide-{number}.png"
            _safe(image)
            inputs += ["-i", str(image)]
            length = each + (TRANSITION if (transitions or layered) and n < count - 1 else 0)
            enter = ""
            if layered and n > 0:
                enter = ",format=yuva420p" + (
                    f",fade=t=in:st=0:d={TRANSITION}:alpha=1" if _transition(n) == "fade" else ""
                )
            graph.append(
                _frame(f"{n}:v", f"p{n}", cover=reel.get("framing") == "cover")
                + _ken_burns(n, length)
                + enter
                + f",settb=AVTB,setpts=PTS-STARTPTS{f'+{n * each}/TB' if layered and n else ''}[v{n}]"
            )
        if layered:
            graph.append(f"color=c=black:s={WIDTH}x{HEIGHT}:r={FPS}:d={round(each * count, 2)},settb=AVTB[canvas]")
            previous = "canvas"
            for n in range(count):
                label = "base" if n == count - 1 else f"o{n}"
                graph.append(f"[{previous}][v{n}]overlay={_slide_in(n, n * each)}:eof_action=pass[{label}]")
                previous = label
        elif transitions:
            previous = "v0"
            for n in range(1, count):
                label = "base" if n == count - 1 else f"x{n}"
                graph.append(
                    f"[{previous}][v{n}]xfade=transition={_transition(n)}:duration={TRANSITION}:offset={n * each}[{label}]"
                )
                previous = label
        else:
            clock = f",settb=1/{FPS},setpts=N" if hard_cuts else ""
            graph.append("".join(f"[v{n}]" for n in range(count)) + f"concat=n={count}:v=1:a=0{clock}[base]")
        seconds, source_audio = round(each * count, 2), None
    else:
        trim = reel.get("trim") or {"in": 0, "out": reel["seconds"]}
        seconds = round(trim["out"] - trim["in"], 2)
        inputs += ["-ss", str(trim["in"]), "-t", str(seconds), "-i", str(draft_dir / reel["source_file"])]
        graph.append(_frame("0:v", "c") + f",fps={FPS},setsar=1[base]")
        count, source_audio = 1, "0:a" if reel.get("audio", True) else None
    label = "base"
    if caps["drawtext"]:
        graph.append(f"[{label}]" + ",".join(_drawtext(beats, work, hard_cuts=hard_cuts) or ["null"]) + "[texted]")
        label = "texted"
    else:
        for index, png in enumerate(_pngs(beats, work)):
            inputs += ["-loop", "1", "-framerate", str(FPS), "-i", str(png)]
            beat = beats[index]
            fade = "" if hard_cuts else f",fade=t=in:st={beat['start']}:d=0.25:alpha=1"
            graph.append(f"[{count + index}:v]format=rgba{fade}[ink{index}]")
            graph.append(f"[{label}][ink{index}]overlay=0:0:enable='{_beat_window(beat, hard_cuts)}'[t{index}]")
            label = f"t{index}"
        count += len(beats)
    graph.append(f"[{label}]format=yuv420p[vout]")
    track_index = None
    if track is not None:
        inputs += ["-stream_loop", "-1", "-i", str(track)]
        track_index = count
    mix = (reel.get("music") or {}).get("mix", "under")
    chain, audio = _audio(source_audio, track_index, mix, seconds, bool(caps.get("loudnorm")))
    if chain:
        graph.append(chain)
    argv = [caps["ffmpeg"], "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *inputs]
    argv += ["-filter_complex_threads", THREADS, "-filter_complex", ";".join(graph), "-map", "[vout]"]
    argv += ["-map", f"[{audio}]", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"] if audio else ["-an"]
    argv += ["-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-crf", "21", "-maxrate", "10M"]
    argv += ["-bufsize", "20M", "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2), "-flags", "+cgop"]
    argv += ["-threads", THREADS, "-t", str(seconds), "-movflags", "+faststart", str(work / OUT)]
    return argv, seconds


def _beats(reel: dict) -> list[dict]:
    """On-screen beats in the rendered reel's own time: shifted by the trim and cut to its length."""
    start = (reel.get("trim") or {}).get("in", 0) if reel.get("source") != "photos" else 0
    end = (
        photo_duration(reel["photos"])
        if reel.get("source") == "photos"
        else (reel.get("trim") or {}).get("out", reel["seconds"])
    )
    beats = []
    for beat in reel.get("on_screen") or []:
        a, b = max(beat["start"], start) - start, min(beat["end"], end) - start
        if b > a and clean_text(beat["text"]):
            beats.append({"start": round(a, 2), "end": round(b, 2), "text": beat["text"]})
    if reel.get("hook") and not any(b["start"] < 0.5 for b in beats):
        first = beats[0]["start"] if beats else 2.0
        beats.insert(0, {"start": 0.0, "end": round(min(first, 2.0), 2) or 2.0, "text": reel["hook"]})
    return beats


def _run(argv: list[str], *, pass_fds: tuple[int, ...] = (), timeout: int | None = None) -> str:
    timeout = TIMEOUT if timeout is None else timeout
    command = ["nice", "-n", str(NICE), *argv] if shutil.which("nice") else argv
    if pass_fds:
        command = ["timeout", "--signal=KILL", str(timeout), *command]
    limit = f"{timeout // 60} minutes" if timeout >= 60 else f"{timeout} seconds"
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout + 5 if pass_fds else timeout,
            check=False,
            pass_fds=pass_fds,
        )
    except subprocess.TimeoutExpired:
        raise RenderError(f"ffmpeg took over {limit}") from None
    except OSError as exc:
        raise RenderError(f"ffmpeg couldn't start ({type(exc).__name__})") from None
    if pass_fds and result.returncode in (-9, 124, 137):
        raise RenderError(f"ffmpeg took over {limit}")
    if result.returncode != 0:
        raise RenderError(f"ffmpeg failed (exit {result.returncode})")
    return result.stderr


def render(
    conn, media_dir: Path, draft_id: str, reel: dict, caps: dict | None = None, *, pass_fds: tuple[int, ...] = ()
) -> dict:
    """Render one draft's reel to <draft>/reel.mp4 and return the updated reel facts."""
    caps = caps or capabilities()
    if not can_render(reel.get("source", "clip"), caps):
        raise RenderError("this server's ffmpeg can't render reels")
    draft_dir = media_dir / draft_id
    if draft_dir.is_symlink() or not draft_dir.is_dir():
        raise RenderError("the draft's files are missing")
    track = None
    if reel.get("music"):
        track = music.usable_file(conn, media_dir, reel["music"].get("track_id", ""))
        if track is None:
            raise RenderError("the chosen music track was deleted or has no recorded licence")
    work = draft_dir / ".render"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(mode=0o700)
    try:
        argv, seconds = command(draft_dir, reel, work, caps, track)
        _run(argv, pass_fds=pass_fds)
        facts, problems = video.check(work / OUT, pass_fds=pass_fds)
        if problems:
            raise RenderError("the rendered reel broke Instagram's rules: " + "; ".join(problems))
        has_audio = audio_presence(work / OUT, facts, caps, pass_fds=pass_fds)
        os.replace(work / OUT, draft_dir / OUT)
        app_file = OUT
        if track is not None:
            _app_version(draft_dir, reel, work, caps, pass_fds=pass_fds)
            app_file = APP_OUT
    finally:
        shutil.rmtree(work, ignore_errors=True)
    start = (reel.get("trim") or {}).get("in", 0) if reel.get("source") != "photos" else 0
    cover = min(max(int(reel.get("cover_ms", 0)) - int(start * 1000), 0), max(int(seconds * 1000) - 100, 0))
    done = {"file": OUT, "app_file": app_file, "render": "done", "seconds": seconds, "cover_ms": cover}
    return {**reel, **done, "bytes": facts["bytes"], "has_audio": has_audio}


def audio_presence(path: Path, facts: dict, caps: dict | None = None, *, pass_fds: tuple[int, ...] = ()) -> bool | None:
    """Return True for audible audio, False for silence, or None if the probe cannot verify it."""
    if not facts.get("audio_codec"):
        return False
    caps = caps if caps is not None else capabilities()
    if not caps.get("volumedetect"):
        return None
    try:
        return _audible(path, caps["ffmpeg"], pass_fds=pass_fds)
    except (RenderError, UnicodeDecodeError):
        return None


def _audible(path: Path, ffmpeg: str, *, pass_fds: tuple[int, ...] = ()) -> bool | None:
    output = _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "info",
            "-nostdin",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        pass_fds=pass_fds,
        timeout=AUDIO_PROBE_TIMEOUT,
    )
    peak = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s+dB", output)
    return float(peak[1]) > -90 if peak else None


def _app_version(draft_dir: Path, reel: dict, work: Path, caps: dict, *, pass_fds: tuple[int, ...] = ()) -> None:
    """The same reel without the library music, for the owner to post from the Instagram app with an in-app
    trending sound. Photo reels (and clips whose audio the music replaced) keep only the video stream; a clip
    with music under its own audio is rendered again with just its own audio."""
    if reel.get("source") == "photos" or (reel.get("music") or {}).get("mix") == "replace":
        argv = [caps["ffmpeg"], "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(draft_dir / OUT)]
        argv += ["-map", "0:v:0", "-c:v", "copy", "-an", "-movflags", "+faststart", str(work / APP_OUT)]
    else:
        argv, _ = command(draft_dir, reel, work, caps, None)
        argv[-1] = str(work / APP_OUT)
    _run(argv, pass_fds=pass_fds)
    _, problems = video.check(work / APP_OUT, pass_fds=pass_fds)
    if problems:
        raise RenderError("the music-free reel broke Instagram's rules: " + "; ".join(problems))
    os.replace(work / APP_OUT, draft_dir / APP_OUT)


def slot_after_render(row, now: datetime) -> str | None:
    """A reel rendered after its posting window posts now if it is still its London day, else not at all."""
    from . import publish

    if not row["scheduled_for"]:
        return row["scheduled_for"]
    when = publish.posts_at(row["scheduled_for"], row["created_at"])
    if when + publish.STALE_AFTER >= now:
        return row["scheduled_for"]
    london = ZoneInfo("Europe/London")
    if publish._instant(row["scheduled_for"]).astimezone(london).date() == now.astimezone(london).date():
        return now.isoformat(timespec="seconds")
    return None


def render_due(
    conn, media_dir: Path, notify_failure=lambda row, error, final: None, now: datetime | None = None, *, reviewer=None
) -> str:
    """Render every reel draft waiting for it, one at a time; skipped while another render runs."""
    media_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(media_dir / LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "render busy"
        rows = conn.execute(
            "SELECT draft_id, topic, category, caption, reel, scheduled_for, created_at FROM drafts "
            "WHERE kind='reel' AND status IN ('pending','approved') "
            "ORDER BY scheduled_for"
        ).fetchall()
        done = failed = 0
        for row in rows:
            reel = json.loads(row["reel"] or "{}")
            review = reel.get("image_review")
            review = review if isinstance(review, dict) else {}
            needs_review = reel.get("render") == "pending" or review.get("status") in (None, "pending")
            if reel.get("render") != "pending" and not needs_review:
                continue
            try:
                if reel.get("render") == "pending":
                    reel = render(conn, media_dir, row["draft_id"], reel)
                    sound = trending_audio.pick(
                        " ".join(str(row[k] or "") for k in ("category", "topic", "caption")),
                        now or datetime.now(timezone.utc),
                    )
                    reel["app_sound"] = sound
                if needs_review:
                    path = media_dir / row["draft_id"] / reel["file"]
                    if reel["file"] not in ("reel.mp4", "reel.mov") or path.is_symlink() or path.parent.is_symlink():
                        raise RenderError("the reel's video is missing or unsafe")
                    _safe(path)
                    owner_media = (
                        conn.execute(
                            "SELECT 1 FROM uploads WHERE draft_id=? AND status='used' UNION ALL "
                            "SELECT 1 FROM clips WHERE draft_id=? AND status='used' LIMIT 1",
                            (row["draft_id"], row["draft_id"]),
                        ).fetchone()
                        is not None
                    )
                    result = image_review.frames(
                        path, reel["seconds"], reviewer, capabilities().get("ffmpeg"), _run, owner_media=owner_media
                    )
                    reel["image_review"] = {**review, **result}
                    if result["status"] != "passed":
                        with conn:
                            conn.execute(
                                "UPDATE drafts SET status='rejected', review_notes=?, decided_at=? WHERE draft_id=?",
                                (
                                    "Image review: " + "; ".join(result["reasons"]),
                                    (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
                                    row["draft_id"],
                                ),
                            )
                        notify_failure(row, "image review: " + "; ".join(result["reasons"]), True)
                done += 1
                slot = slot_after_render(row, now or datetime.now(timezone.utc))  # the clock after a long render
                if slot is None:
                    notify_failure(row, "it was made after its posting day ended", True)
                with conn:
                    conn.execute("UPDATE drafts SET scheduled_for=? WHERE draft_id=?", (slot, row["draft_id"]))
            except (RenderError, OSError, KeyError, TypeError, ValueError) as exc:
                error = str(exc) if isinstance(exc, RenderError) else type(exc).__name__
                tries = int(reel.get("render_attempts", 0)) + 1
                final = tries >= ATTEMPTS
                reel = {**reel, "render_attempts": tries, "render_error": error[:200]}
                if final:
                    reel["render"] = "failed"
                failed += 1
                notify_failure(row, error, final)
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                latest = conn.execute("SELECT reel FROM drafts WHERE draft_id=?", (row["draft_id"],)).fetchone()
                try:
                    stored = json.loads(latest[0] or "{}") if latest else {}
                except (TypeError, ValueError):
                    stored = {}
                stored = stored if isinstance(stored, dict) else {}
                for key in ("hold", "hold_version"):  # set by the owner while this rendered
                    if key in stored:
                        reel[key] = stored[key]
                reel.pop("manual_at", None)  # taken for the app, or handed back by approving, meanwhile
                if stored.get("manual_at"):
                    reel["manual_at"] = stored["manual_at"]
                conn.execute(
                    "UPDATE drafts SET reel=? WHERE draft_id=? AND kind='reel'",
                    (json.dumps(reel, ensure_ascii=False), row["draft_id"]),
                )
    return f"rendered {done}, failed {failed}"
