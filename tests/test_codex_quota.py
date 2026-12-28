import io
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentop.codex_quota import QuotaSync, _exchange, parse_windows
from agentop.engine import Engine
from agentop.server import Monitor
from agentop.tui import render


def window(minutes, used=3, resets=1900000000):
    return {"windowDurationMins": minutes, "usedPercent": used, "resetsAt": resets}


class QuotaTests(unittest.TestCase):
    def test_weekly_primary_alone_and_no_account_data(self):
        response = {"rateLimits": {"limitId": "codex", "primary": window(10080),
                                   "secondary": None, "planType": "private"}, "accountId": "private"}
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(
            b'{"id":1,"result":{}}\n{"method":"notification"}\n'
            + json.dumps({"id": 2, "result": response}).encode() + b"\n"))
        windows = _exchange(proc)
        self.assertEqual([json.loads(r)["method"] for r in proc.stdin.getvalue().splitlines()],
                         ["initialize", "initialized", "account/rateLimits/read"])
        self.assertEqual(windows, [dict(label="Codex 7d", remaining=97, minutes=10080, reset_at=1900000000)])

    def test_two_windows_and_ignore_unrelated_allowances(self):
        groups = {"codex": {"primary": window(10080), "secondary": window(300, 7)},
                  "other": {"primary": window(300, 85)}}
        result = parse_windows({"rateLimitsByLimitId": groups, "rateLimits": groups["other"]})
        self.assertEqual([(w["label"], w["remaining"]) for w in result],
                         [("Codex 5h", 93), ("Codex 7d", 97)])

    def test_invalid_quota_does_not_invent_zero(self):
        for item in (None, window(0), window(300, 101), window(300, -1), window(300, 1, None)):
            with self.assertRaises(ValueError):
                parse_windows({"rateLimits": {"primary": item}})

    def test_expired_quota_and_failed_sync_revert_to_logs(self):
        engine = Engine(clock=lambda: 1000)
        engine.quota("Codex 5h", 82, 2000)
        sync = QuotaSync("auto")
        monitor = Monitor(engine, "watch", quota_sync=sync)
        sync.checked = 990
        sync.windows = parse_windows({"rateLimits": {"primary": window(10080)}})
        state = monitor.snapshot()
        self.assertTrue(state["quota_sync"]["weekly_only"])
        self.assertIn("Weekly only", render(state, 126, 35, ansi=False))
        self.assertEqual(len(state["quotas"]), 1)
        for sync.windows in (None, [dict(reset_at=999, minutes=300)]):
            fallback = monitor.snapshot()
            self.assertEqual(fallback["quota_sync"]["source"], "logs")
            self.assertFalse(fallback["quota_sync"]["weekly_only"])
            self.assertEqual(fallback["quotas"][0]["remaining"], 82)

    def test_background_refresh_and_throttle(self):
        sync = QuotaSync("auto")
        with patch("agentop.codex_quota.read_windows", side_effect=[OSError(), [window(300)]]) as read:
            sync.start()
            try:
                for _ in range(100):
                    if sync.checked:
                        break
                    time.sleep(.01)
                self.assertIsNotNone(sync.checked)
                sync.refresh()
                self.assertFalse(sync.wake.is_set())
                sync.next_manual = 0
                sync.refresh()
                for _ in range(100):
                    if sync.windows:
                        break
                    time.sleep(.01)
                self.assertEqual(read.call_count, 2)
                self.assertIsNotNone(sync.windows)
            finally:
                sync.close()

    def test_auto_delegates_to_discovery_and_close_kills_proc(self):
        from unittest.mock import MagicMock
        from agentop.codex_quota import read_windows

        with patch("agentop.codex_quota.discovery.discover_clients", return_value={}) as disc:
            with self.assertRaises(FileNotFoundError):
                read_windows("auto")
            disc.assert_called_once_with(["codex"])

        sync = QuotaSync("auto")
        proc = MagicMock()
        sync._set_proc(proc)
        sync.close()
        proc.kill.assert_called_once()
