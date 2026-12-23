"""Private, owner-supplied Career Intelligence records."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import parse_qsl, quote_from_bytes, unquote_to_bytes, urlencode, urlsplit, urlunsplit

STATES = ("to_read", "in_progress", "done")
VACANCY = ("verified_open", "listing_live", "closed_stale", "unknown")
ROLE_TYPES = ("hybrid_se_fde", "engineering_fde", "other", "unknown")
COMPENSATION = ("base", "ote", "variable", "equity", "currency", "basis")
TRACKERS = {"gclid", "fbclid", "msclkid"}

STARTER_SHELF = (
    ("LangGraph Introduction", "https://academy.langchain.com/courses/intro-to-langgraph", "Learn stateful agent workflows.", "Build the incident investigation graph"),
    ("Hugging Face Agents", "https://huggingface.co/learn/agents-course", "Compare approaches to building tool-using agents.", "Agent design"),
    ("Hugging Face MCP", "https://huggingface.co/learn/mcp-course", "Learn how MCP clients and servers fit together.", "Read-only CI/CD tools"),
    ("LangChain Academy", "https://academy.langchain.com/", "Find learning material on agents, evaluation and tracing.", "Incident evaluation set"),
    ("OpenTelemetry GenAI conventions", "https://opentelemetry.io/docs/specs/semconv/gen-ai/", "Use common names for model, agent and tool telemetry.", "Instrument the incident investigation"),
    ("MCP specification", "https://modelcontextprotocol.io/specification", "Reference the protocol when designing tool boundaries.", "Read-only tool security model"),
    ("OWASP LLM Top 10", "https://owasp.org/www-project-top-10-for-large-language-model-applications/", "Use common LLM application risks to guide threat modelling.", "Approval-gate and prompt-injection tests"),
    ("Docker Get Started", "https://docs.docker.com/get-started/", "Package the demo so others can run it reproducibly.", "Containerise the demo"),
    ("Harvard CS50P", "https://cs50.harvard.edu/python/", "Refresh Python fundamentals, exceptions and testing.", "Python/FastAPI foundation"),
)  # fmt: skip

PORTFOLIO = {
    "api": "Build a Python/FastAPI service and LangGraph investigation flow with RAG",
    "tools": "Connect read-only MCP tools and add human approval gates",
    "evals": "Evaluate against known incidents and emit OpenTelemetry traces",
    "delivery": "Package with Docker and test with GitHub Actions",
    "demo": "Publish the architecture, demo and security model",
}


class Invalid(ValueError):
    pass


class Conflict(Invalid):
    pass


class NotFound(Invalid):
    pass


def _object(value, fields, *, optional=()):
    if not isinstance(value, dict) or not set(fields) <= value.keys() or value.keys() - set(fields) - set(optional):
        raise Invalid("fields")
    return value


def _text(value, field, *, optional=False, limit=1000):
    if value is None and optional:
        return None
    if (
        not isinstance(value, str)
        or not 0 < len(value.strip()) <= limit
        or any(ord(char) < 32 and char not in "\r\n\t" for char in value)
    ):
        raise Invalid(field)
    value = value.strip()
    try:
        value.encode()
    except UnicodeEncodeError:
        raise Invalid(field) from None
    return value


def _choice(value, choices, field):
    if value not in choices:
        raise Invalid(field)
    return value


def _items(value, low, high, field):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise Invalid(field)
    return value


def _url(value, field="url", *, keep_fragment=False):
    value = _text(value, field, limit=2048)
    if any(char.isspace() or char == "\\" for char in value):
        raise Invalid(field)
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None:
            raise Invalid(field)
        port = parts.port
    except ValueError:
        raise Invalid(field) from None
    netloc = parts.netloc.lower() if port is not None else parts.hostname.lower()
    if ":" in parts.hostname and port is None:
        netloc = f"[{netloc}]"
    if (parts.scheme, port) in (("https", 443), ("http", 80)):
        netloc = netloc.rsplit(":", 1)[0]
    query = urlencode(
        sorted(
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in TRACKERS
        )
    )
    if keep_fragment:
        fragment = quote_from_bytes(unquote_to_bytes(parts.fragment), safe="")
    else:
        fragment = parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    canonical = urlunsplit((parts.scheme, netloc, parts.path.rstrip("/") or "/", query, fragment))
    return value, canonical


def _timestamp(value):
    if value is None:
        return None
    try:
        text = _text(value, "last_verified_at", limit=40)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        text = re.sub(r"[.,]([0-9]+)(?=[+-]|$)", lambda match: "." + match[1][:6].ljust(6, "0"), text)
        stamp = datetime.fromisoformat(text)
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        pass
    raise Invalid("last_verified_at")


def opportunity(value):
    required = ("employer", "title", "url")
    metadata = ("requisition_id", "location", "work_pattern", "work_eligibility")
    value = _object(
        value, required, optional=(*metadata, "fit_score", "role_type", "vacancy", "last_verified_at", "compensation")
    )
    fit = value.get("fit_score")
    if fit is not None and (type(fit) is not int or not 0 <= fit <= 100):
        raise Invalid("fit_score")
    comp = _object(value.get("compensation", {}), (), optional=COMPENSATION)
    url, canonical = _url(value["url"])
    vacancy = _choice(value.get("vacancy", "unknown"), VACANCY, "vacancy")
    verified_at = _timestamp(value.get("last_verified_at"))
    if vacancy == "verified_open" and verified_at is None:
        raise Invalid("last_verified_at")
    return canonical, {
        "employer": _text(value["employer"], "employer", limit=200),
        "title": _text(value["title"], "title", limit=200),
        "url": url,
        **{key: _text(value.get(key), key, optional=True, limit=200) for key in metadata},
        "fit_score": fit,
        "role_type": _choice(value.get("role_type", "unknown"), ROLE_TYPES, "role_type"),
        "vacancy": vacancy,
        "last_verified_at": verified_at,
        "compensation": {key: _text(comp.get(key), key, optional=True, limit=200) for key in COMPENSATION},
    }


def briefing(value):
    keys = ("week", "top_watch", "snapshot", "opportunities", "market_signals", "skills")
    value = _object(value, keys)
    try:
        week = date.fromisoformat(_text(value["week"], "week", limit=10)).isoformat()
        if week != value["week"]:
            raise ValueError
    except ValueError:
        raise Invalid("week") from None
    watch = ("development", "why", "action")
    skills = ("name", "portfolio_task")
    return {
        "week": week,
        "top_watch": {key: _text(_object(value["top_watch"], watch)[key], key) for key in watch},
        "snapshot": [_text(item, "snapshot") for item in _items(value["snapshot"], 3, 5, "snapshot")],
        "market_signals": [
            _text(item, "market_signals") for item in _items(value["market_signals"], 0, 3, "market_signals")
        ],
        "skills": [
            {key: _text(_object(item, skills)[key], key) for key in skills}
            for item in _items(value["skills"], 0, 3, "skills")
        ],
    }, [opportunity(row) for row in _items(value["opportunities"], 5, 8, "opportunities")]


def _shelf(value):
    value = _object(value, ("title", "url", "relevance", "related"), optional=("summary", "status"))
    url, canonical = _url(value["url"], keep_fragment=True)
    return canonical, {
        "url": url,
        "title": _text(value["title"], "title", limit=200),
        "relevance": _text(value["relevance"], "relevance", limit=300),
        "related": _text(value["related"], "related", limit=200),
        "summary": _text(value.get("summary"), "summary", optional=True),
        "status": _choice(value.get("status", "to_read"), STATES, "status"),
    }


def _proposal(value):
    keys = ("problem", "value", "scope", "acceptance_criteria", "dependencies", "effort", "evidence_links", "tests")
    value = _object(value, keys)
    return {
        **{key: _text(value[key], key) for key in keys if key != "evidence_links"},
        "evidence_links": [_url(url)[0] for url in _items(value["evidence_links"], 1, 10, "evidence_links")],
    }


def database_path(root: Path, audit_db: Path, configured: Path | None) -> Path:
    base = audit_db.resolve().parent
    if base.is_relative_to(root.resolve()):
        base = Path.home() / ".local/share/personal-ai"
    path = (configured or base / "career.sqlite3").resolve()
    if path.is_relative_to(root.resolve()) or path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise OSError("Career storage must be outside the checkout")
    return path


def _json(value):
    return json.dumps(value, allow_nan=False, sort_keys=True)


def _proposal_revision(record):
    return sha256(record.encode()).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY, employer TEXT NOT NULL, requisition TEXT, record TEXT NOT NULL,
    UNIQUE (employer, requisition)
);
CREATE TABLE IF NOT EXISTS opportunity_urls (
    url TEXT PRIMARY KEY, opportunity_id INTEGER NOT NULL REFERENCES opportunities(id)
);
CREATE TABLE IF NOT EXISTS vacancy_history (
    id INTEGER PRIMARY KEY, opportunity_id INTEGER NOT NULL REFERENCES opportunities(id),
    status TEXT NOT NULL, recorded_at TEXT NOT NULL, verified_at TEXT
);
CREATE TABLE IF NOT EXISTS briefings (week TEXT PRIMARY KEY, record TEXT NOT NULL, intake TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS briefing_intake_history (digest TEXT PRIMARY KEY NOT NULL);
CREATE TABLE IF NOT EXISTS shelf (url TEXT PRIMARY KEY, record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (id INTEGER PRIMARY KEY, record TEXT NOT NULL UNIQUE, approved_at TEXT);
CREATE TABLE IF NOT EXISTS portfolio (task TEXT PRIMARY KEY, status TEXT NOT NULL);
"""
TABLES = frozenset(
    ("opportunities", "opportunity_urls", "vacancy_history", "briefings", "shelf", "proposals", "portfolio")
)


class CareerStore:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        return sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)

    @contextmanager
    def _write(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
        if self.path.stat().st_mode & 0o077:
            raise OSError("Career storage has non-private permissions")
        with closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            yield conn

    @staticmethod
    def _record(conn, canonical, row, now, *, archive_only=False):
        employer = " ".join(row["employer"].casefold().split())
        req = row["requisition_id"]
        by_req = (
            conn.execute(
                "SELECT id, record FROM opportunities WHERE employer=? AND requisition=?", (employer, req)
            ).fetchone()
            if req
            else None
        )
        by_url = conn.execute(
            "SELECT id, record FROM opportunities JOIN opportunity_urls ON id=opportunity_id WHERE url=?",
            (canonical,),
        ).fetchone()
        if by_req and by_url and by_req[0] != by_url[0]:
            raise Conflict("opportunity_identity")
        previous = by_req or by_url
        old = json.loads(previous[1]) if previous else {}
        if (
            by_url
            and not by_req
            and old.get("requisition_id")
            and (req not in (None, old["requisition_id"]) or employer != " ".join(old["employer"].casefold().split()))
        ):
            raise Conflict("opportunity_identity")
        if archive_only:
            return {**row, "id": previous[0]} if previous else row
        if previous:
            row = {**row, "requisition_id": req or old["requisition_id"]}
            ident = previous[0]
            conn.execute(
                "UPDATE opportunities SET employer=?, requisition=?, record=? WHERE id=?",
                (employer, row["requisition_id"], _json(row), ident),
            )
        else:
            ident = conn.execute(
                "INSERT INTO opportunities(employer,requisition,record) VALUES (?,?,?)",
                (employer, req, _json(row)),
            ).lastrowid
        if by_url is None:
            conn.execute("INSERT INTO opportunity_urls VALUES (?,?)", (canonical, ident))
        if row["vacancy"] != old.get("vacancy"):
            conn.execute(
                "INSERT INTO vacancy_history(opportunity_id,status,recorded_at,verified_at) VALUES (?,?,?,?)",
                (ident, row["vacancy"], now, row["last_verified_at"]),
            )
        return {**row, "id": ident}

    def write(self, action, value, now):
        if action == "opportunities":
            values = [opportunity(row) for row in _items(value, 1, 50, "opportunities")]
        elif action == "briefings":
            entry, values = briefing(value)
        elif action == "shelf":
            canonical, entry = _shelf(value)
        elif action == "shelf-status":
            value = _object(value, ("url", "status"))
            _, canonical = _url(value["url"], keep_fragment=True)
            state = _choice(value["status"], STATES, "status")
        elif action == "proposals":
            entry = _proposal(value)
        elif action == "proposal-approval":
            value = _object(value, ("id", "revision"))
            ident = value["id"]
            if type(ident) is not int or not 0 < ident <= 2**63 - 1:
                raise Invalid("id")
            revision = _text(value["revision"], "revision", limit=64)
        elif action == "portfolio":
            value = _object(value, ("task", "status"))
            task = _choice(value["task"], tuple(PORTFOLIO), "task")
            state = _choice(value["status"], STATES, "status")
        else:
            raise Invalid("action")

        with self._write() as conn:
            if action in ("opportunities", "briefings"):
                archive_only = False
                if action == "briefings":
                    intake = _json([entry, values])
                    old = conn.execute("SELECT intake FROM briefings WHERE week=?", (entry["week"],)).fetchone()
                    if old:
                        if (
                            old[0] == intake
                            or conn.execute(
                                "SELECT 1 FROM briefing_intake_history WHERE digest=?",
                                (sha256(intake.encode()).hexdigest(),),
                            ).fetchone()
                        ):
                            return
                        conn.execute(
                            "INSERT OR IGNORE INTO briefing_intake_history VALUES (?)",
                            (sha256(old[0].encode()).hexdigest(),),
                        )
                    latest = conn.execute("SELECT MAX(week) FROM briefings").fetchone()[0]
                    archive_only = latest is not None and entry["week"] <= latest
                urls = {canonical for canonical, _ in values}
                requisitions = [
                    (" ".join(row["employer"].casefold().split()), row["requisition_id"])
                    for _, row in values
                    if row["requisition_id"]
                ]
                rows = [self._record(conn, canonical, row, now, archive_only=archive_only) for canonical, row in values]
                ids = [row["id"] for row in rows if "id" in row]
                if len(urls) != len(rows) or len(set(requisitions)) != len(requisitions) or len(set(ids)) != len(ids):
                    raise Conflict("duplicate_opportunity")
                if action == "briefings":
                    entry["opportunities"] = rows
                    conn.execute("REPLACE INTO briefings VALUES (?,?,?)", (entry["week"], _json(entry), intake))
            elif action == "shelf":
                if "status" not in value:
                    previous = conn.execute("SELECT record FROM shelf WHERE url=?", (canonical,)).fetchone()
                    if previous:
                        entry["status"] = json.loads(previous[0])["status"]
                conn.execute("REPLACE INTO shelf VALUES (?,?)", (canonical, _json(entry)))
            elif action == "shelf-status":
                record = conn.execute("SELECT record FROM shelf WHERE url=?", (canonical,)).fetchone()
                entry = json.loads(record[0]) if record else _starter_shelf().get(canonical)
                if entry is None:
                    raise NotFound("resource")
                conn.execute("REPLACE INTO shelf VALUES (?,?)", (canonical, _json({**entry, "status": state})))
            elif action == "proposals":
                conn.execute("INSERT OR IGNORE INTO proposals(record) VALUES (?)", (_json(entry),))
            elif action == "proposal-approval":
                record = conn.execute("SELECT record FROM proposals WHERE id=?", (ident,)).fetchone()
                if not record:
                    raise NotFound("proposal")
                if revision != _proposal_revision(record[0]):
                    raise Conflict("proposal_revision")
                conn.execute("UPDATE proposals SET approved_at=COALESCE(approved_at,?) WHERE id=?", (now, ident))
            elif action == "portfolio":
                conn.execute("REPLACE INTO portfolio VALUES (?,?)", (task, state))

    def read(self):
        result = {"briefings": [], "opportunities": [], "proposals": []}
        shelf, progress = _starter_shelf(), {}
        if self.path.exists():
            if self.path.stat().st_mode & 0o077:
                raise OSError("Career storage has non-private permissions")
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
                conn.execute("BEGIN")
                tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not TABLES <= tables:
                    return self._view(result, shelf, progress)
                history = {}
                for ident, status, recorded, verified in conn.execute(
                    "SELECT opportunity_id,status,recorded_at,verified_at FROM vacancy_history ORDER BY id DESC"
                ):
                    history.setdefault(ident, []).append(
                        {"status": status, "recorded_at": recorded, "verified_at": verified}
                    )
                result["opportunities"] = [
                    {**json.loads(record), "id": ident, "status_history": history.get(ident, [])}
                    for ident, record in conn.execute("SELECT id,record FROM opportunities ORDER BY id DESC")
                ]
                result["briefings"] = [
                    json.loads(row[0]) for row in conn.execute("SELECT record FROM briefings ORDER BY week DESC")
                ]
                shelf.update(
                    {
                        url: json.loads(record)
                        for url, record in conn.execute("SELECT url,record FROM shelf ORDER BY rowid")
                    }
                )
                result["proposals"] = [
                    {**json.loads(record), "id": ident, "approved_at": approved, "revision": _proposal_revision(record)}
                    for ident, record, approved in conn.execute(
                        "SELECT id,record,approved_at FROM proposals ORDER BY id DESC"
                    )
                ]
                progress.update(conn.execute("SELECT task,status FROM portfolio"))
        return self._view(result, shelf, progress)

    @staticmethod
    def _view(result, shelf, progress):
        return {
            **result,
            "shelf": list(shelf.values()),
            "portfolio": [
                {"task": task, "title": title, "status": progress.get(task, "to_read")}
                for task, title in PORTFOLIO.items()
            ],
        }


def _starter_shelf():
    return dict(
        _shelf({"title": title, "url": url, "relevance": relevance, "related": related})
        for title, url, relevance, related in STARTER_SHELF
    )
