# Command Centre hosting on iramkhan.com

## Telegram webhook configuration

The existing workflow's `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` secrets are sufficient:
after successful installation, the cPanel host automatically registers the deployed URL.
It subscribes only to messages and preserves pending updates on redeploy. Registration
failure records `telegram_webhook: failed` in the deployment JSON result but does not
roll back or fail deployment; success records `telegram_webhook: registered`.
The webhook secret is derived deterministically from the bot token unless an explicit
`COMMAND_CENTRE_TELEGRAM_WEBHOOK_SECRET` is provided through deployment configuration.
No new GitHub secret is required. See operations.md for manual management and overrides.
Never put secrets in command arguments.

## Approved production change plan

Deploy Phase 1 at `https://iramkhan.com/command-centre/`, using the existing
`CPANEL_*` SSH settings and the approved local passphrase hash in GitHub's
`COMMAND_CENTRE_PASSWORD_HASH` encrypted secret. Phase 2 remains parked.

Read-only SSH inspection confirmed:

- CloudLinux Python Selector is enabled for `iramkhan.com`.
- Python 3.12 is enabled (`/opt/alt/python312/bin/python3`, version 3.12.16).
- `/command-centre` was initially unregistered. The first deployment registered
  it, but stopped it after the public health check failed.
- The live energy database exists.
- The web server is LiteSpeed. Its generated mapping omitted explicit WSGI type
  and startup-file directives; the installer completes only this mount's mapping.
- Inspection found the public mount directory had mode 0700 because the selector
  inherited the private installer umask. LiteSpeed could not traverse it.

These are capability checks, not evidence of deployment. A release is live only
after the deployment workflow completes its public and authenticated checks.

## Scope

Register only the Python application at `iramkhan.com/command-centre`, with
startup file `passenger_wsgi.py` and entry point `application`. The private
application directory is `command-centre-app` beside `CPANEL_APP_PATH`, outside
`public_html`. CloudLinux manages the app's Passenger mapping and Python
virtual environment. No packages need installing.
The installer adds `PassengerAppType wsgi` and
`PassengerStartupFile passenger_wsgi.py` to `public_html/command-centre/.htaccess`
only when missing, after verifying the app root and mount URI. Existing content
is preserved. The domain-root `.htaccess` is not changed.
The credential-free public mount uses mode 0755 and its mapping mode 0644.
Selector subprocesses use umask 022. The app root and `tmp` use execute-only
traversal for non-owners (0711), allowing LiteSpeed to stat its restart marker
without listing the directories. Data and release directories remain 0700;
credentials and databases remain owner-only.
The mount-only mapping redirects ordinary HTTP to the fixed `iramkhan.com` host.
LiteSpeed's `%{HTTPS}` flag can include forwarded request headers, so this rule
is not the security boundary. Live verification also rejected the listener-port
approach: this host's adapter did not distinguish a forged-header HTTP request.
The hosted wrapper instead requires both `SSL_PROTOCOL` and `SSL_CIPHER`,
which LiteSpeed supplies from its TLS connection, not forwarded request headers.
Missing either fails closed by redirecting. Client headers use the `HTTP_`
namespace and do not satisfy this check. Health responses expose only a TLS
presence bit and a bounded port label for safe transport diagnostics.
No proxy trust is added.

The installer does **not** check out, merge, reset, or edit the shared energy
checkout. It does not change energy tables, refresh jobs, cron, the protected
energy dashboard, or domain-wide HTTPS settings. The existing energy deployment
workflow still runs independently under its normal triggers.

```
LiteSpeed TLS → /command-centre/ → CloudLinux WSGI app (Python 3.12)
  command-centre-app/
    passenger_wsgi.py
    command-centre.env          private atomic configuration, mode 0600
    releases/<tested SHA>/     separate versioned code
    data/audit.sqlite3         operational metadata only
    data/sessions.sqlite3      hashed session tokens + shared rate counters
    tmp/restart.txt

  Existing checkout:
    data/octopus_energy.sqlite3          read-only source
    reports/energy/dashboard/status.json read-only source
    data/daily_briefing.sqlite3          optional read-only source
```

No credentials or source content enter deployment logs. The password hash travels
over SSH stdin, not in process arguments. Data/release directories are mode 0700. Private
files are owner-only from creation, not chmodded after exposure.

## Release workflow

`.github/workflows/deploy-command-centre.yml` runs after a successful `Test`
push on `main`. Manual dispatch is allowed only on `main` and requires a
successful push test for that exact SHA.

1. Check the latest `main` SHA and successful tests using GitHub's API. Stale
   workflow runs skip all remote work.
2. Over one SSH connection, hold the existing
   `.git/energy-dashboard.deploy.lock` across the **entire** release, including
   installation, app registration, restart, verification, and failure recovery.
3. Fetch Git objects and recheck `origin/main` under that lock. A stale run
   returns before any app-directory, configuration, entrypoint or restart write.
4. Validate the domain-scoped selector registry. Stop on a conflicting app root
   or URL. Never overwrite an unmanaged app directory.
5. Extract the tested Git archive into a separate versioned release. Explicit
   configuration points data reads back at the existing live files.
6. Save owner-only previous configuration and entrypoint copies. Atomically
   install the new files. Create the domain-scoped app if needed, check that the
   entrypoint imports successfully, and request a Passenger restart.
7. Require the release SHA and unique deployment ID headers and healthy JSON over HTTPS, security headers,
   page and static assets, anonymous API rejection, and HTTP-to-HTTPS redirect
   even with a spoofed `X-Forwarded-Proto` header.
8. Create a short-lived READ session for authenticated HTTPS smoke checks of
   session, overview, energy, integrations and automations. Revoke it in all
   cases. Log only source states and row counts, never source payloads or tokens.
9. If the password hash changed, revoke all Command Centre sessions after these
   checks pass, then verify the smoke cookie is rejected over HTTPS. Preserve
   login/API rate counters. Normal deployments with the same password keep sessions.

The temporary READ session does **not** test the owner's passphrase sign-in.
The owner should confirm sign-in with the currently configured passphrase.

Each deployment has a fresh non-secret ID, even when the code SHA is unchanged.
This prevents an old worker with the previous credential from satisfying reset
readiness. Update only the encrypted `COMMAND_CENTRE_PASSWORD_HASH` secret and
the ignored local configuration through private input, then deploy tested main.
Neither the passphrase nor its hash belongs in chat, command arguments or logs.

## Security and honest source status

- The hosted wrapper requires connection TLS protocol/cipher metadata rather
  than the adapter's header-influenced scheme or port. The public mount also
  redirects ordinary HTTP. The app never trusts forwarded-protocol headers.
  Both plain HTTP and spoofed-header requests must redirect in live verification.
- Startup fails on missing/invalid password hashes, missing shared sessions, or
  a permission ceiling above RECOMMEND. Phase 1 has no execute routes.
- Cookies are Secure, HttpOnly, SameSite=Strict, and use the `__Host-` prefix.
  Idle expiry is 30 minutes; absolute expiry is 12 hours. A "Remember this device" sign-in lasts 30 days from sign-in with no idle expiry.
- **Jarvis notifications (optional).** Set the `NOTIFY_INGEST_TOKEN` Actions secret to a random 64-hex string (`openssl rand -hex 32`) and give the same value to the Jarvis bridge as `JARVIS_NOTIFY_TOKEN`. The deploy passes it, with the existing `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` secrets, over SSH stdin into `command-centre.env` as `COMMAND_CENTRE_NOTIFY_INGEST_TOKEN`, `COMMAND_CENTRE_TELEGRAM_BOT_TOKEN` and `COMMAND_CENTRE_TELEGRAM_CHAT_ID`, so `notifications.notify` can push from the Command Centre process. Without the token `POST /api/v1/notifications` answers `503`; without Telegram the results still reach the Inbox. The deploy summary's `notify_ingest` is `ready` when an authenticated empty post reaches the app (nothing is stored), or `authorization_header_missing` if the host strips the header.
- **Notify owner workflow.** `.github/workflows/notify-owner.yml` (`repository_dispatch` type `notify-owner`, or manual `workflow_dispatch`) posts one update to `POST /api/v1/notifications` with the `NOTIFY_INGEST_TOKEN` Actions secret, so the Jarvis Builder Bot can reach the Inbox and Telegram without holding any token: `gh api repos/squalliram/personal-ai/dispatches -f event_type=notify-owner -f 'client_payload[title]=...'` (needs only `contents: write`, which Devin's GitHub app has; add `client_payload[outcome]`/`[link]` as needed) or `gh workflow run notify-owner.yml -R squalliram/personal-ai -f title="..." [-f outcome=failed] [-f link=https://...]`. The script reads the inputs from the event file, so the message is not printed in the (public) run log; the title is flattened and trimmed to 200 characters; the run fails, naming the HTTP status and the ingest's error code (e.g. `HTTP 401 authentication_required`, never the message), if the Command Centre refuses it; if SSH drops or times out after connecting it reports `Delivery unconfirmed`, so check the Inbox before retrying. iramkhan.com drops connections from GitHub's runners, so the workflow writes the `CPANEL_SSH_*` key like the deploy does and the script reruns itself on the host (`--stdin`, token and message on stdin, never in argv), which posts to its own site; without `CPANEL_SSH_HOST` it posts directly.
- **Ask Jarvis (optional).** The deploy passes the `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` Actions secrets (the same ones the Instagram drafts use) and the optional `COMMAND_CENTRE_OPENAI_API_KEY` over SSH stdin, and writes them to the private `command-centre.env` as `COMMAND_CENTRE_CLOUDFLARE_ACCOUNT_ID`, `COMMAND_CENTRE_CLOUDFLARE_API_TOKEN` and `COMMAND_CENTRE_OPENAI_API_KEY`. Questions go to Workers AI first (free daily allocation, shared with the drafts) and fall back to OpenAI only if Workers AI fails. With neither configured the assistant button stays hidden; the deploy summary reports `assistant_configured`. `COMMAND_CENTRE_OPENAI_MODEL` overrides the default model for local runs only (the hosted `command-centre.env` is rewritten on each deploy). Set a monthly spend limit on the OpenAI project and turn on **Enforce a hard limit**; without it the limit only sends alerts, and enforcement can lag slightly.
- **Passkeys.** Each release installs `deploy/command-centre/requirements.txt` (hash-pinned `cryptography`) into `releases/<sha>/vendor` with the server's own `pip`. If that fails, the release still deploys with passkeys off and the passphrase working, and the deploy result reports `"passkeys_available": false`. Credentials live in `command-centre-app/data/passkeys.sqlite3` (`COMMAND_CENTRE_PASSKEYS_DB`). Add one from Settings → Passkeys after signing in with the passphrase.
- Hosted sessions and rate counters share the private session database across
  Passenger workers. Login attempts reserve their rate-limit slot atomically
  before password verification.
- The app uses its own passphrase authentication, CSRF checks, host allow-list
  and security headers. It does not inherit the energy dashboard's Basic Auth.
- Energy uses existing SQLite `mode=ro` adapters. Legacy or unavailable sources
  stay visibly degraded; the app does not migrate them. Briefing remains
  unconfigured if no server-side run history exists.

## Failure recovery and rollback

If a replacement release fails, the installer restores the previous configuration
and entrypoint and requests a restart while still holding the lock. If first-time
registration succeeds but verification fails, it stops that new app. Files are
retained for diagnosis, not deleted. A failed workflow is not a live sign-off.

For an operator-approved rollback, stop the **Command Centre app only** in cPanel
Setup Python App. To restore the previous release, restore the owner-only
`command-centre.env.previous` and `passenger_wsgi.py.previous` files under the
same deployment lock. The restored environment can contain a withdrawn or replaced
`DECLUTTER_SHORTCUT_TOKEN`: before starting, delete its
`COMMAND_CENTRE_DECLUTTER_SHORTCUT_TOKEN` line, then deploy again to re-enable the Shortcut. Use cPanel's **Start** action for this app (restoring files
does not start a stopped app), then touch `tmp/restart.txt` and rerun the HTTPS checks.
Redeploying the same verified release preserves the previous distinct release's
rollback files.
Do not reset the energy checkout or delete app databases.

## Operations

- Restart: touch `tmp/restart.txt` inside the private app directory.
- Include `data/audit.sqlite3` in the SQLite backup routine described in
  [operations](operations.md#back-up-your-data).
- cPanel's Python App interface and domain error log expose Passenger failures.
- `.github/workflows/probe-command-centre.yml` provides a separate read-only
  hosting inventory. It never prints raw registry environment values.
