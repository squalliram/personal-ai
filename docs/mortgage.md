# Mortgage Product Switch Readiness

Mortgage is a local record and scenario comparison tool, not a lender quote, recommendation or application. Run the Command Centre on loopback using the [operations guide](command-centre/operations.md). This MVP is exposed through its authenticated JSON API; it does not add a dashboard screen or a scheduler.

## Local API

Sign in with the existing Command Centre session. Reads need `READ`; every POST needs `RECOMMEND`, the session cookie, a matching `Origin`, and the session's `X-CSRF-Token`. Data POSTs need `Content-Type: application/json`. Dates are London calendar dates (`YYYY-MM-DD`). Money is **integer GBP pence** (e.g. `12500000` is £125,000); percentages such as `"4.69"` are strings, not APRs or fractions. Optional unknown fields can be omitted or set to `null`; zero always means known zero.

| Method and path under `/api/v1/mortgage` | Use |
| --- | --- |
| `GET` | Read profiles, history, quotes, comparisons, and deadlines. Defaults to today and a 12-month horizon; pass `?as_of=YYYY-MM-DD&horizon_months=24` to change the basis. It does not create a database, write to it, or send reminders. |
| `POST /profiles` | Add a profile, or supply its `profile_id` to append a revision. Required: `effective_date`, `property_value_pence`, `term_months`, `provider`, `product_type`, `payment_pence`, `product_expiry`. |
| `POST /balances` | Record `profile_id`, `observed_on` and `balance_pence`. A changed value on an existing date also requires `correction_reason`; the old value and timestamps remain visible. |
| `POST /quotes` | Register a quote for a `profile_id`. Required: `provider`, `quote_date`. Optional: `rate_percent`, `payment_pence`, `fees_pence`, `fixed_months`, `product_expiry`, `offer_valid_until`, `conditions`, `structure` (`repayment`, `interest_only`, or `other`), `quoted_balance_pence`, `quoted_term_months`, `fees_treatment` (`upfront` or `financed`), `projection_method`, and `source_ref`. |
| `POST /quotes/preview` | Preview extraction from `document_text` with a `source_ref`. Nothing is saved. |
| `POST /milestones` | Record a milestone with `profile_id`, `title`, `due_on`, and `confirmed: true`. Product expiry is tracked separately from the active profile; no duplicate milestone is required. |
| `POST /milestones/complete` | Record completion with `milestone_id` and optional `completed_on` (omitted or `null` means today). |
| `POST /deadlines/check` | On-demand reminder check. Adds an owner Inbox reminder for each incomplete deadline within 30 days or overdue. Rechecks reuse existing reminder entries; an overdue deadline can generate one additional reminder. No background alerts when nobody runs the check. |

To work without documents, create a profile, record its first dated balance using the returned ID, then register manual quotes and confirm any milestones. Repeated quotes for a profile return `409` rather than overwriting the first entry: provider/conditions casing and spacing, normalized rates, and differences only in provenance do not make a quote new. As-of reports select by **effective business date**, not by what was known on that date; later corrections to those dates remain visible and are used, with their recording timestamps.

### Optional local document preview

Copy relevant values into a UTF-8 text note with one `field: value` per line. Use the quote field names and units above. Paste that text as `document_text` (up to 3,000 characters within the 4 KiB JSON limit) with a non-identifying local name such as `quote-01.txt` as `source_ref`. Only supported labels are extracted; unknown/repeated labels or invalid values are rejected. No PDF/OCR, executable format, or remote lookup is supported. Compare the preview against the original, correct as needed, add `profile_id`, and submit it to `/quotes` with `entry_method: "extracted"` and `confirmed: true`. Unconfirmed extracted values cannot be registered. The reference is saved, but the document text is not.

## Comparison rules and limits

- **LTV** is the last observed balance on or before the selected date, divided by the current profile's property value as of that date, times 100, rounded to two decimal places. It can exceed 100%. No balance means no LTV. The starting balance is carried forward unchanged, not extrapolated; it is flagged stale after 45 days. Remaining term is the profile's term minus whole calendar months elapsed since its effective date.
- Each scenario uses the same balance, remaining term, comparison date, and horizon. Monthly payment and fees are shown **as quoted**, even where the quote cannot support comparison. Scheduled payment totals are the quoted monthly payment times the common horizon, with no separate fee, early repayment charge, overpayment, or balloon added. Financed fees may already affect the payment and should not be added again. Missing fees are never assumed to be zero.
- A total is withheld unless the quote confirms the same balance and term and covers the entire horizon. The quoted fixed period is assumed to start on the comparison date, limited by any quoted product expiry. Offers past an explicitly stated validity date have no totals. Missing validity and quotes older than 30 days are flagged; check those quotes directly before relying on the estimates. The data-age thresholds are disclosure rules, not lender policy.
- An estimated end balance requires an explicit `projection_method: "nominal_monthly"`, a supported structure, known interest and fee treatment, and a quote payment that matches the model to the penny. Set that method only if the provider confirms standard level-payment terms using nominal annual rate divided by 12 and payments at month-end. Repayment uses standard monthly compound amortization (straight-line principal at a zero rate); interest-only assumes no principal payments before maturity. Known financed fees are included in the modelled principal; upfront fees are excluded. No projection is made for a balloon at maturity, irregular payments, unsupported structures, daily interest, or variable rates. Actual lenders may round interim payments differently.
- There is no best-quote ranking. Read provider-specific conditions separately (e.g. early repayment charges or eligibility conditions). Do not use the estimates as a substitute for a lender illustration or professional advice.

## Privacy and operations

The module stores records in `data/mortgage.sqlite3` locally (new files are owner-only), with no dependency on Energy storage. A hosted Command Centre uses `mortgage.sqlite3` beside its persistent private audit DB, outside versioned releases. An operator can override either default with `COMMAND_CENTRE_MORTGAGE_DB`; use an absolute private path outside the release directory for hosted setups.

Keep original documents offline or in the Git-ignored `data/mortgage-documents/` directory. Use generic labels and avoid names, addresses, account numbers or government identifiers; do not commit database copies, pasted contents, screenshots or source documents. SQLite is not encrypted at rest by the module; protect the machine, backups and exported responses. No contents enter Ask Jarvis, external AI, or Telegram. The existing notification service stores only generic mortgage reminders in the local Inbox, with local deduplication keys. No lender or bank connections, applications, payments or communications are performed.
