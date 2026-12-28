"""Command centre settings. Only COMMAND_CENTRE_* values are read; other secrets in .env are ignored."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from mortgage.storage import DATABASE as MORTGAGE_DATABASE

from .security import Permission

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "COMMAND_CENTRE_"
NOTIFY_INGEST_TOKEN = re.compile(r"[0-9a-fA-F]{64}")


def _read_env_file(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return {}
    values = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith(PREFIX):
            values[key] = value.strip().strip("\"'")
    return values


@dataclass(frozen=True)
class Settings:
    root: Path
    energy_db: Path
    energy_status: Path
    briefing_db: Path
    briefing_reports: Path
    audit_db: Path
    password_hash: str | None
    allowed_hosts: tuple[str, ...] = ()
    sessions_db: Path | None = None
    permission_ceiling: Permission = Permission.RECOMMEND
    inspect_crontab: bool = True
    energy_stale_hours: int = 48
    session_idle_seconds: int = 30 * 60
    session_absolute_seconds: int = 12 * 60 * 60
    session_remember_seconds: int = 30 * 24 * 60 * 60
    instagram_db: Path | None = None
    instagram_media: Path | None = None
    openai_api_key: str | None = field(default=None, repr=False)
    openai_model: str | None = None
    cloudflare_account_id: str | None = None
    cloudflare_api_token: str | None = field(default=None, repr=False)
    passkeys_db: Path | None = None
    energy_refresh_dir: Path | None = None
    notifications_db: Path | None = None
    notify_ingest_token: str | None = field(default=None, repr=False)
    telegram_bot_token: str | None = field(default=None, repr=False)
    declutter_shortcut_token: str | None = field(default=None, repr=False)
    telegram_chat_id: str | None = field(default=None, repr=False)
    telegram_webhook_secret: str | None = field(default=None, repr=False)
    badminton_db: Path | None = None
    family_db: Path | None = None
    mortgage_db: Path | None = None
    career_db: Path | None = None
    backup_root: Path | None = None
    declutter_db: Path | None = None
    declutter_media: Path | None = None


def load_settings(root: Path = ROOT, environ: Mapping[str, str] | None = None) -> Settings:
    environ = os.environ if environ is None else environ
    values = {**_read_env_file(root / ".env"), **{k: v for k, v in environ.items() if k.startswith(PREFIX)}}

    def path(name: str, default: str) -> Path:
        value = Path(values.get(PREFIX + name) or default).expanduser()
        return value if value.is_absolute() else root / value

    def text(name: str) -> str | None:
        return (values.get(PREFIX + name) or "").strip() or None

    def optional_path(name: str) -> Path | None:
        value = values.get(PREFIX + name)
        if not value:
            return None
        candidate = Path(value).expanduser()
        return candidate if candidate.is_absolute() else root / candidate

    ingest = text("NOTIFY_INGEST_TOKEN")
    shortcut = text("DECLUTTER_SHORTCUT_TOKEN")
    webhook_secret = text("TELEGRAM_WEBHOOK_SECRET")
    bot_token = text("TELEGRAM_BOT_TOKEN")
    audit_db = path("AUDIT_DB", "data/command_centre.sqlite3")
    mortgage_db = optional_path("MORTGAGE_DB")
    if mortgage_db is None:
        # Passenger's CHECKOUT is a versioned release; its audit directory is persistent and private.
        mortgage_db = audit_db.with_name(MORTGAGE_DATABASE.name) if text("CHECKOUT") else root / MORTGAGE_DATABASE
    if webhook_secret is None and bot_token:
        webhook_secret = hmac.new(bot_token.encode(), b"command-centre-telegram-webhook", hashlib.sha256).hexdigest()
    audit_db = path("AUDIT_DB", "data/command_centre.sqlite3")
    return Settings(
        root=root,
        energy_db=path("ENERGY_DB", "data/octopus_energy.sqlite3"),
        energy_status=path("ENERGY_STATUS", "reports/energy/dashboard/status.json"),
        briefing_db=path("BRIEFING_DB", "data/daily_briefing.sqlite3"),
        briefing_reports=path("BRIEFING_REPORTS", "reports/daily"),
        family_db=path("FAMILY_DB", "data/family.sqlite3"),
        audit_db=audit_db,
        password_hash=values.get(PREFIX + "PASSWORD_HASH") or None,
        allowed_hosts=tuple(
            host.strip() for host in values.get(PREFIX + "ALLOWED_HOSTS", "").split(",") if host.strip()
        ),
        sessions_db=optional_path("SESSIONS_DB"),
        permission_ceiling=Permission.parse(values.get(PREFIX + "PERMISSION", "recommend")),
        inspect_crontab=values.get(PREFIX + "INSPECT_CRONTAB", "1").lower() not in ("0", "false", "no"),
        instagram_db=path("INSTAGRAM_DB", "data/instagram.sqlite3"),
        instagram_media=path("INSTAGRAM_MEDIA", "data/instagram/drafts"),
        openai_api_key=(values.get(PREFIX + "OPENAI_API_KEY") or "").strip() or None,
        openai_model=(values.get(PREFIX + "OPENAI_MODEL") or "").strip() or None,
        cloudflare_account_id=(values.get(PREFIX + "CLOUDFLARE_ACCOUNT_ID") or "").strip() or None,
        cloudflare_api_token=(values.get(PREFIX + "CLOUDFLARE_API_TOKEN") or "").strip() or None,
        passkeys_db=path("PASSKEYS_DB", "data/command_centre_passkeys.sqlite3"),
        energy_refresh_dir=path("ENERGY_REFRESH_DIR", "data/energy-refresh"),
        notifications_db=path("NOTIFICATIONS_DB", "data/notifications.sqlite3"),
        badminton_db=optional_path("BADMINTON_DB") or audit_db.with_name("badminton.sqlite3"),
        mortgage_db=mortgage_db,
        career_db=optional_path("CAREER_DB"),
        backup_root=optional_path("BACKUP_ROOT"),
        declutter_db=optional_path("DECLUTTER_DB") or audit_db.with_name("declutter.sqlite3"),
        declutter_media=optional_path("DECLUTTER_MEDIA") or audit_db.parent / "declutter-media",
        # A malformed token leaves the ingest endpoint off rather than accepting a weak credential.
        notify_ingest_token=ingest if NOTIFY_INGEST_TOKEN.fullmatch(ingest or "") else None,
        declutter_shortcut_token=shortcut if NOTIFY_INGEST_TOKEN.fullmatch(shortcut or "") else None,
        telegram_bot_token=bot_token,
        telegram_chat_id=text("TELEGRAM_CHAT_ID"),
        telegram_webhook_secret=webhook_secret
        if re.fullmatch(r"[A-Za-z0-9_-]{16,256}", webhook_secret or "")
        else None,
    )
