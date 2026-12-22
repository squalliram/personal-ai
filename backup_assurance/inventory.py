import re
from datetime import date
from pathlib import Path

ENERGY_SCHEMA = {
    "accounts": {"account_number", "payload_json", "synced_at"},
    "meters": {"id", "fuel", "point_id", "serial_number"},
    "consumption": {"meter_id", "interval_start", "interval_end", "consumption_kwh"},
    "tariff_rates": {"meter_id", "kind", "valid_from", "valid_to", "value_inc_vat"},
    "daily_costs": {"date", "fuel", "consumption_kwh", "total_cost_gbp"},
    "anomalies": {"id", "date", "fuel", "kind"},
    "savings_recommendations": {"id", "category", "recommendation"},
    "sync_history": {"id", "started_at", "status"},
}

AUDIT = Path("data/command_centre.sqlite3")
HOSTED_AUDIT = Path("data/audit.sqlite3")
CAREER = Path("data/career.sqlite3")

DATABASES = {
    AUDIT: {"audit_log": {"id", "at", "actor", "action", "outcome", "detail"}},
    CAREER: {
        "opportunities": {"id", "employer", "requisition", "record"},
        "opportunity_urls": {"url", "opportunity_id"},
        "vacancy_history": {"id", "opportunity_id", "status", "recorded_at", "verified_at"},
        "briefings": {"week", "record", "intake"},
        "shelf": {"url", "record"},
        "proposals": {"id", "record", "approved_at"},
        "portfolio": {"task", "status"},
    },
    Path("data/daily_briefing.sqlite3"): {
        "execution_history": {
            "id",
            "report_date",
            "started_at",
            "ended_at",
            "duration_ms",
            "calendar_events",
            "tasks_processed",
            "error_count",
            "errors",
        }
    },
    Path("data/octopus_energy.sqlite3"): ENERGY_SCHEMA,
    Path("data/octopus_energy_live.sqlite3"): ENERGY_SCHEMA,
    Path("data/instagram.sqlite3"): {
        "posts": {"media_id", "caption"},
        "drafts": {"draft_id", "status", "slides", "caption"},
        "daily_runs": {"id", "run_on", "started_at", "outcome"},
        "publish_runs": {"id", "draft_id", "started_at", "outcome"},
        "token_state": {"id", "expires_at", "last_outcome"},
    },
}

DATED_REPORT_DIRS = (Path("reports/daily"), Path("reports/energy"))
FIXED_REPORTS = (
    Path("reports/energy/monthly-cost-analysis.md"),
    Path("reports/energy/dashboard/data.json"),
    Path("reports/energy/dashboard/status.json"),
)


def is_report(path: Path) -> bool:
    if path in FIXED_REPORTS:
        return True
    if path.parent not in DATED_REPORT_DIRS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", path.name, re.ASCII):
        return False
    try:
        date.fromisoformat(path.stem)
    except ValueError:
        return False
    return True
