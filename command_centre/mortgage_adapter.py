"""Read-only Command Centre access to mortgage readiness and deadline candidates."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path

from mortgage import deadlines, reports

from .sources import connect_read_only


def snapshot(path: Path, as_of: date, horizon: int) -> dict:
    try:
        with closing(connect_read_only(path)) as conn:
            conn.execute("BEGIN")
            return {"state": "available", **reports.readiness(conn, as_of, horizon)}
    except FileNotFoundError:
        return {
            "state": "not_configured",
            "as_of": as_of.isoformat(),
            "horizon_months": horizon,
            "profiles": [],
            "assumptions": reports.ASSUMPTIONS,
        }


def due(path: Path, today: date) -> list[dict]:
    try:
        with closing(connect_read_only(path)) as conn:
            conn.execute("BEGIN")
            return deadlines.candidates(conn, today)
    except FileNotFoundError:
        return []
