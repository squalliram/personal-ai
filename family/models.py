"""Local records, unconfirmed notice candidates and report results."""

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
EVENT_CATEGORIES = (
    "school_activity",
    "sport_club",
    "appointment",
    "family_outing",
    "travel",
    "household_commitment",
)
CHECKLIST_STATES = ("pending", "done")


def instant(value: date | datetime) -> datetime:
    """Normalise a London date or aware datetime to a comparable UTC instant."""
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("Timed events require an explicit timezone")
        return value.astimezone(timezone.utc)
    return datetime.combine(value, time.min, LONDON).astimezone(timezone.utc)


@dataclass(frozen=True)
class FamilyEvent:
    title: str
    category: str
    starts_at: date | datetime
    ends_at: date | datetime
    family_member: str | None = None
    source_ref: str | None = None
    notes: str | None = None
    id: int | None = None


@dataclass(frozen=True)
class ChecklistItem:
    event_id: int
    title: str
    deadline: date | None = None
    status: str = "pending"
    id: int | None = None


@dataclass(frozen=True)
class CandidateEvent:
    day: date
    line: int


@dataclass(frozen=True)
class CandidateTask:
    action: str
    deadline: date | None
    line: int
    excerpt: str = ""


@dataclass(frozen=True)
class ExtractedNotice:
    events: tuple[CandidateEvent, ...] = ()
    tasks: tuple[CandidateTask, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CalendarClash:
    event_id: int
    event_title: str
    other_title: str
    other_source: str
    starts_at: datetime
    ends_at: datetime
    other_ref: str | None = None


@dataclass(frozen=True)
class SuggestedAction:
    text: str
    source: str
    source_ref: str | None = None


@dataclass(frozen=True)
class WeeklySummary:
    start: date
    end: date
    commitments: tuple[FamilyEvent, ...]
    outstanding: tuple[ChecklistItem, ...]
    approaching: tuple[ChecklistItem, ...]
    overdue: tuple[ChecklistItem, ...]
    clashes: tuple[CalendarClash, ...]
    suggestions: tuple[SuggestedAction, ...]
    source_warnings: tuple[str, ...]
