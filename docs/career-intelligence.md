# Career Intelligence — Command Centre

Career is a concise, offline-friendly editorial briefing in Command Centre (estimated 3–5 minute read), not a long report or a job scraper.

## Using Career

- Sign in and open **Career**. With the `READ` ceiling, all records are read-only; `RECOMMEND` or higher enables local saves and approval. Writes require the owner session and CSRF token.
- Use **Import an opportunity batch or weekly briefing** to paste JSON from a private source. An array updates the live pipeline only; an object publishes or replaces one week's edition. Only publishing a new latest edition also updates the live pipeline. Backfills and corrections change the archive only; use a separate opportunity batch to correct the live pipeline. Display order is the supplied editorial ranking.
- Save reading links with a one-line relevance note, related skill/project and optional offline summary. Filter by status and update individual progress. No remote article is fetched by Command Centre; follow a source link when online.
- Open Career while connected. On HTTPS or localhost, once the browser has installed the offline shell, the same tab can reload on Career while disconnected. The read-only briefing and shelf snapshot is kept in tab session storage for up to 30 minutes, never beyond the session expiry. It is cleared on tab close, sign-out, a rejected session, or when you choose **Clear offline copy**. A remote revocation cannot be detected until the browser reconnects. The service worker stores only public HTML, CSS and JavaScript fetched without credentials; it never stores API responses. For reading after closing the tab, explicitly download the standalone HTML under **Offline options**. Treat that file as private: it remains on the device after sign-out. The live pipeline, roadmap and portfolio are not included.
- Record reusable gaps or module improvements using **Draft a roadmap proposal**. Review and approve it explicitly. Approval is held locally as **Approved · awaiting verified pickup**: there is no verified issue trigger configured in Command Centre, so nothing becomes Ready for Devin or is sent to GitHub. Verify the target repository's `ready-for-devin` label and pickup externally before manually handing off approved, public-safe content.

## Private storage and intake contract

Hosted Command Centre stores `career.sqlite3` alongside its audit database in the persistent private data directory. When the default audit path is inside the checkout, the local fallback is `~/.local/share/personal-ai/career.sqlite3`. `COMMAND_CENTRE_CAREER_DB` overrides this with a path outside the checkout. The store is created on the first write with owner-only permissions. Use [Backup Assurance](backup-assurance.md) to make a private snapshot and run an isolated restore drill. Before replacing a live file, stop writers and verify the backup; restore `data/career.sqlite3` to the effective Career path with mode `0600`, not into the checkout. Do not put intake payloads, offline downloads, or source URLs containing credentials in Git, CI or public issues.

All routes are under `/api/v1/career`: `GET` returns the current view; `POST /opportunities`, `/briefings`, `/shelf`, `/shelf-status`, `/proposals`, `/proposal-approval` and `/portfolio` update local storage. Audit entries contain action metadata only. A save can succeed independently of the audit append; `audit_recorded: false` reports that the record was saved without an audit entry.

- **Opportunities** require `employer`, `title` and a direct employer `url`. Optional: `requisition_id`, `location`, `work_pattern`, `work_eligibility`, integer `fit_score` (0–100), `role_type` (`hybrid_se_fde`, `engineering_fde`, `other`, `unknown`), `vacancy` (`verified_open`, `listing_live`, `closed_stale`, `unknown`), `last_verified_at` (ISO timestamp with timezone), and a `compensation` object holding separate text values for `base`, `ote`, `variable`, `equity`, `currency` and `basis`. Omit unknown data or use null for optional free-text fields, score and timestamp. No compensation or eligibility is inferred. Each submission is a full current observation, not a patch. A batch accepts 1–50 observations.
- **Weekly briefing**: `week` is the London editorial date (`YYYY-MM-DD`); `top_watch` contains `development`, `why` and `action`; `snapshot` has 3–5 strings; `opportunities` has 5–8 distinct opportunity records in ranked order; `market_signals` has at most 3 strings; `skills` has at most 3 objects with `name` and `portfolio_task`. Re-importing a previously applied payload leaves the current archive and live pipeline alone, even after a correction. To restore earlier wording, submit it as a distinct editorial update.
- **Identity and verification**: Previous employer URLs remain aliases if a requisition moves. Contradictory requisition and URL records are rejected rather than merged. `verified_open` requires a supplied `last_verified_at`.
- **Reading**: save `title`, `url`, `relevance`, `related`, and optional `summary` and `status`. Change status with `url` and `status` (`to_read`, `in_progress`, `done`).
- **Roadmap**: draft with `problem`, `value`, `scope`, `acceptance_criteria`, `dependencies`, `effort`, `evidence_links` (list of URLs) and `tests`. The separate owner approval takes the reviewed proposal's `id` and `revision`.
- **Portfolio**: save a `task` key from the GET response and its `status` (`to_read` means Not started, `in_progress`, or `done`).

## Page layout

1. **Top watch** — one important development, why it matters and recommended action.
2. **Weekly snapshot** — 3–5 concise bullets.
3. **Best opportunities** — strongest 5–8 roles, ranked; direct employer links; fit score; location/work pattern/work eligibility; separate base, OTE, variable and equity; vacancy confidence; last verified.
4. **Market signals** — maximum three.
5. **Skills to build** — maximum three, each connected to a practical portfolio action.
6. **Devin roadmap** — proposed, approved/ready, in progress, PR review, complete.
7. **Reading shelf** — articles, documentation and courses with a short relevance note, related skill/project and To read / In progress / Done state.
8. **Weekly archive** — chronological, self-contained briefings with offline-readable summaries/content.

## Data quality

- Personal career records belong in private Command Centre storage, not public Git-tracked files.
- Deduplicate opportunities by employer requisition ID, fallback canonical employer application URL.
- Update records in place and preserve status history.
- Vacancy status: Verified open / Listing live—application unverified / Closed or stale / Unknown.
- Never infer compensation basis, work eligibility, visa sponsorship or vacancy status.
- Distinguish hybrid SE/FDE from engineering-led FDE.
- Job discoveries update the opportunity pipeline; a vacancy alone is not a code task.

## Devin hand-off

A roadmap proposal requires problem, evidence/source links, user value, scope, acceptance criteria, dependencies, effort estimate and suggested tests. Keep proposals Proposed until explicitly approved. Only move to Ready for Devin after the repository label and Devin issue-trigger integration have been verified. Devin works on a branch and opens a PR; human review and merge are mandatory. No autonomous production deployment.

## Initial reading shelf

| Resource | Why it matters | Practical application |
|---|---|---|
| [LangGraph Introduction](https://academy.langchain.com/courses/intro-to-langgraph) | Stateful agent workflows | Build the incident-investigation graph |
| [Hugging Face Agents Course](https://huggingface.co/learn/agents-course) | Agent fundamentals | Compare tool-using and graph-based agents |
| [Hugging Face MCP Course](https://huggingface.co/learn/mcp-course) | MCP client/server | Add read-only CI/CD tools |
| [LangChain Academy](https://academy.langchain.com/) | Agent evaluation and observability learning | Build datasets, evaluators and traces |
| [OpenTelemetry GenAI conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/) | Agent/model telemetry | Trace model, retrieval, agent and tool spans |
| [MCP Specification](https://modelcontextprotocol.io/specification) | Protocol and security | Document OAuth, permissions and auditability |
| [OWASP Top 10 for LLM Applications](https://owasp.org/www-project-top-10-for-large-language-model-applications/) | AI application threat model | Add threat scenarios and approval-gate tests |
| [Docker Get Started](https://docs.docker.com/get-started/) | Reproducible deployment | Containerise the portfolio demo |
| [Harvard CS50P](https://cs50.harvard.edu/python/) | Python refresh | Apply testing, exceptions and API skills in project |

## Portfolio anchor: AI Delivery Engineer

Build an agent that investigates simulated CI/CD deployment failures using Python/FastAPI, LangGraph, RAG and read-only MCP tools. Evaluate against known incident scenarios; emit OpenTelemetry traces; require human approval before consequential actions; package with Docker and GitHub Actions. Publish architecture, tests, evaluation results, security model and demo on iramkhan.com.

## Implementation phases

- **P0:** inspect current architecture; choose private storage; build Career page shell and responsive editorial layout.
- **P1:** reading shelf; opportunity data model and pipeline.
- **P1:** weekly intake, idempotent upsert and status history.
- **P1:** proposal approval queue and verified Devin hand-off.
- **P2:** AI Delivery Engineer portfolio progress and polish.

## Acceptance criteria

- Clean mobile and desktop layout; cached offline briefing and reading summaries.
- Reading shelf supports save, filter and To read / In progress / Done.
- Briefings are concise, chronological and self-contained.
- Ingestion is idempotent and preserves status history.
- Compensation and vacancy confidence are explicit and never inferred.
- Only approved proposals enter verified Devin pickup.
- Tests cover deduplication, status history, privacy boundaries and rendering.

Reference blueprint: https://app.notion.com/p/43e138d0804881bb8ef5f718d9c5f40
