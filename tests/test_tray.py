"""Quota model and interaction tests for desktop and headless CI runners."""
import sys
import types
import unittest
from unittest.mock import Mock, patch

from agentop.showcase import Showcase
from agentop.tray import (
    _AMBER,
    _BORDER,
    _MINT,
    _RED,
    _Companion,
    _burn_text,
    _clip,
    _display_width,
    _fit_tip,
    _limit,
    _severity_color,
    _tip,
    Limit,
    live_stats,
    quota_rows,
    run,
)


def _event(x=0, y=0, x_root=0, y_root=0, widget=None):
    return types.SimpleNamespace(x=x, y=y, x_root=x_root, y_root=y_root, widget=widget)


def _bare_panel(*, lang="en", tray=None, monitor=None, visible=True):
    panel = _Companion.__new__(_Companion)
    panel.tk = Mock()
    panel.root = Mock()
    panel.root.winfo_screenwidth.return_value = 1920
    panel.root.winfo_screenheight.return_value = 1080
    panel.root.winfo_x.return_value = 100
    panel.root.winfo_y.return_value = 120
    panel.root.after.side_effect = lambda delay, fn: f"timer:{delay}:{id(fn)}"
    panel.canvas = Mock()
    panel.monitor = monitor if monitor is not None else Mock()
    panel.tray = tray
    panel.url = "http://127.0.0.1:1234"
    panel.lang = lang
    panel.zh = lang == "zh"
    panel.visible = visible
    panel.compact = False
    panel.rows = []
    panel.demo = False
    panel.live = None
    panel.drag = None
    panel.last = None
    panel.height = 300
    panel.xy = (100, 120)
    panel.scale = 1
    panel.stopped = False
    panel._dirty = False
    panel._throttled = False
    panel._hovered = None
    panel._pressed = None
    panel._press_root = None
    panel._moved = False
    panel._alert_rect = None
    panel._footer_rect = None
    panel._empty_rect = None
    panel._timers = {}
    panel._tripped_seen = set()
    panel._last_toast_at = {}
    panel._tk_menu = None
    panel.icons = {}
    return panel


class TrayTests(unittest.TestCase):
    def setUp(self):
        self.state = Showcase(clock=lambda: 0).snapshot()
        self.state["enabled"] = ["claude", "antigravity", "codex"]

    def test_explicit_sources_and_empty(self):
        self.state["enabled"] = []
        self.assertEqual(quota_rows(self.state), [])
        self.state["enabled"] = ["codex"]
        rows = quota_rows(self.state)
        self.assertEqual([row.source for row in rows], ["codex"])
        self.assertEqual(rows[0].week.pct, "68%")
        self.state["quotas"] = [q for q in self.state["quotas"] if q["minutes"] == 10080]
        self.assertEqual(quota_rows(self.state)[0].short, Limit())

    def test_explicit_log_mode_keeps_codex_without_account_sync(self):
        self.state.update(enabled=[], local_logs=True)
        self.assertEqual([r.source for r in quota_rows(self.state)], ["codex"])
        self.assertEqual(self.state["enabled"], [])

    def test_log_sources_prevents_phantom_codex_in_claude_logs_mode(self):
        self.state.update(enabled=[], local_logs=True, log_sources=["claude"])
        self.assertEqual(quota_rows(self.state), [])
        self.state["log_sources"] = ["claude", "codex"]
        self.assertEqual([r.source for r in quota_rows(self.state)], ["codex"])

    def test_syncing_precedence_over_failed_and_stale_logs(self):
        self.state["enabled"] = ["codex", "antigravity"]
        self.state["quotas"] = []
        self.state["quota_sync"] = {"source": "logs", "checked": 100, "busy": True}
        self.state["antigravity"] = {"failed": True, "busy": True, "groups": []}
        rows = quota_rows(self.state, "en")
        self.assertEqual([r.status for r in rows], ["Syncing", "Syncing"])
        rows_zh = quota_rows(self.state, "zh")
        self.assertEqual([r.status for r in rows_zh], ["同步中", "同步中"])

        # Busy still takes precedence even when stale log quotas exist.
        self.state["quotas"] = [{"label": "Codex 7d", "minutes": 10080, "remaining": 50,
                                 "reset_at": self.state["now"] + 3600}]
        self.assertEqual(quota_rows(self.state, "en")[0].status, "Syncing")

        # When not busy, failed/logs states show normally.
        self.state["quota_sync"]["busy"] = False
        self.state["antigravity"]["busy"] = False
        rows = quota_rows(self.state, "en")
        self.assertEqual(rows[0].status, "Logs")
        self.assertEqual(rows[1].status, "Sync failed")

    def test_codex_fallback_labels_and_dynamic_windows(self):
        now = self.state["now"]
        self.state["enabled"] = ["codex"]
        self.state["quota_sync"] = {"source": "codex", "busy": False}

        # Fallback Codex primary / secondary labels (without minutes).
        self.state["quotas"] = [
            {"label": "Codex primary", "remaining": 84, "reset_at": now + 7200},
            {"label": "Codex secondary", "remaining": 42, "reset_at": now + 200000},
        ]
        row = quota_rows(self.state, "en")[0]
        self.assertEqual((row.week.left, row.short.left), (42, 84))

        # Demo-style "5h" and "Weekly" labels.
        self.state["quotas"] = [
            {"label": "5h", "remaining": 64, "reset_at": now + 8000},
            {"label": "Weekly", "remaining": 38, "reset_at": now + 190000},
        ]
        row = quota_rows(self.state, "en")[0]
        self.assertEqual((row.week.left, row.short.left), (38, 64))

        # Dynamic non-standard durations: shortest -> short, longest -> weekly.
        self.state["quotas"] = [
            {"label": "Codex 2h", "minutes": 120, "remaining": 91, "reset_at": now + 3600},
            {"label": "Codex 14d", "minutes": 20160, "remaining": 27, "reset_at": now + 900000},
        ]
        row = quota_rows(self.state, "en")[0]
        self.assertEqual((row.week.left, row.short.left), (27, 91))

        # Single non-standard short window should not populate weekly.
        self.state["quotas"] = [
            {"label": "Codex 1h", "minutes": 60, "remaining": 75, "reset_at": now + 1800},
        ]
        row = quota_rows(self.state, "en")[0]
        self.assertEqual((row.week, row.short.left), (Limit(), 75))

    def test_native_and_shared_do_not_mix(self):
        rows = quota_rows(self.state, "en")
        self.assertEqual([r.group for r in rows], ["", "Gemini", "Claude & GPT", ""])
        self.assertEqual([r.week.left for r in rows], [82, 46, 73, 68])
        self.assertEqual([r.short.left for r in rows], [64, 78, 89, 91])
        tip = _tip(rows, "en", True)
        self.assertIn("Demo", tip)
        self.assertIn("AG Claude & GPT  73%", tip)
        self.assertIn("Claude Code  82%", tip)
        self.state["claude"] = None
        self.assertEqual(quota_rows(self.state)[0].week, Limit())
        self.state["antigravity"] = {"failed": True}
        self.assertEqual(quota_rows(self.state, "en")[1].status, "Sync failed")

    def test_group_status_preserved_and_resetting_vs_waiting(self):
        now = self.state["now"]
        self.state["enabled"] = ["claude", "antigravity"]
        self.state["claude"] = {"windows": {}}
        self.state["antigravity"] = {
            "busy": False,
            "failed": False,
            "groups": [{
                "name": "Gemini Models",
                "windows": {
                    "weekly": {"remaining": 40, "reset_at": now - 10},
                    "5h": {"remaining": 10, "reset_at": now},
                },
            }],
        }
        rows_en = quota_rows(self.state, "en")
        self.assertEqual(rows_en[0].status, "Waiting")
        self.assertEqual(rows_en[1].group, "Gemini")
        self.assertEqual(rows_en[1].status, "Resetting")
        rows_zh = quota_rows(self.state, "zh")
        self.assertEqual(rows_zh[0].status, "等待上报")
        self.assertEqual(rows_zh[1].status, "重置中")

        # draw() must include both group and status rather than swallowing status.
        panel = _bare_panel(lang="en")
        panel.rows = rows_en
        panel.draw()
        drawn_texts = [call.kwargs.get("text", "") for call in panel.canvas.create_text.call_args_list]
        self.assertTrue(any("Gemini ·" in t for t in drawn_texts))

    def test_cjk_clipping_and_three_tier_severity(self):
        clipped = _clip("非常长的中文模型分组名称", 15)
        self.assertTrue(clipped.endswith("…"))
        self.assertLessEqual(_display_width(clipped), 15)
        self.assertEqual(_clip("Claude & GPT", 15), "Claude & GPT")
        self.assertEqual(_clip("Gemini · 重置中", 15), "Gemini · 重置中")

        self.assertEqual(_severity_color(0, _MINT), _RED)
        self.assertEqual(_severity_color(5, _MINT), _RED)
        self.assertEqual(_severity_color(5.1, _MINT), _AMBER)
        self.assertEqual(_severity_color(19.9, _MINT), _AMBER)
        self.assertEqual(_severity_color(20, _MINT), _MINT)
        self.assertEqual(_severity_color(None, _MINT), _MINT)

    def test_exact_zeroes_expiry_and_missing_data(self):
        self.assertEqual(_limit({"remaining": 0}, 123, True).pct, "0%")
        self.assertEqual(_limit({"remaining": 100}, 123, True).countdown, "—")
        self.assertEqual(_limit({"remaining": .001}, 123, True).pct, "<0.1%")
        self.assertEqual(_limit({"remaining": 99.999}, 123, True).pct, ">99.9%")
        for value in (None, float("nan"), -1, True, 101, "10%"):
            self.assertEqual(_limit({"remaining": value}, 123, True), Limit())
        self.assertEqual(_limit({"remaining": 99, "reset_at": 123}, 123, True), Limit())
        self.assertEqual(_limit({"remaining": 99, "reset_at": 3724}, 123, False).countdown, "1h 0m")

    def test_live_burn_strip_tripped_banner_and_resume_pill(self):
        proxy_state = {
            "now": 1000,
            "mode": "proxy",
            "proxy_url": "http://127.0.0.1:8788/s/my-agent/v1",
            "enabled": [],
            "sessions": [
                {"id": "api-build", "status": "tripped", "rpm": 0.032, "tpm": 30000,
                 "blocked": 4, "reason": "Budget reached $2.00 / $2.00",
                 "reason_zh": "预算已达上限 $2.00 / $2.00", "last": 999},
                {"id": "web-ui", "status": "active", "rpm": 0.010, "tpm": 18000,
                 "blocked": 0, "reason": "", "last": 998},
                {"id": "docs", "status": "active", "rpm": 0.0, "tpm": 0,
                 "blocked": 0, "reason": "", "last": 995},
            ],
        }
        stats_en = live_stats(proxy_state, "en")
        self.assertIsNotNone(stats_en)
        self.assertEqual(_burn_text(stats_en, "en"), "$0.042/m · 48k tok/m · 2 active")
        self.assertEqual(_burn_text(stats_en, "zh"), "$0.042/m · 48k tok/m · 2 活跃")
        self.assertTrue(stats_en.tripped.can_resume)
        self.assertEqual(stats_en.tripped.blocked, 4)

        monitor = Mock()
        monitor.snapshot.return_value = proxy_state
        panel = _bare_panel(lang="en", monitor=monitor)
        panel.live = stats_en
        panel.draw()
        # Widget border turns _RED when tripped.
        panel.canvas.configure.assert_any_call(highlightbackground=_RED)
        self.assertIsNotNone(panel._alert_rect)
        rx = (panel._alert_rect[0] + panel._alert_rect[2]) / 2
        ry = (panel._alert_rect[1] + panel._alert_rect[3]) / 2
        self.assertEqual(panel.hit(_event(rx, ry)), ("resume", "api-build"))

        # Clicking the pill triggers monitor.action(sid, "resume").
        panel.press(_event(rx, ry, rx, ry))
        panel.release(_event(rx, ry, rx, ry))
        monitor.action.assert_called_once_with("api-build", "resume")

        # Read-only watch mode renders Open/查看 and routes pill click to dashboard.
        watch_state = dict(proxy_state, mode="watch", proxy_url="")
        stats_ro = live_stats(watch_state, "zh")
        self.assertFalse(stats_ro.tripped.can_resume)
        panel.zh, panel.lang = True, "zh"
        panel.live = stats_ro
        panel.draw()
        drawn = [call.kwargs.get("text", "") for call in panel.canvas.create_text.call_args_list]
        self.assertIn("查看", drawn)
        self.assertEqual(panel.hit(_event(rx, ry)), "web")

    def test_mixed_log_warning_never_claims_to_block_requests(self):
        state = dict(mode="proxy", proxy_url="http://127.0.0.1:8788", watching=True, sessions=[
            dict(id="api", status="tripped", blocked=5, last=200),
            dict(id="log", status="tripped", read_only=True, last=100),
        ])
        for lang, warning, stop, trip in [
            ("en", "Alert only", "stop it manually", "Circuit tripped"),
            ("zh", "未拦截", "手动停止", "熔断告警"),
        ]:
            with self.subTest(lang=lang):
                panel = _bare_panel(lang=lang, tray=Mock())
                panel._notify_tripped(state)
                proxy, log = panel.tray.notify.call_args_list
                self.assertIn(trip, proxy.args[0])
                self.assertEqual(proxy.kwargs["level"], "error")
                self.assertIn(warning, log.args[0])
                self.assertIn(stop, log.args[1])
                self.assertNotIn(trip, log.args[0])
                self.assertEqual(log.kwargs["level"], "warning")

                panel.live = live_stats(state, lang)
                self.assertEqual(panel.live.tripped.sid, "log")
                self.assertFalse(panel.live.tripped.can_resume)
                self.assertIn(warning, _tip([], lang, False, panel.live))
                for compact in (False, True):
                    panel.compact = compact
                    panel.canvas.reset_mock()
                    panel.draw()
                    texts = [c.kwargs["text"] for c in panel.canvas.create_text.call_args_list]
                    self.assertTrue(any(warning in t for t in texts))
                    x1, y1, x2, y2 = panel._alert_rect
                    self.assertEqual(panel.hit(_event((x1+x2)/2, (y1+y2)/2)), "web")
                remaining = dict(state, sessions=state["sessions"][:1])
                self.assertTrue(live_stats(remaining, lang).tripped.can_resume)

    def test_reused_id_does_not_suppress_a_different_alert_type(self):
        panel = _bare_panel(tray=Mock())
        session = dict(id="worker", status="tripped", read_only=True)
        state = dict(mode="proxy", watching=True, sessions=[session])
        panel._notify_tripped(state)
        session["read_only"] = False
        panel._notify_tripped(state)
        self.assertEqual([c.kwargs["level"] for c in panel.tray.notify.call_args_list], ["warning", "error"])

    def test_tripped_toast_debounce_and_tooltip_line_truncation(self):
        tray = Mock()
        monitor = Mock()
        base = {"now": 1000, "enabled": [], "mode": "proxy", "proxy_url": "http://127.0.0.1:8788",
                "sessions": [{"id": "s1", "status": "tripped", "blocked": 2,
                              "reason": "Budget reached", "reason_zh": "预算上限"}]}
        monitor.snapshot.return_value = base
        panel = _bare_panel(lang="en", tray=tray, monitor=monitor)

        with patch("agentop.tray.time.monotonic", side_effect=[100.0, 105.0, 110.0, 145.0]):
            panel.tick(schedule=False)  # first trip -> notifies
            panel.tick(schedule=False)  # stays tripped -> no duplicate
            # Recover then re-trip within 30s cooldown -> debounced
            monitor.snapshot.return_value = dict(base, sessions=[{"id": "s1", "status": "active"}])
            panel.tick(schedule=False)
            monitor.snapshot.return_value = base
            panel.tick(schedule=False)
            self.assertEqual(tray.notify.call_count, 1)
            # Recover then re-trip after 30s cooldown -> notifies again
            monitor.snapshot.return_value = dict(base, sessions=[{"id": "s1", "status": "active"}])
            panel.tick(schedule=False)
            monitor.snapshot.return_value = base
            panel.tick(schedule=False)
            self.assertEqual(tray.notify.call_count, 2)

        # Line-aware tooltip truncation never splits a percentage mid-line.
        long_tip = "\n".join([
            "agentop   7d / 5h",
            "Claude Code  82% / 64%",
            "AG Gemini  46% / 78%",
            "AG Claude & GPT  73% / 89%",
            "Codex  68% / 91%",
            "Extra Provider Long Name  55% / 44%",
        ])
        fitted = _fit_tip(long_tip, 127)
        self.assertLessEqual(len(fitted), 127)
        self.assertTrue(fitted.endswith("\n…"))
        for line in fitted.splitlines()[:-1]:
            self.assertIn(line, long_tip.splitlines())

    def test_click_release_drag_threshold_footer_hitbox_and_multimonitor_clamp(self):
        tray = Mock()
        # Left-docked taskbar (left=80) on primary monitor.
        tray.area.return_value = (80, 0, 1920, 1040)
        panel = _bare_panel(lang="en", tray=tray)
        panel.rows = quota_rows(self.state, "en")
        panel.draw()

        # Footer left ("Timers show next reset") is drag, only "Dashboard ↗" is web.
        fy = (panel._footer_rect[1] + panel._footer_rect[3]) / 2
        self.assertEqual(panel.hit(_event(40, fy)), "drag")
        self.assertEqual(panel.hit(_event(240, fy)), "web")

        # Drag >= threshold on compact button cancels click.
        panel.press(_event(195, 20, 300, 140))
        panel.move(_event(205, 20, 310, 140))
        panel.release(_event(195, 20, 310, 140))
        self.assertFalse(panel.compact)

        # Clean click & release toggles compact.
        panel.press(_event(195, 20, 300, 140))
        panel.release(_event(196, 20, 301, 140))
        self.assertTrue(panel.compact)

        # Titlebar-safe drag uses root.winfo_x/y and clamps to left-docked work area.
        panel.root.winfo_x.return_value = 200
        panel.root.winfo_y.return_value = 150
        panel.press(_event(50, 20, 260, 205))  # titlebar offset simulated
        panel.move(_event(50, 20, 10, 205))    # drag far left past left=80
        self.assertEqual(panel.xy[0], 80)

        # Secondary monitor with negative X coordinates is respected.
        tray.area.return_value = (-1920, 0, 0, 1040)
        panel.move(_event(50, 20, -500, 205))
        self.assertLess(panel.xy[0], 0)
        self.assertGreaterEqual(panel.xy[0], -1920)

    def test_lifecycle_hidden_throttle_stop_and_tclerror_guard(self):
        monitor = Mock()
        monitor.snapshot.return_value = {"now": 1000, "enabled": [], "sessions": []}
        panel = _bare_panel(lang="en", monitor=monitor, visible=False)
        panel.draw = Mock()

        panel.tick(schedule=True)
        panel.draw.assert_not_called()
        self.assertTrue(panel._dirty)
        panel.root.after.assert_called_with(4000, panel.tick)

        # show() redraws immediately when dirty.
        panel.show()
        panel.draw.assert_called_once()
        self.assertFalse(panel._dirty)

        # stop() cancels stored timers and prevents subsequent tick() execution.
        panel.stop()
        self.assertTrue(panel.stopped)
        self.assertTrue(panel.root.after_cancel.called)
        monitor.snapshot.reset_mock()
        panel.tick(schedule=True)
        monitor.snapshot.assert_not_called()

        # Exception inside snapshot does not crash tick().
        panel.stopped = False
        monitor.snapshot.side_effect = RuntimeError("transient")
        panel.tick(schedule=True)
        panel.root.after.assert_called_with(2000, panel.tick)

    def test_add_and_hide_without_a_desktop(self):
        panel = _Companion.__new__(_Companion)
        panel.root, panel.tray = Mock(), Mock()
        panel.url = "http://127.0.0.1:1234"
        panel.visible = True
        panel.xy, panel.height, panel.scale = (1, 2), 300, 1
        panel.action("toggle")
        panel.root.withdraw.assert_called_once()
        self.assertFalse(panel.visible)
        panel.action("toggle")
        panel.tray.show.assert_called_once_with(panel.root)
        self.assertTrue(panel.visible)
        with patch("agentop.tray.webbrowser.open") as open_browser:
            panel.action("add")
            open_browser.assert_called_once_with(panel.url + "#add")
        panel.action("quit")
        panel.root.quit.assert_called_once()

    def test_optional_tk(self):
        with patch.dict(sys.modules, {"tkinter": None}):
            with self.assertRaisesRegex(OSError, "Tkinter"):
                run(None, "", "en")

    def test_run_guards_destroy_tclerror(self):
        class FakeTclError(Exception):
            pass

        fake_root = Mock()
        fake_root.destroy.side_effect = FakeTclError("already destroyed")
        fake_tk = types.SimpleNamespace(Tk=Mock(return_value=fake_root), TclError=FakeTclError)
        fake_panel = Mock()
        fake_panel.tray = Mock()
        with patch.dict(sys.modules, {"tkinter": fake_tk}), \
                patch("agentop.tray._Companion", return_value=fake_panel), \
                patch("agentop.tray.os.name", "posix"):
            run(Mock(), "http://127.0.0.1:8787", "en")
        fake_panel.stop.assert_called_once()
        fake_panel.tray.close.assert_called_once()
        fake_root.destroy.assert_called_once()

    def test_tray_win_notify_reentrancy_debounce_and_shutdown(self):
        from agentop import tray_win

        self.assertEqual(tray_win._colorref("#314353"), 0x00534331)
        self.assertEqual(tray_win._colorref("#ff6b73"), 0x00736bff)

        notif = tray_win.Notification.__new__(tray_win.Notification)
        notif.ready = True
        notif.pending = []
        notif._menu_open = False
        notif._last_click = 0.0
        notif._restart = 0
        notif._original = 1
        notif._call = Mock(return_value=0)
        notif._shell = Mock(return_value=1)
        notif._menu = Mock(return_value=123)
        notif._append = Mock()
        notif._cursor = Mock()
        notif._focus = Mock()
        notif._track = Mock(return_value=1)
        notif._post = Mock()
        notif._free_menu = Mock()
        notif.hwnd = 42
        notif.data = tray_win._NotifyIcon()
        notif.data.uFlags = tray_win._NIF_BASE

        # notify() emits NIF_INFO then immediately resets flags/fields.
        flags_seen = []

        def capture_shell(cmd, _ptr):
            flags_seen.append((cmd, notif.data.uFlags, notif.data.szInfoTitle, notif.data.szInfo))
            return 1

        notif._shell.side_effect = capture_shell
        self.assertTrue(notif.notify("Circuit tripped", "api-build · Budget reached", level="error"))
        self.assertEqual(flags_seen[0][0], tray_win._NIM_MODIFY)
        self.assertTrue(flags_seen[0][1] & tray_win._NIF_INFO)
        self.assertEqual(flags_seen[0][2], "Circuit tripped")
        self.assertEqual(notif.data.uFlags, tray_win._NIF_BASE)
        self.assertEqual(notif.data.szInfo, "")
        self.assertEqual(notif.data.szInfoTitle, "")

        # popup() blocks re-entrant calls.
        notif._menu_open = True
        self.assertIsNone(notif.popup([("Hide", "toggle")]))
        notif._menu.assert_not_called()
        notif._menu_open = False
        self.assertEqual(notif.popup([("Hide", "toggle")]), "toggle")
        self.assertFalse(notif._menu_open)

        # Double-click debounce on tray icon.
        with patch("agentop.tray_win.time.monotonic", side_effect=[10.0, 10.1, 10.5]):
            notif._message(42, 0x8001, 0, tray_win._WM_LBUTTONUP)
            notif._message(42, 0x8001, 0, tray_win._WM_LBUTTONUP)
            notif._message(42, 0x8001, 0, tray_win._WM_LBUTTONUP)
        self.assertEqual(notif.pending, ["toggle", "toggle"])

        # WM_CLOSE removes tray icon and queues quit.
        notif.pending.clear()
        notif._message(42, tray_win._WM_CLOSE, 0, 0)
        self.assertFalse(notif.ready)
        self.assertEqual(notif.pending, ["quit"])

        # WM_ENDSESSION removes tray icon when session ends.
        notif.ready = True
        notif.pending.clear()
        notif._message(42, tray_win._WM_ENDSESSION, 1, 0)
        self.assertFalse(notif.ready)
        self.assertEqual(notif.pending, ["quit"])
