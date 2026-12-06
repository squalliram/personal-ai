"""Opt-in provider-reported token counts; no request or response content."""

import json
import os
import re
import sqlite3
import stat
import sys
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path

DB_NAME = "jarvis_ai_usage.sqlite3"
RETENTION_SECONDS = 45 * 86400
_capture: ContextVar[tuple[Path, str] | None] = ContextVar("ai_usage_capture", default=None)


@contextmanager
def capture(path: Path | None, caller: str):
    token = _capture.set((path, caller) if path is not None else None)
    try:
        yield
    finally:
        _capture.reset(token)


def _is_private_store(path: Path, *, create: bool = False) -> bool:
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags | (os.O_CREAT if create else 0), 0o600)
    try:
        info = os.fstat(fd)
        return stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077
    finally:
        os.close(fd)


def _prune(conn: sqlite3.Connection, now: int) -> None:
    conn.execute("PRAGMA secure_delete=ON")
    conn.execute("DELETE FROM usage WHERE recorded_at < ?", (now - RETENTION_SECONDS,))


def maintain(path: Path) -> None:
    """Expire usage even when neither caller records a new result."""
    try:
        if _is_private_store(path):
            uri = path.absolute().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as conn, conn:
                _prune(conn, int(time.time()))
    except (OSError, sqlite3.Error):
        pass


def _store(path: Path, caller: str, provider: str, operation: str, model: str, counts: dict[str, int]) -> None:
    def number(*keys: str) -> int | None:
        return next((counts[key] for key in keys if key in counts and counts[key] < 10**9), None)

    prompt, completion = number("prompt_tokens", "input_tokens"), number("completion_tokens", "output_tokens")
    total, cached = number("total_tokens"), number("cached_prompt_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    if all(value is None for value in (prompt, completion, total, cached)):
        return
    model = model if re.fullmatch(r"[a-zA-Z0-9._@/:-]{1,128}", model) else "unknown"
    if not _is_private_store(path, create=True):
        return
    now = int(time.time())
    with closing(sqlite3.connect(path, timeout=0.25)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS usage (recorded_at INTEGER NOT NULL, caller TEXT NOT NULL, "
            "provider TEXT NOT NULL, operation TEXT NOT NULL, model TEXT NOT NULL, prompt_tokens INTEGER, "
            "completion_tokens INTEGER, total_tokens INTEGER, cached_prompt_tokens INTEGER)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS usage_recorded_at ON usage(recorded_at)")
        conn.execute(
            "INSERT INTO usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (now, caller, provider, operation, model, prompt, completion, total, cached),
        )
        _prune(conn, now)


def record(provider: str, operation: str, reply: object, *, model: str = "unknown") -> None:
    destination = _capture.get()
    stderr = os.environ.get("JARVIS_AI_USAGE_LOG") == "1"
    if (destination is None and not stderr) or not isinstance(reply, dict):
        return
    usage = reply.get("usage")
    if not isinstance(usage, dict):
        return
    counts = {}
    for field in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(field)
        if type(value) is int and 0 <= value < 2**63:
            counts[field] = value
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if type(cached) is int and 0 <= cached < 2**63:
        counts["cached_prompt_tokens"] = cached
    if not counts:
        return
    if destination is not None:
        try:
            _store(*destination, provider, operation, model, counts)
        except (OSError, sqlite3.Error):
            pass
    if stderr:
        try:
            print(
                "jarvis_ai_usage " + json.dumps({"provider": provider, "operation": operation, **counts}),
                file=sys.stderr,
            )
        except (OSError, ValueError):
            pass
