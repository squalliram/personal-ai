import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def _selected_env_file(argv: list[str]) -> Path:
    for idx, arg in enumerate(argv):
        if arg == "--env-file" and idx + 1 < len(argv):
            return Path(argv[idx + 1])
        if arg.startswith("--env-file="):
            return Path(arg.split("=", 1)[1])
    return Path(".env")


try:
    from .cli import main
except Exception as exc:  # noqa: BLE001
    if "daily" in sys.argv[1:]:
        try:
            from notifications import command_centre_link, notify
            from octopus_energy.cli import load_env

            now = datetime.now(timezone.utc)
            today = now.astimezone(ZoneInfo("Europe/London")).date().isoformat()
            env_file = _selected_env_file(sys.argv[1:])
            try:
                file_env = load_env(env_file)
            except (OSError, ValueError):
                file_env = {}
            env = {**file_env, **os.environ}
            notify(
                "instagram",
                "failed",
                f"Instagram cron failed to start ({type(exc).__name__})",
                command_centre_link(env, "instagram"),
                key=f"instagram-cron-start:{today}:{type(exc).__name__}",
                env=env,
                now=now,
            )
        except Exception:  # noqa: BLE001
            pass
    print(f"Instagram agent failed to start ({type(exc).__name__})", file=sys.stderr)
    sys.exit(1)

sys.exit(main())
