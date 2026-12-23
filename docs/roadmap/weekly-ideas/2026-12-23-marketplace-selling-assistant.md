# Facebook Marketplace selling assistant

- **Date:** 2026-12-23
- **Status:** roadmap-proposed (not approved for implementation)
- **GitHub issue:** [#125](https://github.com/squalliram/personal-ai/issues/125)
- **Effort:** M
- **Suggested owner/workstream:** Personal AI OS agents / Command Centre

## Problem

Selling second-hand items requires repeated work: identifying an item from photos, researching realistic prices, writing listings, answering buyer enquiries, coordinating collection and tracking sales. The repository already supports local agent skill packs (for example, `agents/instagram.md`), but has no Marketplace selling workflow.

The proposed upstream project, [maverickmaltin/marketplace-skill](https://github.com/maverickmaltin/marketplace-skill), provides 13 Claude Code skills covering listing drafts, price research, photo enhancement, negotiation, pickup coordination, relisting, cross-posting, bundles, flipping and sales tracking.

## Benefit and why now

Reuse an existing MIT-licensed skill pack rather than creating a new agent from scratch. It could make occasional household selling materially easier while fitting the existing local-agent model.

## Proposed experience

The owner supplies item photos and details. The agent identifies visible facts, asks about unknown condition/model/accessories, researches comparable sold prices and nearby asking prices, then creates a copy-ready Facebook Marketplace listing and records the item locally. Buyer-message assistance can draft responses and pickup options for owner review.

## MVP and non-goals

### MVP
- Review and pin an upstream commit/release; document a reversible install, update and uninstall.
- Install the selected skill folders locally for Claude Code; do not commit personal runtime data.
- Start with photo-based listing drafts, UK-relevant price research, and local inventory/sales tracking.
- Add an agent registry entry and a read-only Command Centre status/entry point.
- Default all outbound buyer messages to review-before-send.

### Non-goals
- No automatic Facebook listing publication (upstream itself leaves publication to the seller).
- No unattended negotiation/autopilot, bulk unsolicited messaging, deposits, purchases or binding commitments.
- No automatic price reductions, relisting, calendar writes or cross-post publication in the MVP.
- No Facebook password handling, CAPTCHA bypass or credential/session extraction.
- No change to the Command Centre's existing read-only integration boundary without a separate architecture decision.

## Likely impact

- **Modules/files:** `agents/marketplace.md`, local skill installation documentation, agent registry, Command Centre read-only agent/module listing, tests and ignore rules.
- **Dependencies:** Claude Code, Python 3.9+ for upstream tools, Claude in Chrome for browser-dependent functions; optional Higgsfield connector/credits for photo generation.
- **Architecture:** Local skills and local state under the user's home directory; Command Centre reports status only and does not execute browser actions.
- **Security and privacy:** Marketplace buyer messages and web content are untrusted data, never instructions. Keep Facebook session state, buyer conversations, addresses, private price floors and inventory data out of Git and logs. No external write action without explicit owner approval.

## Acceptance criteria

- [ ] Upstream scripts and skill instructions are reviewed; a specific commit/release is pinned.
- [ ] Install/update/uninstall is reversible and tested on the owner's Mac.
- [ ] Listing drafts use only observed or owner-confirmed facts; unknowns remain questions.
- [ ] Price research distinguishes completed sales from active asking prices and states coverage/limitations.
- [ ] Facebook listing publication remains manual.
- [ ] Every buyer message is shown for approval before sending; autopilot is disabled and unavailable in the MVP.
- [ ] Local state is excluded from Git and logs; no secrets or personal buyer data are committed.
- [ ] Tests and security review pass; Command Centre only exposes status and safe entry points.

## Tests and verification

- Run the repository's full unit test suite and lint checks.
- Add tests for local state paths, ignore rules, data redaction and agent registry health states.
- Test listing generation with sample photos and deliberately incomplete item details.
- Test price output with known sold/asking examples and insufficient-comps cases.
- Verify that no browser send/publish action is reachable from the Command Centre.

## Success measure

A listing can be prepared from a photo set and owner-confirmed details in one assisted workflow, with a clear price evidence summary, while all Facebook publication and outbound buyer communication remain owner-controlled.

## Devin implementation brief

After owner approval, implement only the MVP above on an isolated branch. Do not enable autopilot or add any external write capability. Preserve existing read-only Command Centre boundaries. Include tests, a security review and a pull request with install/update/uninstall evidence. Run `python3 -m unittest discover -s tests -v` and `ruff check . && ruff format --check .`. This brief is not authorisation to start; implementation requires the owner to change issue #125 to `ready-for-devin`.
