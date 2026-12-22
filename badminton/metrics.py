"""Measured workload, recorded frequency and comparable drill trends."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean

from .models import RecordedSession

TREND_DAYS = 28
FREQUENCY_DAYS = 7


def week_totals(records: Sequence[RecordedSession], start: date, end: date) -> dict:
    sessions = [record.session for record in records if start <= date.fromisoformat(record.session.session_date) <= end]
    focus = Counter(label for session in sessions for label in session.focus_areas)
    return {
        "start": start.isoformat(),
        "through": end.isoformat(),
        "session_count": len(sessions),
        "training_minutes": sum(session.duration_minutes for session in sessions),
        "training_load": sum(session.duration_minutes * session.rpe for session in sessions),
        "focus_distribution": dict(sorted(focus.items())),
    }


def recent_frequency(
    records: Sequence[RecordedSession], today: date, *, last_recorded_session_date: date | None = None
) -> dict:
    dates = [(today - timedelta(days=i)).isoformat() for i in range(FREQUENCY_DAYS - 1, -1, -1)]
    last_session = (
        last_recorded_session_date.isoformat()
        if last_recorded_session_date and last_recorded_session_date <= today
        else None
    )
    counts: Counter[str] = Counter()
    for record in records:
        day = record.session.session_date
        if day <= dates[-1]:
            if last_session is None or day > last_session:
                last_session = day
            if day >= dates[0]:
                counts[day] += 1
    training_days = [day for day in dates if counts[day]]
    return {
        "start": dates[0],
        "through": dates[-1],
        "session_count": sum(counts[day] for day in dates),
        "training_days": len(training_days),
        "days_without_recorded_training": [day for day in dates if not counts[day]],
        "last_recorded_session_date": last_session,
        "days_since_last_session": (today - date.fromisoformat(last_session)).days if last_session else None,
    }


@dataclass(frozen=True)
class DrillDay:
    date: str
    mean_value: float
    session_ids: tuple[int, ...]
    attempt_count: int


@dataclass(frozen=True)
class DrillTrend:
    metric: str
    drill: str
    unit: str
    first: DrillDay
    latest: DrillDay
    recorded_days: int
    change: float
    direction: str


def _drill_day(day: str, attempts: list[tuple[int, float]]) -> DrillDay:
    return DrillDay(
        day, mean(value for _, value in attempts), tuple(sorted({sid for sid, _ in attempts})), len(attempts)
    )


def drill_trends(records: Sequence[RecordedSession]) -> list[DrillTrend]:
    groups = defaultdict(lambda: defaultdict(list))
    for record in records:
        day = record.session.session_date
        for item in record.session.measurements:
            groups[item.metric, item.drill, item.unit][day].append((record.id, item.value))
    trends = []
    for (metric, drill, unit), days in sorted(groups.items()):
        if len(days) < 2:
            continue
        first_day, latest_day = min(days), max(days)
        first, latest = _drill_day(first_day, days[first_day]), _drill_day(latest_day, days[latest_day])
        change = round(latest.mean_value - first.mean_value, 4)
        progress = -change if metric == "footwork_drill_time" else change
        direction = "improved" if progress > 0 else "declined" if progress < 0 else "unchanged"
        trends.append(DrillTrend(metric, drill, unit, first, latest, len(days), change, direction))
    return trends
