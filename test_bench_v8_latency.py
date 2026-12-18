"""Gates for the latency benchmark. Synthetic data only; it must never reach a provider."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bench_v8_latency as bench


class FixtureTests(unittest.TestCase):
    def test_fixture_is_a_valid_review_table_that_cancels_to_zero(self):
        raw = bench.fixture(20)
        lines = raw.decode().strip().split("\n")
        self.assertEqual(lines[0], "amount,vat")
        self.assertEqual(len(lines), 21)
        from decimal import Decimal
        total = sum(Decimal(line.split(",")[0]) for line in lines[1:])
        self.assertEqual(total, Decimal(0))

    def test_odd_row_counts_round_down_to_whole_pairs(self):
        self.assertEqual(len(bench.fixture(21).decode().strip().split("\n")), 21)


class SafetyTests(unittest.TestCase):
    def test_no_provider_tool_is_reachable(self):
        provider = ("v8_prepare_review", "v8_review_result", "v8_prepare_question",
                    "v8_question_result", "v7_local_claude_review", "v7_triple_verification")
        for name in provider:
            self.assertNotIn(name, bench.ALLOWED, name)
        for name in bench.WORKLOAD:
            self.assertIn(name, bench.ALLOWED, name)

    def test_a_tool_outside_the_allowlist_is_refused_before_it_is_sent(self):
        transport = bench.InProcess()
        with patch.object(transport, "send", side_effect=AssertionError("must not send")) as send:
            with self.assertRaises(ValueError):
                transport.call("v8_prepare_review", transfer_ref="x")
            send.assert_not_called()

    def test_an_external_call_in_a_reply_fails_the_run(self):
        transport = bench.InProcess()
        reply = {"result": {"isError": False,
                            "content": [{"type": "text", "text": json.dumps({"external_calls": 1})}]}}
        with patch.object(transport, "send", return_value=reply):
            with self.assertRaises(RuntimeError):
                transport.call("v8_status")


class PercentileTests(unittest.TestCase):
    def test_nearest_rank_on_small_samples(self):
        self.assertIsNone(bench.percentile([], 0.9))
        self.assertEqual(bench.percentile([5.0], 0.9), 5.0)
        self.assertEqual(bench.percentile([1.0, 2.0], 0.5), 1.0)
        self.assertEqual(bench.percentile(list(range(1, 11)), 0.9), 9)
        self.assertEqual(bench.percentile(list(range(1, 11)), 1.0), 10)

    def test_summary_separates_failures_from_timings(self):
        out = bench.summarize({"op": [(10.0, None), (30.0, None), (1.0, "RuntimeError: WORKER_BUSY")]})
        self.assertEqual(out["op"]["calls"], 3)
        self.assertEqual(out["op"]["ok"], 2)
        self.assertEqual(out["op"]["errors"], 1)
        self.assertEqual(out["op"]["error_kinds"], ["RuntimeError: WORKER_BUSY"])
        # A refused call must not be counted as a fast one.
        self.assertEqual(out["op"]["min_ms"], 10.0)
        self.assertEqual(out["op"]["max_ms"], 30.0)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.patch = patch.dict(os.environ, {"CLOUD_V7_EXCHANGE": "approved",
                                             "CLOUD_MEDIA_PREVIEW": "disabled"})
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_both_transports_report_the_same_operations_and_release_the_fixture(self):
        import v7_mcp_adapter as v7
        before = set(v7.STATE)
        report = bench.run([1], 1, 20, None, ("in_process", "loopback_http"))
        self.assertEqual(report["contract"], "ask-claude-v8.1")
        self.assertEqual(report["provider_calls"], 0)
        self.assertEqual(set(report["transports"]), {"in_process", "loopback_http"})
        for runs in report["transports"].values():
            self.assertEqual(len(runs), 1)
            self.assertEqual(set(runs[0]["operations"]), set(bench.WORKLOAD))
            self.assertEqual(runs[0]["calls"], len(bench.WORKLOAD))
            for stats in runs[0]["operations"].values():
                self.assertEqual(stats["errors"], 0, stats)
        # Staged fixtures are released, so a benchmark run leaves no transfer behind.
        self.assertEqual(set(v7.STATE) - before, set())

    def test_loopback_picks_a_free_port_and_never_claims_18765(self):
        with bench.Loopback(None) as transport:
            self.assertNotEqual(transport.port, 18765)
            self.assertEqual(transport.call("v8_status")["contract"], "ask-claude-v8.1")

    def test_table_prints_the_error_code_next_to_the_count(self):
        report = {"transports": {"in_process": [{"concurrency": 8, "repeat": 1, "calls": 8,
                   "wall_seconds": 1.0, "calls_per_second": 8.0,
                   "operations": {"v7_analyze_file": {"calls": 8, "ok": 1, "errors": 7,
                    "error_kinds": ["RuntimeError: WORKER_BUSY"], "min_ms": 1.0,
                    "p50_ms": 1.0, "p90_ms": 1.0, "max_ms": 1.0}}}]}}
        out = bench.table(report)
        self.assertIn("WORKER_BUSY", out)
        self.assertIn("v7_analyze_file", out)

    def test_cli_writes_a_json_report_and_rejects_bad_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "out.json"
            with patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(bench.main(["--concurrency", "1", "--repeat", "1", "--rows", "20",
                                             "--mode", "in_process", "--json", str(path)]), 0)
            written = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(written["fixture_rows"], 20)
            self.assertIn("in_process", written["transports"])
        for bad in (["--concurrency", "0"], ["--repeat", "0"], ["--rows", "1"]):
            with patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit):
                bench.main(bad + ["--mode", "in_process"])


if __name__ == "__main__":
    unittest.main()
