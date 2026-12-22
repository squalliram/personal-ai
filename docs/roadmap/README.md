# Personal AI OS roadmap

This directory is the delivery backlog for the Personal AI OS. It complements, and does not replace, the architecture and operating documents owned by the relevant workstream leads.

## Files

- [NOW.md](NOW.md) — the current owner-approved priorities and active delivery links.
- [BACKLOG.md](BACKLOG.md) — proposed work awaiting prioritisation or approval.
- [completed.md](completed.md) — delivered roadmap proposals and their implementation evidence.
- [weekly-ideas/](weekly-ideas/) — one dated proposal per weekly review.
- [PROPOSAL-TEMPLATE.md](PROPOSAL-TEMPLATE.md) — required proposal structure.

## Weekly proposal workflow

1. Every Monday at 10:00 Europe/London, review the live repository, this roadmap, open issues, recent merged PRs and prior weekly proposals.
2. Produce exactly one incremental, practical proposal. Check for duplicates and whether the capability already exists before proposing it.
3. Write `weekly-ideas/YYYY-MM-DD.md` and create a matching GitHub issue. The issue must be marked `roadmap-proposed` and link to the dated entry.
4. The owner reviews the proposal. Only the owner may change its label to `ready-for-devin`.
5. Devin may implement only issues explicitly labelled `ready-for-devin`, on an isolated branch, with tests and a pull request. The owner reviews and approves the PR.
6. After delivery, keep the dated proposal in `weekly-ideas/` (never move or delete it) and add a row to [completed.md](completed.md) linking the issue and its delivery evidence (a merged PR or commit).

A proposal is not approval to implement. Never assign Devin, launch an implementation session, merge, deploy, or make production, infrastructure, security-boundary or architecture changes merely because a proposal exists.

## Roles and change control

- **Owner:** product owner and final approver; decides priorities, approves implementation and reviews/merges PRs.
- **Factory:** principal architect and engineering lead; owns architecture and cross-cutting technical decisions.
- **Devin:** scoped implementation and independent review, only after the owner changes the issue to `ready-for-devin`.

Keep changes isolated. Do not have ChatGPT and Devin edit the same files or branch concurrently. Prefer a short feature branch and PR; never commit directly to `main` for roadmap administration.

## Issue labels and automation

The intended lifecycle labels are:

- `roadmap-proposed` — awaiting owner decision; no implementation authorised.
- `ready-for-devin` — explicitly approved by the owner for scoped implementation.
- `in-progress` — implementation has started on an isolated branch.
- `review-required` — PR is ready for owner review.
- `completed` — delivered and verified.

The GitHub connector currently exposes issue/PR operations but not repository-label creation. These labels must exist in repository settings before the weekly publisher can apply them. Do not silently substitute a different label or claim an issue is correctly gated if `roadmap-proposed` is unavailable.

A GitHub App installation and issue event subscriptions do not, by themselves, prove Devin automatically polls issues or starts work based on a label. Treat pickup as manual until the Devin-side trigger is configured and tested. Never claim automatic pickup without evidence.

## Proposal quality bar

Every proposal must identify a real user problem, explain why it matters now, define a small MVP and explicit non-goals, name likely modules/files and dependencies, describe architecture/security/privacy implications, and include measurable acceptance criteria, tests, effort and success measures. Avoid speculative integrations and duplicate capabilities.
