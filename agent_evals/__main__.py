import argparse
import os
import sys
from pathlib import Path

from command_centre import assistant

from .adapters import TextProvider, WorkflowAdapter
from .evaluation import baseline_json, compare, evaluate, load_baseline, markdown_report
from .schema import ValidationError, load_dataset, require

ROOT = Path(__file__).parent
DATASET = ROOT / "scenarios-v1.jsonl"
BASELINE = ROOT / "baseline-v1.json"
LIVE_MODEL = "gpt-5-mini-2025-08-07"
INPUT_CONTEXT_TOKENS = 400_000
INPUT_USD_CENTS_PER_MILLION = 25
OUTPUT_USD_CENTS_PER_MILLION = 200


def _live_provider(budget_cents: int | None, cases: int) -> TextProvider:
    require(not (os.getenv("CI") or os.getenv("GITHUB_ACTIONS")), "live evaluation is disabled in CI")
    require(budget_cents is not None and budget_cents > 0, "live mode requires a positive --budget-cents")
    ceiling = cases * (
        INPUT_CONTEXT_TOKENS * INPUT_USD_CENTS_PER_MILLION + assistant.MAX_ANSWER_TOKENS * OUTPUT_USD_CENTS_PER_MILLION
    )
    require(ceiling <= budget_cents * 1_000_000, "budget cannot cover the maximum live run cost")
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    require(bool(key), "live mode requires OPENAI_API_KEY")
    from instagram_agent.openai_client import OpenAIClient

    return OpenAIClient(key, text_model=LIVE_MODEL, timeout=30, retries=0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the synthetic agent quality gate.")
    parser.add_argument("--dataset", type=Path, help="Custom synthetic JSONL dataset (offline only)")
    parser.add_argument("--baseline", type=Path, help="Approved JSON baseline for this mode")
    parser.add_argument("--write-baseline", type=Path, help="Write an unapproved candidate for human review")
    parser.add_argument("--live", action="store_true", help="Opt in to billed live Jarvis answer evaluation")
    parser.add_argument("--budget-cents", type=int, help="Maximum estimated USD cents for the entire live run")
    args = parser.parse_args(argv)
    mode = "live" if args.live else "offline"
    try:
        require(not args.live or args.dataset is None, "live mode accepts only the bundled synthetic dataset")
        require(args.live or args.budget_cents is None, "--budget-cents requires --live")
        scenarios = load_dataset(args.dataset or DATASET)
        baseline_path = args.baseline or (None if args.live else BASELINE)
        baseline = load_baseline(baseline_path, mode=mode) if baseline_path is not None else {}
        if args.write_baseline is not None:
            require(args.write_baseline.parent.is_dir(), "baseline candidate parent must be an existing directory")
            require(not os.path.lexists(args.write_baseline), "baseline candidate already exists")
        provider = None
        semantic_cases = {}
        if args.live:
            cases = sum(bool(scenario.live_checks) for scenario in scenarios)
            require(cases > 0, "dataset has no live checks")
            semantic_cases = {
                scenario.id: len(scenario.semantic_checks) for scenario in scenarios if scenario.semantic_checks
            }
            semantic_only = {
                scenario.id for scenario in scenarios if scenario.semantic_checks and not scenario.live_checks
            }
            baseline = {identifier: entry for identifier, entry in baseline.items() if identifier not in semantic_only}
            provider = _live_provider(args.budget_cents, cases)
        results = evaluate(scenarios, WorkflowAdapter(provider), live=args.live)
        comparisons = compare(results, baseline)
        sys.stdout.write(markdown_report(comparisons, baseline, live=args.live, semantic_cases=semantic_cases))
        if args.write_baseline:
            require(not any(result.execution_error for result in results), "cannot record adapter execution errors")
            with args.write_baseline.open("x", encoding="utf-8") as stream:
                stream.write(baseline_json(results, mode=mode))
    except ValidationError as exc:
        print(f"Evaluation configuration error: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("Could not write evaluation output.", file=sys.stderr)
        return 2
    if args.live and baseline_path is None:
        return int(any(not result.passed for result in results))
    return int(any(row.critical_regression for row in comparisons))


if __name__ == "__main__":
    raise SystemExit(main())
