"""Instagram in-app sounds seen trending in published weekly trend roundups, for reels the owner posts from the
app herself. Meta's API can't attach in-app audio, so these are only ever suggestions shown with the reel; the
list is curated by hand from the cited source and an entry older than MAX_AGE is never suggested."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

FILE = Path(__file__).with_name("trending_audio.json")
MAX_AGE = timedelta(days=28)
LONDON = ZoneInfo("Europe/London")
KEYS = ("title", "artist", "trend", "source", "seen_on")


def load(path: Path = FILE) -> list[dict]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    valid = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k].strip() for k in KEYS):
            continue
        try:
            date.fromisoformat(entry["seen_on"])
        except ValueError:
            continue
        if entry["source"].startswith("https://") and isinstance(entry.get("fits"), list):
            valid.append(entry)
    return valid


def pick(text: str, now: datetime, entries: list[dict] | None = None) -> dict | None:
    """The fresh sound whose themes best match the reel's category, topic and caption; None if none fits."""
    today = now.astimezone(LONDON).date()
    words = set(re.findall(r"[a-z0-9]+", text.lower()))
    best = None
    for entry in load() if entries is None else entries:
        seen = date.fromisoformat(entry["seen_on"])
        if not today - MAX_AGE <= seen <= today:
            continue
        score = len(words & {str(f).lower() for f in entry["fits"]})
        if score and (best is None or (score, seen) > best[0]):
            best = ((score, seen), entry)
    return {k: best[1][k] for k in KEYS} if best else None
