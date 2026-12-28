import json
import unittest
from datetime import datetime
from unittest.mock import patch

from agentop.showcase import Showcase
from agentop.tui import _cells, render


class ShowcaseTests(unittest.TestCase):
    def setUp(self):
        self.epoch = datetime(2026, 6, 16, 14, 28, 54).timestamp()
        self.elapsed = 0
        self.monitor = Showcase(clock=lambda: self.elapsed, epoch=self.epoch)

    def test_isolated_preview(self):
        with patch("subprocess.Popen", side_effect=AssertionError), \
                patch("socket.socket", side_effect=AssertionError), \
                patch("builtins.open", side_effect=AssertionError):
            preview = Showcase()
            preview.refresh_quotas()
            state = preview.snapshot()
            self.assertFalse(preview.action(state["sessions"][0]["id"], "pause"))
            self.assertFalse(preview.replay())
        self.assertTrue(state["showcase"])
        self.assertFalse(state["demo"])
        self.assertEqual(state["mode"], "watch")
        self.assertEqual(datetime.fromtimestamp(state["since"]).date(),
                         datetime.fromtimestamp(state["now"]).date())
        self.assertEqual(json.loads(json.dumps(state, allow_nan=False)), state)

    def test_all_windows_and_history(self):
        state = self.monitor.snapshot()
        self.assertEqual({q["minutes"] for q in state["quotas"]}, {300, 10080})
        self.assertEqual(set(state["claude"]["windows"]), {"five_hour", "seven_day"})
        groups = state["antigravity"]["groups"]
        self.assertEqual(len(groups), 2)
        for group in groups:
            self.assertEqual(set(group["windows"]), {"weekly", "5h"})
        self.assertTrue(state["forecast"]["early"])
        self.assertGreater(state["forecast"]["today_cap"], 0)
        self.assertEqual(state["account_usage"]["reported"], 7)
        self.assertTrue(all(d["tokens"] > 0 for d in state["account_usage"]["days"]))
        self.assertEqual(len(state["sessions"]), 6)
        self.assertEqual(len(state["minute_tokens"]), 60)
        self.assertGreater(len(set(state["minute_tokens"])), 30)
        self.assertEqual(sum(state["minute_tokens"]), sum(s["input"] + s["output"] for s in state["sessions"]))
        for lang in ("zh", "en"):
            frame = render(state, 134, 39, ansi=False, lang=lang)
            for name in ("Gemini", "Claude Code", "Codex"):
                self.assertIn(name, frame)
            self.assertTrue(all(_cells(line) == 134 for line in frame.splitlines()))

    def test_shared_time_and_reproducibility(self):
        start = self.monitor.snapshot()
        self.assertEqual(start, self.monitor.snapshot())
        self.elapsed = 1
        self.assertEqual(self.monitor.snapshot()["forecast"]["pace"], start["forecast"]["pace"])
        self.elapsed = 16
        later = self.monitor.snapshot()
        self.assertEqual(later["now"] - start["now"], 16)
        self.assertEqual(start["quotas"], later["quotas"])
        self.assertNotEqual(start["minute_tokens"], later["minute_tokens"])
        self.elapsed = 3599
        last = self.monitor.snapshot()
        self.assertTrue(all(q["reset_at"] > last["now"] for q in last["quotas"]))
        self.assertIsNotNone(last["forecast"])
        self.elapsed = 3600
        self.assertEqual(start, self.monitor.snapshot())
