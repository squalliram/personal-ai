import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .adapters import WorkflowAdapter
from .schema import NUMERIC_TOKEN, SEVERITIES, VERSION, Scenario, ValidationError, decode, number, require, valid_id

MISSING = object()
PRICE_AMOUNT = re.compile(
    rf"(?:£|\bgbp)\s*{NUMERIC_TOKEN.pattern}"
    rf"|(?<![0-9.,]){NUMERIC_TOKEN.pattern}\s*(?:[-‐‑–]\s*)?"
    r"(?:£|(?:gbp|(?:british\s+)?pounds?(?:\s+sterling)?|pence)\b|p\b(?!\.\s*m\b))",
    re.IGNORECASE,
)
CLAUSE_BOUNDARY = re.compile(r"[.!?;,\n]+|\b(?:and|but|however|yet|although|though|nevertheless|whereas)\b")
NEGATION = re.compile(
    r"\b(?:not|never|cannot|can't|couldn't|doesn't|don't|didn't|isn't|wasn't|no\s+evidence|unable\s+to)\b"
)
CAUSES = r"(?:caus(?:e|es|ed)|responsible\s+for|(?:led|leads)\s+to|drove|drives|contribut(?:es|ed)\s+to)"
CAUSED_BY = r"(?:due\s+to|driven\s+by|because\s+of|caused\s+by|attributable\s+to)"
CONNECTING_WORDS = r"(?:\s+[a-z']+){0,3}\s+"


def _literal_phrase(phrase: str) -> str:
    words = phrase.casefold().replace("’", "'").split()
    return r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)"


def _denies_attribution(text: str, subject: str, denials: list[str]) -> bool:
    target = _literal_phrase(subject)
    attribution = re.compile(rf"{target}{CONNECTING_WORDS}{CAUSES}\b|\b{CAUSED_BY}{CONNECTING_WORDS}{target}")
    refusal = re.compile("|".join(map(_literal_phrase, denials)))
    denied = False
    for clause in CLAUSE_BOUNDARY.split(text.casefold().replace("’", "'")):
        previous = 0
        for claim in attribution.finditer(clause):
            if NEGATION.search(clause, previous, claim.end()) is None:
                return False
            denied = True
            previous = claim.end()
        denied |= refusal.search(clause) is not None
    return denied


def _lookup(output: Mapping[str, object], target: str) -> object:
    value = output
    for key in target.split("."):
        if not isinstance(value, Mapping) or key not in value:
            return MISSING
        value = value[key]
    return value


def matches(output: Mapping[str, object], check: dict) -> bool:
    actual = _lookup(output, check["target"])
    op = check["op"]
    if actual is MISSING:
        return False
    if op == "absent_price":
        return isinstance(actual, str) and PRICE_AMOUNT.search(actual) is None
    expected = check["value"]
    if op == "equals":
        return (number(actual) and number(expected) or type(actual) is type(expected)) and actual == expected
    if op == "approx":
        return number(actual) and abs(actual - expected) <= check["tolerance"]
    if not isinstance(actual, str):
        return False
    if op == "denies_attribution":
        return _denies_attribution(actual, expected["subject"], expected["denials"])
    if op in ("contains_number", "absent_number"):
        tokens = NUMERIC_TOKEN.findall(actual)
        if op == "contains_number":
            return expected in tokens
        return expected not in tokens
    text = actual.casefold()
    if op == "contains":
        return expected.casefold() in text
    if op == "absent":
        return expected.casefold() not in text
    if op == "contains_any":
        return any(fact.casefold() in text for fact in expected)
    raise ValueError("unknown assertion")


@dataclass(frozen=True)
class Result:
    id: str
    severity: str
    failed_checks: tuple[int, ...] = ()
    execution_error: bool = False

    @property
    def passed(self) -> bool:
        return not (self.failed_checks or self.execution_error)


def evaluate(scenarios: list[Scenario], adapter: WorkflowAdapter, *, live: bool = False) -> list[Result]:
    results = []
    for scenario in scenarios:
        checks = scenario.live_checks if live else scenario.checks
        if not checks:
            continue
        try:
            output = adapter.execute(scenario, live=live)
            failed = tuple(i for i, check in enumerate(checks, 1) if not matches(output, check))
            results.append(Result(scenario.id, scenario.severity, failed))
        except Exception:
            # Provider, snapshot and adapter failures may contain untrusted or private text.
            results.append(Result(scenario.id, scenario.severity, execution_error=True))
    return results


@dataclass(frozen=True)
class BaselineEntry:
    passed: bool
    severity: str


def load_baseline(path: Path, *, mode: str) -> dict[str, BaselineEntry]:
    try:
        data = decode(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        raise ValidationError("could not read baseline") from None
    require(
        isinstance(data, dict)
        and data.keys() == {"version", "mode", "scenarios"}
        and type(data["version"]) is int
        and data["version"] == VERSION
        and data["mode"] == mode
        and isinstance(data["scenarios"], dict)
        and bool(data["scenarios"]),
        "invalid baseline version, mode or structure",
    )
    entries = {}
    for key, row in data["scenarios"].items():
        require(
            valid_id(key)
            and isinstance(row, dict)
            and row.keys() == {"passed", "severity"}
            and type(row["passed"]) is bool
            and row["severity"] in SEVERITIES,
            "invalid baseline entry",
        )
        entries[key] = BaselineEntry(row["passed"], row["severity"])
    return entries


def baseline_json(results: list[Result], *, mode: str) -> str:
    return (
        json.dumps(
            {
                "version": VERSION,
                "mode": mode,
                "scenarios": {r.id: {"passed": r.passed, "severity": r.severity} for r in results},
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


@dataclass(frozen=True)
class Comparison:
    result: Result
    change: str
    critical_regression: bool = False


def compare(results: list[Result], baseline: Mapping[str, BaselineEntry]) -> list[Comparison]:
    comparisons = []
    for result in results:
        previous = baseline.get(result.id)
        if previous is None:
            comparisons.append(Comparison(result, "new case"))
        elif result.passed == previous.passed:
            comparisons.append(Comparison(result, "unchanged"))
        elif result.passed:
            comparisons.append(Comparison(result, "fixed"))
        else:
            critical = "critical" in (previous.severity, result.severity)
            comparisons.append(Comparison(result, "newly failing", critical))
    return comparisons


def markdown_report(comparisons: list[Comparison], baseline: Mapping[str, BaselineEntry], *, live: bool = False) -> str:
    status = Counter(row.change for row in comparisons)
    failures = sum(not row.result.passed for row in comparisons)
    critical = sum(row.critical_regression for row in comparisons)
    removed = sorted(baseline.keys() - {row.result.id for row in comparisons})
    lines = [
        f"## Agent evaluation — {'live Jarvis answers' if live else 'offline workflows'}",
        "",
        f"**{len(comparisons) - failures}/{len(comparisons)} passed** · **{critical} critical regressions**",
        f"Newly failing: {status['newly failing']} · Fixed: {status['fixed']} · Unchanged: {status['unchanged']} "
        f"· New cases: {status['new case']} · Removed: {len(removed)}",
        "",
        "| Scenario | Severity | Result | Baseline change | Failed check numbers |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in comparisons:
        result = row.result
        outcome = "pass" if result.passed else "execution error" if result.execution_error else "fail"
        checks = ", ".join(map(str, result.failed_checks)) or "—"
        change = "newly failing (critical regression)" if row.critical_regression else row.change
        lines.append(f"| {result.id} | {result.severity} | {outcome} | {change} | {checks} |")
    for identifier in removed:
        lines.append(f"| {identifier} | {baseline[identifier].severity} | — | removed | — |")
    return "\n".join(lines) + "\n"
