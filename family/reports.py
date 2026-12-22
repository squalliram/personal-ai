"""Review family logistics for the next seven London calendar days."""

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

import notifications
from daily_briefing.snapshot import Snapshot, load

from .checklists import deadlines, read_items
from .events import read_events
from .models import LONDON, ChecklistItem, WeeklySummary
from .recommendations import calendar_clashes, suggested_actions
from .storage import DEFAULT_DATABASE, read_transaction

_MARKDOWN = re.compile(r"([\\`*_{}\[\]()#!|~])")


def weekly_summary(
    *, database: Path = DEFAULT_DATABASE, snapshot_path: Path | None = None, today: date | None = None
) -> WeeklySummary:
    start = today if today is not None else datetime.now(LONDON).date()
    end = start + timedelta(days=7)
    warnings = []
    try:
        with read_transaction(database) as conn:
            events = read_events(conn, start=start, end=end)
            outstanding = read_items(conn, outstanding_only=True)
    except FileNotFoundError:
        events, outstanding = [], []
        warnings.append("Family database not initialised.")
    snapshot = load(snapshot_path) if snapshot_path is not None else Snapshot()
    if snapshot_path is None:
        warnings.append("No Calendar or Notion snapshot supplied.")
    elif snapshot.errors:
        warnings.append("Connector snapshot reported errors; Calendar or Notion coverage may be incomplete.")
    overdue, approaching = deadlines(outstanding, start, end)
    clashes = calendar_clashes(events, snapshot, start=start, end=end)
    suggestions = suggested_actions(overdue, approaching, clashes, snapshot, start=start, end=end)
    return WeeklySummary(
        start, end, tuple(events), tuple(outstanding), approaching, overdue, clashes, suggestions, tuple(warnings)
    )


def _text(value: str) -> str:
    return escape(_MARKDOWN.sub(r"\\\1", " ".join(value.split())), quote=False)


def _when(value: date | datetime) -> str:
    return value.astimezone(LONDON).isoformat(timespec="minutes") if isinstance(value, datetime) else value.isoformat()


def _reference(value: str | None) -> str:
    return f" — source: {_text(value)}" if value else ""


def _preparation(item: ChecklistItem) -> str:
    due = f" — due {item.deadline}" if item.deadline else ""
    return f"{_text(item.title)} (event #{item.event_id}){due}"


def render_markdown(summary: WeeklySummary) -> str:
    lines = [
        f"# Weekly Family Summary — {summary.start} to {summary.end - timedelta(days=1)}",
        "",
        "Times are Europe/London; all-day event end dates are exclusive.",
    ]

    def section(title: str, entries: Iterable[str], empty: str = "None.") -> None:
        lines.extend(("", f"## {title}"))
        lines.extend([f"- {entry}" for entry in entries] or [f"- {empty}"])

    section(
        "Upcoming commitments",
        (
            f"{_when(event.starts_at)} to {_when(event.ends_at)}: {_text(event.title)} "
            f"({event.category.replace('_', ' ')}, event #{event.id}){_reference(event.source_ref)}"
            for event in summary.commitments
        ),
    )
    section("Outstanding preparation", map(_preparation, summary.outstanding))
    section("Approaching deadlines", map(_preparation, summary.approaching))
    section("Overdue preparation", map(_preparation, summary.overdue))
    section(
        "Calendar conflicts",
        (
            f"{_when(item.starts_at)} to {_when(item.ends_at)}: {_text(item.event_title)} overlaps "
            f"{_text(item.other_title)} ({item.other_source}){_reference(item.other_ref)}"
            for item in summary.clashes
        ),
        "None detected from available data.",
    )
    section(
        "Suggested next actions (not commitments)",
        (f"{_text(action.text)}{_reference(action.source_ref)}" for action in summary.suggestions),
    )
    if summary.source_warnings:
        section("Source coverage", summary.source_warnings)
    return "\n".join(lines) + "\n"


def notify_weekly_summary(
    summary: WeeklySummary,
    *,
    approved: bool = False,
    env: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> int | None:
    """Send only an approved metadata-only summary notification via the owner channel."""
    if approved is not True:
        raise PermissionError("Approval is required to send a family notification")
    return notifications.notify(
        source="family",
        outcome="ok",
        title=f"Family summary ready for {summary.start.isoformat()}",
        key=f"family-weekly:{summary.start.isoformat()}",
        env=env,
        now=now,
    )
