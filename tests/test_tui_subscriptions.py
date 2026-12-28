import copy
import unittest

from agentop.agy_quota import AgySync
from agentop.codex_quota import QuotaSync
from agentop.engine import Engine
from agentop.server import Monitor
from agentop.tui import _cells, render


class SubscriptionTerminalTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.monitor = Monitor(Engine(clock=lambda: self.now), "watch", subscriptions=True)
        self.monitor.claude = (self.now, {
            "five_hour": {"used_percentage": 20, "resets_at": self.now + 3600},
            "seven_day": {"used_percentage": 60, "resets_at": self.now + 72000},
        })

    def test_native_claude_without_automated_readers(self):
        state = self.monitor.snapshot()
        before = copy.deepcopy(state)
        for width, height in ((56, 15), (88, 24), (134, 39)):
            frame = render(state, width, height, ansi=False)
            self.assertIn("Claude Code", frame)
            self.assertIn("80%", frame)
            self.assertIn("40%", frame)
            for text in ("Antigravity", "Codex", "Sessions", "USD", "Burn rate", "Sync quota"):
                self.assertNotIn(text, frame)
        self.assertEqual(before, state)

    def test_independent_sources_and_minimum_terminal(self):
        ag = self.monitor.agy_sync = AgySync("auto")
        ag.checked = self.now
        sync = self.monitor.quota_sync = QuotaSync("auto")
        sync.checked = self.now
        self.assertIn("Check agy usage", render(self.monitor.snapshot(), 90, 20, ansi=False))
        ag.groups = [dict(name=name, windows={"weekly": dict(remaining=pct, reset_at=None)})
                     for name, pct in (("Gemini Models", 23), ("Claude and GPT models", 95))]
        sync.windows = [dict(label="Codex 7d", minutes=10080, remaining=72, reset_at=self.now + 86400)]
        for lang in ("zh", "en"):
            for width, height in ((56, 15), (70, 19), (88, 24), (134, 39)):
                frame = render(self.monitor.snapshot(), width, height, ansi=False, lang=lang)
                for text in ("Claude Code", "Claude & GPT", "Gemini", "Codex", "23%", "95%", "72%"):
                    self.assertIn(text, frame)
                self.assertEqual([_cells(row) for row in frame.splitlines()], [width] * height)

    def test_expired_status_line_does_not_invent_new_window(self):
        self.now += 75000
        frame = render(self.monitor.snapshot(), 80, 20, ansi=False)
        self.assertIn("Expired", frame)
        self.assertNotIn("80%", frame)