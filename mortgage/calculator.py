"""Scenario amounts are estimates on a documented, common basis, not lender illustrations."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext


def ltv_percent(balance_pence: int, value_pence: int) -> str:
    return str((Decimal(balance_pence) * 100 / value_pence).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def add_months(start: date, months: int) -> date:
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))


def elapsed_months(start: date, end: date) -> int:
    elapsed = (end.year - start.year) * 12 + end.month - start.month
    return elapsed - (add_months(start, elapsed) > end)


def _projection(quote: dict, balance: int, term: int, months: int) -> tuple[int | None, str | None]:
    if quote["projection_method"] != "nominal_monthly" or quote["structure"] not in ("repayment", "interest_only"):
        return None, "unsupported_projection_terms"
    if quote["rate_percent"] is None or quote["fees_pence"] is None or quote["fees_treatment"] is None:
        return None, "missing_projection_inputs"
    principal = Decimal(balance + (quote["fees_pence"] if quote["fees_treatment"] == "financed" else 0))
    with localcontext() as ctx:
        ctx.prec = 40
        rate = Decimal(quote["rate_percent"]) / 1200
        if quote["structure"] == "interest_only":
            expected = principal * rate
            projected = principal
        elif not rate:
            expected = principal / term
            projected = principal - quote["payment_pence"] * months
        else:
            expected = principal * rate / (1 - (1 + rate) ** -term)
            growth = (1 + rate) ** months
            projected = principal * growth - quote["payment_pence"] * (growth - 1) / rate
        if int(expected.quantize(Decimal("1"), rounding=ROUND_HALF_UP)) != quote["payment_pence"]:
            return None, "payment_does_not_match_projection_terms"
        return int(max(Decimal(0), projected).quantize(Decimal("1"), rounding=ROUND_HALF_UP)), None


def compare(quote: dict, as_of: date, balance: int | None, term: int, horizon: int) -> dict:
    flags = []
    if (as_of - date.fromisoformat(quote["quote_date"])).days > 30:
        flags.append("stale_quote")
    if quote["offer_valid_until"] is None:
        flags.append("offer_validity_unknown")
    elif date.fromisoformat(quote["offer_valid_until"]) < as_of:
        flags.append("offer_expired")

    end = add_months(as_of, horizon)
    if balance is None or balance == 0 or term == 0:
        flags.append("no_active_starting_basis")
    elif quote["quoted_balance_pence"] is None or quote["quoted_term_months"] is None:
        flags.append("quote_basis_unknown")
    elif quote["quoted_balance_pence"] != balance or quote["quoted_term_months"] != term:
        flags.append("quote_basis_differs")
    if horizon > term:
        flags.append("horizon_exceeds_remaining_term")
    if quote["fixed_months"] is None:
        flags.append("fixed_period_unknown")
    elif horizon > quote["fixed_months"]:
        flags.append("horizon_exceeds_fixed_period")
    if quote["product_expiry"] and end > date.fromisoformat(quote["product_expiry"]):
        flags.append("horizon_exceeds_product_expiry")
    if quote["payment_pence"] is None:
        flags.append("monthly_payment_unknown")
    if horizon == term and quote["structure"] != "repayment":
        flags.append("maturity_payment_unknown")

    payment_total = end_balance = projection_limit = None
    if all(flag in ("stale_quote", "offer_validity_unknown") for flag in flags):
        payment_total = quote["payment_pence"] * horizon
        end_balance, projection_limit = _projection(quote, balance, term, horizon)
    return {
        "quote_id": quote["id"],
        "provider": quote["provider"],
        "structure": quote["structure"],
        "quoted_monthly_payment_pence": quote["payment_pence"],
        "quoted_fees_pence": quote["fees_pence"],
        "fees_treatment": quote["fees_treatment"],
        "estimated_scheduled_payment_total_pence": payment_total,
        "estimated_end_balance_pence": end_balance,
        "comparison_flags": flags,
        "projection_limit": projection_limit,
    }
