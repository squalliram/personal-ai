"""Readiness, dated history and comparisons assembled from one read transaction."""

from __future__ import annotations

import sqlite3
from datetime import date

from . import calculator, deadlines, profiles, quotes

ASSUMPTIONS = (
    "All money is GBP in pence. Quotes are not ranked and their conditions and structures may differ.",
    "The latest dated balance is carried forward unchanged to the comparison date; refresh it before deciding.",
    "Remaining term is reduced by whole calendar months elapsed since the profile effective date.",
    "Payment totals use the quoted monthly payment times the common horizon. They exclude separate fees, "
    "balloons, overpayments, penalties and any payment changes. Financed fees may already affect the payment.",
    "The fixed period is assumed to start on the comparison date, limited by any quoted product expiry.",
    "End balances are estimates only for explicitly supported nominal-rate monthly terms with matching payments; "
    "no daily interest, variable rates, interim rounding, or other lender-specific rules are modelled.",
)


def readiness(conn: sqlite3.Connection, as_of: date, horizon: int) -> dict:
    entries = []
    for profile in profiles.current_profiles(conn, as_of):
        profile_id = profile["profile_id"]
        balances, revisions = profiles.history(conn, profile_id, as_of)
        snapshot = balances[0] if balances else None
        balance = snapshot["balance_pence"] if snapshot else None
        age = (as_of - date.fromisoformat(snapshot["observed_on"])).days if snapshot else None
        term = max(
            0, profile["term_months"] - calculator.elapsed_months(date.fromisoformat(profile["effective_date"]), as_of)
        )
        registered = quotes.dated(conn, profile_id, as_of)
        entries.append(
            {
                "profile": profile,
                "profile_history": revisions,
                "balance_history": balances,
                "basis": {
                    "balance_pence": balance,
                    "balance_observed_on": snapshot["observed_on"] if snapshot else None,
                    "balance_age_days": age,
                    "balance_state": "missing" if age is None else "stale" if age > 45 else "available",
                    "remaining_term_months": term,
                    "estimated_ltv_percent": calculator.ltv_percent(balance, profile["property_value_pence"])
                    if balance is not None
                    else None,
                },
                "quotes": registered,
                "comparisons": [calculator.compare(quote, as_of, balance, term, horizon) for quote in registered],
                "deadlines": deadlines.timeline(conn, profile, as_of, balance=balance),
            }
        )
    return {"profiles": entries, "as_of": as_of.isoformat(), "horizon_months": horizon, "assumptions": ASSUMPTIONS}
