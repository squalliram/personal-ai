# Backup and recovery assurance

The agent runs on demand with Python 3.10+ on a Unix host. It uses only the
standard library; it does not contact any remote service, load `.env`, change
cron, or add to the Phase 5 scheduler.

## Run from a checkout that holds data

```sh
python3.12 -m backup_assurance run --keep 7
python3.12 -m backup_assurance status
python3.12 -m backup_assurance verify
python3.12 -m backup_assurance restore-drill
```

Global options go before the command. `--source-root` points at a checkout other
than the current directory. The default destination is
`~/personal-ai-backups/<checkout-name>-<path-hash>/`, separate for each source.
For example, use `--backup-root /home/me/private-backups/personal-ai` to specify a
different private destination. Do not share an explicit destination between
different source checkouts or source configurations. Destinations must be
outside the source roots, owned by the invoking user, and private (directories
`0700`, files `0600`). Use a filesystem with directory locks, atomic rename and
directory fsync. Local durability still depends on whether that storage
honors fsync across power loss. The agent rejects symlinks in the paths it uses.
Use the real path (for example, `pwd -P`) if an ancestor is a symlink.

Snapshots use UTC IDs such as `20261212T153405.123456Z`. If the clock moves
behind the latest published ID, correct it and retry; the agent refuses to
publish an out-of-order snapshot. `run` stages the backup,
checks that it can restore the files to a disposable directory, and only then
publishes the snapshot. A snapshot contains the database and report paths
listed below, `manifest.json` (SHA-256 for every payload file and the generated
`backup-report.md`), and the Markdown report. A run with no allowlisted
databases fails; absent databases on an otherwise successful run are reported
in both JSON and Markdown. Copied dashboard reports must parse as JSON objects.
If a present file cannot be read, copied or verified, the run fails instead of
silently skipping it.

`status` is a read-only JSON interface, also available as
`backup_assurance.service.status(backup_root)`. It reports the
latest snapshot's ID, verification state, database coverage and report count.
It rechecks hashes and SQLite, so call it outside request latency-sensitive
paths for large backups. It does not fall back to an older snapshot if the
latest fails. The default selection ignores timestamped entries that are not
real directories or have no manifest; a snapshot whose manifest was deleted
must be inspected by its explicit ID. A present but invalid manifest still
fails verification. `verify` and `restore-drill` accept a specific snapshot ID
after the command; otherwise they use the latest. A verification failure exits
nonzero. A missing destination is `no-backup` for `status`.

Command Centre's Settings tab displays the latest published snapshot's manifest
via the authenticated `GET /api/v1/backup-assurance` route. This read does not
hold the backup destination lock, open the payload files or verify current
file integrity. Use CLI `status` or `verify` to recheck integrity.
Local Command Centre uses the default
destination for its checkout unless you set `COMMAND_CENTRE_BACKUP_ROOT` to the
private destination used by the agent. The hosted deploy uses the agent's
default destination for the stable data checkout and hosted app root,
independent of the versioned release directory. The managed deploy regenerates
its configuration; for a custom hosted `--backup-root`, check that destination
with the CLI rather than the Settings tab.
The tab does not run backups or restore drills and does not verify off-machine
recovery.

## Allowlisted sources

| Source path | Data and journal convention |
| --- | --- |
| `data/command_centre.sqlite3` | Command Centre audit log, normal SQLite journal defaults; includes any Telegram update-deduplication table present. |
| `data/career.sqlite3` | Private Career briefings, pipeline and history, shelf, proposals and portfolio progress. |
| `data/daily_briefing.sqlite3` | Briefing execution history, normal SQLite journal defaults. |
| `data/octopus_energy.sqlite3` | Meter, tariff, consumption, cost and sync history; the writer enables WAL. |
| `data/octopus_energy_live.sqlite3` | Optional legacy alternate named in the Command Centre operations/architecture; validated against the same energy schema floor if present. |
| `data/instagram.sqlite3` | Instagram account and publishing/draft state; the writer enables WAL. |
| `reports/daily/YYYY-MM-DD.md` | Generated daily briefings. |
| `reports/energy/YYYY-MM-DD.md`, `reports/energy/monthly-cost-analysis.md` | Generated energy analyses. |
| `reports/energy/dashboard/data.json`, `reports/energy/dashboard/status.json` | Dashboard data and refresh status, not the HTML or executable PHP. |

The hosted Command Centre deployment places the audit DB at `data/audit.sqlite3`
under its separate app root. On that installation, an authorized operator can
specify `--hosted-app-root /absolute/path/to/command-centre-app` and point
`--source-root` at the data-holding checkout. The hosted audit substitutes for
the local audit source and still appears as `data/command_centre.sqlite3` in the
snapshot. Career is read from that same app root's `data/career.sqlite3`. Local jobs must explicitly opt in with `--career-db "$HOME/.local/share/personal-ai/career.sqlite3"`, or pass the effective private file if Command Centre uses a custom path. This selects only the input, not the backup destination. Career is reported as missing when no source is selected or the source is absent or uninitialized. Snapshots containing Career use manifest version 2; if rolling back Command Centre, keep a Career-aware Backup Assurance CLI to verify and restore those snapshots. Other snapshots still use version 1.

There is no recursive collection of arbitrary files. The agent excludes
`.env`, credentials, tokens and configuration files, all SQLite sidecars,
session and passkey databases, notification/AI usage databases, connector
snapshots, Instagram media, and everything else not listed above. SQLite's
online API incorporates committed WAL data without copying WAL/SHM files.
SQLite can require permissions to use or create its WAL coordination files
in the live directory; the agent does not change those permissions. The
manifest protects against accidental corruption, not someone able to rewrite
both a snapshot and its manifest.

Backups are **private plaintext**: the included databases and reports can contain
personal names, schedules, account numbers, activity, and content. Instagram's
token-state table stores refresh metadata, including a fingerprint, not the
bearer token. The agent does not scan or redact arbitrary text or SQLite data;
do not store secrets in the allowlisted sources. Use encrypted storage and
transport for off-machine copies; never commit these files to Git or attach
them to public CI.

## Retention and limits

`run --keep N` defaults to seven (minimum one). Pruning starts only after a
newer snapshot passed the drill and was published. Older snapshots are
re-verified before counting toward the target; snapshots that fail verification
are left in place and do not count. Verified snapshots beyond the target are
preserved if their database coverage isn't included in the new snapshot.
Dated reports are retained with their snapshot, not archived indefinitely.
Within one backup destination, retention counts Career snapshots separately per source database path. A snapshot with Career data but no recorded source identity is not pruned automatically. Retention does not manage off-machine copies or old manual backups. If pruning
fails after publication, `run` still prints the verified backup ID and includes
a `retention_error` in its JSON, then exits nonzero.
If the snapshot rename succeeds but the destination sync fails, `run` instead
reports the visible, verified ID with a `publication_error`, exits nonzero, and
does not prune. That ID is visible but its durability is unconfirmed.

`run` and `restore-drill` take an exclusive destination lock; read-only
operations use a shared lock. A hard interruption may leave private hidden
`.incomplete-*` or `.restore-drill-*` directories. Retention removes a snapshot
from the published namespace before deleting it, so a failed or interrupted
deletion may also leave a hidden `.retired-*` directory. These directories are
ignored and can be removed by the operator after ensuring no run or drill is
active. Size storage for the retained backups plus staging and a full scratch copy. Each SQLite
database is consistent independently; the databases and reports are not one
application-level transaction. Schema checks validate expected tables and core
columns, not application behavior, every migration or semantic correctness.

## Restore and off-machine verification

1. **Copy off-machine.** Coordinate with anyone who runs the agent: finish
   the copy before another `run` against the same backup root can prune the
   selected ID. External copy tools do not hold the agent's destination lock.
   Use your approved encrypted mechanism to copy the entire published ID
   directory (preserving its name and private modes) to independently
   recoverable storage. Maintain independent retention there.
2. **Test what you copied.** On another machine, fetch/decrypt that copy into
   a private parent directory and run
   `python3.12 -m backup_assurance --backup-root /private/fetched restore-drill ID`.
   This tests the fetched bytes, not the original local backup. Record the
   destination, snapshot ID and result separately. The CLI always reports
   `local-only` and `off_machine_verified: false`; it cannot establish physical
   independence or attest to an off-machine verification. Do not claim
   recovery protection until the independent copy has passed this test.
3. **Recover only with approval.** Choose and verify the intended snapshot
   before manually restoring anything. Inspect copies in a separate workspace
   first, with any scheduler, Telegram webhook and Instagram publisher
   disabled. Coordinate an approved restore window: stop the relevant writers
   and readers, preserve the current database and its sidecars separately, and
   install the verified standalone database at the configured path with the
   correct private ownership/mode. Never pair a restored DB with old WAL/SHM
   files. Restore selected reports to their configured paths if needed.
   Smoke-test read-only before re-enabling writes; reconcile Instagram
   publishing and Telegram deduplication against external state before
   reactivating them. The tool never replaces live files.
