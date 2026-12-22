from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from .inventory import AUDIT, CAREER, DATABASES, DATED_REPORT_DIRS, FIXED_REPORTS, HOSTED_AUDIT, is_report

MANIFEST = Path("manifest.json")
STATUS_MANIFEST_LIMIT = 1024 * 1024
REPORT = Path("backup-report.md")
STAMP = "%Y%m%dT%H%M%S.%fZ"
SIDECARS = ("-wal", "-shm", "-journal")
DEFAULT_KEEP = 7


class BackupError(Exception):
    pass


def _absolute(path: Path) -> Path:
    if ".." in path.parts or path.anchor == "//":
        raise BackupError("Ambiguous paths and parent traversal are not allowed")
    return path.absolute()


def _directory(path: Path, *, create: bool = False, private: bool = False) -> None:
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            if not create:
                raise
            component.mkdir(mode=0o700, exist_ok=True)
            _sync_directory(component.parent)
            info = component.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise BackupError(f"Not a real directory: {component.name}")
    if private and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise BackupError("Backup directories must be owned by the current user and private (0700)")


def _check_file(info: os.stat_result, name: str, *, private: bool = False) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise BackupError(f"Not a single-link regular file: {name}")
    if private and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise BackupError(f"Backup file must be owned by the current user and private (0600): {name}")


def _file_info(path: Path) -> None:
    _directory(path.parent)
    _check_file(path.lstat(), path.name)


@contextmanager
def _reader(path: Path, *, private: bool = False) -> Iterator[BinaryIO]:
    _directory(path.parent, private=private)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        _check_file(os.fstat(stream.fileno()), path.name, private=private)
        yield stream


def _create(path: Path) -> BinaryIO:
    _directory(path.parent, create=True, private=True)
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "wb")


def _sync(stream: BinaryIO) -> None:
    stream.flush()
    os.fsync(stream.fileno())


def _write(path: Path, content: str) -> None:
    with _create(path) as stream:
        stream.write(content.encode())
        _sync(stream)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with _reader(path, private=True) as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _copy_file(source: Path, target: Path, *, private: bool = False) -> None:
    with _reader(source, private=private) as incoming, _create(target) as outgoing:
        before = os.fstat(incoming.fileno())
        shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
        after = os.fstat(incoming.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise BackupError(f"File changed during copy: {source.name}")
        _sync(outgoing)


def _backup_database(source: Path, target: Path) -> None:
    for suffix in SIDECARS:
        try:
            _file_info(source.with_name(source.name + suffix))
        except FileNotFoundError:
            pass
    with _create(target):
        pass
    deadline = time.monotonic() + 120

    def progress(_status: int, _remaining: int, _total: int) -> None:
        if time.monotonic() >= deadline:
            raise BackupError(f"SQLite online backup timed out: {source.name}")

    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as incoming,
        closing(sqlite3.connect(target)) as outgoing,
    ):
        if incoming.execute("PRAGMA journal_mode").fetchone() == ("wal",):
            incoming.execute("BEGIN")
            incoming.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        incoming.backup(outgoing, pages=128, progress=progress, sleep=0.05)
        if outgoing.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise BackupError(f"Cannot make standalone SQLite snapshot: {source.name}")
    with _reader(target, private=True) as stream:
        os.fsync(stream.fileno())


def _empty_database(path: Path) -> bool:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        return conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is None


def _validate_database(path: Path, schema: dict[str, set[str]]) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        cursor = conn.execute("PRAGMA integrity_check")
        if cursor.fetchone() != ("ok",) or cursor.fetchone() is not None:
            raise BackupError(f"SQLite integrity check failed: {path.name}")
        for table, required in schema.items():
            columns = {
                row[0]
                for row in conn.execute(
                    "SELECT p.name FROM sqlite_schema s JOIN pragma_table_info(s.name) p "
                    "WHERE s.type='table' AND s.name=?",
                    (table,),
                )
            }
            if not required <= columns:
                raise BackupError(f"SQLite schema mismatch: {path.name} ({table})")


def _reports(source: Path) -> Iterator[Path]:
    for directory in DATED_REPORT_DIRS:
        try:
            _directory(source / directory)
        except FileNotFoundError:
            continue
        for path in sorted((source / directory).iterdir()):
            relative = directory / path.name
            if relative not in FIXED_REPORTS and is_report(relative):
                yield relative
    for relative in FIXED_REPORTS:
        try:
            _file_info(source / relative)
        except FileNotFoundError:
            continue
        yield relative


def _valid_id(value: str) -> bool:
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}Z", value):
        return False
    try:
        datetime.strptime(value, STAMP)
    except ValueError:
        return False
    return True


def _snapshot_ids(root: Path) -> list[str]:
    return sorted((path.name for path in root.iterdir() if _valid_id(path.name)), reverse=True)


def _check_clock(root: Path, backup_id: str) -> None:
    for newer in _snapshot_ids(root):
        if newer <= backup_id:
            break
        try:
            _load_manifest(root / newer, newer)
        except (BackupError, OSError, ValueError):
            continue
        raise BackupError(f"UTC clock is behind the latest backup ({newer}); correct the clock and retry")


def _allowed_entry(name: str) -> bool:
    path = Path(name)
    return path.as_posix() == name and (path == REPORT or path in DATABASES or is_report(path))


def _check_layout(root: Path, names: set[Path]) -> None:
    expected: dict[Path, set[str]] = {}
    for name in names:
        for entry in (name, *name.parents[:-1]):
            expected.setdefault(entry.parent, set()).add(entry.name)
    for parent, children in expected.items():
        _directory(root / parent, private=True)
        if {entry.name for entry in (root / parent).iterdir()} != children:
            raise BackupError("Backup contents do not match the manifest")


def _load_manifest(
    root: Path, backup_id: str, *, metadata_only: bool = False, retention_source: str | None = None
) -> dict[Path, str]:
    with _reader(root / MANIFEST, private=True) as stream:
        try:
            if metadata_only:
                content = stream.read(STATUS_MANIFEST_LIMIT + 1)
                if len(content) > STATUS_MANIFEST_LIMIT:
                    raise BackupError("Backup manifest exceeds the status size limit")
                data = json.loads(content)
            else:
                data = json.load(stream)
        except RecursionError as exc:
            raise BackupError("Invalid backup manifest") from exc
    if not isinstance(data, dict) or data.get("version") not in (1, 2) or data.get("backup_id") != backup_id:
        raise BackupError("Invalid backup manifest version or ID")
    entries = data.get("sha256")
    if not isinstance(entries, dict) or REPORT.as_posix() not in entries:
        raise BackupError("Backup manifest is missing its report")
    if any(
        not _allowed_entry(name) or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
        for name, digest in entries.items()
    ):
        raise BackupError("Invalid backup manifest entry")
    files = {Path(name): digest for name, digest in entries.items()}
    career_source = data.get("career_source") if CAREER in files else ""
    if retention_source is not None and career_source != retention_source:
        raise BackupError("Snapshot belongs to a different retention group")
    if not DATABASES.keys() & files.keys():
        raise BackupError("Backup manifest contains no databases")
    if not metadata_only:
        _check_layout(root, {MANIFEST, *files})
    return files


def _verify_files(root: Path, files: dict[Path, str]) -> None:
    for relative, digest in files.items():
        if _digest(root / relative) != digest:
            raise BackupError(f"SHA-256 mismatch: {relative}")
        if relative in DATABASES:
            _validate_database(root / relative, DATABASES[relative])
        elif relative.suffix == ".json":
            with _reader(root / relative, private=True) as stream:
                try:
                    report = json.load(stream)
                except (ValueError, RecursionError) as exc:
                    raise BackupError(f"Invalid JSON report: {relative}") from exc
            if not isinstance(report, dict):
                raise BackupError(f"Invalid JSON report: {relative}")


def _drill(source: Path, work_root: Path, backup_id: str) -> dict[Path, str]:
    files = _load_manifest(source, backup_id)
    with tempfile.TemporaryDirectory(prefix=".restore-drill-", dir=work_root) as scratch:
        restored = Path(scratch)
        for relative in (MANIFEST, *files):
            _copy_file(source / relative, restored / relative, private=True)
        restored_files = _load_manifest(restored, backup_id)
        if restored_files != files:
            raise BackupError("Restore copy manifest mismatch")
        _verify_files(restored, restored_files)
    return files


def _summary(backup_id: str | None, files: dict[Path, str] | None = None, *, state: str) -> dict:
    files = {} if files is None else files
    return {
        "state": state,
        "backup_id": backup_id,
        "location": "local-only",
        "off_machine_verified": False,
        "databases": [path.as_posix() for path in DATABASES if path in files],
        "missing_databases": [path.as_posix() for path in DATABASES if path not in files],
        "report_count": sum(is_report(path) for path in files),
    }


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _lock(root: Path, *, exclusive: bool = False, create: bool = False) -> Iterator[None]:
    _directory(root, private=True, create=create)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupError("Backup destination is busy") from exc
        yield
    finally:
        os.close(fd)


def default_destination(source: Path, *, hosted_app: Path | None = None) -> Path:
    source = _absolute(source)
    identity = os.fsencode(source)
    if hosted_app is not None:
        identity += b"\0" + os.fsencode(_absolute(hosted_app))
    checkout_id = hashlib.sha256(identity).hexdigest()[:16]
    return Path.home() / "personal-ai-backups" / f"{source.name}-{checkout_id}"


def _prune(root: Path, backup_id: str, files: dict[Path, str], keep: int, career_source: str) -> None:
    remaining = keep - 1
    for older in _snapshot_ids(root):
        if older >= backup_id:
            continue
        try:
            previous = _load_manifest(root / older, older, retention_source=career_source)
            _verify_files(root / older, previous)
        except (BackupError, OSError, ValueError, sqlite3.Error):
            continue
        if remaining:
            remaining -= 1
            continue
        if (DATABASES.keys() & previous.keys()) <= files.keys():
            retired = root / f".retired-{older}"
            if os.path.lexists(retired):
                raise BackupError(f"Retirement already exists for {older}")
            (root / older).rename(retired)
            _sync_directory(root)
            shutil.rmtree(retired)
            _sync_directory(root)


def run(
    source: Path, root: Path, *, keep: int = DEFAULT_KEEP, hosted_app: Path | None = None, career_db: Path | None = None
) -> dict:
    if keep < 1:
        raise BackupError("Retention must keep at least one backup")
    source, root = _absolute(source), _absolute(root)
    hosted_app = _absolute(hosted_app) if hosted_app is not None else None
    career_source = _absolute(career_db) if career_db is not None else hosted_app / CAREER if hosted_app else None
    if career_source is not None and (career_source.is_relative_to(source) or career_source.is_relative_to(root)):
        raise BackupError("Career database must be outside the checkout and backup destination")
    for origin in (source,) if hosted_app is None else (source, hosted_app):
        _directory(origin)
        if root.is_relative_to(origin) or origin.is_relative_to(root):
            raise BackupError("Backup destination must be separate from all source roots")
    with _lock(root, exclusive=True, create=True):
        backup_id = datetime.now(timezone.utc).strftime(STAMP)
        final = root / backup_id
        if os.path.lexists(final):
            raise BackupError("Backup ID already exists")
        _check_clock(root, backup_id)
        stage = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=root))
        try:
            files = {}
            for relative in DATABASES:
                if relative == CAREER and career_source is None:
                    continue
                original = (
                    career_source
                    if relative == CAREER
                    else hosted_app / HOSTED_AUDIT
                    if relative == AUDIT and hosted_app is not None
                    else source / relative
                )
                try:
                    if relative == CAREER:
                        with _reader(original) as stream:
                            _check_file(os.fstat(stream.fileno()), original.name, private=True)
                    else:
                        _file_info(original)
                except FileNotFoundError:
                    continue
                _backup_database(original, stage / relative)
                if relative == CAREER and _empty_database(stage / relative):
                    (stage / relative).unlink()
                    continue
                files[relative] = _digest(stage / relative)
            if not files:
                raise BackupError("No allowlisted SQLite databases found")
            for relative in _reports(source):
                _copy_file(source / relative, stage / relative)
                files[relative] = _digest(stage / relative)
            summary = _summary(backup_id, files, state="verified")
            report = [
                "# Backup assurance report",
                "",
                f"- Backup ID (UTC): `{backup_id}`",
                "- Destination: local-only; no off-machine recovery protection verified.",
                "- SHA-256, SQLite integrity/schema checks and isolated restore drill: passed.",
                f"- Retention target: {keep} snapshots (see operations guide for exceptions).",
                "",
                "## Included files",
                "",
                *(f"- `{path}`" for path in sorted(files)),
                "",
                "## Missing databases",
                "",
                *(f"- `{path}`" for path in summary["missing_databases"]),
            ]
            if not summary["missing_databases"]:
                report.append("- None.")
            _write(stage / REPORT, "\n".join(report) + "\n")
            files[REPORT] = _digest(stage / REPORT)
            manifest = {"version": 1, "backup_id": backup_id, "sha256": {p.as_posix(): h for p, h in files.items()}}
            career_identity = ""
            if CAREER in files:
                career_identity = hashlib.sha256(os.fsencode(career_source.resolve())).hexdigest()
                manifest["career_source"] = career_identity
                manifest["version"] = 2
            _write(stage / MANIFEST, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            _drill(stage, root, backup_id)
            for directory, _, _ in os.walk(stage, topdown=False):
                _sync_directory(Path(directory))
            stage.rename(final)
            try:
                _sync_directory(root)
            except OSError as exc:
                summary["publication_error"] = str(exc)
                return summary
            try:
                _prune(root, backup_id, files, keep, career_identity)
            except (BackupError, OSError) as exc:
                summary["retention_error"] = str(exc)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    return summary


def _select(root: Path, backup_id: str | None) -> str | None:
    if backup_id is not None:
        if not _valid_id(backup_id):
            raise BackupError("Invalid backup ID")
        return backup_id
    for candidate in _snapshot_ids(root):
        snapshot = root / candidate
        try:
            if not stat.S_ISDIR(snapshot.lstat().st_mode):
                continue
            (snapshot / MANIFEST).lstat()
        except FileNotFoundError:
            continue
        except PermissionError:
            pass
        return candidate
    return None


def verify(root: Path, backup_id: str | None = None) -> dict:
    root = _absolute(root)
    with _lock(root):
        selected = _select(root, backup_id)
        if selected is None:
            raise BackupError("No published backups found")
        files = _load_manifest(root / selected, selected)
        _verify_files(root / selected, files)
    return _summary(selected, files, state="verified")


def restore_drill(root: Path, backup_id: str | None = None) -> dict:
    root = _absolute(root)
    with _lock(root, exclusive=True):
        selected = _select(root, backup_id)
        if selected is None:
            raise BackupError("No published backups found")
        files = _drill(root / selected, root, selected)
    return _summary(selected, files, state="restore-drill-passed")


def status(root: Path) -> dict:
    root = _absolute(root)
    selected = None
    try:
        with _lock(root):
            selected = _select(root, None)
            if selected is not None:
                files = _load_manifest(root / selected, selected)
                _verify_files(root / selected, files)
                return _summary(selected, files, state="verified")
    except FileNotFoundError:
        if selected is None:
            return _summary(None, state="no-backup")
        return _summary(selected, state="verification-failed")
    except (BackupError, OSError, ValueError, sqlite3.Error):
        if selected is None:
            raise
        return _summary(selected, state="verification-failed")
    return _summary(None, state="no-backup")


def published_status(root: Path) -> dict:
    root = _absolute(root)
    try:
        _directory(root, private=True)
    except FileNotFoundError:
        return _summary(None, state="no-backup")
    selected = _select(root, None)
    if selected is None:
        return _summary(None, state="no-backup")
    try:
        files = _load_manifest(root / selected, selected, metadata_only=True)
    except FileNotFoundError:
        replacement = _select(root, None)
        if replacement is None or replacement == selected:
            raise
        selected = replacement
        files = _load_manifest(root / selected, selected, metadata_only=True)
    return _summary(selected, files, state="published")
