"""Deterministic, local next-session suggestions; not training or medical diagnoses."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict

from .metrics import DrillTrend
from .models import METRIC_UNITS, ValidationError


def validate_goal(goal: str | None) -> None:
    if goal is not None and (not isinstance(goal, str) or goal not in METRIC_UNITS):
        raise ValidationError("goal")


def next_session(trends: Sequence[DrillTrend], *, goal: str | None = None) -> dict:
    validate_goal(goal)
    matching = [trend for trend in trends if goal is None or trend.metric == goal]
    if not matching:
        return {
            "status": "insufficient_evidence",
            "goal": goal,
            "suggestion": None,
            "reason": "No matching drill was recorded on at least two different days in the last 28 days.",
            "evidence": None,
        }
    # Prefer a decline to re-check, then the most recently repeated drill, without comparing unlike units.
    chosen = max(matching, key=lambda trend: (trend.direction == "declined", trend.latest.date, trend.recorded_days))
    reason = (
        "The latest daily mean was worse than the first comparable daily mean."
        if chosen.direction == "declined"
        else "Repeating this recently measured drill adds another comparable observation."
    )
    return {
        "status": "suggested",
        "goal": goal,
        "suggestion": f"Repeat {chosen.drill} for {chosen.metric} with the same setup and record the result in {chosen.unit}.",
        "reason": reason,
        "evidence": asdict(chosen),
    }
