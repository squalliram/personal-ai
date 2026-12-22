"""Use connector snapshot data to propose actions without modifying sources."""

from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta
from itertools import combinations

from daily_briefing.briefing import rank_tasks
from daily_briefing.snapshot import Snapshot

from .models import LONDON, CalendarClash, ChecklistItem, FamilyEvent, SuggestedAction, instant


def _snapshot_time(value: str) -> date | datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if len(value) == 10:
        return parsed.date()
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=LONDON)


def _calendar_intervals(
    snapshot: Snapshot,
) -> Iterator[tuple[str, str | None, frozenset[str], datetime, datetime]]:
    seen = set()
    for record in snapshot.events:
        if not record.get("start"):
            continue
        try:
            start = _snapshot_time(record["start"])
            if value := record.get("end"):
                end = _snapshot_time(value)
            elif not isinstance(start, datetime):
                end = start + timedelta(days=1)
            else:
                continue
            left, right = instant(start), instant(end)
        except (ValueError, OverflowError):
            continue
        if right <= left:
            continue
        ref = record.get("url") or record.get("id")
        title = record.get("title") or "Untitled calendar event"
        key = (record.get("id") or ref or title, left, right)
        if key not in seen:
            seen.add(key)
            references = frozenset(value for value in (record.get("url"), record.get("id")) if value)
            yield title, ref, references, left, right


def calendar_clashes(
    events: Iterable[FamilyEvent], snapshot: Snapshot, *, start: date, end: date
) -> tuple[CalendarClash, ...]:
    """Find real interval overlaps in the window; adjacent commitments do not clash."""
    window_start, window_end = instant(start), instant(end)
    family = [(event, instant(event.starts_at), instant(event.ends_at)) for event in events if event.id is not None]
    clashes: list[CalendarClash] = []

    def add(event: FamilyEvent, title: str, source: str, ref: str | None, left: datetime, right: datetime) -> None:
        if max(left, window_start) < min(right, window_end):
            clashes.append(CalendarClash(event.id, event.title, title, source, left, right, ref))

    for (event, left, right), (other, other_left, other_right) in combinations(family, 2):
        add(event, other.title, "family", other.source_ref, max(left, other_left), min(right, other_right))
    mirrors = {(event.source_ref, left, right) for event, left, right in family if event.source_ref}
    for title, ref, references, other_left, other_right in _calendar_intervals(snapshot):
        if any((reference, other_left, other_right) in mirrors for reference in references):
            continue
        for event, left, right in family:
            if event.source_ref not in references:
                add(event, title, "calendar", ref, max(left, other_left), min(right, other_right))
    return tuple(sorted(clashes, key=lambda clash: clash.starts_at))


def suggested_actions(
    overdue: tuple[ChecklistItem, ...],
    approaching: tuple[ChecklistItem, ...],
    clashes: tuple[CalendarClash, ...],
    snapshot: Snapshot,
    *,
    start: date,
    end: date,
) -> tuple[SuggestedAction, ...]:
    actions = [SuggestedAction(f"Review overdue preparation: {item.title}", "family") for item in overdue]
    actions.extend(SuggestedAction(f"Plan preparation: {item.title}", "family") for item in approaching)
    actions.extend(
        SuggestedAction(
            f"Check the overlap between {clash.event_title} and {clash.other_title}.",
            clash.other_source,
            clash.other_ref,
        )
        for clash in clashes
    )
    due_soon = []
    for task in snapshot.tasks:
        if not task.get("due"):
            continue
        try:
            due = _snapshot_time(task["due"])
            day = due.astimezone(LONDON).date() if isinstance(due, datetime) else due
        except (ValueError, OverflowError):
            continue
        if start <= day < end:
            due_soon.append({**task, "due": day.isoformat()})
    actions.extend(
        SuggestedAction(
            f"Review existing Notion deadline ({task['due']}): {task.get('title') or 'Untitled task'}",
            "notion",
            task.get("url") or task.get("id"),
        )
        for task in rank_tasks(due_soon, start)[:3]
    )
    return tuple(actions)
