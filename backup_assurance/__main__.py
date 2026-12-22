import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import service


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up and verify allowlisted Personal AI OS data.")
    parser.add_argument("--source-root", type=Path, default=Path.cwd(), help="checkout holding data/ and reports/")
    parser.add_argument(
        "--backup-root", type=Path, help="private destination (default: per-checkout directory in home)"
    )
    parser.add_argument(
        "--hosted-app-root", type=Path, help="read default hosted audit and Career databases from this app's data/"
    )
    parser.add_argument("--career-db", type=Path, help="explicit private Career database path outside the checkout")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="publish a backup only after a successful restore drill")
    run.add_argument("--keep", type=int, default=service.DEFAULT_KEEP, help="retention count (default: %(default)s)")
    for command, help_text in (
        ("verify", "verify checksums and SQLite integrity/schema"),
        ("restore-drill", "verify an isolated restoration without changing live data"),
    ):
        commands.add_parser(command, help=help_text).add_argument("backup_id", nargs="?", help="default: latest")
    commands.add_parser("status", help="read-only JSON status of the latest published backup")
    args = parser.parse_args()
    try:
        root = args.backup_root or service.default_destination(
            args.source_root, hosted_app=args.hosted_app_root, career_db=args.career_db
        )
        if args.command == "run":
            result = service.run(
                args.source_root, root, keep=args.keep, hosted_app=args.hosted_app_root, career_db=args.career_db
            )
        elif args.command == "verify":
            result = service.verify(root, args.backup_id)
        elif args.command == "restore-drill":
            result = service.restore_drill(root, args.backup_id)
        else:
            result = service.status(root)
    except (service.BackupError, OSError, ValueError, sqlite3.Error) as exc:
        print(f"Backup assurance: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return int(result["state"] == "verification-failed" or "publication_error" in result or "retention_error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
