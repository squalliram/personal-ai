# Daily Restaurant Review Assistant

- **Date:** 2026-12-29
- **Status:** roadmap-proposed (not approved for implementation)
- **GitHub issue:** https://github.com/squalliram/personal-ai/issues/134
- **Effort:** L
- **Suggested owner/workstream:** Mobile / Command Centre

## Problem

The owner wants to write Google Maps reviews consistently without having to remember every restaurant visited or manually log venues. Google Maps Timeline is disabled. The owner normally starts turn-by-turn Google Maps navigation, but Google does not expose personal navigation history through a public API.

## Benefit and why now

Automatically assembling a daily list of likely restaurant visits reduces forgotten reviews and makes the workflow useful during travel. The agreed review time is **22:00 Europe/London**, with both a notification and an in-app voice review session.

## Proposed experience

1. An iPhone companion app passively detects candidate visits using Apple's Core Location visit monitoring (subject to iOS permissions and delivery latency).
2. Resolve candidate coordinates against Google Places and classify likely restaurants/cafés. Treat a detected stop as a candidate, not proof of a visit or meal.
3. At 22:00 Europe/London, send a notification summarising the day's candidate restaurant visits and offer to open a voice-led review session.
4. Present venues in chronological order with confidence and visit-time context. Let the owner confirm, skip, correct or add a missing venue.
5. For each confirmed venue, collect experience details by voice (food, standout dishes, service, atmosphere, value and recommendation). Never fabricate experience details or ratings from location data.
6. Generate a natural British-English Google Maps review draft and suggested star rating, then allow editing and approval.
7. Open the matching Google Maps listing for the owner to post manually. The owner independently chooses and adds any photos.

## MVP and non-goals

### MVP
- iPhone companion app with explicit location permission onboarding and background visit detection.
- Local, minimal candidate-visit queue with timestamps, coordinates and confidence.
- Google Places venue resolution and restaurant/café filtering.
- 22:00 Europe/London notification plus user-initiated voice review session.
- Per-venue confirm/skip/correct flow, voice experience capture, review drafting/editing and manual Google Maps hand-off.
- Review lifecycle: detected, needs-confirmation, confirmed, awaiting-experience, draft-ready, approved, posted, skipped.
- Clear handling for delayed/missing location events and ambiguous venue matches.

### Non-goals
- Reading Google Maps private search/navigation history or relying on Google Maps Timeline (disabled).
- Claiming navigation start events are available to third-party apps.
- Automatic Google Maps review submission or rating selection without owner approval.
- Automatic photo access, selection or upload.
- Notion integration or storing review text in Notion.
- Treating every location stop as a restaurant visit.

## Likely impact

- **Modules/files:** mobile/ Expo app, native iOS capability/configuration, Command Centre API/notification integration, a new review-assistant workstream and documentation under docs/.
- **Dependencies:** Apple Core Location native APIs; Google Places API and API key restrictions; existing Command Centre notification pathway; voice capture/transcription and LLM drafting integration.
- **Architecture:** Expo SDK currently 58. Verify the exact versioned Expo docs before choosing a native integration. Core Location visit monitoring may require a custom native module/config plugin and an EAS development build. Validate iOS background behaviour on a physical device before committing to the full architecture. Use a staged proof of concept.
- **Security and privacy:** Request location permission transparently and only for this feature; explain background collection and provide pause/delete controls. Minimise retained location data and avoid continuous GPS tracking. Keep API keys server-side where applicable. No Notion storage. The owner selected ChatGPT-only storage for review content; do not introduce a cloud review database without explicit approval. Investigate a supported ChatGPT hand-off rather than assuming the app can write directly into a ChatGPT conversation. Any local queue should contain only the minimum transient visit metadata and have a clear retention policy.

## Acceptance criteria

- [ ] Owner can enable/disable visit detection and understand the permission and privacy implications.
- [ ] On a physical iPhone, a visit-monitoring proof of concept records plausible arrival/departure events in the background without requiring Google Timeline.
- [ ] Venue matching shows candidates and confidence; ambiguous or low-confidence results require confirmation.
- [ ] Daily review prompt is configured for 22:00 Europe/London and includes both a notification and a user-initiated voice-session entry point.
- [ ] The workflow presents all candidate restaurant visits for the day, allows correction/skip, and does not assume a visit was a meal.
- [ ] Each confirmed venue can be reviewed through voice answers and converted into an editable British-English draft without invented facts.
- [ ] Owner explicitly approves and manually posts each review in Google Maps; no automated posting occurs.
- [ ] Photo handling remains entirely manual.
- [ ] Review text is not sent to or stored in Notion; any proposed ChatGPT hand-off and storage behaviour is validated rather than assumed.
- [ ] Tests cover duplicate visits, ambiguous venue matching, delayed events, missing permissions, timezone/DST changes and notification delivery.

## Tests and verification

- Unit tests for visit deduplication, candidate scoring, venue classification, state transitions and Europe/London scheduling.
- Physical-device iOS tests for background visit delivery, permission changes, battery impact and app termination/relaunch.
- Integration tests with mocked Google Places responses and notification delivery.
- Privacy review of location retention, logs, API key handling and user deletion controls.
- Run mobile lint, typecheck and tests; follow repository verification instructions.

## Success measure

During a two-week pilot, at least 90% of actual restaurant visits are surfaced in the daily queue, with no more than one false-positive restaurant candidate per day on average; measure owner corrections and review completion rate. Do not claim this target is achieved until measured.

## Devin implementation brief

First deliver a time-boxed technical spike, not the full product:
1. Inspect the existing Expo SDK 58 app and current notification/API architecture.
2. Read the matching Expo SDK 58 documentation and Apple Core Location documentation.
3. Prove whether a supported native Core Location Visits integration can be shipped with the current Expo/EAS setup; document required native configuration and physical-device test results.
4. Validate the Google Places matching approach and key restrictions.
5. Design the privacy-preserving data flow and explicitly resolve the ChatGPT-only review-content hand-off constraint.
6. Return an architecture decision record, risk list, prototype evidence and a phased implementation estimate.

Do not build continuous GPS tracking, add Notion storage, auto-post reviews, or assume direct write access to ChatGPT conversations. Implementation requires the owner to change the linked issue label to `ready-for-devin`.
