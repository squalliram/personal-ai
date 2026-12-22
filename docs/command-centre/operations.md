# Command Centre operations

## Telegram Ask Jarvis replies

No additional owner setup is needed: when the deployment has `TELEGRAM_BOT_TOKEN`
and `TELEGRAM_CHAT_ID` secrets, it registers the webhook on the cPanel host after
a successful install. Registration outcomes are reported safely in the deployment JSON
(`telegram_webhook` is `registered` or `failed`) without failing deployment.
The webhook secret defaults to a deterministic HMAC-SHA256 of the bot token.
An optional `COMMAND_CENTRE_TELEGRAM_WEBHOOK_SECRET` in the private host environment
overrides it (16–256 letters, digits, underscores or hyphens).
Token rotation changes the derived secret; redeploy to register the new value.
For manual management, load the host's private environment and run:

```sh
export COMMAND_CENTRE_URL=https://iramkhan.com/command-centre/
python3.12 -m command_centre telegram-webhook set
python3.12 -m command_centre telegram-webhook info
```

`set` preserves pending updates and subscribes only to messages, as does automatic registration.
`delete` unregisters the webhook. Webhooks disable Telegram's `getUpdates` polling API;
this repository does not use it.
Only private text messages sent by the configured owner receive read-only Ask Jarvis answers.
Replies share the website's AI providers, context and hourly question limit.
Update IDs are persisted in the audit database before answering: retries cannot send twice,
but a crash or delivery failure may lose a reply; send a new message to try again.
Do not delete this database while the webhook is active. No message text or IDs are audited.

## Run locally

Requires Python 3.10 or newer. On this Mac `python3` is 3.9.6, so the launcher picks a supported interpreter through `scripts/find-python.sh`.

1. Create a passphrase hash (12+ characters) and add the printed line to `.env`:

   ```sh
   python3.12 -m command_centre hash-password
   ```

   The line looks like `COMMAND_CENTRE_PASSWORD_HASH='pbkdf2_sha256$600000$...'`. Keep the single quotes. Only the hash is stored.

2. Point the app at your existing data if it is not in this checkout (paths are optional; relative paths resolve from the repository root):

   ```sh
   COMMAND_CENTRE_ENERGY_DB=/Users/iramkhan/personal-ai/data/octopus_energy.sqlite3
   COMMAND_CENTRE_BRIEFING_DB=/Users/iramkhan/personal-ai/data/daily_briefing.sqlite3
   COMMAND_CENTRE_BRIEFING_REPORTS=/Users/iramkhan/personal-ai/reports/daily
   ```

3. Start it in the foreground and open `http://127.0.0.1:8770/`:

   ```sh
   ./scripts/start-command-centre.sh
   ```

   Stop it with Ctrl-C. It creates no scheduled job, so there is no stop script.

### Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `COMMAND_CENTRE_PASSWORD_HASH` | none (server refuses to start) | PBKDF2 hash from `hash-password` |
| `COMMAND_CENTRE_PERMISSION` | `recommend` | Session ceiling: `read`, `recommend` or `execute` |
| `COMMAND_CENTRE_ENERGY_DB` | `data/octopus_energy.sqlite3` | Opened read-only |
| `COMMAND_CENTRE_ENERGY_STATUS` | `reports/energy/dashboard/status.json` | Refresh status, validated. The Energy view also reads the published `data.json` beside it |
| `COMMAND_CENTRE_ENERGY_REFRESH_DIR` | `data/energy-refresh` | Private (0700) runner directory; **Fetch latest data** only publishes `request.flag` here |
| `COMMAND_CENTRE_BRIEFING_DB` | `data/daily_briefing.sqlite3` | Opened read-only |
| `COMMAND_CENTRE_BRIEFING_REPORTS` | `reports/daily` | Only file names are read |
| `COMMAND_CENTRE_AUDIT_DB` | `data/command_centre.sqlite3` | Audit log (mode 0600) |
| `COMMAND_CENTRE_INSTAGRAM_DB` | `data/instagram.sqlite3` | Read for the Instagram queue; Approve/Reject updates only a draft's status and the examples table |
| `COMMAND_CENTRE_INSTAGRAM_MEDIA` | `data/instagram/drafts` | Generated slide images, served by draft ID |
| `COMMAND_CENTRE_INSPECT_CRONTAB` | `1` | Count marked energy cron entries with `crontab -l` |
| `COMMAND_CENTRE_ALLOWED_HOSTS` | none | Extra Host header values, comma-separated (used when hosted) |
| `COMMAND_CENTRE_SESSIONS_DB` | none (in-memory sessions) | SQLite session store for multi-process hosting (0600) |

For hosting on iramkhan.com see [deployment](deployment.md).

Only `COMMAND_CENTRE_*` lines are read from `.env`; Octopus credentials are ignored.

### What you will see with the current local data

The energy databases in the main checkout use the legacy schema, so Energy shows **Refresh required** and no totals. That is deliberate: the app never migrates data. An approved sync with the current code (`./scripts/start-energy.sh --days 90 --gas-units kwh`) updates the schema; it writes to the database, so run it only when you choose to.

## Remote access

Do not expose the app without TLS. Binding to anything other than loopback requires a certificate:

```sh
./scripts/start-command-centre.sh --host 0.0.0.0 --port 8443 \
  --tls-cert cert.pem --tls-key key.pem --allowed-host my.host.example:8443
```

cPanel hosting is planned for Phase 6 and needs approval.

## Back up your data

Reports and databases under `reports/` and `data/` are deliberately not in Git.
Use the [backup and recovery assurance agent](../backup-assurance.md) to make
verified SQLite snapshots without stopping the apps. The agent keeps the
per-checkout convention under `~/personal-ai-backups`, but does not manage manual
backups or include Mortgage. Use the manual procedure below for Mortgage. A
local backup alone does not protect against a lost disk.

### Manual SQLite backup (legacy fallback)

Use the SQLite backup API rather than copying live database files. **If this
run includes Mortgage, first stop Command Centre and any other writers to its
mortgage and audit databases.** The two files are copied separately and must
not change between the copies.

```sh
(
umask 077
checkout_path=$(pwd -P) || exit 1
checkout_id=$(printf '%s' "$checkout_path" | cksum) || exit 1
checkout_id=${checkout_id%% *}
[ -n "$checkout_id" ] || exit 1
backup_dir="$HOME/personal-ai-backups/$(basename "$checkout_path")-$checkout_id"
mkdir -p -m 700 "$backup_dir" && chmod 700 "$backup_dir" || exit 1
for backup in "$backup_dir"/*.sqlite3; do
  [ ! -e "$backup" ] || chmod 600 "$backup" || exit 1
done
backup_source_path() {
  case "$1" in
    "~"*)
      expanded=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).expanduser())' "$1") || return 1
      set -- "$expanded" ;;
  esac
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$checkout_path" "$1" ;;
  esac
}
mortgage_override=${MORTGAGE_DB_FOR_BACKUP:-${COMMAND_CENTRE_MORTGAGE_DB:-}}
audit_override=${AUDIT_DB_FOR_BACKUP:-${COMMAND_CENTRE_AUDIT_DB:-}}
if [ -n "${COMMAND_CENTRE_CHECKOUT:-}" ]; then
  if [ "${BACKUP_WITHOUT_MORTGAGE:-}" = 1 ]; then
    [ -n "$audit_override" ] || { printf 'Hosted non-Mortgage backups require an explicit audit path.\n' >&2; exit 1; }
  elif [ -z "$mortgage_override" ] || [ -z "$audit_override" ]; then
    printf 'Hosted backups require explicit mortgage and audit paths.\n' >&2
    exit 1
  fi
fi
mortgage_db=
if [ "${BACKUP_WITHOUT_MORTGAGE:-}" != 1 ]; then
  mortgage_db=$(backup_source_path "${mortgage_override:-data/mortgage.sqlite3}") || exit 1
  if [ ! -f "$mortgage_db" ]; then
    printf 'The selected mortgage database does not exist.\n' >&2
    exit 1
  fi
fi
audit_db=$(backup_source_path "${audit_override:-data/command_centre.sqlite3}") || exit 1
if [ ! -f "$audit_db" ] && { [ -n "$audit_override" ] || [ -n "$mortgage_db" ]; }; then
  printf 'The selected audit database does not exist.\n' >&2
  exit 1
fi
career_override=${CAREER_DB_FOR_BACKUP:-${COMMAND_CENTRE_CAREER_DB:-}}
case "$audit_db" in
  "$checkout_path"/*) career_default="$HOME/.local/share/personal-ai/career.sqlite3" ;;
  *) career_default="${audit_db%/*}/career.sqlite3" ;;
esac
career_db=$(backup_source_path "${career_override:-$career_default}") || exit 1
if [ -f "$career_db" ]; then
  (cd "$backup_dir" && sqlite3 -readonly "$career_db" ".backup career.sqlite3") || exit 1
elif [ -n "$career_override" ]; then
  printf 'The selected Career database does not exist.\n' >&2
  exit 1
fi
pair_stage=
if [ -n "$mortgage_db" ]; then
  pair_stage=$(mktemp -d "$backup_dir/.mortgage-pair.XXXXXXXX") || exit 1
  (cd "$pair_stage" &&
    sqlite3 -readonly "$audit_db" ".backup command_centre.sqlite3" &&
    sqlite3 -readonly "$mortgage_db" ".backup mortgage.sqlite3") || exit 1
elif [ -f "$audit_db" ]; then
  (cd "$backup_dir" && sqlite3 -readonly "$audit_db" ".backup command_centre.sqlite3") || exit 1
fi
for db in daily_briefing octopus_energy octopus_energy_live; do
  if [ -f "data/$db.sqlite3" ]; then
    source_db="$checkout_path/data/$db.sqlite3"
    (cd "$backup_dir" && sqlite3 "$source_db" ".backup $db.sqlite3") || exit 1
  fi
done
if [ -n "$pair_stage" ]; then
  pair_name=${pair_stage##*/}
  pair_dir="$backup_dir/${pair_name#.}"
  [ ! -e "$pair_dir" ] || exit 1
  mv "$pair_stage" "$pair_dir" || exit 1
  printf '%s\n' "$pair_dir"
fi
)
```

Run the fallback from each checkout that holds data you need. It does not
automatically verify its copies or retain history. Before transferring the
backup, run `sqlite3 -readonly /path/to/copied.sqlite3 'PRAGMA integrity_check;'`
for each database being transferred, including both files in the printed
`mortgage-pair.*` directory if this run included Mortgage and `career.sqlite3` if Career has been initialized. For a custom Career source, supply `CAREER_DB_FOR_BACKUP` or `COMMAND_CENTRE_CAREER_DB`; ensure the resulting backup contains `career.sqlite3`. Require
exactly `ok` from each check; if any check fails, do not replace an existing
off-machine copy with that backup.

Use approved encrypted storage to copy the checked files off-machine,
preserving private permissions, before a later run replaces the local files.
Keep a Mortgage pair together in its named directory.
On another machine, fetch the copies into a private scratch directory and
repeat the integrity checks against the fetched files. Confirm the expected
tables and records are present there. The manual files have no agent manifest
and cannot be checked with the agent's `verify` or `restore-drill` commands.

Restore only in an approved recovery window. Stop the relevant apps and other
database readers and writers, set aside the current database and its sidecars,
then install the checked standalone copy at the configured database path with
the correct private ownership and permissions. Never reuse the old WAL or SHM
files with the restored copy. Smoke-test read-only before resuming writes.
If you restored the Command Centre audit database, keep the Telegram webhook
disabled while reconciling update IDs. For the same bot, compare the
`telegram_updates.update_id` values in the preserved pre-restore audit database
and the checked recovery copy. In the approved restore window, merge the IDs
missing from the recovery copy before putting it into service. If the
pre-restore database is unavailable or unreadable, the webhook CLI can report
the pending update count but cannot identify which updates were already
handled. Re-enabling the webhook preserves pending updates, so leave it
disabled until the owner decides whether to accept possible duplicate replies.
See the
[recovery precautions](../backup-assurance.md#restore-and-off-machine-verification).

The local defaults are `data/mortgage.sqlite3` and `data/command_centre.sqlite3`. The command honors exported `COMMAND_CENTRE_MORTGAGE_DB` and `COMMAND_CENTRE_AUDIT_DB`; for overrides only in `.env`, set `MORTGAGE_DB_FOR_BACKUP` and `AUDIT_DB_FOR_BACKUP` explicitly. On an approved hosted installation, run from the stable checkout (not the active release directory) and set both backup overrides to the absolute live paths. The standard hosted mortgage database is beside the persistent audit database.

For a checkout without Mortgage data, including before the first Mortgage write, set `BACKUP_WITHOUT_MORTGAGE=1` for that run to copy the audit database and existing Briefing and Energy databases without looking for a Mortgage database. On a hosted installation, still set `AUDIT_DB_FOR_BACKUP` to the live audit database. Unset the flag for paired backups, which fail if the default or explicitly selected Mortgage database is missing.

Use a private destination; the copy contains financial records. Stop all writers before restoring to the original configured paths. For a Mortgage rollback, restore only `mortgage.sqlite3` and leave the healthy audit database untouched. This preserves newer audit history and Telegram's processed-update state. Audit entries for mortgage writes after the backup will not match receipts in the restored store.

For either kind of Mortgage restore, pause automatic retries and discard queued pre-restore Mortgage requests before allowing clients to write again. A backup may predate a committed write and its idempotency key. Replaying that request can create a duplicate or make an outdated correction current, even if the target profile survived. Refresh readiness, compare the restored history with the source records, and use any surviving audit receipts to identify writes that were rolled back. Submit only changes still needed as new requests with fresh keys; do not reuse keys from the discarded requests.

If both databases were lost or damaged, recover both files from the **same `mortgage-pair.*` directory** printed by a successful run. Never pair a mortgage copy with the standalone audit backup or use a hidden `.mortgage-pair.*` staging directory. Recovering the audit file also rewinds unrelated Command Centre audit history and Telegram's processed-update state. If the Telegram webhook is enabled, keep it out of service until the operator has checked the risk of pending retries: an already processed update missing from the recovered state can be processed again.

## Verification

```sh
python3.12 -m unittest discover -s tests -v      # full suite, including command centre tests
ruff check . && ruff format --check .
```

## Rollback

To roll back the code, stop the foreground process and revert the commit. Keep the audit database while retaining Mortgage records; deleting it removes those records' audit events. If rolling back data as well, follow the Mortgage restore procedure above. Remove the `COMMAND_CENTRE_*` lines from `.env` only if no remaining Command Centre installation needs them.
