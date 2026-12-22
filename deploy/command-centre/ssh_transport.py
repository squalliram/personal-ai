"""Runner-side SSH with retries limited to TCP connect timeouts."""

import re
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

CONNECT_RETRY_DELAYS = (2, 5)
CONNECT_TIMEOUT_DIAGNOSTIC = re.compile(r"ssh: connect to host \S+ port [0-9]+: Connection timed out")


def run_ssh(args: list[str], payload: bytes, *, timeout: int | None = 600) -> int:
    with TemporaryDirectory() as directory:
        log = Path(directory) / "ssh.log"
        for delay in (*CONNECT_RETRY_DELAYS, None):
            try:
                # Only local SSH diagnostics can authorize another attempt.
                result = subprocess.run(
                    ["ssh", "-E", str(log), "-o", "ConnectTimeout=20", "-o", "ConnectionAttempts=1", *args],
                    input=payload,
                    timeout=timeout,
                )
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


if __name__ == "__main__":
    sys.exit(run_ssh(sys.argv[1:], sys.stdin.buffer.read(), timeout=None))
