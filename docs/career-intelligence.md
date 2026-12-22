# Career Intelligence — Command Centre

This document is the implementation brief for the Career tab. The user-facing experience must be a concise, polished, offline-friendly editorial briefing (3–5 minute read), not a long report.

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
