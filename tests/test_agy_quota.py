import io
import json
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from urllib.request import Request, urlopen

from agentop.agy_quota import AgySync, parse_usage, read_usage
from agentop.codex_quota import QuotaSync
from agentop.engine import Engine
from agentop.server import LocalServer, Monitor, Panel
from agentop.tui import _cells, _Controls, render


def report():
    return {"status": "SUCCESS", "response": "ignore this text", "usage": {"total_tokens": 0},
            "command": {"name": "usage", "data": {"groups": [
                {"name": "Gemini Models", "description": "private", "buckets": [
                    {"window": "weekly", "remaining_fraction": 0.17062, "reset_time": "2030-01-01T01:00:00+01:00"},
                    {"window": "5h", "remaining_fraction": 1, "reset_time": "2030-01-01T02:00:00Z"}]},
                {"name": "Claude and GPT models", "buckets": [
                    {"window": "5h", "remaining_fraction": 0},
                    {"window": "weekly", "remaining_fraction": 1}]}]}}}


class AntigravityTests(unittest.TestCase):
    def test_fraction_time_and_absent_reset(self):
        groups = parse_usage(report())
        self.assertEqual(groups[0]["windows"]["weekly"], {"remaining": 17.062, "reset_at": 1893456000})
        self.assertEqual(groups[1]["windows"]["5h"], {"remaining": 0, "reset_at": None})
        self.assertNotIn("private", json.dumps(groups))
        self.assertNotIn("ignore", json.dumps(groups))

    def test_bad_fields_never_invent_balances(self):
        for value in (None, True, 17, -1, "0.5", float("nan")):
            obj = report()
            obj["command"]["data"]["groups"][0]["buckets"][0]["remaining_fraction"] = value
            self.assertNotIn("weekly", parse_usage(obj)[0]["windows"])
        for obj in (None, {}, {"status": "SUCCESS"}, dict(report(), status="ERROR")):
            with self.assertRaises(ValueError):
                parse_usage(obj)

    def test_cli_no_prompt_or_shell_and_bounded_stdout(self):
        exe = str(Path.cwd().parent / "test-bin" / "agy")
        payload = json.dumps(report()).encode()

        def make_proc(data, returncode=0):
            proc = MagicMock()
            proc.__enter__.return_value = proc
            proc.__exit__.return_value = False
            proc.stdout = io.BytesIO(data)
            proc.wait.return_value = returncode
            proc.poll.return_value = returncode
            return proc

        with patch("agentop.agy_quota.subprocess.Popen", return_value=make_proc(payload)) as popen:
            self.assertEqual(read_usage(exe), parse_usage(report()))
            self.assertEqual(popen.call_args.args[0], [exe, "usage", "--json"])
            self.assertEqual(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertFalse(popen.call_args.kwargs.get("shell"))
            with self.assertRaises(FileNotFoundError):
                read_usage("relative/agy")

        # Auto delegates directly to discovery.discover_clients(["antigravity"]).
        with patch("agentop.agy_quota.discovery.discover_clients", return_value={"antigravity": exe}) as disc, \
             patch("agentop.agy_quota.subprocess.Popen", return_value=make_proc(payload)):
            self.assertEqual(read_usage("auto"), parse_usage(report()))
            disc.assert_called_once_with(["antigravity"])

        # Output exceeding 4 MiB is rejected and process is killed.
        big_proc = make_proc(b"x" * (4 * 1024 * 1024 + 2))
        with patch("agentop.agy_quota.subprocess.Popen", return_value=big_proc):
            with self.assertRaises(ValueError):
                read_usage(exe)
            big_proc.kill.assert_called()

        # QuotaWorker.close() kills any tracked active subprocess.
        worker = AgySync(exe)
        live_proc = MagicMock()
        worker._set_proc(live_proc)
        worker.close()
        live_proc.kill.assert_called_once()

    def test_independent_refresh_error_and_retry(self):
        ag = AgySync("auto")
        codex = QuotaSync("auto")
        codex.windows = [dict(minutes=10080, remaining=82, reset_at=1893456000, label="Codex 7d")]
        codex.checked = 1893440000
        monitor = Monitor(Engine(clock=lambda:1893440000), "watch", quota_sync=codex, agy_sync=ag)
        with patch("agentop.agy_quota.read_usage", side_effect=[
                subprocess.TimeoutExpired("agy", 30), parse_usage(report())]) as read:
            ag.start()
            try:
                for _ in range(100):
                    if ag.checked:
                        break
                    time.sleep(.01)
                snap = monitor.snapshot()
                self.assertTrue(snap["antigravity"]["failed"])
                self.assertEqual(snap["quotas"][0]["remaining"], 82)
                ag.refresh()
                self.assertFalse(ag.wake.is_set())
                ag.next_manual = 0
                _Controls().key("u", snap, monitor)
                self.assertTrue(codex.wake.is_set())
                for _ in range(100):
                    if ag.groups:
                        break
                    time.sleep(.01)
                self.assertEqual(read.call_count, 2)
                self.assertEqual(len(monitor.snapshot()["antigravity"]["groups"]), 2)
            finally:
                ag.close()

    def test_expired_window_terminal_and_api(self):
        ag = AgySync("auto")
        ag.checked = 1893455900
        ag.groups = parse_usage(report())
        ag.refresh = Mock()
        clock = [1893455900]
        monitor = Monitor(Engine(clock=lambda:clock[0]), "watch", agy_sync=ag)
        with LocalServer(0, Panel, monitor=monitor) as srv:
            with urlopen(srv.url + "/api/state", timeout=3) as r:
                state = json.load(r)
            with urlopen(Request(srv.url + "/api/quota/refresh", data=b"{}", headers={"X-Agentop":"1"}), timeout=3) as r:
                self.assertEqual(r.status, 200)
            ag.refresh.assert_called_once()
        self.assertEqual(state["quotas"], [])
        self.assertNotIn("forecast", state)
        for width, height in ((56,19),(80,24),(118,33),(134,39)):
            for lang in ("zh","en"):
                screen = render(state,width,height,lang=lang,ansi=False)
                self.assertIn("17.1%",screen)
                self.assertIn("Claude & GPT",screen)
                self.assertEqual([_cells(row) for row in screen.splitlines()], [width]*height)
        clock[0] += 101
        groups = monitor.snapshot()["antigravity"]["groups"]
        self.assertNotIn("weekly", groups[0]["windows"])
        self.assertEqual(groups[1]["windows"]["weekly"]["remaining"], 100)
