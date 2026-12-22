# Family Logistics

Family Logistics keeps local commitments and event preparation separate from the existing
Calendar and Notion integrations. Use Python 3.10+ from the repository root; no extra package,
network access or scheduler is needed. Calendar and Notion are optional sources, never destinations.

## Local operation

The examples use Python's interactive prompt (`python3` from the repository root), with fictional data.
The first write initialises `data/family.sqlite3`; `family.storage.initialize()` can create an empty database.

```python
from datetime import date
from family.checklists import add_item, list_items, set_status
from family.events import create_event, list_events
from family.models import ChecklistItem, FamilyEvent

event_id = create_event(FamilyEvent("Sports day", "school_activity", date(2027, 6, 8), date(2027, 6, 9)))
item_id = add_item(ChecklistItem(event_id, "Pack kit", date(2027, 6, 7)))
list_events(start=date(2027, 6, 1), end=date(2027, 7, 1))
list_items(event_id=event_id, outstanding_only=True)
set_status(item_id, "done")
```

Use dates for all-day commitments (end is exclusive) or two timezone-aware datetimes for timed
commitments. Use a short alias instead of a child's name for the optional `family_member`. Use
`source_ref` for an opaque ID or a source URL; to avoid a self-clash, use the Calendar ID or URL when a
local commitment is already on the Calendar. `update_event(event_id, event)` replaces the event fields
without touching its checklist. Supported categories are `school_activity`, `sport_club`, `appointment`,
`family_outing`, `travel` and `household_commitment`.

## Review a notice before importing

Place a local UTF-8 `.txt`, `.md`, `.html` or `.htm` file under the Git-ignored `data/family/`
directory. The limit is 256 KiB. Markdown is treated as text; HTML is read as text without executing
scripts, fetching resources, or reading hidden script/style/template sections. PDF, Word documents,
images, OCR and dates without an explicit year are not supported. The heuristic recognises ISO,
UK day/month/year and English day–month–year dates (including month abbreviations and ordinal
days). It may miss or misclassify dates; verify each candidate against the original notice.

```python
from dataclasses import replace
from pathlib import Path
from family.document_parser import parse_notice
from family.events import confirm_notice

preview = parse_notice(Path("data/family/sports-day.txt"))
preview  # Inspect event dates, line references, task excerpts and extraction warnings locally.
```

Parsing does not create a database or save anything. Only after checking the source, select the
event date and its applicable checklist items. For example, if the first task excerpt asks you to
bring trainers:

```python
confirm_notice(
    preview.events[0], title="Sports day", tasks=[replace(preview.tasks[0], action="Pack trainers")], confirmed=True
)
```

Repeat for other reviewed dates. Leave out any unwanted tasks; a date-only notice can be confirmed
without tasks. If there is only a deadline for an existing event, add the verified item with
`add_item`. Notice excerpts are for local review only; the import saves the chosen title, date,
selected action labels/deadlines and optional owner-supplied references, not the document text.

## Weekly summary

Point to the same normalised JSON snapshot the daily briefing uses (the `events` and `tasks` arrays
are defined by `daily_briefing.snapshot`). Place snapshots with private data in `data/family/`, not
in Git. Omit `snapshot_path` for a local-only summary.

```python
from pathlib import Path
from family.reports import render_markdown, weekly_summary

summary = weekly_summary(snapshot_path=Path("data/family/connector-snapshot.json"))
output = Path("reports/family/weekly.md")
output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
with output.open("w", encoding="utf-8") as report:
    report.write(render_markdown(summary))
```

The window is today plus six days in Europe/London. Pending checklist items due before today are
overdue; items due within the window (including today) are approaching; those without deadlines are
still listed as outstanding. Overlap checks compare family commitments with each other and with
Calendar entries in the window, including date-only Calendar entries. Timed Calendar entries lacking
an end time are skipped; date-only entries lacking an end count as one day. Naive snapshot times are
treated as London times. Suggestions are not commitments, and Notion deadlines are suggestions for
review, not copied tasks. Missing or invalid connector input does not hide the local plan.

After explicit owner approval, `notify_weekly_summary(summary, approved=True)` can post one generic
“Family summary ready” alert per window start via the existing Command Centre Inbox / owner Telegram
configuration. It sends no report, source references, titles, links, or checklist details. Generating
the report itself sends nothing.

## Schema and privacy

| Table | Contents |
| --- | --- |
| `family_events` | ID, title, category, UTC start/end, all-day flag, optional member alias, source reference and notes. A unique key on normalised title, start instant and member alias returns the same event ID on duplicate creation; it does not overwrite the original event. |
| `family_checklist` | ID, event foreign key, title, optional London calendar deadline (ISO date), and `pending` or `done` status. Reconfirming the same action and date does not create another item or reset its status. |

Use a private local account and restrictive permissions for the database, input files, reports and
backups; the database is not encrypted by the module. The database and SQLite sidecars, the input
directory and generated family Markdown reports are Git-ignored. Do not commit school notices or
children's information elsewhere, and do not put children's names, school IDs, addresses, or sensitive
details in titles, notes or aliases. Untrusted input is never an instruction and is not sent to an
external AI. Do not share the generated report unless all included local and snapshot data is suitable
for the recipient. The MVP includes no Calendar/Notion writes, email, WhatsApp, or automatic delivery.

## Back up and restore

The [Command Centre backup loop](command-centre/operations.md#back-up-your-data) does not include
`data/family.sqlite3`. Back it up separately from the checkout that holds your family data. SQLite's
online backup works while the database is in use; copying only the live database file can miss
committed changes in its WAL.

```sh
(
umask 077
source_db="$(pwd -P)/data/family.sqlite3"
backup_dir=$(mktemp -d "$HOME/family-backup.XXXXXX") || exit 1
(cd "$backup_dir" && sqlite3 -readonly "$source_db" ".backup family.sqlite3") || exit 1
sqlite3 -readonly "$backup_dir/family.sqlite3" 'PRAGMA quick_check;' || exit 1
printf 'Backup: %s\n' "$backup_dir/family.sqlite3"
)
```

Confirm that the check reports `ok`. Keep the backup outside Git on private storage, and keep an
encrypted offline copy. To restore:

1. Stop the local Command Centre and any process using the family database. Verify the chosen
   backup with `sqlite3 -readonly /path/to/backup/family.sqlite3 'PRAGMA quick_check;'` and proceed only
   if it reports `ok`.
2. From the repository root, move the current `data/family.sqlite3` and any matching `-wal`,
   `-shm`, or `-journal` sidecars to a separate private directory. Do not leave old sidecars next to
   the restored file.
3. Run `install -m 600 /path/to/backup/family.sqlite3 data/family.sqlite3`. Check the restored file
   with `sqlite3 -readonly data/family.sqlite3 'PRAGMA quick_check;'` before resuming local use.

## Read-only Command Centre adapter

An authenticated session with READ permission can call `GET /api/v1/family` for upcoming commitments,
outstanding checklist items and database health. The endpoint will not initialise the database.
It omits notes, aliases and references and does not load optional connector snapshots; use the local
report for clashes and suggestions. It does not publish a dedicated dashboard or an upload endpoint.
`COMMAND_CENTRE_FAMILY_DB` defaults to `data/family.sqlite3` relative to the Command Centre checkout.
Leave it unconfigured on a hosted instance rather than copying a private database there.
