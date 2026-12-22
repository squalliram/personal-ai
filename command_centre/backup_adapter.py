"""Read-only Command Centre access to local backup assurance."""

from pathlib import Path

from backup_assurance import service


def snapshot(source: Path, backup_root: Path | None) -> dict:
    return service.published_status(backup_root or service.default_destination(source))
