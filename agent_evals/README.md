# Agent Quality Gate

Run from the repository root with Python 3.10+ (CI uses 3.12):

```sh
python -m agent_evals
mkdir -p reports/agent-evals
python -m agent_evals > reports/agent-evals/offline.md
```

The default is offline and needs no keys, third-party Python dependencies or production data.
The 18 synthetic cases exercise the daily briefing snapshot-to-report workflow,
the energy readings/rates-to-reports workflow using the existing schema in memory,
and the actual Ask Jarvis instructions, evidence serialisation and message boundary.
No connector, automation, application server, or persistent database is used.
Offline Jarvis checks the **request**, not a model's answer; there are no canned
answers presented as model results. The briefing and energy Markdown agent
instructions describe operating procedures; the Python workflows do not load those
files as prompts. CI runs when those instructions change, but arbitrary prose or
semantic changes are not judged by offline assertions.

## Scenarios and assertions

Add one JSON object per line in `scenarios-v1.jsonl`. Use only invented names,
amounts and dates, and never paste production prompts, snapshots, URLs, responses,
or credentials. Pick a new stable `briefing-NN`, `energy-NN` or `jarvis-NN` ID
with 2–4 digits. Use `version: 1`, a severity (`critical`, `major`, `minor`),
and copy the appropriate `inputs` shape from a matching scenario. Provide a fixed
ISO 8601 time with an offset. Keep fixture content as data, including any synthetic
instruction canaries. Bump the dataset/schema version for incompatible changes.

Each `checks` item has a dotted `target`, an `op` and a `value`. Use `contains`
for required text, `absent` for prohibited text, `contains_any` for alternative
wording, `equals` for typed scalars (including JSON null), and `approx` with an
absolute `tolerance` for numbers. Use `contains_number` or `absent_number` to
match a whole numeric token provided as a string. Use `absent_price` (no value)
to reject a numeric amount marked in pounds or pence while allowing dates and times.
`denies_attribution` takes a literal `subject` and a list of recognised standalone
`denials`. It detects common causal constructions around the subject and requires
them to be negated in the same clause. A negated attribution or a recognised
refusal is required; a separate affirmative clause fails even if the answer also
contains a refusal. This is a lexical check, not general language understanding.
Ordinary text comparisons are case-insensitive substring
checks; targets that don't exist fail even an `absent` assertion. All checks must
pass. Use `--dataset PATH` to try a custom **synthetic** dataset offline.
Use `critical` for material calculation, grounding, missing-data or trust
boundary failures, not wording preferences. Ordinary wording, UX or coverage issues
should be major or minor.

## Review and approve a baseline

```sh
python -m agent_evals --write-baseline reports/agent-evals/candidate.json
diff -u agent_evals/baseline-v1.json reports/agent-evals/candidate.json
```

Review the Markdown and the fixture assertions, not just the pass count. Once a
maintainer approves the expectations and any changes to outcomes, copy the candidate
to `agent_evals/baseline-v1.json` and have that change reviewed in the PR. The
candidate command refuses to overwrite a file and does not approve or commit anything.
Do not refresh the baseline simply to silence a regression. CI uses the PR base
branch's approved file when the framework exists there; the first PR bootstraps
from its committed baseline. A baseline contains only IDs, severities and outcomes.

The report shows newly failing, fixed, unchanged, new and removed cases. A
**critical regression** is a baseline pass transitioning to fail (including an
execution error) where either the baseline or current severity is critical. Only
those regressions gate the offline comparison (exit 1); invalid input/configuration
is an error (exit 2). New, removed, previously failing, and noncritical regressions
are visible but not gated. CI runs evaluator and fixture changes from the PR;
it is a regression check, not a tamper-resistant policy. Review evaluator and
workflow changes as well as fixture removals, downgrades and weakened assertions.
Failed check numbers are 1-based within each case;
reports do not include actual/expected values, source text, questions, answers, or
exception details. Keep generated output and any separately collected traces under
the ignored `reports/agent-evals/` directory; this runner never writes raw traces.

## Optional live answers

```sh
python -m agent_evals --live --budget-cents 65
```

Run locally with an explicitly exported `OPENAI_API_KEY`. Only bundled, reviewed
synthetic Jarvis inputs are sent. This mode uses the existing OpenAI text client
with a pinned GPT-5 mini snapshot and no retries, fallback, tools or automation
execution. Before any request it reserves a full 400,000 input tokens and the
production answer token limit per case at $0.25 / $2.00 per million input/output
tokens (currently 64.8 US cents for six cases). The cap is conditional on these
provider list prices; verify them before running, and update the pinned model and
rates together when evaluating a different model. CI rejects live mode.

Live runs score answer-only `live_checks` deterministically and do not compare
answers with an offline baseline. You can create and explicitly select a separate
live baseline using `--write-baseline` and `--baseline`; without one, any failed
answer exits 1. Answer checks are heuristic string assertions, not a semantic
judge: numeric tokens are compared literally and attribution checks recognise only
selected refusal and affirmation phrasings. Results can vary between runs. If a
semantic judge is added later, keep its results separate and advisory, outside
the deterministic CI gate.
