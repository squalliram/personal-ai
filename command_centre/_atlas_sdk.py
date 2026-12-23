"""Dependency-free Atlas SDK for trusted Python services."""

import json
import math
import re
import time
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from http.client import HTTPException
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ENVIRONMENTS = ("development", "staging", "production")
MAX_MESSAGE_BYTES = 1024 * 1024
MAX_RULESET_BYTES = 8 * MAX_MESSAGE_BYTES
MAX_COUNT = 2**31 - 1
MAX_BATCH_ROWS = 1000
_KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")


def is_key(value):
    return isinstance(value, str) and _KEY.fullmatch(value) is not None


def read_json(data):
    def finite_float(text):
        number = float(text)
        if not math.isfinite(number):
            raise ValueError("non-finite number")
        return number

    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate JSON fields")
        return fields

    return json.loads(data, parse_float=finite_float, parse_constant=finite_float, object_pairs_hook=unique_fields)


def default_configuration():
    return {
        "enabled": False,
        "variations": [
            {"key": "off", "name": "Off", "value": False},
            {"key": "on", "name": "On", "value": True},
        ],
        "offVariationKey": "off",
        "rules": [],
        "defaultAllocation": [
            {"variationKey": "on", "weight": 0},
            {"variationKey": "off", "weight": 100},
        ],
    }


def _fields(value, required, optional=()):
    return isinstance(value, dict) and set(required) <= set(value) <= set(required) | set(optional)


def _validate_allocation(items, variations):
    if not isinstance(items, list) or not items:
        raise ValueError("invalid allocation")
    seen, total = set(), 0
    for item in items:
        if not _fields(item, ("variationKey", "weight")):
            raise ValueError("invalid allocation")
        key, weight = item["variationKey"], item["weight"]
        if (
            not is_key(key)
            or key not in variations
            or key in seen
            or type(weight) not in (float, int)
            or not 0 <= weight <= 100
        ):
            raise ValueError("invalid allocation")
        seen.add(key)
        total += weight
    if abs(total - 100) > 1e-9:
        raise ValueError("allocation weights must total 100")


def _scalar(value):
    if value is None or type(value) in (str, bool):
        return True
    if type(value) is int:
        return abs(value) <= 2**53 - 1
    return type(value) is float and math.isfinite(value)


def validate_configuration(config):
    if (
        not _fields(config, ("variations", "defaultAllocation"), ("enabled", "offVariationKey", "rules"))
        or type(config.get("enabled", False)) is not bool
    ):
        raise ValueError("invalid configuration")
    variants = config["variations"]
    if not isinstance(variants, list) or not variants:
        raise ValueError("invalid variations")
    variations = {}
    for variant in variants:
        if (
            not _fields(variant, ("key", "name", "value"))
            or not is_key(variant["key"])
            or variant["key"] in variations
            or not isinstance(variant["name"], str)
            or not variant["name"].strip()
        ):
            raise ValueError("invalid variation")
        variations[variant["key"]] = variant["value"]
    off = config.get("offVariationKey", "off")
    if not is_key(off) or variations.get(off) is not False:
        raise ValueError("off variant must be false")
    _validate_allocation(config["defaultAllocation"], variations)
    rules = config.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("invalid rules")
    seen = set()
    for rule in rules:
        if (
            not _fields(rule, ("id", "conditions"), ("name", "variationKey", "allocation"))
            or not is_key(rule["id"])
            or rule["id"] in seen
            or not isinstance(rule.get("name", ""), str)
            or not isinstance(rule["conditions"], list)
            or not rule["conditions"]
            or ("variationKey" in rule) == ("allocation" in rule)
        ):
            raise ValueError("invalid rule")
        seen.add(rule["id"])
        for condition in rule["conditions"]:
            if (
                not _fields(condition, ("attribute", "operator", "value"))
                or not isinstance(condition["attribute"], str)
                or not condition["attribute"].strip()
                or condition["attribute"] == "id"
            ):
                raise ValueError("invalid condition")
            operator, value = condition["operator"], condition["value"]
            if operator == "in":
                if not isinstance(value, list) or not value or not all(map(_scalar, value)):
                    raise ValueError("invalid membership condition")
            elif operator not in ("equals", "not_equals") or not _scalar(value):
                raise ValueError("invalid condition")
        if "variationKey" in rule:
            if not is_key(rule["variationKey"]) or rule["variationKey"] not in variations:
                raise ValueError("invalid rule variation")
        else:
            _validate_allocation(rule["allocation"], variations)


def bucket(key, subject):
    """Refine each established whole-percent bucket without moving its boundaries."""
    result = 2166136261
    for char in f"{key}:{subject}":
        code = ord(char)
        if code > 0xFFFF:
            code = 0xD800 + ((code - 0x10000) >> 10)
        result = ((result ^ code) * 16777619) & 0xFFFFFFFF
    return result % 100 + result / 2**32


def _as_text(value):
    if value is None:
        return ""
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is float:
        if value == 0:
            return "0"
        number = Decimal(repr(value)).normalize()
        if 1e-6 <= abs(value) < 1e21:
            return format(number, "f")
        return format(number, "e")
    return str(value)


def _matches(condition, attrs):
    name = condition["attribute"]
    if name not in attrs or not _scalar(attrs[name]):
        return False
    actual = _as_text(attrs[name])
    expected = condition["value"]
    if condition["operator"] == "in":
        return any(actual == _as_text(value) for value in expected)
    equal = actual == _as_text(expected)
    return equal if condition["operator"] == "equals" else not equal


def _select(config, key, subject, attrs):
    if not config.get("enabled", False):
        return config.get("offVariationKey", "off"), "off"
    allocation, reason = config["defaultAllocation"], "default-allocation"
    for rule in config.get("rules", []):
        if all(_matches(condition, attrs) for condition in rule["conditions"]):
            if "variationKey" in rule:
                return rule["variationKey"], rule["id"]
            allocation, reason = rule["allocation"], rule["id"]
            break
    boundary, assignment = 0, bucket(key, subject)
    for item in allocation:
        boundary += item["weight"]
        if assignment < boundary:
            return item["variationKey"], reason
    return allocation[-1]["variationKey"], reason


def _ruleset(data):
    if (
        not _fields(data, ("version", "flags"))
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["flags"], dict)
    ):
        raise ValueError("unsupported ruleset")
    for key, flag in data["flags"].items():
        if (
            not is_key(key)
            or not _fields(flag, ("revision", "configuration"))
            or type(flag["revision"]) is not int
            or not 0 < flag["revision"] <= MAX_COUNT
        ):
            raise ValueError("invalid flag")
        validate_configuration(flag["configuration"])
    return data["flags"]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Decision:
    value: object
    variant: str | None
    reason: str
    _tracking: tuple | None = field(default=None, repr=False, compare=False)


class AtlasClient:
    def __init__(
        self, base_url, token, environment="production", *, timeout=2, max_cache_age=300, collect_counts=False
    ):
        url = urlsplit(base_url)
        if (
            not url.hostname
            or url.username is not None
            or "?" in base_url
            or "#" in base_url
            or (url.scheme != "https" and not (url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")))
        ):
            raise ValueError("Atlas requires an HTTPS base URL (HTTP is allowed only on loopback)")
        if environment not in ENVIRONMENTS or not token or not all(33 <= ord(char) <= 126 for char in token):
            raise ValueError("invalid environment or SDK credential")
        if not math.isfinite(timeout) or timeout <= 0 or not math.isfinite(max_cache_age) or max_cache_age <= 0:
            raise ValueError("timeout and max_cache_age must be finite positive seconds")
        self._url = f"{base_url.rstrip('/')}/v1/environments/{environment}"
        self._token, self._timeout = token, timeout
        self._max_cache_age = max_cache_age
        self._collect_counts = collect_counts
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())
        self._lock = Lock()
        self._refresh_lock = Lock()
        self._cached = None
        self._counts = {}
        self._owner = object()

    def _request(self, endpoint, payload=None, limit=MAX_MESSAGE_BYTES):
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self._url + endpoint, data=payload, headers=headers)
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise ValueError("Atlas response is too large")
                return read_json(body)
        except HTTPError as error:
            error.close()
            raise

    def refresh(self):
        """Refresh explicitly; leave the last good in-memory ruleset intact on failure."""
        with self._refresh_lock:
            try:
                flags = _ruleset(self._request("/ruleset", limit=MAX_RULESET_BYTES))
            except (OSError, HTTPException, ValueError, RecursionError):
                return False
            with self._lock:
                self._cached = (time.monotonic(), flags)
            return True

    def evaluate(self, flag_key, *, subject=None, attributes=None, default=False):
        """Evaluate without I/O; subject and attributes never enter telemetry."""
        with self._lock:
            cached = self._cached
        if cached is None or time.monotonic() - cached[0] > self._max_cache_age:
            return Decision(default, None, "ruleset-unavailable")
        flag = cached[1].get(flag_key) if is_key(flag_key) else None
        if flag is None:
            return Decision(default, None, "unknown-flag")
        config = flag["configuration"]
        key, reason = _select(config, flag_key, "anonymous" if subject is None else subject, attributes or {})
        value = next(variant["value"] for variant in config["variations"] if variant["key"] == key)
        tracking = (self._owner, flag_key, key, flag["revision"]) if config.get("enabled", False) else None
        return Decision(deepcopy(value), key, reason, tracking)

    def _record(self, decision, index):
        if not self._collect_counts or not isinstance(decision, Decision) or decision._tracking is None:
            return False
        owner, flag_key, variant, revision = decision._tracking
        if owner is not self._owner:
            return False
        with self._lock:
            if self._cached is None or time.monotonic() - self._cached[0] > self._max_cache_age:
                return False
            flag = self._cached[1].get(flag_key)
            if (
                flag is None
                or flag["revision"] != revision
                or not flag["configuration"].get("enabled", False)
                or not any(entry["key"] == variant for entry in flag["configuration"]["variations"])
            ):
                return False
            key = (flag_key, variant, revision)
            if key not in self._counts:
                if len(self._counts) >= MAX_BATCH_ROWS:
                    return False
                self._counts[key] = [0, 0]
            if self._counts[key][index] == MAX_COUNT:
                return False
            self._counts[key][index] += 1
            return True

    def record_exposure(self, decision):
        return self._record(decision, 0)

    def record_conversion(self, decision):
        return self._record(decision, 1)

    def flush(self):
        """Send only aggregate counters. A failed batch is not retried or requeued."""
        with self._lock:
            pending, self._counts = self._counts, {}
        if not pending:
            return True
        counts = [
            {
                "flagKey": key,
                "variant": variant,
                "revision": revision,
                "exposures": exposures,
                "conversions": conversions,
            }
            for (key, variant, revision), (exposures, conversions) in pending.items()
        ]
        payload = json.dumps({"counts": counts}, separators=(",", ":")).encode()
        try:
            result = self._request("/counts", payload)
        except (OSError, HTTPException, ValueError, RecursionError):
            return False
        return result == {"applied": len(counts)}
