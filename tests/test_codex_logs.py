import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agentop.codex_logs import CodexLogs
from agentop.engine import Engine


def line(event, **payload):
    return (json.dumps({"type": event, "payload": payload}) + "\n").encode()


def usage(total, used=15):
    return line("event_msg", type="token_count", info={
        "total_token_usage": {"total_tokens": total, "input_tokens": total - 50},
        "last_token_usage": {"input_tokens": 120, "cached_input_tokens": 72, "output_tokens": 30},
    }, rate_limits={
        "primary": {"used_percent": used, "window_minutes": 300, "resets_at": 2000},
        "secondary": {"used_percent": 85, "window_minutes": 10080, "resets_at": 5000},
    })


class CodexLogsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "rollout-private-name.jsonl"
        self.engine = Engine(error_limit=2, clock=lambda: 1000)
        self.watcher = CodexLogs(self.root, self.engine)

    def append(self, data):
        with self.file.open("ab") as stream:
            stream.write(data)
        self.watcher.poll()

    def test_preload_uses_event_times_not_modification_order(self):
        def dated(stamp, total, used):
            entry = json.loads(usage(total, used))
            entry["timestamp"] = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
            return (json.dumps(entry) + "\n").encode()

        self.file.write_bytes(dated(800, 150, 1) + dated(980, 300, 3))
        old = self.root / "rollout-old.jsonl"
        old.write_bytes(dated(910, 150, 2))
        os.utime(self.file, (time.time()-30, time.time()-30))
        self.watcher = CodexLogs(self.root, self.engine, since=900)
        self.watcher.poll()
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["quotas"][0]["remaining"], 97)
        self.assertEqual(sum(s["input"] for s in snapshot["sessions"]), 240)
        self.assertEqual(sum(s["spent"] for s in snapshot["sessions"]), 0)
        self.assertEqual(sum(s["tpm"] for s in snapshot["sessions"]), 150)
        self.assertEqual([e["time"] for e in snapshot["events"]], [980, 910])
        self.append(dated(990, 300, 3) + dated(1000, 450, 4))
        self.assertEqual(sum(s["input"] for s in self.engine.snapshot()["sessions"]), 360)

    def test_warm_metadata_then_incremental_usage(self):
        self.append(line("turn_context", model="codex-mini") + usage(10000))
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["sessions"], [])
        self.assertEqual({q["label"]: q["remaining"] for q in snapshot["quotas"]},
                         {"Codex 5h": 85, "Codex 7d": 15})
        self.append(usage(10000, 25))
        self.assertEqual(self.engine.snapshot()["sessions"], [])
        self.append(usage(10150) + usage(10150, 40))
        self.watcher.poll()
        snapshot = self.engine.snapshot()
        session, = snapshot["sessions"]
        self.assertTrue(session["id"].startswith("log-"))
        self.assertNotIn("private-name", json.dumps(snapshot))
        self.assertEqual(session["model"], "codex-mini")
        self.assertEqual((session["input"], session["cached"], session["output"]), (120, 72, 30))
        self.assertEqual(snapshot["quotas"][0]["remaining"], 60)

    def test_new_file_partial_and_rewrite(self):
        self.watcher.poll()
        data = usage(150)
        self.append(b"invalid\n[]\n" + data[:-2])
        self.assertEqual(self.engine.snapshot()["sessions"], [])
        self.append(data[-2:])
        self.assertEqual(self.engine.snapshot()["sessions"][0]["tpm"], 150)
        self.file.write_bytes(usage(150) + usage(300))
        self.watcher.poll()
        self.assertEqual(self.engine.snapshot()["sessions"][0]["tpm"], 300)
        self.file.write_bytes(usage(450))
        self.watcher.poll()
        self.assertEqual(self.engine.snapshot()["sessions"][0]["tpm"], 450)

    def test_errors_are_observed_but_never_block_costs(self):
        self.watcher.poll()

        def failure(call_id):
            return line("response_item", type="function_call_output", call_id=call_id,
                        output="Exit code: 1\nOutput:\nerror TS2322: private text")

        self.append(failure("a") * 2 + failure("b") + failure("c") + usage(150))
        snapshot = self.engine.snapshot()
        session, = snapshot["sessions"]
        self.assertEqual(session["status"], "tripped")
        self.assertIn("TS2322", session["reason"])
        self.assertEqual(session["blocked"], 0)
        self.assertEqual(session["tpm"], 150)
        self.assertNotIn("private text", json.dumps(snapshot))

    def test_oversized_lines_and_recent_date_folder(self):
        self.watcher.poll()
        self.file.write_bytes(usage(50))
        past = time.time() - 3 * 86400
        os.utime(self.file, (past, past))
        folder = self.root / datetime.now(timezone.utc).strftime("%Y/%m/%d")
        folder.mkdir(parents=True)
        self.file = folder / "rollout-session.jsonl"
        self.append(b"x" * (1024 * 1024 + 8) + b"\n" + usage(150))
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual(session["tpm"], 150)

    def test_bad_usage_and_missing_total_tokens(self):
        self.watcher.poll()
        malformed = line("event_msg", type="token_count", info={
            "last_token_usage": {"input_tokens": 1, "cached_input_tokens": 2},
        })
        record = line("event_msg", type="token_count", info={
            "total_token_usage": {"input_tokens": 1000, "output_tokens": 200},
            "last_token_usage": {"input_tokens": 10, "output_tokens": 2},
        })
        self.append(malformed + record + record)
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual(session["tpm"], 12)
        self.assertTrue(session["read_only"])

    def test_resumed_old_date_folder_aborted_turn_deltas_and_token_usage_record_model(self):
        self.watcher.poll()
        # Session started 30 days ago but modified today should still be discovered.
        old_folder = self.root / "2026" / "11" / "15"
        old_folder.mkdir(parents=True)
        resumed = old_folder / "rollout-resumed.jsonl"
        t_rec = (json.dumps({"type": "token_usage_record", "model": "gpt-5.3-codex"}) + "\n").encode()
        ev1 = (json.dumps({
            "type": "event_msg",
            "timestamp": datetime.fromtimestamp(900, timezone.utc).isoformat(),
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {"input_tokens": 1000, "cached_input_tokens": 500, "output_tokens": 200, "total_tokens": 1200},
                    "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 500, "output_tokens": 200},
                },
            },
        }) + "\n").encode()
        # Next turn after an aborted turn: total_token_usage jumped by (500, 200, 150) while last_token_usage only shows (200, 100, 50).
        ev2 = (json.dumps({
            "type": "event_msg",
            "timestamp": datetime.fromtimestamp(1010, timezone.utc).isoformat(),
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {"input_tokens": 1500, "cached_input_tokens": 700, "output_tokens": 350, "total_tokens": 1850},
                    "last_token_usage": {"input_tokens": 200, "cached_input_tokens": 100, "output_tokens": 50},
                },
            },
        }) + "\n").encode()
        resumed.write_bytes(t_rec + ev1 + ev2)
        self.watcher.poll()
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual(session["model"], "gpt-5.3-codex")
        # ev1 (timestamp=900 < started_at=1000) was primed as watermark; ev2 charged full monotonic delta (500, 200, 150).
        self.assertEqual((session["input"], session["cached"], session["output"]), (500, 200, 150))
        self.assertTrue(session["read_only"])

        # Truncate and rewrite with smaller counter should reset previous_total/prev_totals.
        ev_small = (json.dumps({
            "type": "event_msg",
            "timestamp": datetime.fromtimestamp(1020, timezone.utc).isoformat(),
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {"input_tokens": 80, "cached_input_tokens": 20, "output_tokens": 10, "total_tokens": 90},
                    "last_token_usage": {"input_tokens": 80, "cached_input_tokens": 20, "output_tokens": 10},
                },
            },
        }) + "\n").encode()
        resumed.write_bytes(ev_small)
        self.watcher.poll()
        session, = self.engine.snapshot()["sessions"]
        self.assertEqual((session["input"], session["cached"], session["output"]), (580, 220, 160))
