import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

VERSION = 1
AREAS = ("briefing", "energy", "jarvis")
SEVERITIES = ("critical", "major", "minor")
CASE_ID = re.compile(r"(briefing|energy|jarvis)-[0-9]{2,4}")
TARGET = re.compile(r"[a-z_][a-z_0-9]*(\.[a-z_][a-z_0-9]*)*")
NUMERIC_TOKEN = re.compile(r"[+-]?[0-9]+(?:[.,][0-9]+)*(?:[eE][+-]?[0-9]+)?")
OPERATORS = {
    "contains": {"value"},
    "absent": {"value"},
    "contains_number": {"value"},
    "absent_number": {"value"},
    "absent_price": set(),
    "denies_attribution": {"value"},
    "contains_any": {"value"},
    "equals": {"value"},
    "approx": {"value", "tolerance"},
}


class ValidationError(ValueError):
    """Validation errors intentionally omit input content."""


@dataclass(frozen=True)
class Scenario:
    id: str
    area: str
    severity: str
    inputs: dict
    checks: list[dict]
    live_checks: list[dict]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def valid_id(value: object) -> bool:
    return isinstance(value, str) and CASE_ID.fullmatch(value) is not None


def number(value: object) -> bool:
    return type(value) in (int, float) and abs(value) <= 10**15 and math.isfinite(value)


def aware_datetime(value: object) -> datetime:
    if isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if result.utcoffset() is not None:
                return result
        except ValueError:
            pass
    raise ValidationError("expected a timestamp with an explicit offset")


def _inputs(area: str, inputs: object) -> None:
    require(isinstance(inputs, dict), "inputs must be an object")
    aware_datetime(inputs.get("now"))
    if area == "briefing":
        # The production parser owns the snapshot schema, including malformed snapshots.
        require(inputs.keys() == {"now", "snapshot"}, "invalid briefing fields")
    elif area == "energy":
        require(
            inputs.keys() == {"now", "fuel", "gas_units", "readings", "rates"}
            and inputs["fuel"] in ("electricity", "gas")
            and inputs["gas_units"] in ("unknown", "kwh"),
            "invalid energy fields",
        )
        require(isinstance(inputs["readings"], list) and isinstance(inputs["rates"], list), "invalid energy lists")
        for row in inputs["readings"]:
            require(
                isinstance(row, dict)
                and row.keys() == {"interval_start", "interval_end", "consumption"}
                and number(row["consumption"]),
                "invalid reading",
            )
            require(aware_datetime(row["interval_start"]) < aware_datetime(row["interval_end"]), "invalid interval")
        for row in inputs["rates"]:
            require(
                isinstance(row, dict)
                and row.keys() == {"kind", "valid_from", "valid_to", "value_inc_vat"}
                and row["kind"] in ("standard-unit-rates", "standing-charges")
                and number(row["value_inc_vat"]),
                "invalid tariff rate",
            )
            start = aware_datetime(row["valid_from"])
            require(row["valid_to"] is None or start < aware_datetime(row["valid_to"]), "invalid rate interval")
    else:
        require(inputs.keys() == {"now", "question", "dashboard"}, "invalid Jarvis fields")
        question, dashboard = inputs["question"], inputs["dashboard"]
        require(
            isinstance(question, str) and 0 < len(question) <= 500 and question == " ".join(question.split()),
            "invalid question",
        )
        require(
            isinstance(dashboard, dict)
            and dashboard.keys() == {"energy", "briefing", "integrations", "automations"}
            and all(isinstance(dashboard[key], dict) for key in ("energy", "briefing"))
            and all(isinstance(dashboard[key], list) for key in ("integrations", "automations")),
            "invalid dashboard fields",
        )
        for key in ("integrations", "automations"):
            require(
                all(
                    isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("name", "status", "summary"))
                    for row in dashboard[key]
                ),
                "invalid dashboard source or automation",
            )
        for section, fields in (
            ("energy", ("daily", "monthly", "anomalies")),
            ("briefing", ("runs",)),
        ):
            for key in fields:
                rows = dashboard[section].get(key, [])
                require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), "invalid dashboard rows")


def _check(row: object, *, live: bool = False) -> None:
    require(isinstance(row, dict), "check must be an object")
    op, target = row.get("op"), row.get("target")
    require(isinstance(op, str) and op in OPERATORS, "unknown assertion")
    require(isinstance(target, str) and TARGET.fullmatch(target) is not None, "invalid assertion target")
    require((target == "answer") == live, "answer assertions must be live only")
    require(row.keys() == {"op", "target"} | OPERATORS[op], "invalid assertion fields")
    if op == "absent_price":
        return
    value = row["value"]
    if op in ("contains", "absent"):
        require(isinstance(value, str) and bool(value.strip()), "expected a non-empty fact")
    elif op in ("contains_number", "absent_number"):
        require(
            isinstance(value, str) and NUMERIC_TOKEN.fullmatch(value) is not None,
            "expected a numeric token",
        )
    elif op == "contains_any":
        require(_phrases(value), "expected non-empty alternatives")
    elif op == "denies_attribution":
        require(
            isinstance(value, dict)
            and value.keys() == {"subject", "denials"}
            and isinstance(value["subject"], str)
            and bool(value["subject"].strip())
            and _phrases(value["denials"]),
            "expected an attribution subject and non-empty denial phrases",
        )
    elif op == "approx":
        require(number(value) and number(row["tolerance"]) and row["tolerance"] >= 0, "invalid numeric tolerance")
    else:
        require(value is None or isinstance(value, (str, bool)) or number(value), "expected a JSON scalar")


def _phrases(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item.strip() for item in value)


def validate_scenario(row: object) -> Scenario:
    require(isinstance(row, dict), "scenario must be an object")
    required = {"version", "id", "severity", "inputs", "checks"}
    require(required <= row.keys() <= required | {"live_checks"}, "invalid scenario fields")
    require(type(row["version"]) is int and row["version"] == VERSION, "unsupported scenario version")
    require(valid_id(row["id"]), "invalid scenario identifier")
    area = row["id"].split("-")[0]
    require(row["severity"] in SEVERITIES, "invalid severity")
    _inputs(area, row["inputs"])
    checks, live_checks = row["checks"], row.get("live_checks", [])
    require(isinstance(checks, list) and bool(checks), "missing offline assertions")
    require(isinstance(live_checks, list) and (not live_checks or area == "jarvis"), "invalid live assertions")
    for check in checks:
        _check(check)
    for check in live_checks:
        _check(check, live=True)
    return Scenario(row["id"], area, row["severity"], row["inputs"], checks, live_checks)


def decode(text: str) -> object:
    def invalid_constant(_: str) -> None:
        raise ValidationError("non-finite JSON number")

    def unique_fields(pairs: list[tuple[str, object]]) -> dict:
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON field")
        return result

    def finite_float(value: str) -> float:
        parsed = float(value)
        require(math.isfinite(parsed), "non-finite JSON number")
        return parsed

    return json.loads(text, parse_float=finite_float, parse_constant=invalid_constant, object_pairs_hook=unique_fields)


def load_dataset(path: Path) -> list[Scenario]:
    scenarios, seen = [], set()
    try:
        with path.open(encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                try:
                    scenario = validate_scenario(decode(line))
                    require(scenario.id not in seen, "duplicate scenario identifier")
                except ValidationError as exc:
                    raise ValidationError(f"dataset line {line_number}: {exc}") from None
                except (ValueError, RecursionError):
                    raise ValidationError(f"dataset line {line_number}: invalid JSON") from None
                seen.add(scenario.id)
                scenarios.append(scenario)
    except (OSError, UnicodeError):
        raise ValidationError("could not read dataset") from None
    require(bool(scenarios), "dataset is empty")
    return scenarios
