"""Read-only adapters and evidence-based health for existing Personal AI data sources.

Every database is opened with SQLite ``mode=ro``. Never call the energy storage, report, dashboard
or CLI writers from here: on a legacy database they rebuild derived tables.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import stat
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from badminton.reports import build_report, report_start
from badminton.storage import latest_session_date, read_sessions
from family import checklists as family_checklists
from family import events as family_events
from family import storage as family_storage
from instagram_agent import content_plan as instagram_content_plan
from instagram_agent import learnings as instagram_learnings
from instagram_agent import music as instagram_music
from instagram_agent import publish as instagram_publish
from instagram_agent import render as instagram_render
from instagram_agent import storage as instagram_storage
from instagram_agent import trending_audio as instagram_trending_audio
from octopus_energy.mcp_server import RefreshRequiredError, dispatch
from octopus_energy.refresh import validate_status

from .config import Settings
from .instagram_analytics import performance as instagram_performance

LONDON = ZoneInfo("Europe/London")
HEALTH_STATES = (
    "operational",
    "running",
    "degraded",
    "stale",
    "failed",
    "refresh_required",
    "not_configured",
    "not_implemented",
    "unverified",
)
ENERGY_BASIS = {
    "consumption_kwh": "measured",
    "total_cost_gbp": "estimated",
    "anomalies": "inferred",
    "tariffs": "source_record",
}
_REPORT_NAME = re.compile(r"\d{4}-\d\d-\d\d\.md")


def connect_read_only(path: Path) -> sqlite3.Connection:
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("Database unavailable")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _health(
    source_id: str, name: str, domain: str, kind: str, status: str, summary: str, now: datetime, **evidence
) -> dict:
    assert status in HEALTH_STATES
    return {
        "id": source_id,
        "name": name,
        "domain": domain,
        "kind": kind,
        "status": status,
        "summary": summary,
        "evidence": evidence,
        "checked_at": now.isoformat(timespec="seconds"),
    }


def badminton_summary(settings: Settings, now: datetime, *, goal: str | None = None) -> dict:
    today = now.astimezone(LONDON).date()
    records = []
    last_recorded_session_date = None
    state, summary = "not_configured", "No badminton training database yet."
    if settings.badminton_db is not None:
        try:
            with closing(connect_read_only(settings.badminton_db)) as conn:
                conn.execute("BEGIN")
                records = read_sessions(conn, report_start(today), today)
                if not records:
                    last_recorded_session_date = latest_session_date(conn, today)
        except FileNotFoundError:
            pass
        except (sqlite3.Error, OSError, ValueError, RecursionError):
            state, summary = "degraded", "Badminton training database could not be read."
        else:
            state, summary = "operational", "Badminton training database is readable."
    return {
        **build_report(records, today, goal=goal, last_recorded_session_date=last_recorded_session_date),
        "health": _health("badminton", "Badminton", "badminton", "sqlite", state, summary, now),
    }


# Energy -----------------------------------------------------------------------------------------


def energy_snapshot(settings: Settings, now: datetime) -> dict:
    path = settings.energy_db
    result = {
        "source": "octopus_energy",
        "state": "not_configured",
        "basis": ENERGY_BASIS,
        "actual_bills": {
            "available": False,
            "reason": "No bill source is integrated. Costs are estimates from stored tariff rates.",
        },
        "notice": "Whole-home meter data cannot identify individual appliances.",
        "totals": [],
        "daily": [],
        "monthly": [],
        "tariffs": [],
        "anomalies": [],
        "coverage": [],
        "sync_history": [],
        "last_successful_sync_at": None,
    }
    if path.is_symlink() or not path.is_file():
        return result
    try:
        with closing(connect_read_only(path)) as conn:
            result["sync_history"] = [
                dict(row)
                for row in conn.execute(
                    "SELECT started_at,ended_at,status,electricity_records,gas_records,error_category "
                    "FROM sync_history ORDER BY id DESC LIMIT 10"
                )
            ]
            success = conn.execute(
                "SELECT ended_at FROM sync_history WHERE status='success' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            result["last_successful_sync_at"] = success["ended_at"] if success else None
    except (OSError, sqlite3.Error):
        result["state"] = "unavailable"
        return result
    today = now.date()
    try:
        result["totals"] = dispatch("get_energy_summary", {}, path)
        result["daily"] = dispatch(
            "get_daily_consumption",
            {"start": (today - timedelta(days=14)).isoformat(), "end": (today + timedelta(days=1)).isoformat()},
            path,
        )
        monthly = dispatch("get_monthly_bill_comparison", {}, path)
        # Cap each fuel separately so one fuel's newer months never crowd out the other's.
        result["monthly"] = [
            row for fuel in ("electricity", "gas") for row in [r for r in monthly if r["fuel"] == fuel][:12]
        ]
        result["tariffs"] = dispatch("get_tariff_details", {}, path)
        result["anomalies"] = sorted(
            dispatch("detect_energy_anomalies", {}, path), key=lambda row: row["date"], reverse=True
        )[:10]
        with closing(connect_read_only(path)) as conn:
            # The exact dates behind the available-period totals (all stored daily rows).
            result["coverage"] = [
                dict(row)
                for row in conn.execute(
                    "SELECT fuel,MIN(date) first_date,MAX(date) last_date,COUNT(*) days "
                    "FROM daily_costs GROUP BY fuel ORDER BY fuel"
                )
            ]
        result["state"] = "available"
    except RefreshRequiredError:
        result["state"] = "refresh_required"
    except (OSError, sqlite3.Error):
        result["state"] = "unavailable"
    return result


def energy_history(settings: Settings, now: datetime, snapshot: dict, days: int) -> list[dict]:
    """Daily rows for both fuels over the last `days` London days, through the read-only MCP tool."""
    if snapshot["state"] != "available":
        return []
    today = now.astimezone(LONDON).date()
    try:
        return dispatch(
            "get_daily_consumption",
            {"start": (today - timedelta(days=days)).isoformat(), "end": today.isoformat()},
            settings.energy_db,
        )
    except (RefreshRequiredError, OSError, sqlite3.Error):
        return []


def energy_health(snapshot: dict, settings: Settings, now: datetime) -> dict:
    history = snapshot["sync_history"]
    latest = history[0] if history else {}
    evidence = {
        "latest_sync_status": latest.get("status"),
        "latest_sync_ended_at": latest.get("ended_at"),
        "latest_error_category": latest.get("error_category"),
        "last_successful_sync_at": snapshot["last_successful_sync_at"],
        "latest_daily_date": max((row["date"] for row in snapshot["daily"]), default=None),
    }
    state = snapshot["state"]
    if state == "not_configured":
        status, summary = "not_configured", "No energy database exists at the configured path."
    elif state == "unavailable":
        status, summary = "failed", "The energy database could not be read."
    elif state == "refresh_required":
        status = "refresh_required"
        summary = (
            "The database uses the legacy derived-cost schema. Read-only views stay unavailable until an "
            "approved sync with the current code migrates it."
        )
    elif not latest:
        status, summary = "unverified", "No sync has been recorded."
    elif latest["status"] == "failed":
        status, summary = "failed", "The latest Octopus sync failed."
    elif latest["status"] in ("partial", "no_data"):
        status, summary = "degraded", "The latest Octopus sync returned incomplete data; earlier data was kept."
    elif latest["status"] == "running":
        status, summary = "running", "An Octopus sync is recorded as running."
    else:
        success = _instant(snapshot["last_successful_sync_at"])
        if success is None or now - success > timedelta(hours=settings.energy_stale_hours):
            status = "stale"
            summary = f"No successful sync in the last {settings.energy_stale_hours} hours."
        else:
            status, summary = "operational", "The latest Octopus sync succeeded recently."
    return _health("octopus_energy", "Octopus Energy", "energy", "local_sqlite", status, summary, now, **evidence)


DASHBOARD_KEYS = (
    "generated_at",
    "latest_reading_at",
    "last_successful_sync_at",
    "daily",
    "hourly",
    "latest_day",
    "notice",
)
DASHBOARD_MAX_BYTES = 8 * 1024 * 1024


def _non_finite(token: str):
    raise ValueError(f"non-finite number {token}")


def _finite(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def energy_dashboard(settings: Settings) -> dict:
    """Read the snapshot the energy runner publishes for /energy-usage (``data.json`` beside the status).

    This is the exact dataset the standalone dashboard renders, so the Energy view keeps parity with it.
    The browser validates it with the dashboard's own ``validateData`` before drawing anything.
    """
    path = settings.energy_status.with_name("data.json")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"state": "not_published", "dashboard": None}
    except OSError:
        return {"state": "unavailable", "dashboard": None}
    if not stat.S_ISREG(info.st_mode) or info.st_size > DASHBOARD_MAX_BYTES:
        return {"state": "invalid", "dashboard": None}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            raw = source.read(DASHBOARD_MAX_BYTES + 1)
        data = (
            json.loads(raw, parse_constant=_non_finite, parse_float=_finite)
            if len(raw) <= DASHBOARD_MAX_BYTES
            else None
        )
    except (OSError, ValueError):
        return {"state": "invalid", "dashboard": None}
    if (
        not isinstance(data, dict)
        or _instant(data.get("generated_at")) is None
        or not isinstance(data.get("daily"), list)
        or not isinstance(data.get("hourly"), list)
        or not isinstance(data.get("latest_reading_at", {}), dict)
    ):
        return {"state": "invalid", "dashboard": None}
    return {"state": "available", "dashboard": {key: data[key] for key in DASHBOARD_KEYS if key in data}}


def energy_refresh_status(settings: Settings) -> tuple[str, dict | None]:
    """Read the payload-free refresh status published by the energy runner."""
    path = settings.energy_status
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "invalid", None
    if not stat.S_ISREG(info.st_mode):
        return "invalid", None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            raw = source.read(16 * 1024 + 1)
        if len(raw) > 16 * 1024:
            return "invalid", None
        return "valid", validate_status(json.loads(raw))
    except (OSError, ValueError, TypeError):
        return "invalid", None


# Daily briefing ---------------------------------------------------------------------------------


def briefing_snapshot(settings: Settings, limit: int = 14) -> dict:
    result = {"state": "not_configured", "runs": [], "latest_report_date": None}
    reports = settings.briefing_reports
    try:
        if reports.is_dir() and not reports.is_symlink():
            names = [p.name for p in reports.iterdir() if _REPORT_NAME.fullmatch(p.name) and not p.is_symlink()]
            result["latest_report_date"] = max(names)[:10] if names else None
    except OSError:
        pass
    path = settings.briefing_db
    if path.is_symlink() or not path.is_file():
        return result
    try:
        with closing(connect_read_only(path)) as conn:
            # Never select `errors`: it can carry connector text, which is untrusted content.
            result["runs"] = [
                dict(row)
                for row in conn.execute(
                    "SELECT report_date,started_at,ended_at,duration_ms,calendar_events,tasks_processed,error_count "
                    "FROM execution_history ORDER BY id DESC LIMIT ?",
                    (limit,),
                )
            ]
        result["state"] = "available"
    except (OSError, sqlite3.Error):
        result["state"] = "unavailable"
    return result


def briefing_health(snapshot: dict, now: datetime) -> dict:
    latest = snapshot["runs"][0] if snapshot["runs"] else {}
    evidence = {
        "latest_report_date": latest.get("report_date"),
        "latest_run_ended_at": latest.get("ended_at"),
        "latest_error_count": latest.get("error_count"),
        "latest_report_file_date": snapshot["latest_report_date"],
    }
    if snapshot["state"] == "unavailable":
        status, summary = "failed", "The briefing run history could not be read."
    elif not latest:
        status, summary = "not_configured", "No briefing run has been recorded."
    elif latest["error_count"]:
        status, summary = "degraded", f"The latest run reported {latest['error_count']} connector error(s)."
    elif latest["report_date"] != now.date().isoformat():
        status = "stale"
        summary = "No briefing run is recorded for today. The briefing is not scheduled; run scripts/start.sh."
    else:
        status, summary = "operational", "Today's briefing ran without connector errors."
    return _health("daily_briefing", "Daily briefing", "productivity", "local_sqlite", status, summary, now, **evidence)


# Family -----------------------------------------------------------------------------------------


def family_snapshot(settings: Settings, now: datetime) -> dict:
    start = now.astimezone(LONDON).date()
    end = start + timedelta(days=7)
    result = {
        "state": "not_configured",
        "start": start.isoformat(),
        "end_exclusive": end.isoformat(),
        "commitments": [],
        "outstanding": [],
    }
    if settings.family_db is None:
        return result
    try:
        with family_storage.read_transaction(settings.family_db) as conn:
            commitments = family_events.read_events(conn, start=start, end=end)
            outstanding = family_checklists.read_items(conn, outstanding_only=True)
            event_titles = dict(
                conn.execute(
                    "SELECT id, title FROM family_events WHERE id IN "
                    "(SELECT event_id FROM family_checklist WHERE status = 'pending')"
                )
            )
    except FileNotFoundError:
        return result
    except (OSError, sqlite3.Error, ValueError, OverflowError):
        return {**result, "state": "unavailable"}
    return {
        **result,
        "state": "available",
        "commitments": [
            {
                "id": event.id,
                "title": event.title,
                "category": event.category,
                "starts_at": event.starts_at.isoformat(),
                "ends_at": event.ends_at.isoformat(),
            }
            for event in commitments
        ],
        "outstanding": [
            {
                "id": item.id,
                "event_id": item.event_id,
                "event_title": event_titles.get(item.event_id),
                "title": item.title,
                "deadline": item.deadline.isoformat() if item.deadline else None,
            }
            for item in outstanding
        ],
    }


def _family_state(settings: Settings) -> str:
    if settings.family_db is None:
        return "not_configured"
    try:
        with family_storage.read_transaction(settings.family_db) as conn:
            conn.execute("SELECT id FROM family_events LIMIT 1").fetchone()
            conn.execute("SELECT id FROM family_checklist LIMIT 1").fetchone()
    except FileNotFoundError:
        return "not_configured"
    except (OSError, sqlite3.Error):
        return "unavailable"
    return "available"


def family_health(state: str, now: datetime) -> dict:
    status, summary = {
        "not_configured": ("not_configured", "No local family database has been initialised."),
        "unavailable": ("failed", "The local family database could not be read."),
        "available": ("operational", "The local family database is readable."),
    }[state]
    return _health("family", "Family Logistics", "family", "local_sqlite", status, summary, now)


# Registry ---------------------------------------------------------------------------------------

NOT_IMPLEMENTED = (
    (
        "career",
        "External job monitoring",
        "career",
        "Career accepts private editorial intake; no external job connector.",
    ),
    ("finance", "Finance and mortgage", "finance", "No lender or bank connector. Mortgage uses a separate local API."),
    ("health_fitness", "General health and fitness", "health", "No swimming, sleep or nutrition source exists."),
    (
        "caldav",
        "CalDAV calendar",
        "calendar",
        "A CalDAV integration was described, but no CalDAV code exists in this repository. Its location needs confirming.",
    ),
)


def integrations(settings: Settings, now: datetime, energy: dict, briefing: dict) -> list[dict]:
    latest = briefing["runs"][0] if briefing["runs"] else {}
    bridge = (
        "No direct connector exists in this repository. Data arrives through a read-only connector snapshot "
        "passed to the daily briefing, so connector health is not observable here."
    )
    found = [
        energy_health(energy, settings, now),
        briefing_health(briefing, now),
        family_health(_family_state(settings), now),
        _health(
            "calendar_snapshot",
            "Calendar (connector snapshot)",
            "calendar",
            "snapshot_bridge",
            "unverified",
            bridge,
            now,
            latest_events_in_briefing=latest.get("calendar_events"),
        ),
        _health(
            "notion_snapshot",
            "Notion tasks (connector snapshot)",
            "tasks",
            "snapshot_bridge",
            "unverified",
            bridge,
            now,
            latest_tasks_in_briefing=latest.get("tasks_processed"),
        ),
    ]
    found += [
        _health(source_id, name, domain, "none", "not_implemented", summary, now)
        for source_id, name, domain, summary in NOT_IMPLEMENTED
    ]
    return found


MODULES = (
    ("overview", "Overview", "available", 1, ("octopus_energy", "daily_briefing"),
     "Integration health, briefing run status and energy summary. Priorities and recommendations arrive in Phases 2 and 4."),
    ("my-day", "My Day", "planned", 2, ("daily_briefing", "calendar_snapshot", "notion_snapshot"),
     "Will show the daily briefing safely once the snapshot contract is validated."),
    ("tasks", "Tasks", "planned", 2, ("notion_snapshot",),
     "Will show Notion tasks from the read-only snapshot, de-duplicated and ranked from supplied fields only."),
    ("calendar", "Calendar", "planned", 2, ("calendar_snapshot", "caldav"),
     "Will show events from the read-only snapshot. The CalDAV source needs locating first."),
    ("energy", "Energy", "available", 1, ("octopus_energy",),
     "Measured consumption, estimated costs, stored tariffs and statistical anomalies. Actual bills are not integrated."),
    ("career", "Career", "available", 3, (), "Private career briefings, opportunity pipeline, and reading shelf. No external job connector."),
    ("finance", "Finance", "partial", 3, ("finance",),
     "Read-only Mortgage Product Switch Readiness: recorded mortgage details, deadlines and unranked quote estimates."),
    ("family", "Family", "partial", 3, ("family",),
     "Read-only dashboard for upcoming family commitments and outstanding checklist items."),
    ("health", "Health", "partial", 3, ("health_fitness",),
     "Read-only badminton dashboard with recorded training totals, comparable drills and next-session suggestions."),
    ("agents", "AI Agents", "partial", 5, ("daily_briefing", "octopus_energy"),
     "Agent registry and offline evaluation reports. Execution evidence appears under Automations. Agents cannot be started here."),
    ("automations", "Automations", "available", 1, ("octopus_energy", "daily_briefing"),
     "Read-only registry with execution evidence. Enable, disable and run-now controls arrive in Phase 5."),
    ("integrations", "Integrations", "available", 1, (), "Evidence-based health for every known source."),
    ("settings", "Settings", "available", 1, (),
     "Session, permission level, audit log and read-only local Backup & Recovery Assurance."),
)  # fmt: skip


INSTAGRAM_COMMANDS = (
    ("/ig-reel", "One idea into a Reel: three scored hooks, the script, on-screen text and a timed beat sheet."),
    (
        "/ig-viral",
        "Ranks what is working in the niche by multiple over each account's median and writes the swipe file.",
    ),
    ("/ig-caption", "The caption, linted, with the 125 characters the feed shows before the tap."),
    ("/ig-carousel", "Swipe posts: the cover, slide copy and the 1080x1350 files."),
    ("/ig-story", "The daily story sequence, sticker choices and the DM funnel."),
    ("/ig-profile", "Scores the profile out of 100 against a 12-part rubric, then rewrites in fix-first order."),
    ("/ig-plan", "The week: what to post, which format, when, and the accounts to engage with."),
    ("/ig-human", "The humanizer: strips AI tells and invisible characters, then scores the draft."),
    ("/ig-comment", "Comments on other people's posts, picked by what the post actually is."),
    ("/ig-reply", "Sorts the thread under a post and drafts replies in priority order."),
    ("/ig-dm", "Keyword delivery, first message, collab pitch and two follow-ups."),
    ("/ig-repurpose", "One video, podcast or newsletter into a week of standalone reels and carousels."),
    ("/ig-audit", "Post-mortem on published posts, ranked by outlier multiple and sends per reach."),
)

AGENTS = (
    {
        "id": "daily-briefing",
        "name": "Daily Intelligence Briefing",
        "status": "available",
        "summary": "Builds the daily Markdown briefing from read-only Calendar and Notion snapshots.",
        "definition": "agents/daily-briefing.md",
        "runs_in": "scripts/start.sh with a connector snapshot",
        "guardrail": "Read-only. Never writes to Calendar or Notion.",
        "commands": (),
    },
    {
        "id": "energy-analyst",
        "name": "Energy Analyst",
        "status": "available",
        "summary": "Writes evidence-based energy summaries from the read-only Octopus database.",
        "definition": "agents/energy-analyst.md",
        "runs_in": "The read-only Octopus Energy MCP tools",
        "guardrail": "Read-only. Never switches tariffs or controls appliances.",
        "commands": (),
    },
    {
        "id": "instagram",
        "name": "Instagram",
        "status": "available",
        "summary": (
            "Manages Instagram content — reel scripts with scored hooks, captions, carousels, stories, DM replies,"
            " weekly planning and post audits. Daily carousels post at their slot unless rejected first."
        ),
        "definition": "agents/instagram.md",
        "runs_in": "Jarvis bridge (squalliram/jarvis) or Claude Code, via the instagram-agent-skill pack",
        "guardrail": (
            "Posts only drafts that passed review or were approved, at their slot, unless rejected first."
            " Never comments, follows or sends DMs."
        ),
        "commands": INSTAGRAM_COMMANDS,
    },
)


def agents() -> list[dict]:
    return [
        {
            **{key: value for key, value in agent.items() if key != "commands"},
            "commands": [{"command": command, "purpose": purpose} for command, purpose in agent["commands"]],
        }
        for agent in AGENTS
    ]


def modules(found: list[dict]) -> list[dict]:
    by_id = {item["id"]: item["status"] for item in found}
    return [
        {
            "id": module_id,
            "name": name,
            "state": state,
            "phase": phase,
            "summary": summary,
            "sources": [{"id": source, "status": by_id.get(source, "not_implemented")} for source in sources],
        }
        for module_id, name, state, phase, sources, summary in MODULES
    ]


# Instagram --------------------------------------------------------------------------------------

DRAFT_ID = re.compile(r"[0-9a-f]{16}")
DRAFT_COLUMNS = (
    "draft_id,created_on,created_at,status,category,topic,angle,slides,caption,hashtags,"
    "review_score,review_notes,scheduled_for,decided_at,media_id"
)


def _posts_at(row) -> str | None:
    try:
        when = instagram_publish.posts_at(row["scheduled_for"], row["created_at"])
    except (TypeError, ValueError):
        return None
    return when.isoformat(timespec="minutes") if when else None


def _publishing(conn) -> dict:
    """Whether the publisher is on, and each draft's latest publish error. Older databases have neither table."""
    try:
        state = conn.execute("SELECT value FROM publisher_state WHERE key='auto_publish'").fetchone()
        latest = conn.execute(
            "SELECT draft_id, outcome, error FROM publish_runs r WHERE outcome IN ('failed','started') AND id="
            "(SELECT MAX(id) FROM publish_runs s WHERE s.draft_id=r.draft_id)"
        ).fetchall()
    except sqlite3.OperationalError:
        return {"on": False, "errors": {}, "started": set()}
    return {
        "on": bool(state and state[0] == "on"),
        "errors": {r["draft_id"]: r["error"] for r in latest if r["outcome"] == "failed"},
        "started": {r["draft_id"] for r in latest if r["outcome"] == "started"},
    }


def _token_snapshot(row, now: datetime) -> dict:
    """Public-safe token lifecycle metadata; credential material is never read by this adapter."""
    result = {
        "state": "unknown",
        "expires_at": None,
        "last_refreshed_at": None,
        "last_attempt_at": None,
        "last_error": None,
    }
    if row is None:
        return result
    expires = _instant(row["expires_at"])
    refreshed = _instant(row["last_refreshed_at"])
    attempted = _instant(row["last_attempt_at"])
    result.update(
        expires_at=expires.isoformat(timespec="seconds") if expires else None,
        last_refreshed_at=refreshed.isoformat(timespec="seconds") if refreshed else None,
        last_attempt_at=attempted.isoformat(timespec="seconds") if attempted else None,
        last_error=row["last_error"][:300] if isinstance(row["last_error"], str) else None,
    )
    outcome = row["last_outcome"]
    if outcome in ("not_configured", "externally_managed", "unsupported"):
        result["state"] = outcome
    elif expires and expires <= now:
        result["state"] = "expired"
    elif outcome == "failed":
        result["state"] = "refresh_failed"
    elif expires is None:
        result["state"] = "unknown"
    elif expires <= now + timedelta(days=14):
        result["state"] = "expiring"
    else:
        result["state"] = "valid"
    return result


def instagram_drafts(settings: Settings, limit: int = 30, now: datetime | None = None) -> dict:
    """Every draft awaiting review and the latest `limit` decisions. Scores and publish times are suggestions."""
    now = now or datetime.now(timezone.utc)
    result = {
        "source": "instagram",
        "state": "not_configured",
        "basis": "inferred",
        "auto_publish": False,
        "token": _token_snapshot(None, now) | {"state": "not_configured"},
        "drafts": [],
        "calendar": [],
        "uploads": [],
        "clips": [],
        "music": [],
        "renders": {"clip": False, "photos": False},
        "runs": [],
        "latest_attempt": None,
        "learnings": None,
        "performance": {"window_days": 90, "items": [], "last_synced_at": None, "truncated": False},
    }
    path = settings.instagram_db
    if path is None or path.is_symlink() or not path.is_file():
        return result
    try:
        with closing(connect_read_only(path)) as conn:
            # Every pending draft stays reviewable; only decided ones are capped.
            have = {row[1] for row in conn.execute("PRAGMA table_info(drafts)")}
            columns = DRAFT_COLUMNS + "".join(f",{c}" for c in ("kind", "reel") if c in have)
            rows = conn.execute(
                f"SELECT {columns} FROM drafts WHERE status='pending' OR draft_id IN "
                "(SELECT draft_id FROM drafts WHERE status!='pending' ORDER BY decided_at DESC, draft_id LIMIT ?) "
                "ORDER BY created_at DESC",
                (limit,),
            )
            rows = rows.fetchall()
            runs = conn.execute(
                "SELECT run_on,started_at,outcome,drafts,error FROM daily_runs ORDER BY id DESC LIMIT 10"
            ).fetchall()
            publishing = _publishing(conn)
            result["calendar"] = instagram_content_plan.rows(conn, now, publishing["on"])
            waiting, notes = _uploads(conn)
            clips, clip_notes = _clips(conn)
            notes.update(clip_notes)
            tracks = instagram_music.tracks(conn)
            # Ticks every 15 minutes mostly skip, so find the latest real attempt separately.
            attempt = conn.execute(
                "SELECT run_on,started_at,outcome,drafts,error FROM daily_runs WHERE outcome!='skipped' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
            try:
                token_row = conn.execute(
                    "SELECT expires_at,last_refreshed_at,last_attempt_at,last_outcome,last_error "
                    "FROM token_state WHERE id=1"
                ).fetchone()
            except sqlite3.OperationalError:
                token_row = None  # Older databases have no token lifecycle table.
            learned = instagram_learnings.summary(conn)
            result["performance"] = instagram_performance(conn, now)
    except (OSError, sqlite3.Error):
        result["state"] = "unavailable"
        return result
    for row in rows:
        try:
            slides = json.loads(row["slides"])
        except (TypeError, ValueError):
            slides = []
        if not isinstance(slides, list):
            slides = []
        draft_kind = instagram_publish.kind(row)
        try:
            reel = json.loads(row["reel"]) if draft_kind == "reel" else None
        except (TypeError, ValueError):
            reel = None
        if isinstance(reel, dict) and reel.get("source") == "photos":
            count = reel.get("photos")
            if type(count) is int and 1 <= count <= 10:
                if len(slides) != count:
                    slides = [{"text": f"Photo {n}", "file": f"slide-{n}.jpg"} for n in range(1, count + 1)]
                else:
                    slides = [
                        {"file": f"slide-{n}.jpg", **(slide if isinstance(slide, dict) else {})}
                        for n, slide in enumerate(slides, 1)
                    ]
        result["drafts"].append(
            {
                **dict(row),
                "slides": [
                    {
                        "text": str(s.get("text", "")),
                        "format": "jpg" if str(s.get("file", "")).endswith(".jpg") else "png",
                    }
                    for s in slides
                    if isinstance(s, dict)
                ],
                "hashtags": (row["hashtags"] or "").split(),
                "posts_at": _posts_at(row),
                "kind": draft_kind,
                "text_review_passed": instagram_storage.text_review_passed(row["review_score"]),
                "reel": _reel(reel, now) if draft_kind == "reel" else None,
                "will_post": not instagram_publish.manual(row)
                and instagram_publish.will_post(row["status"], row["review_score"], instagram_publish.held(row))
                and bool(row["decided_at"])
                and instagram_publish.rendered(row),
                "publish_error": publishing["errors"].get(row["draft_id"]),
                "publishing": row["draft_id"] in publishing["started"],
            }
        )
    for draft in result["drafts"]:
        draft["note"] = notes.get(draft["draft_id"])
    result["uploads"] = waiting
    result["clips"] = clips
    result["music"] = tracks
    result["renders"] = {source: instagram_render.can_render(source) for source in ("clip", "photos")}
    result["auto_publish"] = publishing["on"]
    result["runs"] = [dict(run) for run in runs]
    result["latest_attempt"] = dict(attempt) if attempt else None
    result["token"] = _token_snapshot(token_row, now)
    result["learnings"] = learned
    result["state"] = "available"
    return result


def _reel(reel, now: datetime) -> dict:
    """The reel's script for the draft card: hook, timed on-screen text and cover moment."""
    reel = reel if isinstance(reel, dict) else {}
    beats = reel.get("on_screen") if isinstance(reel.get("on_screen"), list) else []
    number = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0  # noqa: E731
    trim, song = reel.get("trim"), reel.get("music")
    return {
        "hook": str(reel.get("hook", "")),
        "on_screen": [
            {"start": number(b.get("start")), "end": number(b.get("end")), "text": str(b.get("text", ""))}
            for b in beats
            if isinstance(b, dict)
        ],
        "cover_seconds": number(reel.get("cover_ms")) / 1000,
        "seconds": number(reel.get("seconds")),
        "source": "photos" if reel.get("source") == "photos" else "clip",
        "render": reel.get("render") if reel.get("render") in ("pending", "done", "failed") else None,
        "render_error": str(reel.get("render_error", "")) or None,
        "has_audio": reel.get("has_audio") if type(reel.get("has_audio")) is bool else None,
        "hold": reel.get("hold") is True,
        "hold_version": reel["hold_version"] if type(reel.get("hold_version")) is int else 0,
        "image_review": reel.get("image_review") if isinstance(reel.get("image_review"), dict) else None,
        "trim": {"in": number(trim.get("in")), "out": number(trim.get("out"))} if isinstance(trim, dict) else None,
        "music": {k: str(song.get(k, "")) for k in ("title", "licence", "mix")} if isinstance(song, dict) else None,
        "app_video": reel.get("render") == "done"
        and reel.get("app_file") in ("reel.mp4", "app.mp4")
        and instagram_storage.image_review_passed(reel),
        "manual": bool(reel.get("manual_at")),
        "app_sound": {k: str(sound.get(k, "")) for k in ("title", "artist", "trend", "source", "seen_on")}
        if _fresh_sound(sound := reel.get("app_sound"), now)
        else None,
    }


def _fresh_sound(sound, now: datetime) -> bool:
    """A suggested sound still within the trend list's age limit, so a draft left waiting stops suggesting it."""
    try:
        seen = datetime.strptime(str(sound["seen_on"]), "%Y-%m-%d").date()
    except (TypeError, KeyError, ValueError):
        return False
    today = now.astimezone(LONDON).date()
    return today - instagram_trending_audio.MAX_AGE <= seen <= today


def _clips(conn) -> tuple[list[dict], dict[str, str]]:
    """Clips waiting to become reels, oldest (next) first, and the owner's note for each drafted one."""
    try:
        rows = conn.execute("SELECT * FROM clips").fetchall()
    except sqlite3.OperationalError:
        return [], {}  # the daily run hasn't added the table yet
    waiting = []
    for row in rows:
        if row["status"] != "waiting":
            continue
        try:
            facts = json.loads(row["facts"] or "{}")
        except ValueError:
            facts = {}
        seconds = facts.get("seconds") if isinstance(facts, dict) else None
        waiting.append(
            {
                "clip_id": row["clip_id"],
                "created_at": row["created_at"],
                "note": row["note"],
                "seconds": seconds if isinstance(seconds, (int, float)) else None,
                **_owner_media_review_error(row),
            }
        )
    waiting.sort(key=lambda c: (bool(c.get("review_error")), c["created_at"], c["clip_id"]))
    return waiting, {row["draft_id"]: row["note"] for row in rows if row["draft_id"]}


def _uploads(conn) -> tuple[list[dict], dict[str, str]]:
    """Photo uploads still waiting, oldest (next to post) first, and the owner's note for each drafted one."""
    try:
        rows = conn.execute("SELECT * FROM uploads").fetchall()
    except sqlite3.OperationalError:
        return [], {}  # the daily run hasn't added the table yet
    waiting = sorted(
        (
            {
                **{k: row[k] for k in ("upload_id", "created_at", "note", "photos")},
                "reel": bool(row["reel"]) if "reel" in row.keys() else False,
                **_owner_media_review_error(row),
            }
            for row in rows
            if row["status"] == "waiting"
        ),
        key=lambda u: (bool(u.get("review_error")), u["created_at"], u["upload_id"]),
    )
    return waiting, {row["draft_id"]: row["note"] for row in rows if row["draft_id"]}


def _owner_media_review_error(row) -> dict:
    return {"review_error": row["review_error"]} if "review_error" in row.keys() and row["review_error"] else {}


def instagram_health(snapshot: dict, now: datetime) -> dict:
    pending = sum(1 for draft in snapshot["drafts"] if draft.get("status") == "pending")
    latest = snapshot.get("latest_attempt")
    started = _instant(latest.get("started_at")) if latest else None
    if snapshot["state"] == "not_configured":
        status, summary = "not_configured", "No Instagram drafts database is configured on this host."
    elif snapshot["state"] == "unavailable":
        status, summary = "failed", "The Instagram drafts database could not be read."
    elif latest is None:
        status, summary = "unverified", "No daily drafting run has been recorded yet."
    elif latest.get("outcome") == "not_configured":
        status, summary = "not_configured", "The daily drafting run has no AI credentials configured."
    elif started is None or now - started > timedelta(hours=48):
        status, summary = "stale", "No drafting run in the last 48 hours."
    elif latest.get("outcome") in ("failed", "gave_up"):
        status, summary = "degraded", f"The latest drafting run on {latest.get('run_on')} failed."
    elif latest.get("outcome") == "partial":
        status, summary = (
            "degraded",
            f"The latest drafting run on {latest.get('run_on')} made fewer drafts than planned.",
        )
    else:
        status, summary = (
            "operational",
            f"Latest drafting run on {latest.get('run_on')} made {latest.get('drafts')} draft(s).",
        )
    if pending:
        summary += f" {pending} draft{'s' if pending != 1 else ''} awaiting your review."
    return _health(
        "instagram",
        "Instagram drafts",
        "social",
        "local_database",
        status,
        summary,
        now,
        pending_drafts=pending,
        latest_attempt=latest,
    )
