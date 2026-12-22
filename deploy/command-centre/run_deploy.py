"""Runner-side SSH transport. Never put the password hash or API keys in argv or output."""

import base64
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

CONNECT_RETRY_DELAYS = (2, 5)
CONNECT_TIMEOUT_DIAGNOSTIC = re.compile(r"ssh: connect to host \S+ port [0-9]+: Connection timed out")


def wheels(directory: str) -> dict[str, str]:
    """Passkey wheels downloaded on the runner; the host checks each against the pinned hashes."""
    path = Path(directory) if directory else None
    if path is None or not path.is_dir():
        return {}
    return {wheel.name: base64.b64encode(wheel.read_bytes()).decode() for wheel in sorted(path.glob("*.whl"))}


def run_ssh(args: list[str], payload: bytes) -> int:
    with TemporaryDirectory() as directory:
        log = Path(directory) / "ssh.log"
        for delay in (*CONNECT_RETRY_DELAYS, None):
            try:
                # Only local SSH diagnostics can authorize another attempt.
                result = subprocess.run(["ssh", "-E", str(log), *args], input=payload, timeout=600)
            finally:
                diagnostics = log.read_text(errors="replace") if log.exists() else ""
                sys.stderr.write(diagnostics)
            if (
                delay is None
                or result.returncode != 255
                or not any(CONNECT_TIMEOUT_DIAGNOSTIC.fullmatch(line) for line in diagnostics.splitlines())
            ):
                return result.returncode
            print(f"SSH connection timed out before deployment; retrying in {delay}s.", file=sys.stderr)
            log.unlink()
            time.sleep(delay)


def main():
    env = os.environ
    checkout, sha = env["CPANEL_APP_PATH"], env["DEPLOY_SHA"]
    port = env.get("CPANEL_SSH_PORT") or "22"
    host, user = env["CPANEL_SSH_HOST"], env["CPANEL_SSH_USERNAME"]
    for value, pattern in (
        (checkout, r"/[a-zA-Z0-9_./-]+"),
        (sha, r"[a-f0-9]{40}"),
        (port, r"[0-9]+"),
        (host, r"[a-zA-Z0-9][a-zA-Z0-9.-]*"),
        (user, r"[a-zA-Z0-9_][a-zA-Z0-9_-]*"),
    ):
        if not re.fullmatch(pattern, value):
            raise ValueError("Invalid SSH deployment configuration")
    script = Path(__file__).with_name("deploy_host.py").read_text()
    command = shlex.join(["/opt/alt/python312/bin/python3", "-c", script, checkout, sha])
    return run_ssh(
        [
            "-i",
            str(Path.home() / ".ssh/id_ed25519"),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ConnectTimeout=20",
            "-o",
            "ConnectionAttempts=1",
            "-p",
            port,
            f"{user}@{host}",
            command,
        ],
        json.dumps(
            {
                "password_hash": env["COMMAND_CENTRE_PASSWORD_HASH"],
                "openai_api_key": env.get("COMMAND_CENTRE_OPENAI_API_KEY", ""),
                "cloudflare_account_id": env.get("COMMAND_CENTRE_CLOUDFLARE_ACCOUNT_ID", ""),
                "cloudflare_api_token": env.get("COMMAND_CENTRE_CLOUDFLARE_API_TOKEN", ""),
                "notify_ingest_token": env.get("COMMAND_CENTRE_NOTIFY_INGEST_TOKEN", ""),
                "telegram_bot_token": env.get("COMMAND_CENTRE_TELEGRAM_BOT_TOKEN", ""),
                "telegram_chat_id": env.get("COMMAND_CENTRE_TELEGRAM_CHAT_ID", ""),
                "telegram_webhook_secret": env.get("COMMAND_CENTRE_TELEGRAM_WEBHOOK_SECRET", ""),
                "wheels": wheels(env.get("COMMAND_CENTRE_WHEELS_DIR", "")),
            }
        ).encode(),
    )


if __name__ == "__main__":
    sys.exit(main())
