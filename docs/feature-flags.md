# Feature flags with Atlas

Ship new features behind a disabled Atlas flag. Personal AI runs the
[Atlas SDK](https://github.com/squalliram/project-atlas/blob/6bbbe25941fc97cbd4789481a1549d0e7a2ffc16/atlas_sdk.py)
from PR #3, vendored in `command_centre/_atlas_sdk.py` with Ruff formatting; no extra wheel is needed.
The Atlas web sandbox is not the SDK API.

## Configuration

Leave Atlas unconfigured until the API is available. Set these variables in the **server process environment**
(for hosted Command Centre, the Passenger app environment, not the generated `command-centre.env`):

| Variable | Value |
| --- | --- |
| `ATLAS_BASE_URL` | Atlas API base URL. HTTPS; HTTP is for numeric loopback development only. |
| `ATLAS_SDK_TOKEN` | Environment-scoped Atlas SDK credential from your secret store, not the admin token. |
| `ATLAS_ENVIRONMENT` | `production` (default), `staging` or `development`. |
| `ATLAS_ROLLOUT_ID` | Optional stable, deployment-local random UUID (generate once per installation). Otherwise evaluations without an explicit subject share the anonymous bucket. |
| `ATLAS_COLLECT_COUNTS` | Set to `1` to opt in to aggregate experiment counts; otherwise no counts are submitted. |

Without both the URL and token there is no Atlas network traffic. Command Centre starts a background poller
per worker on first flag evaluation. It fetches rules and flushes pending counts every 30 seconds, independently
of request handling. A flag stays off until the first successful fetch and goes off after a failed refresh or
when the cached ruleset expires (60 seconds). Unknown flags, disabled flags and non-boolean values do not enable
features. Restart the app after changing its environment.

## Add a feature or experiment

1. Use a static flag key and keep the existing behavior as the off path. Evaluate in the backend after normal
   authentication and authorization; a flag must never replace either.
2. Create the disabled flag in Atlas. In development or staging, configure boolean `off` and `on` variants and
   verify both paths. When ready, enable it in the desired environment and set local targeting rules or an
   allocation, such as 5% on and 95% off. Increase the on allocation as you gain confidence.
3. Pass only an opaque rollout UUID (if needed) and explicitly chosen non-PII attributes. Never use names, email
   addresses, cookies, raw request objects, or app content. Do not put PII in Atlas flag or variant keys, names,
   or rules. Subjects and attributes are used only in memory; the SDK sends only the authenticated ruleset
   request and, if enabled, counters keyed by flag, variant and ruleset revision. Atlas still sees the server's
   connection IP; aggregate counts are not anonymous-user or unique-user statistics.
4. For an experiment, call `flags.record_exposure(decision)` when serving either variant and
   `flags.record_conversion(decision)` when its intended outcome occurs. Use the **same decision** for both.
   Attribute outcomes and deduplicate locally if needed. Counts are in memory; restarts and failed submissions
   can lose counts. Atlas reports conversions per exposure for the current revision; changing the configuration
   starts a new revision.

The reference flag is `overview-always-on-weekly-estimate` in Command Centre. Off preserves the existing
energy suggestion. On adds an estimate of the weekly always-on electricity load. Target the
`surface = command-centre` attribute, or allocate by rollout ID. It counts exposures only when the overview
includes the suggestion; it does not track clicks or record a demo conversion.
