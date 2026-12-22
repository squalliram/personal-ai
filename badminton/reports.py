"""Assemble a measured snapshot and a separate next-session suggestion."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, timedelta

from .metrics import TREND_DAYS, drill_trends, recent_frequency, week_totals
from .models import RecordedSession
from .recommendations import next_session


def report_start(today: date) -> date:
    return today - timedelta(days=TREND_DAYS - 1)


def _recent_session(record: RecordedSession) -> dict:
    session = asdict(record.session)
    del session["notes"]
    return {"id": record.id, "recorded_at": record.recorded_at, **session}


def build_report(
    records: Sequence[RecordedSession],
    today: date,
    *,
    goal: str | None = None,
    last_recorded_session_date: date | None = None,
) -> dict:
    start = report_start(today)
    first, last = start.isoformat(), today.isoformat()
    recent = sorted(
        (record for record in records if first <= record.session.session_date <= last),
        key=lambda record: (record.session.session_date, record.session.started_at or "", record.id),
        reverse=True,
    )
    monday = today - timedelta(days=today.weekday())
    trends = drill_trends(recent)
    recommendation = next_session(trends, goal=goal)
    if evidence := recommendation["evidence"]:
        recorded_at = {record.id: record.recorded_at for record in recent}
        for day in (evidence["first"], evidence["latest"]):
            day["sessions"] = [
                {"id": session_id, "recorded_at": recorded_at[session_id]} for session_id in day["session_ids"]
            ]
    return {
        "as_of": last,
        "measured_facts": {
            "current_week": week_totals(recent, monday, today),
            "previous_week": week_totals(recent, monday - timedelta(days=7), monday - timedelta(days=1)),
            "recent_frequency": recent_frequency(records, today, last_recorded_session_date=last_recorded_session_date),
            "trend_start": first,
            "drill_trends": [asdict(trend) for trend in trends],
            "recent_sessions": [_recent_session(record) for record in recent[:10]],
        },
        "recommendation": recommendation,
    }


def render_markdown(report: dict) -> str:
    facts = report["measured_facts"]
    lines = [f"# Badminton training — {report['as_of']}", "", "## Measured facts", ""]
    for name, key in (("Current week", "current_week"), ("Previous week", "previous_week")):
        week = facts[key]
        focus = (
            ", ".join(f"`{label}` ({count})" for label, count in week["focus_distribution"].items()) or "none recorded"
        )
        lines.extend(
            [
                f"- {name} ({week['start']} to {week['through']}): {week['session_count']} sessions, "
                f"{week['training_minutes']} minutes, {week['training_load']} load (minutes × RPE).",
                f"  Focus: {focus}.",
            ]
        )
    frequency = facts["recent_frequency"]
    days = ", ".join(frequency["days_without_recorded_training"]) or "none"
    last = frequency["last_recorded_session_date"]
    recency = f"{last} ({frequency['days_since_last_session']} days ago)" if last else "none"
    lines.extend(
        [
            f"- Last 7 days: {frequency['session_count']} sessions on {frequency['training_days']} days.",
            f"- Days without recorded training: {days}.",
            f"- Last recorded session: {recency}.",
            "",
            "### Comparable drills",
            "",
        ]
    )
    for trend in facts["drill_trends"]:
        first, latest = trend["first"], trend["latest"]
        lines.append(
            f"- `{trend['drill']}` / `{trend['metric']}`: "
            f"{first['mean_value']:.4g} ({first['date']}) → {latest['mean_value']:.4g} ({latest['date']}) "
            f"{trend['unit']} ({trend['direction']})."
        )
    if not facts["drill_trends"]:
        lines.append("No comparable drills recorded.")
    recommendation = report["recommendation"]
    lines.extend(["", "## Next-session suggestion", ""])
    evidence = recommendation["evidence"]
    if evidence:
        citations = ", ".join(
            f"{session['id']} (recorded {session['recorded_at']})"
            for day in (evidence["first"], evidence["latest"])
            for session in day["sessions"]
        )
        lines.extend([recommendation["suggestion"], "", f"Evidence: sessions {citations}."])
    else:
        lines.append("Insufficient evidence for a suggestion.")
    lines.append(recommendation["reason"])
    return "\n".join(lines) + "\n"
