"""Replay a single response through both metering paths, in either order."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentop.claude_logs import ClaudeLogs
from agentop.codex_logs import CodexLogs
from agentop.engine import Engine
from agentop.providers import parse_json
from agentop.proxy import _record_usage


MODEL = "claude-sonnet-4-6"


class UnifiedAccountingTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(root) / "chat.jsonl"
        self.now = 8000
        self.engine = Engine(budget=0.005, clock=lambda: self.now)
        self.reader = ClaudeLogs(Path(root), self.engine)
        self.reader.poll()

    @staticmethod
    def message(identity, output):
        return dict(id=identity, model=MODEL, usage=dict(input_tokens=1000, output_tokens=output))

    def log(self, identity="msg_shared", output=200):
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(dict(type="assistant", message=self.message(identity, output))) + "\n")
        self.reader.poll()

    def proxy(self):
        self.assertTrue(self.engine.admit("api", MODEL))
        data = json.dumps(self.message("msg_shared", 200)).encode()
        _record_usage(self.engine, "api", parse_json(data, MODEL))

    def assert_one_charge(self):
        state = self.engine.snapshot()
        row, = state["sessions"]
        self.assertEqual(row["id"], "api")
        self.assertFalse(row["read_only"])
        self.assertEqual(row["status"], "tripped")
        self.assertEqual((row["input"], row["output"], row["requests"]), (1000, 200, 1))
        self.assertEqual((row["spent"], row["cost"], row["rpm"]), (0.006,) * 3)
        self.assertEqual(sum(state["second_tokens"]), 1200)
        self.assertEqual(sum(state["minute_tokens"]), 1200)
        self.assertEqual(sum(state["minute_cost"]), 0.006)
        self.assertEqual([e["kind"] for e in state["events"]], ["trip", "usage"])
        self.assertNotIn("msg_shared", json.dumps(state))
        self.assertFalse(self.engine.admit("api", MODEL))

    def test_proxy_then_streaming_log(self):
        self.proxy()
        self.log(output=10)
        self.log()
        self.assert_one_charge()

    def test_log_then_proxy_replaces_all_deltas_even_across_minutes(self):
        self.log(output=10)
        self.now += 75
        self.log()
        self.assertEqual(self.engine.snapshot()["sessions"][0]["status"], "tripped")
        self.proxy()
        self.assert_one_charge()

    def test_unrelated_log_charge_and_fresh_budget_survive_reconciliation(self):
        self.log()
        log_id = self.engine.snapshot()["sessions"][0]["id"]
        self.assertTrue(self.engine.action(log_id, "resume"))
        self.log("msg_other", 10)
        self.proxy()
        s = next(s for s in self.engine.snapshot()["sessions"] if s["id"] == log_id)
        self.assertEqual((s["input"], s["output"], s["requests"]), (1000, 10, 1))
        self.assertEqual(s["spent"], s["cost"])
        self.assertEqual(s["status"], "active")

    def test_no_matching_by_cost_model_or_timestamp_alone(self):
        self.proxy()
        self.log("msg_unrelated")
        self.log(None)
        self.engine.record("other", "gpt-5", 1000, 0, 200, read_only=True, response_id="msg_shared")
        self.assertEqual(sum(self.engine.snapshot()["minute_tokens"]), 4800)

    def test_usage_and_cache_savings_rollback_with_identical_neighbours(self):
        for mid in ("msg_separate", "msg_shared"):
            self.engine.record("local", MODEL, 1000, 400, 200, 100, write_1h_tokens=200,
                               response_id=mid, read_only=True)
        self.proxy()
        state = self.engine.snapshot()
        log, = [s for s in state["sessions"] if s["read_only"]]
        self.assertEqual((log["input"], log["cached"], log["cache_write"]), (1000, 400, 300))
        self.assertEqual((log["tpm"], log["rpm"]), (1200, log["cost"]))
        self.assertAlmostEqual(log["cache_saved"], 0.000405)
        self.assertEqual(state["cache_saved"], log["cache_saved"])

    def test_mirrored_tool_failure_does_not_duplicate_alert_or_suppress_admission_gate(self):
        for proxy_first in (True, False):
            e = Engine(error_limit=1)
            failure = [("tool_1", "TS2322")]
            if not proxy_first:
                e.observe("log", MODEL, failure)
            self.assertFalse(e.admit("api", MODEL, failure))
            e.observe("log", MODEL, failure)
            snap = e.snapshot()
            row, = snap["sessions"]
            self.assertEqual((row["id"], row["errors"], row["blocked"]), ("api", 1, 1))
            self.assertEqual([a["kind"] for a in snap["events"]], ["block", "trip", "error"])

    def test_codex_matches_only_explicit_response_for_a_single_call(self):
        path = self.path.with_name("rollout-synthetic.jsonl")
        watcher = CodexLogs(path.parent, self.engine)
        watcher.poll()
        self.engine.record("api", "gpt-5", 100, 0, 20, event_id="resp_1")
        for count, rid in ((100, "resp_1"), (200, None), (400, "resp_1")):
            info = dict(last_token_usage=dict(input_tokens=100, output_tokens=20),
                        total_token_usage=dict(input_tokens=count, output_tokens=count // 5))
            payload = dict(type="token_count", model="gpt-5", info=info, response_id=rid)
            with path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(dict(type="event_msg", payload=payload)) + "\n")
            watcher.poll()
        self.assertEqual(sum(self.engine.snapshot()["minute_tokens"]), 480)

    def test_identity_state_is_bounded_even_for_streaming_updates(self):
        with patch("agentop.engine._ID_LIMIT", 4):
            for i in range(50):
                self.engine.record("log", MODEL, 1, 0, 0, response_id="msg_repeat", read_only=True)
                self.engine.record("api", MODEL, 1, 0, 0, event_id=f"msg_{i}")
        self.assertEqual(len(self.engine._proxy_ids), 4)
        self.assertEqual(sum(map(len, self.engine._log_entries.values())), 4)
