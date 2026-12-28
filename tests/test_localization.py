import contextlib
import io
import re
import unittest
from unittest.mock import patch

from agentop.__main__ import parser
from agentop.demo import Demo, frame
from agentop.engine import Engine
from agentop.tui import _cells, render, run


class ChineseUITests(unittest.TestCase):
    def test_cells_and_alerts(self):
        for width, height in ((56, 15), (69, 19), (80, 24), (99, 28), (134, 39)):
            for mode in ("proxy", "watch"):
                state = dict(frame(15 if mode == "watch" else 16), mode=mode, demo=False)
                state["sessions"][0]["model"] = "中文模型\x1b[2J"
                for confirm in (False, True):
                    screen = render(state, width, height, lang="zh", confirm=confirm, ansi=False)
                    self.assertNotIn("\x1b", screen)
                    self.assertEqual([_cells(row) for row in screen.splitlines()], [width] * height)
                    self.assertIn("q 退出", screen)
                    if mode == "watch":
                        self.assertIn("确认告警", screen)
                        self.assertNotIn("已拦截请求", screen)
                    elif not confirm:
                        self.assertIn("已触发熔断", screen)

    def test_default_and_live_switch(self):
        with patch.dict("os.environ", {"AGENTOP_LANG": "zh"}, clear=False):
            self.assertEqual(parser().parse_args([]).lang, "zh")
        with patch.dict("os.environ", {"AGENTOP_LANG": "en"}, clear=False):
            self.assertEqual(parser().parse_args([]).lang, "en")
        self.assertEqual(parser().parse_args(["--lang", "en"]).lang, "en")
        self.assertEqual(parser().parse_args(["--lang", "zh"]).lang, "zh")
        class Terminal(io.StringIO):
            def isatty(self):
                return True
        out = Terminal()
        keys = iter(["p", "l", "r", "l", "r", "q"])
        monitor = Demo(clock=lambda: 0)
        with patch("agentop.tui._terminal", return_value=contextlib.nullcontext(lambda t: next(keys))), \
             patch("agentop.tui.shutil.get_terminal_size", return_value=(134, 39)), \
             patch("sys.stdin", Terminal()), patch("sys.stdout", out):
            run(monitor, "", lang="zh")
        text = re.sub(r"\x1b\[[0-9;]*m", "", out.getvalue())
        self.assertIn("剩余额度", text)
        self.assertIn("Resume session?", text)
        self.assertIn("恢复当前会话？", text)
        self.assertEqual(monitor.snapshot()["sessions"][0]["status"], "active")

    def test_buckets_and_localized_usage(self):
        now = [7200]
        engine = Engine(clock=lambda: now[0])
        for offset in (0, 60, 120, 3540):
            engine.record("abc", "llm", 100, 30, 2, historical_at=7200-offset)
        snap = engine.snapshot()
        self.assertEqual(sum(snap["minute_tokens"]), 408)
        self.assertEqual(sum(snap["second_tokens"]), 102)
        self.assertEqual(snap["minute_cost"][-1], sum(snap["history"]))
        self.assertIn("输入 100 · 输出 2", snap["events"][0]["zh"])
        now[0] += 60
        self.assertEqual(sum(engine.snapshot()["minute_tokens"]), 306)
        now[0] += 3600
        self.assertEqual(sum(engine.snapshot()["minute_cost"]), 0)
