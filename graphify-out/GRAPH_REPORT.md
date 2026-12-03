# Graph Report - personal-ai-graphify  (2026-12-03)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 3162 nodes · 8882 edges · 136 communities (88 shown, 48 thin omitted)
- Extraction: 95% EXTRACTED · 5% INFERRED · 0% AMBIGUOUS · INFERRED: 433 edges (avg confidence: 0.89)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `5ee5dec4`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Community 0
- Community 1
- Community 2
- Community 3
- Community 4
- Community 5
- Community 6
- Community 7
- Community 8
- Community 9
- Community 10
- Community 11
- Community 12
- Community 13
- Community 14
- Community 15
- Community 16
- Community 17
- Community 18
- Community 19
- Community 20
- Community 21
- Community 22
- Community 23
- Community 24
- Community 25
- Community 26
- Community 27
- Community 28
- Community 29
- Community 30
- Community 31
- Community 32
- Community 33
- Community 34
- Community 35
- Community 36
- Community 37
- Community 38
- Community 39
- Community 40
- Community 41
- Community 42
- Community 43
- Community 44
- Community 45
- Community 46
- Community 47
- Community 48
- Community 49
- Community 50
- Community 51
- Community 52
- Community 53
- Community 54
- Community 55
- Community 56
- Community 57
- Community 58
- Community 59
- Community 60
- Community 61
- Community 62
- Community 63
- Community 64
- Community 65
- Community 66
- Community 67
- Community 68
- Community 69
- Community 70
- Community 71
- Community 72
- Community 73
- Community 74
- Community 75
- Community 76
- Community 77
- Community 78
- Community 79
- Community 80
- Community 81
- Community 82
- Community 83
- Community 84
- Community 85
- Community 86
- Community 87
- Community 88
- Community 89
- Community 90
- Community 91
- Community 92
- Community 93
- Community 94
- Community 95
- Community 96
- Community 97
- Community 98
- Community 99
- Community 100
- Community 101
- Community 102
- Community 103
- Community 104
- Community 105
- Community 106
- Community 107
- Community 108
- Community 109
- Community 110
- Community 111
- Community 112
- Community 113
- Community 114
- Community 115
- Community 116
- Community 117
- Community 119
- Community 120
- Community 121
- Community 122
- Community 123
- Community 124
- Community 125
- Community 126
- Community 127
- Community 128
- Community 129
- Community 130
- Community 131
- Community 132
- Community 133
- Community 134
- Community 135

## God Nodes (most connected - your core abstractions)
1. `Client` - 104 edges
2. `CommandCentreApp` - 94 edges
3. `EnergyRefreshTests` - 74 edges
4. `Clock` - 71 edges
5. `GraphAPIError` - 59 edges
6. `make_settings()` - 58 edges
7. `make_app()` - 55 edges
8. `Request` - 51 edges
9. `Permission` - 47 edges
10. `GraphClient` - 46 edges

## Surprising Connections (you probably didn't know these)
- `reset_then_verify()` --calls--> `verify()`  [INFERRED]
  tests/test_command_centre_passkeys.py → deploy/command-centre/deploy_host.py
- `PasskeyApiTests` --uses--> `CommandCentreApp`  [INFERRED]
  tests/test_command_centre_passkeys.py → command_centre/app.py
- `Client` --uses--> `CommandCentreApp`  [INFERRED]
  tests/command_centre_fixtures.py → command_centre/app.py
- `IngestTestCase` --uses--> `CommandCentreApp`  [INFERRED]
  tests/test_command_centre_notify_ingest.py → command_centre/app.py
- `NotifyOwnerTests` --uses--> `CommandCentreApp`  [INFERRED]
  tests/test_notify_owner.py → command_centre/app.py

## Import Cycles
- 3-file cycle: `instagram_agent/drafts.py -> instagram_agent/render.py -> instagram_agent/publish.py -> instagram_agent/drafts.py`

## Communities (136 total, 48 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.07
Nodes (104): addTurn(), agentsView(), alertItem(), api(), askJarvis(), auditCard(), show(), automationsView() (+96 more)

### Community 1 - "Community 1"
Cohesion: 0.06
Nodes (37): append(), clip_file(), ClipError, delete(), finish(), _finish(), _finished(), folder() (+29 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (4): EnergyRefreshTests, worker(), incoming(), incoming()

### Community 3 - "Community 3"
Cohesion: 0.07
Nodes (31): _always_on_insight(), attention(), _complete_through(), _day(), energy_fuels(), energy_insights(), _insight(), _instagram_items() (+23 more)

### Community 4 - "Community 4"
Cohesion: 0.14
Nodes (3): verify_password(), _jpeg(), connect()

### Community 5 - "Community 5"
Cohesion: 0.07
Nodes (25): read_crontab(), main(), wheels(), install(), main(), marked_crontab(), _write_lock(), _write() (+17 more)

### Community 6 - "Community 6"
Cohesion: 0.09
Nodes (31): anomalies(), _covers_day(), expensive_days(), _instant(), _local_date(), overnight_baseline(), _previous_day(), _rate() (+23 more)

### Community 7 - "Community 7"
Cohesion: 0.06
Nodes (16): Route, load_settings(), _read_env_file(), _b64(), Permission, _unb64(), valid_password_hash(), application() (+8 more)

### Community 8 - "Community 8"
Cohesion: 0.08
Nodes (20): _env(), load_env(), main(), parse_env(), sync(), _instant(), Meter, OctopusAPIError (+12 more)

### Community 9 - "Community 9"
Cohesion: 0.11
Nodes (9): Client, Clock, make_app(), make_settings(), HostedSessionTests, HttpsRedirectTests, OverviewPayloadTests, CommandCentreLearningsTests (+1 more)

### Community 10 - "Community 10"
Cohesion: 0.08
Nodes (10): PasskeyStore, Authenticator, b64(), cbor(), CborTests, LocalClient, PasskeyApiTests, reset_then_read() (+2 more)

### Community 11 - "Community 11"
Cohesion: 0.09
Nodes (3): CommandCentreApp, Request, modules()

### Community 12 - "Community 12"
Cohesion: 0.09
Nodes (27): _energy_refresh(), _instagram_daily(), list_automations(), marked_entries(), Settings, agents(), briefing_health(), briefing_snapshot() (+19 more)

### Community 13 - "Community 13"
Cohesion: 0.04
Nodes (47): concurrency, cancel-in-progress, group, env, if, runs-on, steps, timeout-minutes (+39 more)

### Community 14 - "Community 14"
Cohesion: 0.05
Nodes (46): cancel-in-progress, group, concurrency, if, needs, runs-on, steps, CLOUDFLARE_ACCOUNT_ID (+38 more)

### Community 15 - "Community 15"
Cohesion: 0.09
Nodes (11): _insights(), GraphAPIError, GraphClient, _origin(), fetch(), FakeGraph, GraphClientTests, get() (+3 more)

### Community 16 - "Community 16"
Cohesion: 0.10
Nodes (7): _error(), _fields(), _form_parts(), _json_body(), _photo_form(), available(), clean_note()

### Community 17 - "Community 17"
Cohesion: 0.06
Nodes (36): anomaly, anomalyDays, assert, boundary, browserHarness(), call(), capped, cappedRows (+28 more)

### Community 18 - "Community 18"
Cohesion: 0.12
Nodes (13): checksum(), iso(), seed_briefing(), seed_energy(), seed_legacy_energy(), AgentTests, AutomationTests, BriefingTests (+5 more)

### Community 19 - "Community 19"
Cohesion: 0.06
Nodes (35): concurrency, cancel-in-progress, group, GH_TOKEN, jobs, refresh, name, on (+27 more)

### Community 20 - "Community 20"
Cohesion: 0.05
Nodes (41): CPANEL_SSH_HOST, CPANEL_SSH_KNOWN_HOSTS, CPANEL_SSH_PORT, CPANEL_SSH_PRIVATE_KEY, CPANEL_SSH_USERNAME, NOTIFY_INGEST_TOKEN, link, outcome (+33 more)

### Community 21 - "Community 21"
Cohesion: 0.15
Nodes (26): _claimed_request_id(), _command(), _config(), _event(), _flags(), _history(), _initial_status(), _instant() (+18 more)

### Community 22 - "Community 22"
Cohesion: 0.12
Nodes (6): _unique_object(), validate_status(), PublishDashboardTests, second_publish(), status(), StatusValidationTests

### Community 23 - "Community 23"
Cohesion: 0.10
Nodes (21): _notify_daily(), _notify_render(), failed(), _short(), _attempt_failed(), baseline(), due(), _gave_up() (+13 more)

### Community 24 - "Community 24"
Cohesion: 0.12
Nodes (21): _posting(), _eligible_drafts(), _media_error(), _public_error(), run(), configured(), due(), held() (+13 more)

### Community 25 - "Community 25"
Cohesion: 0.09
Nodes (16): cgroup_files(), _chain(), find_tool(), _inside(), _limit(), lines(), main(), _mounts() (+8 more)

### Community 26 - "Community 26"
Cohesion: 0.12
Nodes (20): _ask_with_photos(), clean_hashtags(), context(), create(), generate(), generate_from_clip(), generate_from_upload(), _image() (+12 more)

### Community 27 - "Community 27"
Cohesion: 0.12
Nodes (9): build_context(), _dump(), _last_days(), _trim(), user_message(), AssistantTests, opener(), opener() (+1 more)

### Community 28 - "Community 28"
Cohesion: 0.11
Nodes (9): _decode(), kind(), PhotoError, prepare(), form(), photo(), PrepareTests, SniffTests (+1 more)

### Community 29 - "Community 29"
Cohesion: 0.13
Nodes (34): anomalyModel(), chartLayout(), compareUtcTimestamps(), completePeriod(), contributorEstimate(), escapeHtml(), groupRows(), initializeDashboard() (+26 more)

### Community 31 - "Community 31"
Cohesion: 0.18
Nodes (6): FakeGraph, PermalinkGraph, PublishCase, PublishNotificationTests, PublishTests, reject_while_checking()

### Community 32 - "Community 32"
Cohesion: 0.12
Nodes (4): SqliteRateLimiter, SqliteSessionStore, _token_hash(), SqliteSessionStoreTests

### Community 33 - "Community 33"
Cohesion: 0.09
Nodes (17): make_drafts(), model_client(), _read(), _free_slots(), load_rules(), _private_dir(), publish_slots(), render_and_store() (+9 more)

### Community 34 - "Community 34"
Cohesion: 0.13
Nodes (6): dashboard_data(), write_dashboard(), upsert_consumption(), upsert_meter(), DashboardTags, DashboardTests

### Community 35 - "Community 35"
Cohesion: 0.11
Nodes (13): _band(), _engagement(), features(), _finding(), for_prompt(), _hook(), _lift(), measured() (+5 more)

### Community 36 - "Community 36"
Cohesion: 0.15
Nodes (7): normalise(), drafts_on(), replace_audience_hours(), DailyTickTests, DraftTests, FakeAI, raw_draft()

### Community 37 - "Community 37"
Cohesion: 0.10
Nodes (3): DeploymentWorkflowTests, DeploymentSafetyTests, workflow_run_block()

### Community 38 - "Community 38"
Cohesion: 0.15
Nodes (15): atomic_write(), configure_wsgi_mapping(), fetch(), ingest_check(), install(), main(), NoRedirect, registration() (+7 more)

### Community 39 - "Community 39"
Cohesion: 0.07
Nodes (29): IG_BASELINE_AGE_RECIPIENT, INSTAGRAM_ACCESS_TOKEN, INSTAGRAM_USER_ID, env, if, runs-on, steps, timeout-minutes (+21 more)

### Community 40 - "Community 40"
Cohesion: 0.12
Nodes (3): FakeTelegram, NotifierTestCase, NotifyTests

### Community 41 - "Community 41"
Cohesion: 0.09
Nodes (9): product_code(), EnergyTests, FakeClient, FakeSyncClient, half_hour(), PaginationParamsTests, ProductCodeTests, rate() (+1 more)

### Community 42 - "Community 42"
Cohesion: 0.22
Nodes (4): connect(), EnergyMCPTests, initialization(), request()

### Community 44 - "Community 44"
Cohesion: 0.20
Nodes (6): DashboardSnapshotTests, EnergyTestCase, iso(), RefreshRequestTests, runner_finishes(), status_payload()

### Community 45 - "Community 45"
Cohesion: 0.17
Nodes (12): _authenticator_data(), available(), b64url_decode(), b64url_encode(), cbor_decode(), cbor_decode_prefix(), _cbor_item(), client_data_challenge() (+4 more)

### Community 46 - "Community 46"
Cohesion: 0.16
Nodes (10): benchmark_rankings(), best_hours(), hashtags(), _instant(), learned_examples(), post_performance(), _since(), top_benchmark_posts() (+2 more)

### Community 48 - "Community 48"
Cohesion: 0.11
Nodes (6): csv_cell(), describe_device(), AuditExportTests, AuditPaginationTests, SessionManagementTests, SettingsTestCase

### Community 49 - "Community 49"
Cohesion: 0.08
Nodes (24): CPANEL_APP_PATH, CPANEL_SSH_HOST, CPANEL_SSH_KNOWN_HOSTS, CPANEL_SSH_PORT, CPANEL_SSH_PRIVATE_KEY, CPANEL_SSH_USERNAME, runs-on, steps (+16 more)

### Community 50 - "Community 50"
Cohesion: 0.14
Nodes (6): CloudflareAI, CloudflareError, NoRedirects, CloudflareClientTests, ProviderTransportTests, SlidePromptTests

### Community 51 - "Community 51"
Cohesion: 0.11
Nodes (7): EnvChangedError, parse(), upsert(), EnvInstallTests, write(), PublishEnvTests, TelegramDeployTests

### Community 52 - "Community 52"
Cohesion: 0.15
Nodes (9): decide_draft(), hold_reel(), publishing_started(), reject_while_checking(), ReelGraph, ReelPublishTests, hold_then_publish(), hold_then_fail() (+1 more)

### Community 53 - "Community 53"
Cohesion: 0.12
Nodes (12): main(), _username(), usernames(), export(), save(), graph_client(), main(), metric_value() (+4 more)

### Community 54 - "Community 54"
Cohesion: 0.15
Nodes (13): sync(), add_benchmarks(), _add_columns(), link_published(), link_published_drafts(), mark_benchmark_failed(), record_decision(), update_benchmark() (+5 more)

### Community 55 - "Community 55"
Cohesion: 0.15
Nodes (3): connect(), record_run(), InstagramQueueTests

### Community 56 - "Community 56"
Cohesion: 0.22
Nodes (5): token_state(), tick(), FakeRefresh, TokenRefreshTests, rotate()

### Community 57 - "Community 57"
Cohesion: 0.10
Nodes (5): ApiTestCase, LoginTests, PublicSurfaceTests, SecretExposureTests, SessionLifecycleTests

### Community 58 - "Community 58"
Cohesion: 0.09
Nodes (21): drafts, enabled, enabled, chat, auto_reply, autofix, language, enabled (+13 more)

### Community 59 - "Community 59"
Cohesion: 0.23
Nodes (5): _post_reports(), tick(), Case, InsightsGraph, PostReportTests

### Community 60 - "Community 60"
Cohesion: 0.14
Nodes (8): _audio(), _beats(), command(), _frame(), _ken_burns(), photo_seconds(), CommandTests, photo_reel()

### Community 61 - "Community 61"
Cohesion: 0.19
Nodes (3): FakeNotify, IngestTestCase, IngestTests

### Community 63 - "Community 63"
Cohesion: 0.16
Nodes (7): main(), initialize(), record_run(), _json_object(), _error_code(), image_extension(), jpeg_data_url()

### Community 64 - "Community 64"
Cohesion: 0.21
Nodes (4): Session, SessionStore, SessionTests, SessionStoreDeviceTests

### Community 65 - "Community 65"
Cohesion: 0.16
Nodes (7): _clean_items(), _iso_ok(), load(), parse(), Snapshot, LoadTests, ParseTests

### Community 66 - "Community 66"
Cohesion: 0.10
Nodes (20): ENERGY_REQUIRE_PHP, jobs, test, name, on, pull_request, push, permissions (+12 more)

### Community 67 - "Community 67"
Cohesion: 0.12
Nodes (9): daily(), graph_client(), main(), _now(), CliTests, PreflightCliTests, DailyRefreshIntegrationTests, refresh() (+1 more)

### Community 68 - "Community 68"
Cohesion: 0.15
Nodes (7): rendered(), render(), RenderError, _run(), held_meanwhile(), RealRenderTests, RenderDueTests

### Community 69 - "Community 69"
Cohesion: 0.12
Nodes (4): HostingProbeTests, NotifyOwnerTests, run(), Opener

### Community 70 - "Community 70"
Cohesion: 0.18
Nodes (8): start(), choice(), delete(), _field(), kind(), MusicError, save(), usable_file()

### Community 71 - "Community 71"
Cohesion: 0.25
Nodes (5): is_waiting(), DailyFromUploadTests, Fixture, photo_draft(), PhotoAI

### Community 72 - "Community 72"
Cohesion: 0.21
Nodes (11): _existing(), _mtime(), _publish(), _read_id(), _regular(), _reply(), request_refresh(), _status() (+3 more)

### Community 73 - "Community 73"
Cohesion: 0.16
Nodes (6): oldest(), private_root(), save(), ReelAI, ReelDraftTests, ReelDraftRenderTests

### Community 74 - "Community 74"
Cohesion: 0.17
Nodes (7): ExportTests, get(), get(), get(), media(), response(), SummaryTests

### Community 75 - "Community 75"
Cohesion: 0.19
Nodes (8): clean_text(), _drawtext(), _layout(), lines(), _pngs(), render_due(), _safe(), slot_after_render()

### Community 76 - "Community 76"
Cohesion: 0.23
Nodes (3): OpenAIClient, OpenAIError, OpenAIClientTests

### Community 77 - "Community 77"
Cohesion: 0.14
Nodes (9): record_token_failure(), record_token_status(), record_token_success(), _instant(), should_refresh(), _terminal(), _tick(), TokenRefreshError (+1 more)

### Community 78 - "Community 78"
Cohesion: 0.19
Nodes (12): build_request(), clean_title(), endpoint(), from_stdin(), main(), NoRedirect, payload(), relay() (+4 more)

### Community 79 - "Community 79"
Cohesion: 0.17
Nodes (4): main(), build(), is_loopback(), ThreadingWSGIServer

### Community 82 - "Community 82"
Cohesion: 0.25
Nodes (6): generate_demo(), _has_only_demo_data(), _is_demo_database(), main(), _readings(), _utc()

### Community 83 - "Community 83"
Cohesion: 0.20
Nodes (8): _check_public(), _check_public_video(), _is_jpeg(), _public_folder(), publish_draft(), publish_reel(), PublishError, _quota_left()

### Community 84 - "Community 84"
Cohesion: 0.20
Nodes (13): audience_hours, benchmark_accounts, benchmark_posts, daily_runs, drafts, drafts_created_on, examples, post_metrics (+5 more)

### Community 87 - "Community 87"
Cohesion: 0.32
Nodes (5): calendar_overlaps(), _parse(), rank_tasks(), render(), BriefingTests

### Community 89 - "Community 89"
Cohesion: 0.27
Nodes (3): fetch(), SmokeTests, fetch()

### Community 93 - "Community 93"
Cohesion: 0.31
Nodes (6): read_refresh_id(), read_refresh_status(), refresh_flag_vanished(), refresh_reply(), RefreshFlagVanished, reply_existing_refresh()

### Community 95 - "Community 95"
Cohesion: 0.28
Nodes (8): accounts, anomalies, consumption, daily_costs, meters, savings_recommendations, sync_history, tariff_rates

### Community 96 - "Community 96"
Cohesion: 0.25
Nodes (3): CodeRabbitFindingsTests, thread(), with_comments()

### Community 97 - "Community 97"
Cohesion: 0.39
Nodes (5): app_diagnostics(), cpanel_registration(), inspect_command(), main(), registered()

### Community 99 - "Community 99"
Cohesion: 0.29
Nodes (3): _NoRedirect, NotifyError, send_telegram()

### Community 104 - "Community 104"
Cohesion: 0.33
Nodes (3): can_render(), CapabilityTests, has_ffmpeg()

### Community 108 - "Community 108"
Cohesion: 0.40
Nodes (3): _deliver(), _message(), _send_queue()

## Knowledge Gaps
- **1 isolated node(s):** `personal-ai`
  These have ≤1 connection - possible missing edges. (Counts symbols only; 802 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **48 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Client` connect `Community 9` to `Community 4`, `Community 7`, `Community 10`, `Community 11`, `Community 15`, `Community 18`, `Community 27`, `Community 28`, `Community 44`, `Community 48`, `Community 55`, `Community 57`, `Community 61`, `Community 64`, `Community 69`, `Community 74`, `Community 88`, `Community 101`, `Community 113`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._
- **Are the 35 inferred relationships involving `Client` (e.g. with `CommandCentreApp` and `ApiTestCase`) actually correct?**
  _`Client` has 35 INFERRED edges - model-reasoned connections that need verification._
- **What connects `personal-ai` to the rest of the system?**
  _1 weakly-connected nodes found - possible missing edges._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.06576670128071997 - nodes in this community are weakly interconnected._
- **Why does `EnergyRefreshTests` connect `Community 2` to `Community 4`?**
  _High betweenness centrality (0.029) - this node is a cross-community bridge._
- **Are the 12 inferred relationships involving `CommandCentreApp` (e.g. with `AuditLog` and `Settings`) actually correct?**
  _`CommandCentreApp` has 12 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.058002735978112174 - nodes in this community are weakly interconnected._