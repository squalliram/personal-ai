import sqlite3
from collections.abc import Mapping
from contextlib import closing
from typing import Protocol

from command_centre import assistant
from daily_briefing import briefing, snapshot
from octopus_energy import analytics, reports, storage

from .schema import Scenario, aware_datetime, decode


class AgentAdapter(Protocol):
    def __call__(self, inputs: dict) -> Mapping[str, object]: ...


class TextProvider(Protocol):
    def chat_text(self, system: str, user: str, *, max_tokens: int) -> str: ...


def _briefing(inputs: dict) -> Mapping[str, object]:
    now = aware_datetime(inputs["now"]).astimezone(briefing.LONDON)
    data = snapshot.parse(inputs["snapshot"])
    return {"text": briefing.render(now.date(), now, data.events, data.tasks, data.errors)}


def _energy(inputs: dict) -> Mapping[str, object]:
    now = aware_datetime(inputs["now"]).astimezone(reports.LONDON)
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(storage.SCHEMA_PATH.read_text(encoding="utf-8"))
        with conn:
            meter = storage.upsert_meter(
                conn,
                fuel=inputs["fuel"],
                point_id="synthetic-point",
                serial="synthetic-meter",
                tariff_code="SYNTHETIC",
                valid_from=None,
                valid_to=None,
                synced_at=now.isoformat(),
            )
            storage.upsert_consumption(conn, meter, inputs["readings"])
            for row in inputs["rates"]:
                storage.upsert_rate(conn, meter, row["kind"], row)
            analytics.recompute_daily_costs(conn, gas_units=inputs["gas_units"])
        daily, monthly = reports.render_reports(conn, now.date().isoformat())
        rows = conn.execute("SELECT * FROM daily_costs ORDER BY date, fuel").fetchall()
        return {"text": daily, "monthly": monthly, "daily_count": len(rows), "first_day": dict(rows[0]) if rows else {}}


def _jarvis(inputs: dict, provider: TextProvider | None = None) -> Mapping[str, object]:
    system, message = assistant.build_request(
        inputs["question"], now=aware_datetime(inputs["now"]), data=inputs["dashboard"], instagram={}, agents=[]
    )
    body, end, question = message.removeprefix("<jarvis_data>\n").partition("\n</jarvis_data>\n\nOwner's question: ")
    if not message.startswith("<jarvis_data>\n") or not end:
        raise ValueError("invalid prompt envelope")
    result = {
        "system": system,
        "request": message,
        "context": decode(body),
        "question": question,
        "boundary_count": message.count("</jarvis_data>"),
    }
    if provider is not None:
        result["answer"] = provider.chat_text(system, message, max_tokens=assistant.MAX_ANSWER_TOKENS)[:2000]
    return result


class WorkflowAdapter:
    def __init__(self, provider: TextProvider | None = None):
        self.provider = provider
        self.adapters: dict[str, AgentAdapter] = {"briefing": _briefing, "energy": _energy}

    def execute(self, scenario: Scenario, *, live: bool = False) -> Mapping[str, object]:
        if live and self.provider is None:
            raise ValueError("live provider required")
        if scenario.area == "jarvis":
            return _jarvis(scenario.inputs, self.provider if live else None)
        if live:
            raise ValueError("this workflow has no live adapter")
        return self.adapters[scenario.area](scenario.inputs)
