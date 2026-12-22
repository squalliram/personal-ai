"""Validated inputs for completed sessions and repeatable drills."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
SESSION_TYPES = ("coaching", "club", "match", "individual_practice")
METRIC_UNITS = {
    "smash_accuracy": ("percent",),
    "defensive_return_success": ("percent",),
    "serve_accuracy": ("percent",),
    "footwork_drill_time": ("seconds",),
    "endurance_drill_result": ("seconds", "reps", "metres"),
}
LABEL = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", re.ASCII)
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class ValidationError(ValueError):
    """Invalid session or measurement; the message identifies only a field."""


def _integer(value: object, low: int, high: int, name: str) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValidationError(name)


def _label(value: object, name: str) -> None:
    if not isinstance(value, str) or len(value) > 48 or not LABEL.fullmatch(value):
        raise ValidationError(name)


def _timestamp(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 32 or not TIMESTAMP.fullmatch(value):
        raise ValidationError(name)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise ValidationError(name) from None


@dataclass(frozen=True)
class Measurement:
    metric: str
    drill: str
    value: float
    unit: str
    measured_at: str | None = None

    def __post_init__(self) -> None:
        _label(self.drill, "drill")
        if not isinstance(self.metric, str) or self.metric not in METRIC_UNITS:
            raise ValidationError("metric")
        if self.unit not in METRIC_UNITS[self.metric]:
            raise ValidationError("unit")
        upper = 100 if self.unit == "percent" else 1_000_000
        if type(self.value) not in (int, float) or not 0 <= self.value <= upper or not math.isfinite(self.value):
            raise ValidationError("value")
        if self.metric == "footwork_drill_time" and self.value == 0:
            raise ValidationError("value")
        if self.unit == "reps" and self.value % 1:
            raise ValidationError("value")
        object.__setattr__(self, "value", float(self.value) or 0.0)
        object.__setattr__(self, "measured_at", _timestamp(self.measured_at, "measured_at"))

    @classmethod
    def from_payload(cls, payload: object) -> Measurement:
        required = {"metric", "drill", "value", "unit"}
        if not isinstance(payload, dict) or not required <= payload.keys() <= required | {"measured_at"}:
            raise ValidationError("measurements")
        return cls(**payload)


@dataclass(frozen=True)
class Session:
    session_date: str
    session_type: str
    duration_minutes: int
    rpe: int
    focus_areas: tuple[str, ...] = ()
    notes: str | None = field(default=None, repr=False)
    fatigue: int | None = None
    soreness: int | None = None
    measurements: tuple[Measurement, ...] = ()
    started_at: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.session_date, str)
            or len(self.session_date) != 10
            or not DATE.fullmatch(self.session_date)
        ):
            raise ValidationError("session_date")
        try:
            session_day = date.fromisoformat(self.session_date)
        except ValueError:
            raise ValidationError("session_date") from None
        started_at = _timestamp(self.started_at, "started_at")
        if started_at:
            try:
                local_day = datetime.fromisoformat(started_at).astimezone(LONDON).date()
            except OverflowError:
                raise ValidationError("started_at") from None
            if local_day != session_day:
                raise ValidationError("started_at")
        object.__setattr__(self, "started_at", started_at)
        if self.session_type not in SESSION_TYPES:
            raise ValidationError("session_type")
        _integer(self.duration_minutes, 1, 1440, "duration_minutes")
        _integer(self.rpe, 1, 10, "rpe")
        if self.fatigue is not None:
            _integer(self.fatigue, 1, 10, "fatigue")
        if self.soreness is not None:
            _integer(self.soreness, 1, 10, "soreness")
        if not isinstance(self.focus_areas, (list, tuple)) or len(self.focus_areas) > 12:
            raise ValidationError("focus_areas")
        for label in self.focus_areas:
            _label(label, "focus_areas")
        if len(set(self.focus_areas)) != len(self.focus_areas):
            raise ValidationError("focus_areas")
        object.__setattr__(self, "focus_areas", tuple(self.focus_areas))
        if self.notes is not None:
            if not isinstance(self.notes, str) or len(self.notes) > 2000 or "\x00" in self.notes:
                raise ValidationError("notes")
            try:
                self.notes.encode("utf-8")
            except UnicodeEncodeError:
                raise ValidationError("notes") from None
        if not isinstance(self.measurements, (list, tuple)) or len(self.measurements) > 40:
            raise ValidationError("measurements")
        if not all(isinstance(item, Measurement) for item in self.measurements):
            raise ValidationError("measurements")
        object.__setattr__(self, "measurements", tuple(self.measurements))

    @classmethod
    def from_payload(cls, payload: object) -> Session:
        required = {"session_date", "session_type", "duration_minutes", "rpe"}
        optional = {"started_at", "focus_areas", "notes", "fatigue", "soreness", "measurements"}
        if not isinstance(payload, dict) or not required <= payload.keys() <= required | optional:
            raise ValidationError("session")
        measurements = payload.get("measurements", [])
        if not isinstance(measurements, list) or len(measurements) > 40:
            raise ValidationError("measurements")
        return cls(**{**payload, "measurements": tuple(Measurement.from_payload(item) for item in measurements)})


@dataclass(frozen=True)
class RecordedSession:
    id: int
    recorded_at: str
    session: Session
