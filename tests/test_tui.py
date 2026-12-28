import contextlib
import io
import re
import unittest
from unittest.mock import patch

from agentop.demo import Demo, frame
from agentop.engine import Engine
from agentop.tui import _Controls, render, run


class TerminalTests(unittest.TestCase):
    def test_resize(self):
        for state in (frame(14), frame(16), Engine().snapshot()):
            for w, h in ((10, 4), (56, 15), (67, 19), (80, 24), (96, 25),
                         (110, 26), (118, 33), (126, 40), (160, 50)):
                with self.subTest(w=w, h=h):
                    screen = render(state, w, h)
                    plain = re.sub(r"\x1b\[[0-9;]*m", "", screen)
                    self.assertEqual(len(plain.splitlines()), h)
                    self.assertTrue(all(len(line) == w for line in plain.splitlines()))
                    self.assertEqual(render(state, w, h, ansi=False), plain)
                    if w >= 56:
                        self.assertIn("q Quit", plain)
                        self.assertNotIn("$/minBudget", plain)
                        self.assertIn("Quota left", plain)
                        if state["sessions"] and state["sessions"][0]["status"] == "tripped":
                            self.assertIn("Circuit Breaker Triggered", plain)

    def test_ansi_sanitized(self):
        s = frame(3)
        s["sessions"][0]["model"] = "evil\x1b[2J\n"
        s["events"][0]["message"] = "\x1b]title\x07"
        screen = render(s, 118, 33, ansi=False)
        self.assertNotIn("\x1b", screen)
        self.assertNotIn("\x07", screen)

    def test_watch_mode(self):
        state = dict(frame(15), mode="watch", demo=False)
        screen = render(state, 118, 33, ansi=False)
        self.assertIn("Observe only", screen)
        self.assertIn("Logs cannot block traffic", screen)
        self.assertIn("Acknowledge", screen)
        self.assertNotIn("p Pause", screen)
        self.assertNotIn("REQUESTS BLOCKED", screen)
        self.assertNotIn("Replay", screen)

    def test_mixed_alerts_use_session_specific_actions_and_event_labels(self):
        engine = Engine(error_limit=1)
        engine.observe("logs", "local", [("tool-log", "compile")])
        engine.admit("api", "proxy", [("tool-api", "compile")])
        state = dict(engine.snapshot(), mode="proxy", watching=True)
        dismissed = ("logs", "api")
        for lang, counts, label, event in [
            ("en", "1 ALERT · 1 TRIPPED", "! ALERT", "ALERT  logs"),
            ("zh", "1 已告警 · 1 已熔断", "! 已告警", "告警   logs"),
        ]:
            with self.subTest(lang=lang):
                view = render(state, 118, 31, dismissed=dismissed, ansi=False, lang=lang)
                self.assertIn(counts, view.splitlines()[0])
                self.assertIn(label, view)
                self.assertIn(event, view)
        help_text = render(state, 118, 31, show_help=True, ansi=False)
        self.assertIn("Acknowledge alert", help_text)
        self.assertIn("Resume session", help_text)
        # A retained event keeps its original classification after session eviction.
        history = dict(state, sessions=[state["sessions"][1]])
        self.assertIn("ALERT  logs", render(history, 118, 31, dismissed=dismissed, ansi=False))

        controls = _Controls()
        controls.sync(state)
        self.assertEqual(controls.selected_id, "logs")
        footer = render(state, 118, 31, ansi=False).splitlines()[-1]
        self.assertIn("a Acknowledge", footer)
        self.assertNotIn("r Resume", footer)
        controls.key("r", state, engine)
        self.assertIsNone(controls.pending)
        controls.key("a", state, engine)
        self.assertEqual(controls.pending, "logs")
        self.assertIn("may still be running", render(state, 118, 31, confirm=True, ansi=False))
        controls.key("\r", state, engine)
        state = dict(engine.snapshot(), mode="proxy", watching=True)
        self.assertEqual([s["status"] for s in state["sessions"]], ["active", "tripped"])
        controls.sync(state)
        self.assertEqual(controls.selected_id, "api")
        footer = render(state, 118, 31, controls.selected, ansi=False).splitlines()[-1]
        self.assertIn("r Resume", footer)
        self.assertNotIn("a Acknowledge", footer)
        controls.key("r", state, engine)
        controls.key("y", state, engine)
        self.assertTrue(engine.admit("api", "proxy"))

    def test_interactive_loop_and_restore(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True

        demo = Demo(clock=lambda: 0)
        output = Terminal()
        keys = iter(["j", "p", "r", "r", "k", "q"])
        with patch("agentop.tui._terminal", return_value=contextlib.nullcontext(lambda t: next(keys))), \
                patch("agentop.tui.shutil.get_terminal_size", return_value=(118, 33)), \
                patch("sys.stdin", Terminal()), patch("sys.stdout", output):
            run(demo, "http://localhost")
        buf = output.getvalue()
        self.assertIn("Resume session?", buf)
        self.assertTrue(buf.endswith("\x1b[?25h\x1b[?1049l"))
        self.assertEqual(demo.snapshot()["sessions"][1]["spent"], 0)

    def test_trip_focus_and_confirmation(self):
        t = [0]
        demo = Demo(clock=lambda: t[0])
        controls = _Controls()

        def press(key):
            state = demo.snapshot()
            controls.sync(state)
            controls.key(key, state, demo)

        press("j")
        self.assertEqual(controls.selected, 1)
        t[0] = 15
        press("\x1b")
        self.assertEqual(controls.selected, 0)
        self.assertIn("api-build", controls.dismissed)
        press("r")
        press("\x1b")
        self.assertEqual(demo.snapshot()["sessions"][0]["status"], "tripped")
        press("r")
        press("r")
        session = demo.snapshot()["sessions"][0]
        self.assertEqual(session["status"], "active")
        self.assertEqual(session["spent"], 0)
        self.assertEqual(session["cost"], 2)
        press("d")
        self.assertEqual(demo.snapshot()["sessions"][0]["cost"], .5)

    def test_bug_fixes_layout_and_rendering(self):
        from agentop.showcase import Showcase
        from agentop.tui import _Screen, _cells, _forecast, _safe

        # 60x18 with quota panels must not overwrite Burn rate row 3
        sc = Showcase(clock=lambda: 0, epoch=1780323060).snapshot()
        frame_60x18 = render(sc, 60, 18, ansi=False)
        lines = frame_60x18.splitlines()
        self.assertEqual(len(lines), 18)
        self.assertTrue(all(len(line) == 60 for line in lines))
        self.assertNotIn("Resize to 19 rows", lines[3])
        self.assertIn("Resize to 19 rows", lines[-1])
        # Codex quota strips redundant "Codex " prefix
        self.assertNotIn("Co~", frame_60x18)

        # Quota slice never overwrites bottom border at h=4
        s = frame(14)
        s["quotas"] = [
            dict(label=f"Q{i}", remaining=50, reset_at=s["now"] + 3600)
            for i in range(4)
        ]
        plain = render(s, 60, 18, ansi=False)
        self.assertTrue(plain.splitlines()[4].endswith("╯"))

        # _forecast handles missing 'forecast' key and omits '- missing' when all days reported
        c = _Screen(100, 6)
        _forecast(c, {"now": 1000, "account_usage": {"days": [
            {"date": "2026-12-27", "tokens": 100}, {"date": "2026-12-28", "tokens": 200},
        ]}}, 1)
        out = c.output(False)
        self.assertNotIn("missing", out)
        c2 = _Screen(100, 6)
        _forecast(c2, {"now": 1000, "account_usage": {"days": [
            {"date": "2026-12-27", "tokens": None}, {"date": "2026-12-28", "tokens": 200},
        ]}}, 1)
        self.assertIn("- missing", c2.output(False))

        # weekly_only narrow clipping keeps exact width
        s_wo = frame(14)
        s_wo["quotas"] = [dict(label="Codex 7d", remaining=70, reset_at=s_wo["now"] + 86400)]
        s_wo["quota_sync"] = {"source": "codex", "busy": False, "checked": s_wo["now"], "weekly_only": True}
        narrow = render(s_wo, 56, 26, ansi=False)
        self.assertTrue(all(_cells(r) == 56 for r in narrow.splitlines()))

        # Plain-text bar uses '░' for empty track
        self.assertIn("░", render(frame(14), 100, 26, ansi=False))

        # _safe keeps common CJK/Latin punctuation and strips controls & bidi
        self.assertEqual(_safe("提示：A、B（C）！—…·\u202e\x1b[2J"), "提示：A、B（C）！—…·??[2J")

        # _Screen.status fallback for unknown status
        self.assertEqual(_Screen(20, 5, "zh").status("unknown_state"), "unknown_state")

        # Repeat-error tripped dialog renders Errors bar + blocked_saved
        err_state = frame(16)
        err_state["sessions"][0]["spent"] = 0.25
        err_state["sessions"][0]["errors"] = 5
        err_state["sessions"][0]["reason"] = "TS2322 repeated 5 times in 180s"
        err_state["sessions"][0]["blocked_saved"] = 0.45
        dlg = render(err_state, 118, 31, ansi=False)
        self.assertIn("Errors 5 / 5", dlg)
        self.assertIn("~$0.45 saved", dlg)

    def test_unified_mode_compact_and_sidebar(self):
        from agentop.showcase import Showcase
        from agentop.tui import RED, _ansi

        # Unified proxy+watch mode shows WATCH+PROXY, keeps Budget/Spent $, protects read_only
        state = frame(16)
        state["mode"] = "proxy"
        state["demo"] = False
        state["watching"] = True
        state["since"] = state["now"] - 3600
        state["sessions"][0]["read_only"] = True
        plain = render(state, 118, 31, ansi=False)
        self.assertIn("WATCH+PROXY", plain)
        self.assertIn("Budget", plain)
        self.assertIn("Spent", plain)
        self.assertNotIn("Share of tokens", plain)
        self.assertIn("OBSERVE ONLY", plain)
        self.assertIn("Threshold reached", plain)

        # Forbid 'p' pause on read_only session
        controls = _Controls()
        ro_state = frame(14)
        ro_state["mode"] = "proxy"
        ro_state["sessions"][0]["read_only"] = True
        actions = []
        class FakeMon:
            def action(self, sid, act):
                actions.append((sid, act))
                return True
        controls.sync(ro_state)
        controls.key("p", ro_state, FakeMon())
        self.assertEqual(actions, [])

        # Watch mode 100% Share bar must NOT be coloured RED
        w_state = frame(14)
        w_state["mode"] = "watch"
        w_state["demo"] = False
        w_state["since"] = w_state["now"] - 3600
        w_state["sessions"] = [w_state["sessions"][0]]
        ansi_w = render(w_state, 100, 24, ansi=True)
        session_row = [ln for ln in ansi_w.splitlines() if "api-build" in ln][0]
        self.assertNotIn(_ansi(38, RED), session_row)

        # 118x31 with quotas + forecast + sessions compacts cleanly and keeps Circuit breaker sidebar
        sc = Showcase(clock=lambda: 0, epoch=1780323060).snapshot()
        out = render(sc, 118, 31, ansi=False)
        self.assertIn("Subscriptions", out)
        self.assertIn("Circuit breaker", out)
        self.assertIn("1-3 / 6", out)

        # Sidebar visible at width 82 with Cache saved, Ctx%, Est. saved
        s82 = frame(16)
        s82["sessions"][0]["cache_saved"] = 0.18
        s82["sessions"][0]["ctx_pct"] = 62.0
        s82["sessions"][0]["blocked_saved"] = 0.35
        out82 = render(s82, 82, 28, dismissed=("api-build",), ansi=False)
        self.assertIn("Circuit breaker", out82)
        self.assertIn("Est. saved", out82)
        self.assertIn("Ctx%", out82)
        self.assertIn("Cache saved", out82)

    def test_btop_visuals_and_ergonomics(self):
        # Braille sparkline by default, 'g' toggles bars, 't' toggles 60m, bold/dim SGR present
        s = frame(16)
        ansi_out = render(s, 118, 31, dismissed=("api-build",), ansi=True)
        self.assertIn("\x1b[1m", ansi_out)
        self.assertIn("\x1b[2m", ansi_out)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", ansi_out)
        self.assertTrue(any("\u2800" <= ch <= "\u28ff" for ch in plain))
        # Persistent tripped pill stays visible even when dismissed
        self.assertIn("▲ 1 TRIPPED", plain)
        # Semantic status icons
        self.assertIn("● ACTIVE", plain)
        self.assertIn("× TRIPPED", plain)

        bars_out = render(s, 118, 31, dismissed=("api-build",), ansi=False, graph="bars", span="60m")
        self.assertIn("Last 60m", bars_out)
        self.assertFalse(any("\u2800" <= ch <= "\u28ff" for ch in bars_out))

        # Sort cycle keeps selected_id stable and displays ▼ indicator
        demo = Demo(clock=lambda: 14)
        controls = _Controls()
        snap = demo.snapshot()
        controls.sync(snap)
        controls.key("j", snap, demo)  # select second session
        chosen = controls.selected_id
        self.assertIsNotNone(chosen)
        controls.key("s", snap, demo)
        self.assertEqual(controls.sort, "spent")
        controls.sync(snap)
        self.assertEqual(controls.selected_id, chosen)
        sorted_screen = render(snap, 118, 31, controls.selected, sort=controls.sort, ansi=False)
        self.assertIn("Spent▼", sorted_screen)

        # Help overlay toggle with '?' and close with Esc
        controls.key("?", snap, demo)
        self.assertTrue(controls.show_help)
        help_en = render(snap, 100, 26, show_help=True, ansi=False)
        self.assertIn("Keybindings", help_en)
        help_zh = render(snap, 100, 26, show_help=True, ansi=False, lang="zh")
        self.assertIn("快捷键帮助", help_zh)
        controls.key("\x1b", snap, demo)
        self.assertFalse(controls.show_help)

        # Enter/y confirms and n cancels confirmation modal
        t = [0]
        demo2 = Demo(clock=lambda: t[0])
        demo2.snapshot()
        t[0] = 15
        c2 = _Controls()
        st = demo2.snapshot()
        c2.sync(st)
        c2.key("r", st, demo2)
        self.assertEqual(c2.pending, "api-build")
        c2.key("n", st, demo2)
        self.assertIsNone(c2.pending)
        c2.key("r", st, demo2)
        c2.key("\r", st, demo2)
        self.assertEqual(demo2.snapshot()["sessions"][0]["status"], "active")
        # Also verify 'y' confirmation after pausing
        st2 = demo2.snapshot()
        c2.sync(st2)
        c2.key("p", st2, demo2)
        st3 = demo2.snapshot()
        c2.sync(st3)
        c2.key("r", st3, demo2)
        c2.key("y", st3, demo2)
        self.assertEqual(demo2.snapshot()["sessions"][0]["status"], "active")

        # Resize emits \x1b[2J clear screen
        class Terminal(io.StringIO):
            def isatty(self):
                return True

        out = Terminal()
        sizes = iter([(118, 31), (90, 24), (90, 24)])
        keys = iter(["g", "q"])
        with patch("agentop.tui._terminal", return_value=contextlib.nullcontext(lambda t: next(keys))), \
                patch("agentop.tui.shutil.get_terminal_size", side_effect=lambda *a: next(sizes)), \
                patch("sys.stdin", Terminal()), patch("sys.stdout", out):
            run(Demo(clock=lambda: 0), "http://localhost")
        self.assertIn("\x1b[2J", out.getvalue())
