"""Read-only hosting inventory. Never print environment values or raw API output."""

# Bootstrap with the host's Python 3.6 before discovering a supported application interpreter.
# ruff: noqa: UP021, UP022

import glob
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

OWNER_DRAFT = "896ec430cf778864"
QUEUE_RUN_REVISION = "4439e9a831583d83c2c782af14576384ea1d5f86"
QUEUE_RUNTIME_PATHS = ("instagram_agent", "octopus_energy", "notifications", "scripts/find-python.sh")
QUEUE_STEP_START, QUEUE_STEP_END = 1796571338, 1796571354


def inspect_command(args, timeout):
    try:
        return subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout
        )
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(args, 1, "", "")


def cpanel_registration(data):
    if isinstance(data, dict):
        records = list(data.values())
    elif isinstance(data, list):
        records = data
    else:
        return None
    if not records:
        return False
    recognized = False
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("base_uri"), str):
            continue
        recognized = True
        if record["base_uri"].strip("/") == "command-centre" and record.get("domain", "iramkhan.com") == "iramkhan.com":
            return True
    return False if recognized else None


def app_diagnostics(app):
    result = {"mapping": {}, "error_categories": [], "permissions": {}}
    home = Path.home()
    for label, path in (
        ("app", app),
        ("webroot", home / "public_html"),
        ("mount", home / "public_html/command-centre"),
        ("mount_mapping", home / "public_html/command-centre/.htaccess"),
    ):
        try:
            result["permissions"][label] = oct(stat.S_IMODE(path.stat().st_mode))
        except OSError:
            pass
    for label, path in (
        ("domain", home / "public_html/.htaccess"),
        ("mount", home / "public_html/command-centre/.htaccess"),
    ):
        try:
            body = path.read_text(encoding="utf-8")
        except OSError:
            continue
        result["mapping"][label] = {
            "app_root_matches": str(app) in body,
            "directives": sorted(set(re.findall(r"(?m)^\s*(Passenger\w+|AuthType|Require)\b", body))),
            "passenger_disabled": bool(re.search(r"(?im)^\s*PassengerEnabled\s+off\b", body)),
        }
    categories = set()
    for path in (app / "stderr.log", app / "passenger.log", home / "public_html/error_log"):
        try:
            with path.open("rb") as source:
                source.seek(max(0, path.stat().st_size - 64 * 1024))
                body = source.read().decode("utf-8", "replace")
        except OSError:
            continue
        for category in (
            "ModuleNotFoundError",
            "ImportError",
            "PermissionError",
            "RuntimeError",
            "SyntaxError",
            "Permission denied",
            "cannot load such file",
            "Could not spawn",
            "No such file or directory",
        ):
            if category in body:
                categories.add(category)
    result["error_categories"] = sorted(categories)
    return result


def ai_usage_summary(path):
    """Only fixed labels and aggregate counts are safe in public Actions logs."""
    if path.is_symlink() or not path.is_file():
        return {"status": "not_recorded"}
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            summary = {}
            for days in (7, 30):
                rows = db.execute(
                    "SELECT caller,provider,COUNT(*) AS calls_with_usage,SUM(prompt_tokens) AS prompt_tokens,"
                    "SUM(completion_tokens) AS completion_tokens,SUM(total_tokens) AS total_tokens,"
                    "COUNT(total_tokens) AS calls_with_total,SUM(cached_prompt_tokens) AS cached_prompt_tokens FROM usage "
                    "WHERE recorded_at >= CAST(strftime('%s','now') AS INTEGER) - ? "
                    "AND caller IN ('instagram','assistant') AND provider IN ('cloudflare','openai') "
                    "GROUP BY caller,provider ORDER BY caller,provider",
                    (days * 86400,),
                ).fetchall()
                summary[str(days)] = [dict(row) for row in rows]
            return {"status": "available", "days": summary}
    except sqlite3.Error:
        return {"status": "unavailable"}


def lock_state(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"present": False, "active": False}
    except OSError:
        return {"present": None, "active": None}
    if not stat.S_ISREG(info.st_mode):
        return {"present": True, "active": None}
    state = {
        "present": True,
        "active": None,
        "changed_during_queue_step": QUEUE_STEP_START <= info.st_ctime < QUEUE_STEP_END,
    }
    device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    try:
        locks = Path("/proc/locks").read_text()
    except OSError:
        return state
    state["active"] = any("FLOCK" in line.split() and device in line.split() for line in locks.splitlines())
    return state


def owner_photo_state(checkout):
    media = checkout / "data/instagram/drafts"
    transfer = Path.home() / ".owner-photo-transfer"
    request = transfer / "request"
    db_path = checkout / "data/instagram.sqlite3"
    result = {
        "transfer_staging_present": request.exists() or request.is_symlink(),
        "transfer_lock": lock_state(transfer / "lock"),
        "render_lock": lock_state(media / ".owner-photo-reel.lock"),
        "render_staging_count": sum(1 for p in media.glob(".owner-photo-reel-*") if p.is_dir() and not p.is_symlink()),
        "final_media_directory_present": (media / OWNER_DRAFT).is_dir(),
        "final_reel_present": (media / OWNER_DRAFT / "reel.mp4").is_file(),
        "timeout_available": bool(shutil.which("timeout")),
        "flock_available": bool(shutil.which("flock")),
        "database": "missing",
    }
    processes = inspect_command(["ps", "-ww", "-u", str(os.getuid()), "-o", "args="], 5)
    if processes.returncode == 0:
        result["owner_photo_worker_visible"] = any(
            "queue-owner-photo-reel.py" in line or ".owner-photo-reel-" in line
            for line in processes.stdout.splitlines()
        )
    if db_path.is_file() and not db_path.is_symlink():
        try:
            with closing(sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                row = conn.execute(
                    "SELECT status, scheduled_for FROM drafts WHERE draft_id=?", (OWNER_DRAFT,)
                ).fetchone()
            result["database"] = "readable"
            result["draft"] = {"present": row is not None}
            if row:
                result["draft"].update(status=row[0], scheduled_for=row[1])
        except sqlite3.Error as exc:
            message = str(exc).lower()
            result["database"] = (
                "schema_error" if "no such table" in message or "no such column" in message else "unavailable"
            )

    def objects(ref):
        return inspect_command(
            ["git", "-C", str(checkout), "rev-parse"] + [ref + ":" + path for path in QUEUE_RUNTIME_PATHS], 10
        )

    expected, actual = objects(QUEUE_RUN_REVISION), objects("HEAD")
    result["runtime_tree_matches_queue_run"] = (
        actual.stdout == expected.stdout if expected.returncode == actual.returncode == 0 else None
    )
    diff = inspect_command(["git", "-C", str(checkout), "diff", "--quiet", "HEAD", "--", *QUEUE_RUNTIME_PATHS], 10)
    result["runtime_paths_clean"] = diff.returncode == 0

    probe = """
import json, os, sqlite3
from contextlib import closing
from pathlib import Path
from instagram_agent import cli, image_review, music, render
from octopus_energy.cli import load_env

def provider(client):
    return {"CloudflareAI": "cloudflare", "OpenAIClient": "openai"}.get(type(client).__name__)

result = {}
env = {**load_env(Path(".env")), **os.environ}
try:
    result["text_review_provider"] = provider(cli.model_client(env))
    result["vision_review_provider"] = provider(image_review.client(env))
except ValueError:
    result["review_configuration_invalid"] = True
caps = render.capabilities()
result["photo_render_ready"] = bool(render.can_render("photos", caps) and caps.get("loudnorm"))
db = Path("data/instagram.sqlite3")
if db.is_file() and not db.is_symlink():
    try:
        with closing(sqlite3.connect(db.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            result["licensed_track_count"] = conn.execute(
                "SELECT COUNT(*) FROM music WHERE length(trim(licence))>0"
            ).fetchone()[0]
            result["usable_licensed_track_count"] = len(music.for_reel(conn, Path("data/instagram/drafts")))
    except sqlite3.Error as exc:
        message = str(exc).lower()
        result["music_read_status"] = "schema_error" if "no such table" in message or "no such column" in message else "unavailable"
print(json.dumps(result))
"""
    try:
        check = subprocess.run(
            ["sh", "-ec", '. ./scripts/find-python.sh; PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD" "$PYTHON" -'],
            cwd=str(checkout),
            input=probe,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=60,
        )
        result["creation_runtime"] = json.loads(check.stdout) if check.returncode == 0 else {"status": "failed"}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        result["creation_runtime"] = {"status": "unavailable"}
    return result


def owner_photo_publication(checkout):
    path = checkout / "data/instagram.sqlite3"
    if not path.is_file() or path.is_symlink():
        return {"database": "missing"}
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT status, scheduled_for, decided_at, media_id, reel FROM drafts WHERE draft_id=?",
                (OWNER_DRAFT,),
            ).fetchone()
            result = {
                "database": "readable",
                "draft_id": OWNER_DRAFT,
                "publisher": [
                    dict(row)
                    for row in conn.execute("SELECT value, updated_at FROM publisher_state WHERE key='auto_publish'")
                ],
            }
            if row is None:
                return {**result, "present": False}
            result.update(present=True, **{k: row[k] for k in ("status", "scheduled_for", "decided_at", "media_id")})
            result["publish_runs"] = [
                dict(item)
                for item in conn.execute(
                    "SELECT started_at, outcome, media_id, error FROM publish_runs "
                    "WHERE draft_id=? ORDER BY id DESC LIMIT 10",
                    (OWNER_DRAFT,),
                )
            ]
            story = json.loads(row["reel"] or "{}").get("story") or {}
            result["story"] = {
                k: story.get(k) for k in ("state", "media_id", "permalink", "started_at", "reason", "error")
            }
            result["reel_post"] = [
                dict(item)
                for item in conn.execute("SELECT posted_at, permalink FROM posts WHERE media_id=?", (row["media_id"],))
            ]
            result["reel_metrics"] = [
                dict(item)
                for item in conn.execute(
                    "SELECT captured_on, reach, views, likes, comments, saved, shares, avg_watch_ms "
                    "FROM post_metrics WHERE media_id=? ORDER BY captured_on DESC LIMIT 1",
                    (row["media_id"],),
                )
            ]
            result["story_insights"] = [
                dict(item)
                for item in conn.execute(
                    "SELECT posted_at, permalink, captured_at, metrics FROM story_insights WHERE media_id=?",
                    (story.get("media_id"),),
                )
            ]
            result["checkpoints"] = [
                dict(item)
                for item in conn.execute(
                    "SELECT media_id, checkpoint, captured_at, reach, views, likes, comments, saved, shares, avg_watch_ms "
                    "FROM post_reports WHERE media_id IN (?,?) ORDER BY captured_at",
                    (row["media_id"], story.get("media_id")),
                )
            ]
            return result
    except sqlite3.Error as exc:
        return {"database": "unavailable", "error": str(exc)}


def published_graph_readback(checkout, publication):
    reel = publication.get("media_id")
    if publication.get("status") != "published" or not isinstance(reel, str) or not reel.isdigit():
        return None
    story = publication["story"]
    story_id = story.get("media_id")
    story_id = story_id if story["state"] == "published" and isinstance(story_id, str) and story_id.isdigit() else ""
    probe = """
import json, os, sys
from pathlib import Path
from instagram_agent.cli import graph_client
from instagram_agent.graph import GraphAPIError, REEL_METRICS
from octopus_energy.cli import load_env

result = {}
try:
    client = graph_client({**load_env(Path(".env")), **os.environ}, timeout=5, retries=0)
    result["reel"] = client.get(sys.argv[1], {"fields": "id,media_product_type,timestamp,permalink,like_count,comments_count"})
    result["reel_metrics"] = client.media_insights(sys.argv[1], REEL_METRICS)
    if sys.argv[2]:
        result["story_metrics"] = client.media_insights(sys.argv[2], "views,reach,replies,shares,total_interactions")
except (GraphAPIError, KeyError, ValueError) as exc:
    result["read_error"] = str(exc) if isinstance(exc, GraphAPIError) else "invalid_graph_configuration"
print(json.dumps(result))
"""
    try:
        check = subprocess.run(
            [
                "sh",
                "-ec",
                '. ./scripts/find-python.sh; PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD" "$PYTHON" - "$@"',
                "readback",
                reel,
                story_id,
            ],
            cwd=str(checkout),
            input=probe,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=25,
        )
        return json.loads(check.stdout) if check.returncode == 0 else {"read_error": "graph_probe_failed"}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"read_error": "graph_probe_unavailable"}


def main():
    checkout = Path(sys.argv[1])
    app = checkout.parent / "command-centre-app"
    interpreters = {}
    candidates = [
        "python3.13",
        "python3.12",
        "python3.11",
        "python3.10",
        "python3",
        *glob.glob("/opt/alt/python*/bin/python3"),
    ]
    for name in candidates:
        executable = shutil.which(name)
        if executable:
            result = inspect_command([executable, "--version"], 10)
            interpreters[name] = result.stdout.strip() if result.returncode == 0 else "unavailable"
    report = {
        "interpreters": interpreters,
        "passenger_config": bool(shutil.which("passenger-config")),
        "cloudlinux_selector": bool(shutil.which("cloudlinux-selector")),
        "passenger_directory": Path("/usr/share/passenger").is_dir(),
        "app_directory_exists": app.is_dir(),
        "entrypoint_exists": (app / "passenger_wsgi.py").is_file(),
        "energy_database_exists": (checkout / "data/octopus_energy.sqlite3").is_file(),
        "passenger_registry": "unavailable",
        "command_centre_registered": None,
        "selector_registry": "unavailable",
        "selector_enabled": None,
        "selector_python312_enabled": None,
        "selector_command_centre_registered": None,
        "app_diagnostics": app_diagnostics(app),
        "ai_usage": ai_usage_summary(checkout / "data/jarvis_ai_usage.sqlite3"),
        "instagram_state": owner_photo_publication(checkout),
    }
    report["instagram_state"]["graph_readback"] = published_graph_readback(checkout, report["instagram_state"])
    uapi = shutil.which("uapi") or (
        "/usr/local/cpanel/bin/uapi" if Path("/usr/local/cpanel/bin/uapi").is_file() else None
    )
    if uapi:
        result = inspect_command([uapi, "--output=json", "PassengerApps", "list_applications"], 30)
        try:
            response = json.loads(result.stdout).get("result", {})
            if response.get("status") == 1:
                data = response.get("data", {})
                # Emit a boolean only: the registry can contain protected environment values.
                report["passenger_registry"] = "accessible"
                report["command_centre_registered"] = cpanel_registration(data)
            else:
                report["passenger_registry"] = "not_accessible_or_feature_disabled"
        except (ValueError, AttributeError):
            report["passenger_registry"] = "unreadable_response"
    selector = shutil.which("cloudlinux-selector")
    if selector:
        result = inspect_command([selector, "get", "--json", "--interpreter", "python", "--domain", "iramkhan.com"], 60)
        try:
            response = json.loads(result.stdout)
            if response.get("result") == "success":
                report["selector_registry"] = "accessible"
                report["selector_enabled"] = response.get("selector_enabled")
                versions = response.get("available_versions", {})
                report["selector_python312_enabled"] = any(
                    version.startswith("3.12") and info.get("status") == "enabled" for version, info in versions.items()
                )

                def registered(node):
                    if isinstance(node, dict):
                        if (
                            node.get("domain") == "iramkhan.com"
                            and str(node.get("app_uri", "")).strip("/") == "command-centre"
                        ):
                            report["selector_app_status"] = (
                                node.get("app_status")
                                if node.get("app_status") in ("started", "stopped")
                                else "unknown"
                            )
                            report["selector_startup_matches"] = node.get("startup_file") == "passenger_wsgi.py"
                            return True
                        return any(registered(value) for key, value in node.items() if key != "env_vars")
                    return isinstance(node, list) and any(registered(value) for value in node)

                report["selector_command_centre_registered"] = registered(response)
            else:
                report["selector_registry"] = "not_accessible_or_feature_disabled"
        except (ValueError, AttributeError):
            report["selector_registry"] = "unreadable_response"
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
