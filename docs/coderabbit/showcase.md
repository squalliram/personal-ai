# CodeRabbit feature showcase

Where to see each CodeRabbit capability in this repo.

| Capability | Where |
|---|---|
| Walkthrough and summary, effort estimate, sequence diagram | Any reviewed pull request |
| Per-folder path instructions | `reviews.path_instructions` in [`.coderabbit.yaml`](../../.coderabbit.yaml), one entry per top-level folder |
| Coding guidelines | [`docs/coding-guidelines.md`](../coding-guidelines.md), [`AGENTS.md`](../../AGENTS.md), loaded via `knowledge_base.code_guidelines` |
| Linters (Ruff for Python and more) | `reviews.tools`; Ruff rules in `pyproject.toml` |
| Security: CWE, CVE, secrets, SAST | [`docs/security/`](../security/README.md); Gitleaks, Semgrep, OSV-Scanner, Trivy |
| Linked-issue assessment | "Assessment against linked issues" in the summary; enabled by `assess_linked_issues` and `pre_merge_checks.issue_assessment` |
| Pre-merge checks | Custom checks "No hard-coded secrets" and "Read-only integrations" |
| Learnings | See below |
| Raise an issue from a PR | Reply `@coderabbitai please open an issue for this` on a finding |
| Commit a suggestion / autofix | "Commit suggestion" button on a finding; `finishing_touches.autofix` |
| New-interface review (change stack) | `examples/review-demo/storage_backend.py` |
| Severity, effort and discussion | Each inline comment carries severity and category; reply in the thread to discuss |

## Learnings

A learning is created when you tell CodeRabbit to remember something in a pull request, for example `@coderabbitai remember: use hmac.compare_digest for tokens in command_centre/`. It is stored per repository (`knowledge_base.learnings.scope: local`), shown in the CodeRabbit dashboard under Learnings, and applied to later reviews. Learnings cannot be committed as files; use `path_instructions` for rules that should live in git. Learnings created for this repo are listed in the review demo pull request.
