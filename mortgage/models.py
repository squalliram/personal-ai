"""Validation and units shared by the local mortgage inputs."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

MAX_PENCE = 100_000_000_000
MAX_MONTHS = 600
FINANCING_STRUCTURES = ("repayment", "interest_only", "other")


class InputError(ValueError):
    """An invalid mortgage input."""


class NotFoundError(LookupError):
    """A referenced mortgage record does not exist."""


class ConflictError(ValueError):
    """A matching record is already stored."""


def fields(value: object, required: set[str], optional: set[str] | frozenset[str] = frozenset()) -> dict:
    if not isinstance(value, dict) or not required <= value.keys() <= required | optional:
        raise InputError("invalid fields")
    return value


def integer(value: object, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise InputError("invalid integer")
    return value


def record_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise InputError("invalid record ID")
    return value


def pence(value: object, *, minimum: int = 0) -> int:
    return integer(value, minimum, MAX_PENCE)


def months(value: object) -> int:
    return integer(value, 1, MAX_MONTHS)


def text(value: object, limit: int) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= limit or not value.isprintable() or not value.strip():
        raise InputError("invalid text")
    return value.strip()


def day(value: object, *, latest: date | None = None) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise InputError("invalid date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise InputError("invalid date") from None
    if latest is not None and parsed > latest:
        raise InputError("date is in the future")
    return parsed


def rate(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", value):
        raise InputError("invalid nominal annual rate percentage")
    return format(Decimal(value).normalize(), "f")


def choice(value: object, options: tuple[str, ...]) -> str:
    if value not in options:
        raise InputError("invalid option")
    return value


def optional(value: dict, name: str, validate):
    item = value.get(name)
    return None if item is None else validate(item)
