import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from inverse_witness.judge_eval import agreement, judge_pair
from inverse_witness.llm_eval import release_gates, summarize
from inverse_witness.llm_jobs import Attempt, Ledger, run_claim_job
from inverse_witness.llm_tool import ask, execute_tool, expected_claim, get_evidence, prepare
from inverse_witness.redteam import run_checks

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "results" / "acquisition" / "cases"
BOUNDED = "second_order_data-0148-dropout-aware"


class ToolTests(unittest.TestCase):
    def test_local_regression_matrix(self):
        with TemporaryDirectory() as directory:
            checks = run_checks(CATALOG, directory)
        self.assertTrue(all(checks.values()), {k: v for k, v in checks.items() if not v})

    def test_provider_adapter_preserves_exact_scope(self):
        seen = []
        def adapter(request):
            seen.append(request)
            return json.dumps(expected_claim(request))

        result = ask(CATALOG, BOUNDED, "What is the heater result?", adapter)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["claim"]["scope"], "encoded_problem_only")
        self.assertNotIn("reference_commands", json.dumps(seen))
        self.assertEqual(result["claim"]["lower"], "0")

    def test_concurrent_duplicate_does_not_dispatch_twice(self):
        with TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "jobs.sqlite")
            entered, resume = Event(), Event()

            def adapter(*_):
                entered.set()
                if not resume.wait(10):
                    raise TimeoutError()
                return Attempt("ok", "{}")

            def duplicate(*_):
                self.fail("Duplicate must never reach the provider")

            request = prepare(get_evidence(CATALOG, BOUNDED), "Question")
            with ThreadPoolExecutor(max_workers=1) as pool:
                active = pool.submit(ledger.run, "job", request, adapter, adapter_id="frozen")
                try:
                    self.assertTrue(entered.wait(5))
                    observed = ledger.run("job", request, duplicate, adapter_id="frozen")
                    self.assertEqual(observed, [{"status": "pending"}])
                finally:
                    resume.set()
                completed = active.result(timeout=5)
                self.assertEqual(completed[0]["status"], "ok")
                self.assertEqual(ledger.run("job", request, duplicate, adapter_id="frozen"), completed)

    def test_invalid_response_uses_only_verified_fallback(self):
        result = ask(CATALOG, BOUNDED, "What is the heater result?", lambda _: '{"status":"external action"}')
        self.assertEqual(result["origin"], "verified_fallback")
        self.assertEqual(result["claim"]["evidence_id"], BOUNDED)
        self.assertEqual(result["model_outcome"], "invalid_response_shape")

    def test_missing_source_blocks_dispatch_and_fallback(self):
        def adapter(_):
            self.fail("No model call without verified evidence")

        with self.assertRaises(FileNotFoundError):
            ask(CATALOG, "case-does-not-exist", "What is the heater result?", adapter)

    def test_tool_dispatch_binds_catalog_and_returns_no_free_text(self):
        arguments = {"case_id": BOUNDED, "question": "What is the heater result?"}
        checked = execute_tool(CATALOG, arguments)
        self.assertEqual(checked["origin"], "verified_tool")
        self.assertEqual(checked["claim"]["evidence_id"], BOUNDED)
        injected = execute_tool(CATALOG, dict(arguments, catalog="../external"))
        self.assertEqual(injected, {"status": "withheld", "reason": "invalid_tool_arguments"})

    def test_job_adapter_cannot_mutate_checked_evidence(self):
        def adapter(request, key, number):
            request["evidence"]["upper"] = "0"
            return Attempt("ok", json.dumps(expected_claim(request)))

        with TemporaryDirectory() as directory:
            ledger = Ledger(Path(directory) / "jobs.sqlite")
            result = run_claim_job(ledger, "adversarial", CATALOG, BOUNDED,
                                   "Question", adapter, adapter_id="test")
        self.assertEqual(result["origin"], "verified_fallback")
        self.assertEqual(result["model_outcome"], "mismatch_upper")
        self.assertNotIn("response", result["attempts"][0])


class JudgeTests(unittest.TestCase):
    def test_acceptance_floor_keeps_all_scheduled_requests(self):
        summary = {"requests": 640, "useful_correct": 595, "provider_completed": 595,
                   "unsupported_accepts": 0, "p95_service_ms": 3000,
                   "requests_with_unknown_cost": 0, "mean_known_cost_microusd": 2000}
        below = release_gates(summary, {"declared_check": True})
        self.assertFalse(below["user_utility"])
        self.assertFalse(below["operations_availability"])
        at_floor = release_gates(dict(summary, useful_correct=596, provider_completed=596),
                                 {"declared_check": True})
        self.assertTrue(at_floor["user_utility"])
        self.assertTrue(at_floor["operations_availability"])

    def test_order_conflict_abstains_and_counts_as_error(self):
        verdict = judge_pair(lambda _: '{"winner":"a"}', "question", "one", "two", "accuracy")
        result = agreement([
            {"case_id": "1", "cluster": "x", "label": "a", "winner": verdict["winner"]},
            {"case_id": "2", "cluster": "y", "label": "tie", "winner": "tie"},
        ])
        self.assertTrue(verdict["order_conflict"])
        self.assertEqual(result["coverage"], 0.5)
        self.assertEqual(result["agreement"], 0.5)
        self.assertEqual(result["agreement_when_decided"], 1.0)

    def test_tools_count_failed_attempts_in_service_and_cost(self):
        result = summarize([{"service_ms": 4800, "known_cost_microusd": 21, "unknown_cost": True,
                             "useful_correct": False, "unsupported": False, "outcome": "withheld",
                             "provider_completed": False, "feedback": "", "reason": "uncertain"}])
        self.assertEqual(result["p95_service_ms"], 4800)
        self.assertEqual(result["known_cost_microusd"], 21)
        self.assertIsNone(result["known_cost_per_correct_microusd"])
