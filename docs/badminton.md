# Badminton training and performance

Log completed badminton sessions on your own machine and review weekly workload and drill progress. Only
sessions you explicitly record count toward the report. Nothing is inferred from a calendar.

## Log a session

From the repository root (Python 3.10+):

```python
from datetime import date, datetime

from badminton.models import LONDON, Measurement, Session
from badminton.reports import build_report, render_markdown
from badminton.sessions import list_sessions, log_session

today = datetime.now(LONDON).date()
record = log_session(
    Session(
        session_date=today.isoformat(),
        session_type="individual_practice",
        duration_minutes=45,
        rpe=6,
        focus_areas=("short_serve", "footwork"),
        measurements=(Measurement("serve_accuracy", "short_serve_20", 75, "percent"),),
    )
)
records = list_sessions(date.min, today)
print(render_markdown(build_report(records, today, goal="serve_accuracy")))
```

Session types: `coaching`, `club`, `match`, `individual_practice`. A session requires a London date
(`YYYY-MM-DD`), type, duration (1–1,440 minutes) and RPE (1–10). Optional fields include fatigue and
soreness (1–10 each), notes (up to 2,000 characters), and up to 12 distinct focus labels. Focus and drill
labels are lowercase identifiers (letters/digits separated by hyphens or underscores, up to 48 characters).
An optional `started_at` timestamp must fall on the supplied London date. Timestamps use ISO 8601 with
seconds and an explicit offset (e.g. `2026-06-15T19:00:00+01:00`). The logger rejects future dates and times.

You can record zero to 40 attempts per session, including repeats of the same drill. Each attempt has a
`metric`, `drill` identifier, `value`, `unit`, and optional `measured_at` timestamp. When a timestamp is
omitted, the session date still locates the observation; no exact measurement time is inferred.

| Metric | Units and comparison |
| --- | --- |
| `smash_accuracy` | `percent` (0–100, higher is better) |
| `defensive_return_success` | `percent` (0–100, higher is better) |
| `serve_accuracy` | `percent` (0–100, higher is better) |
| `footwork_drill_time` | `seconds` (positive, lower is better for a fixed course) |
| `endurance_drill_result` | `seconds`, `reps` (whole number), or `metres` (nonnegative, higher is better for a fixed protocol) |

Use the same drill identifier only for the same test setup (including target, distance, time cap or attempt
count as applicable). For percentages, enter the percentage rather than a fraction, e.g. `75` for 15 of 20.
Change the identifier if the test setup changes. For endurance seconds, log sustained time rather than
the time to finish a fixed course.

## Command Centre API

Use the normal [Command Centre local setup](command-centre/operations.md) and sign in. There is no new UI or
authentication mechanism.

- `GET /api/v1/badminton` requires `READ`. It returns `measured_facts`, a separate `recommendation`
  with measured evidence (session IDs, drill, unit and values) when available, and source health.
  Optional query parameter `goal` is one of the metric identifiers above. The endpoint never initializes
  the database and returns an empty report with source health if it is missing or unreadable.
- `POST /api/v1/badminton/sessions` requires `RECOMMEND`, a same-origin request, the signed-in session
  cookie, and the `X-CSRF-Token` header. Send `Content-Type: application/json`, for example:

  ```json
  {
    "session_date": "2026-06-15",
    "session_type": "club",
    "duration_minutes": 60,
    "rpe": 5,
    "focus_areas": ["short_serve"],
    "measurements": [
      {"metric": "serve_accuracy", "drill": "short_serve_20", "value": 75, "unit": "percent"}
    ]
  }
  ```

  The response is `201` with the ID and recording timestamp, `400` for invalid session fields,
  `409` for a duplicate, or `503` if storage is unavailable.

## Storage and privacy

- `COMMAND_CENTRE_BADMINTON_DB` overrides the Command Centre database path. If unset, the path is
  `audit_db.parent / "badminton.sqlite3"`: `data/badminton.sqlite3` with the local defaults, or
  the persistent host data directory outside versioned releases when `COMMAND_CENTRE_AUDIT_DB` points there.
  Hosted Command Centre does not require a separate badminton enablement flag. An authorized POST to the hosted
  API stores the session on the host, not on your device; local records are not copied automatically. Authenticated
  `READ` sessions can see recent training details, including fatigue and soreness ratings, but not notes.
  If you want training data to remain on your device, use the local API or Python functions. Restrict access to
  the hosted database and its backups if you use the hosted API.
- The Python log/query functions default to `data/badminton.sqlite3` and accept `path=Path(...)`.
  The writer creates the file with owner-only access (`0600`) and rejects symlinked database files.
- `sessions` stores the completed session, London date, optional UTC start timestamp, UTC recording timestamp,
  duration, RPE, JSON focus labels, optional notes and optional ratings. A unique fingerprint of the validated
  submission prevents exact replays, even if labels or attempts are reordered or offsets differ for the same
  instant. To distinguish otherwise identical same-day sessions, provide distinct start timestamps.
- `measurements` stores one row per attempt with its parent session ID, drill, metric, value, unit and
  optional UTC measurement timestamp. The session and its attempts are inserted in one transaction. Existing
  records are not overwritten; there is no edit/delete API in this MVP.
- The database and SQLite sidecars are Git-ignored by default. Keep notes, any database backups and any
  exported reports out of Git. Notes are untrusted plain text and are omitted from summaries, Markdown
  reports, recommendations and the audit log. The audit log records outcomes, not session IDs or session data.
- Before restoring a SQLite backup, stop every writer using that database: the hosted Command Centre,
  any local Command Centre API instance, and any local Python logging command or script. Wait for in-flight
  writes to finish before replacing the database. Resume logging only after the restore is complete; otherwise
  a session acknowledged just before replacement can be lost.
- Recommendations are rule-based and local. The module does not call an external AI or transmit training
  data, make external writes, integrate wearables, or start a scheduler.

## Reading the numbers

Weeks start on Monday in Europe/London. The report shows the current week to date and the previous
complete week. Training load sums `duration in minutes × RPE`; it is a relative workload score, not a
calorie estimate or a medical measure. Each focus label counts once per session; a session can count in
multiple focus categories. The frequency panel covers the last seven London dates including today. Days
without a log are possible rest days, **not** proof of rest.
The last recorded session date and days since it are shown even if the session falls outside the
trend window. With no recorded session on or before the report date, both values are unavailable.

Trends use the last 28 London dates, including today. For the same drill, metric and unit, they compare the
mean of attempts on the first and last recorded dates (at least two distinct dates). Changes are descriptive
and depend on consistent measurements; they are not statistical conclusions. The optional goal limits
recommendations to the selected metric. When comparable data exists, one suggestion asks to repeat a measured
drill for another comparable result; otherwise the report explains that evidence is insufficient. The module
does not diagnose injury or give medical advice. It has no calendar integration; any future calendar input
must be suggestion-only.
