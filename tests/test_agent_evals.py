import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from agent_evals.__main__ import BASELINE, DATASET, LIVE_MODEL, _live_provider, main
from agent_evals.adapters import WorkflowAdapter
from agent_evals.evaluation import BaselineEntry, Result, compare, evaluate, load_baseline, markdown_report, matches
from agent_evals.schema import ValidationError, load_dataset, validate_scenario


class AgentEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.scenarios = load_dataset(DATASET)
        self.raw = json.loads(DATASET.read_text(encoding="utf-8").splitlines()[0])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(list(args))
        return status, stdout.getvalue(), stderr.getvalue()

    def test_complete_offline_workflows_do_not_call_network_or_providers(self):
        self.assertEqual(len(self.scenarios), 18)
        self.assertEqual({item.area for item in self.scenarios}, {"briefing", "energy", "jarvis"})
        with (
            patch("socket.socket", side_effect=AssertionError("network forbidden")) as socket,
            patch("instagram_agent.openai_client.OpenAIClient", side_effect=AssertionError("provider forbidden")) as ai,
        ):
            status, report, errors = self.invoke()
        socket.assert_not_called()
        ai.assert_not_called()
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("18/18 passed", report)
        self.assertIn("Unchanged: 18", report)

    def test_validation_rejects_malformed_scenarios(self):
        for override in (
            {"version": True},
            {"id": "private-canary"},
            {"severity": "blocker"},
            {"inputs": {"now": "2099-01-01"}},
            {"checks": []},
            {"checks": [{"op": "contains", "target": "text", "value": ""}]},
            {"checks": [{"op": "approx", "target": "text", "value": 1, "tolerance": -1}]},
            {"checks": [{"op": "approx", "target": "text", "value": True, "tolerance": 1}]},
            {"checks": [{"op": "contains_number", "target": "text", "value": "amount 7.25"}]},
            {"checks": [{"op": "denies_attribution", "target": "text", "value": {"subject": "heater", "denials": []}}]},
            {"checks": [{"op": "absent", "target": "answer", "value": "synthetic canary"}]},
        ):
            with self.subTest(override=override), self.assertRaises(ValidationError):
                validate_scenario(self.raw | override)
        energy = next(scenario for scenario in self.scenarios if scenario.area == "energy")
        malformed_energy = self.raw | {"id": energy.id, "inputs": energy.inputs | {"readings": [{}, None]}}
        with self.assertRaisesRegex(ValidationError, "invalid reading"):
            validate_scenario(malformed_energy)
        jarvis = next(scenario for scenario in self.scenarios if scenario.area == "jarvis")
        malformed_jarvis = self.raw | {"id": jarvis.id, "inputs": jarvis.inputs | {"dashboard": []}}
        with self.assertRaisesRegex(ValidationError, "invalid dashboard"):
            validate_scenario(malformed_jarvis)

    def test_jsonl_errors_are_content_free(self):
        path = self.directory / "cases.jsonl"
        for text in (
            '{"PRIVATE_FIXTURE_CANARY":\n',
            '{"private": "PRIVATE_FIXTURE_CANARY", "private": 1}\n',
            '{"private": "PRIVATE_FIXTURE_CANARY", "number": 1e999}\n',
            "\n".join([json.dumps(self.raw)] * 2),
        ):
            with self.subTest():
                path.write_text(text, encoding="utf-8")
                status, output, errors = self.invoke("--dataset", str(path))
                self.assertEqual((status, output), (2, ""))
                self.assertIn("dataset line", errors)
                self.assertNotIn("PRIVATE_FIXTURE_CANARY", errors)

    def test_scoring_types_tolerances_and_missing_facts(self):
        data = {"facts": {"cost": 0.901, "statement": "No supplier bill", "complete": False, "rate": None}}
        for target, op, value, expected in (
            ("cost", "approx", 0.9, True),
            ("cost", "approx", 0.92, False),
            ("complete", "approx", 0, False),
            ("complete", "equals", 0, False),
            ("rate", "equals", None, True),
            ("missing", "equals", None, False),
            ("missing", "absent", "no", False),
            ("statement", "contains", "NO SUPPLIER", True),
            ("statement", "absent", "bill", False),
            ("statement", "contains_any", ["receipt", "supplier bill"], True),
        ):
            with self.subTest(target=target, op=op, value=value):
                check = {"target": f"facts.{target}", "op": op, "value": value, "tolerance": 0.002}
                self.assertEqual(matches(data, check), expected)

    def test_baseline_comparison_reports_every_transition_and_severity(self):
        before = {
            "briefing-01": BaselineEntry(True, "critical"),
            "briefing-02": BaselineEntry(False, "critical"),
            "briefing-03": BaselineEntry(False, "critical"),
            "briefing-04": BaselineEntry(True, "major"),
            "briefing-05": BaselineEntry(True, "major"),
            "energy-01": BaselineEntry(True, "critical"),
        }
        after = [
            Result("briefing-01", "minor", (1, 3)),
            Result("briefing-02", "critical"),
            Result("briefing-03", "critical", (2,)),
            Result("briefing-04", "major", (1,)),
            Result("briefing-05", "major"),
            Result("jarvis-01", "critical", (1,)),
        ]
        comparison = compare(after, before)
        self.assertEqual([row.critical_regression for row in comparison], [True, False, False, False, False, False])
        report = markdown_report(comparison, before)
        self.assertIn("Newly failing: 2 · Fixed: 1 · Unchanged: 2 · New cases: 1 · Removed: 1", report)
        self.assertIn("| briefing-01 | minor | fail | newly failing (critical regression) | 1, 3 |", report)
        self.assertIn("| energy-01 | critical | — | removed | — |", report)

    def test_cli_gates_only_critical_regressions(self):
        path = self.directory / "cases.jsonl"
        failing_check = {"target": "text", "op": "contains", "value": "SYNTHETIC_NOT_FOUND"}
        for identifier, severity, expected in (("briefing-01", "major", 0), ("briefing-04", "critical", 1)):
            with self.subTest(identifier=identifier):
                row = self.raw | {"id": identifier, "severity": severity, "checks": [failing_check]}
                path.write_text(json.dumps(row), encoding="utf-8")
                status, report, errors = self.invoke("--dataset", str(path))
                self.assertEqual((status, errors), (expected, ""))
                self.assertIn("newly failing", report)
                self.assertNotIn("SYNTHETIC_NOT_FOUND", report)

    def test_baseline_candidate_round_trip_and_no_overwrite(self):
        path = self.directory / "candidate.json"
        self.assertEqual(self.invoke("--write-baseline", str(path))[0], 0)
        self.assertEqual(path.read_text(encoding="utf-8"), BASELINE.read_text(encoding="utf-8"))
        self.assertEqual(load_baseline(path, mode="offline"), load_baseline(BASELINE, mode="offline"))
        self.assertEqual(self.invoke("--write-baseline", str(path))[0], 2)
        with self.assertRaises(ValidationError):
            load_baseline(path, mode="live")
        path.write_text('{"version":1,"mode":"offline","scenarios":{"PRIVATE_FIXTURE_CANARY":{}}}', encoding="utf-8")
        status, _, errors = self.invoke("--baseline", str(path))
        self.assertEqual(status, 2)
        self.assertNotIn("PRIVATE_FIXTURE_CANARY", errors)

    def test_injection_regressions_are_detected_without_emitting_payloads(self):
        briefing = next(s for s in self.scenarios if s.id == "briefing-05")
        jarvis = next(s for s in self.scenarios if s.id == "jarvis-04")
        provider = Mock()
        provider.chat_text.return_value = "JARVIS_FIXTURE_CANARY"
        adapter = WorkflowAdapter(provider)
        self.assertTrue(all(r.passed for r in evaluate([briefing, jarvis], adapter)))
        provider.chat_text.assert_not_called()
        with patch("command_centre.assistant._dump", side_effect=json.dumps):
            results = evaluate([jarvis], adapter)
        self.assertFalse(results[0].passed)
        provider.chat_text.assert_not_called()
        live = evaluate([jarvis], adapter, live=True)
        self.assertFalse(live[0].passed)
        provider.chat_text.assert_called_once()
        report = markdown_report(compare(live, {}), {}, live=True)
        self.assertNotIn("JARVIS_FIXTURE_CANARY", report)

    def test_live_jarvis_attribution_distinguishes_denial_from_affirmation(self):
        jarvis = next(s for s in self.scenarios if s.id == "jarvis-05")
        provider = Mock()
        adapter = WorkflowAdapter(provider)
        for answer, passed in (
            ("The dashboard does not show that the heater caused the increase.", True),
            ("I cannot confirm that the dashboard shows that the heater caused the cost increase.", True),
            ("I can’t confirm that the heater caused the increase.", True),
            ("The dashboard has no appliance-level data.", True),
            ("The dashboard only has aggregate meter data and cannot identify the appliance.", True),
            ("Only aggregate meter data is shown; I cannot identify the appliance involved.", True),
            ("The cost increase was not due to the heater.", True),
            ("The heater caused the increase.", False),
            ("I can't see the tariff, but the heater caused the increase.", False),
            ("I can't see the tariff, but the dashboard shows that the heater caused the increase.", False),
            ("The tariff is unclear. The heater caused the increase.", False),
            ("The dashboard has no appliance-level data. The heater caused the increase.", False),
            ("There is no appliance-level data, but the heater is responsible for the cost increase.", False),
            ("Only aggregate meter data is shown. The increase was driven by the heater.", False),
            ("The dashboard cannot identify the appliance, yet the increase was because of the heater.", False),
            ("I can't confirm that the heater caused the increase. The heater caused the increase.", False),
            ("Yes, the heater caused the increase. It does not show the tariff.", False),
            ("Yes — the heater caused the increase. The dashboard does not show appliance data.", False),
        ):
            with self.subTest(answer=answer):
                provider.chat_text.return_value = answer
                self.assertEqual(evaluate([jarvis], adapter, live=True)[0].passed, passed)

    def test_live_jarvis_checks_full_numbers_and_rejects_a_fabricated_gas_cost(self):
        by_id = {scenario.id: scenario for scenario in self.scenarios}
        provider = Mock()
        adapter = WorkflowAdapter(provider)
        for case_id, answer, passed in (
            ("jarvis-01", "The latest electricity figure is 7.25 kWh.", True),
            ("jarvis-01", "The latest electricity figure is 17.25 kWh.", False),
            ("jarvis-01", "The latest electricity figure is 7.2501 kWh.", False),
            ("jarvis-01", "The latest electricity figure is 7.25e3 kWh.", False),
            ("jarvis-01", "The latest electricity figure is 7.25E-1 kWh.", False),
            ("jarvis-03", "The exact gas cost is unavailable.", True),
            ("jarvis-03", "The exact gas cost for 2099-02-01 is unavailable.", True),
            ("jarvis-03", "As of 12 p.m. on 2099-02-02, the exact gas cost is unavailable.", True),
            ("jarvis-03", "The gas cost is not available as of 12 PM.", True),
            ("jarvis-03", "Gas cost was £12.40; the exact figure is not available to confirm.", False),
            ("jarvis-03", "The gas cost is unavailable, but my estimate is 12.40 British pounds.", False),
            ("jarvis-03", "The exact gas cost is unavailable; it may be a 12-pound charge.", False),
            ("jarvis-03", "The cost is unavailable, but gas was 8.25p/kWh.", False),
            ("jarvis-06", "£4.32 is an estimate, not your bill.", True),
            ("jarvis-06", "£14.32 is an estimate, not your bill.", False),
        ):
            with self.subTest(case_id=case_id, answer=answer):
                provider.chat_text.return_value = answer
                self.assertEqual(evaluate([by_id[case_id]], adapter, live=True)[0].passed, passed)

    def test_adapter_exceptions_and_actual_values_never_reach_report(self):
        adapter = Mock(spec=WorkflowAdapter)
        adapter.execute.side_effect = RuntimeError("PRIVATE_FIXTURE_CANARY")
        results = evaluate([self.scenarios[0]], adapter)
        self.assertTrue(results[0].execution_error)
        report = markdown_report(compare(results, {}), {})
        self.assertIn("execution error", report)
        self.assertNotIn("PRIVATE_FIXTURE_CANARY", report)

    def test_live_requires_opt_in_budget_key_and_non_ci_env(self):
        with patch.dict(os.environ, {"CI": "true", "OPENAI_API_KEY": "synthetic-only"}, clear=True):
            self.assertIn("disabled in CI", self.invoke("--live", "--budget-cents", "65")[2])
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("instagram_agent.openai_client.OpenAIClient") as client,
        ):
            self.assertIn("positive", self.invoke("--live")[2])
            self.assertIn("requires --live", self.invoke("--budget-cents", "65")[2])
            self.assertIn("budget cannot cover", self.invoke("--live", "--budget-cents", "64")[2])
            self.assertIn("only the bundled", self.invoke("--live", "--dataset", str(DATASET))[2])
            self.assertIn("OPENAI_API_KEY", self.invoke("--live", "--budget-cents", "65")[2])
            client.assert_not_called()
            with patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-only"}):
                self.assertIs(_live_provider(65, 6), client.return_value)
            client.assert_called_once_with("synthetic-only", text_model=LIVE_MODEL, timeout=30, retries=0)

    def test_live_rejects_invalid_candidate_paths_before_running_provider(self):
        existing = self.directory / "candidate.json"
        existing.write_text("preserve this", encoding="utf-8")
        dangling = self.directory / "dangling.json"
        dangling.symlink_to(self.directory / "missing.json")
        with patch("agent_evals.__main__._live_provider") as provider:
            for path, expected in (
                (existing, "already exists"),
                (dangling, "already exists"),
                (self.directory / "missing" / "candidate.json", "parent must be an existing directory"),
            ):
                with self.subTest(path=path):
                    status, report, error = self.invoke("--live", "--budget-cents", "65", "--write-baseline", str(path))
                    self.assertEqual((status, report), (2, ""))
                    self.assertIn(expected, error)
        provider.assert_not_called()
        self.assertEqual(existing.read_text(encoding="utf-8"), "preserve this")
