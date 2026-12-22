"""Extract reviewable candidates from local school notices without network access."""

import os
import re
import stat
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from .models import CandidateEvent, CandidateTask, ExtractedNotice

MAX_BYTES = 256 * 1024
_FORMATS = {".txt", ".md", ".html", ".htm"}
_MONTHS = "january february march april may june july august september october november december".split()
_MONTH_NUMBER = {name: number for number, month in enumerate(_MONTHS, 1) for name in (month, month[:3])}
_MONTH_NUMBER["sept"] = 9
_MONTH_WORDS = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_DATE = re.compile(
    rf"\b(?:(?P<iso>[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})|"
    rf"(?P<uk>[0-9]{{1,2}}/[0-9]{{1,2}}/[0-9]{{4}})|"
    rf"(?P<day>[0-9]{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{_MONTH_WORDS})\s+(?P<year>[0-9]{{4}}))\b",
    re.IGNORECASE,
)
_TASKS = (
    (re.compile(r"\b(?:pay|payment|payments|fee|fees|deposit)\b", re.I), "Make payment"),
    (re.compile(r"\b(?:permission|consent|slip|authorisation)\b", re.I), "Handle permission requirement"),
    (
        re.compile(r"\b(?:bring|pack|prepare|wear|return|submit|register|rsvp|book|complete)\b", re.I),
        "Review preparation action",
    ),
)
_DEADLINE = re.compile(r"\b(?:due|deadline|no later than|by)\s*:?\s*$", re.I)
_CLAUSE = re.compile(
    r";|(?<=[.!?])\s+|(?:,\s*|\band\s+)(?=(?:please\s+)?"
    r"(?:pay(?:ment)?|fees?|deposit|permission|consent|bring|pack|prepare|wear|return|submit|register|"
    r"rsvp|book|complete)\b)",
    re.I,
)
_HIDDEN = {"head", "script", "style", "template", "iframe", "object", "svg", "noscript"}
_BLOCKS = {"br", "div", "p", "li", "section", "article", "h1", "h2", "h3", "td", "tr", "ul", "ol"}


class NoticeError(ValueError):
    """The local notice is unsupported or could not safely be decoded."""


class _NoticeHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body" and self.hidden == ["head"]:
            self.hidden.pop()
        elif tag in _HIDDEN:
            self.hidden.append(tag)
        elif not self.hidden and tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if not self.hidden and tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _day(match: re.Match[str]) -> date:
    if value := match["iso"]:
        return date.fromisoformat(value)
    if value := match["uk"]:
        day, month, year = map(int, value.split("/"))
        return date(year, month, day)
    return date(int(match["year"]), _MONTH_NUMBER[match["month"].lower()], int(match["day"]))


def _read(path: Path) -> str:
    if any(part.is_symlink() for part in (path.absolute(), *path.absolute().parents)):
        raise NoticeError("Symlinked notices are not supported")
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise NoticeError("Notice must be a regular file")
            if info.st_size > MAX_BYTES or len(data := file.read(MAX_BYTES + 1)) > MAX_BYTES:
                raise NoticeError("Notice exceeds the size limit")
    except OSError as exc:
        raise NoticeError("Notice could not be opened") from exc
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise NoticeError("Notice must be UTF-8 text") from exc
    if any(ord(char) < 32 and char not in "\n\r\t" for char in text):
        raise NoticeError("Notice contains unsupported control characters")
    return text


def parse_notice(path: Path) -> ExtractedNotice:
    """Read a bounded local text/HTML file; return candidates, never write records."""
    suffix = path.suffix.lower()
    if suffix not in _FORMATS:
        raise NoticeError("Unsupported notice format")
    text = _read(path)
    if suffix in {".html", ".htm"}:
        html = _NoticeHTML()
        try:
            html.feed(text)
            html.close()
        except (ValueError, AssertionError) as exc:
            raise NoticeError("Malformed HTML notice") from exc
        text = "".join(html.parts)

    events: list[CandidateEvent] = []
    tasks: list[CandidateTask] = []
    invalid = 0
    for number, line in enumerate(text.splitlines(), 1):
        for clause in _CLAUSE.split(line):
            excerpt = " ".join(clause.split())[:200]
            dates = []
            for match in _DATE.finditer(clause):
                try:
                    day = _day(match)
                except ValueError:
                    invalid += 1
                    continue
                dates.append((day, bool(_DEADLINE.search(clause[max(0, match.start() - 80) : match.start()]))))
            labels = [label for pattern, label in _TASKS if pattern.search(clause)]
            if labels:
                due = [day for day, explicit in dates if explicit] or [day for day, _ in dates] or [None]
                # A specific payment/permission requirement is more useful than "return/submit".
                if len(labels) > 1 and labels[-1] == _TASKS[-1][1]:
                    labels.pop()
                tasks.extend(CandidateTask(label, day, number, excerpt) for label in labels for day in due)
                if any(explicit for _, explicit in dates):
                    events.extend(CandidateEvent(day, number) for day, explicit in dates if not explicit)
            else:
                deadline_clause = re.search(r"\b(?:deadline|due date)\b", clause, re.I)
                for day, explicit in dates:
                    if explicit or deadline_clause:
                        tasks.append(CandidateTask("Review deadline", day, number, excerpt))
                    else:
                        events.append(CandidateEvent(day, number))
    warnings = []
    if invalid:
        warnings.append(f"Ignored {invalid} invalid date(s).")
    if not events and not tasks:
        warnings.append("No event dates or preparation requirements found.")
    return ExtractedNotice(tuple(events), tuple(tasks), tuple(warnings))
