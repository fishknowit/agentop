import json
import unittest
from concurrent.futures import ThreadPoolExecutor

from agentop.engine import Engine


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.5
        self.engine = Engine(clock=lambda: self.now)

    def session(self, sid="one"):
        return next(s for s in self.engine.snapshot()["sessions"] if s["id"] == sid)

    def test_exact_budget_trip_and_isolation(self):
        e = self.engine
        for _ in range(20):
            self.assertTrue(e.admit("one", "model"))
            e.record("one", "model", 0, 0, 10_000)
        self.assertEqual(self.session()["status"], "tripped")
        self.assertEqual(self.session()["spent"], 2.0)
        self.assertFalse(e.admit("one", "other"))
        self.assertTrue(e.admit("two", "model"))
        self.assertEqual(self.session()["blocked"], 1)
        self.assertFalse(e.action("one", "pause"))
        self.assertTrue(e.action("one", "resume"))
        self.assertTrue(e.admit("one", "model"))
        e.record("one", "model", 0, 0, 10_000)
        self.assertEqual(self.session()["spent"], .1)
        self.assertEqual(self.session()["cost"], 2.1)
        self.assertFalse(e.action("one", "resume"))

    def test_overlapping_failures_are_distinct_and_old_ids_stay_seen(self):
        e = self.engine
        history = [(f"a{i}", "TS2322") for i in range(4)]
        history.extend((f"b{i}", "ENOENT") for i in range(3))
        self.assertTrue(e.admit("one", "model", history))
        self.assertTrue(e.admit("one", "model", history))
        self.assertEqual(self.session()["errors"], 4)
        self.now += 179.99
        history.append(("new", "TS2322"))
        self.assertFalse(e.admit("one", "model", history))
        self.assertIn("TS2322", self.session()["reason"])
        self.assertEqual(self.session()["blocked"], 1)
        self.assertTrue(e.action("one", "resume"))
        self.assertTrue(e.admit("one", "model", history))
        self.assertEqual(self.session()["errors"], 0)

    def test_failure_window_and_observe_mode(self):
        e = self.engine
        first = [(str(i), "TS2322") for i in range(4)]
        self.assertTrue(e.observe("one", "m", first))
        self.now += 180
        self.assertTrue(e.observe("one", "m", [("fresh", "TS2322")]))
        self.assertEqual(self.session()["errors"], 1)
        self.assertFalse(e.observe("one", "m", [(f"x{i}", "TS2322") for i in range(4)]))
        e.observe("one", "m")
        self.assertEqual(self.session()["blocked"], 0)
        self.assertEqual(self.session()["status"], "tripped")

    def test_cache_read_write_and_model_override(self):
        e = self.engine = Engine(prices={"*": [0, 0, 1, 0], "a": [2, .5, 5, 3]})
        e.record("one", "a", 100_000, 30_000, 10_000, 20_000, event_id="e1")
        e.record("one", "a", 100_000, 30_000, 10_000, 20_000, event_id="e1")
        self.assertEqual(self.session()["cost"], .225)
        self.assertEqual(self.session()["input"], 100_000)
        self.assertEqual(self.session()["cached"], 30_000)
        self.assertEqual(self.session()["output"], 10_000)
        e.record("one", "b", 50, 0, 100_000)
        self.assertEqual(self.session()["cost"], .325)
        with self.assertRaises(ValueError):
            e.record("one", "b", 50, 40, 100, 20)
        self.assertEqual(self.session()["cost"], .325)

    def test_exact_rolling_minute_history_and_idle_state(self):
        e = self.engine
        e.record("one", "m", 8_000, 0, 1_000)
        self.now += 59.75
        e.record("two", "m", 0, 0, 2_000)
        self.assertEqual(e.snapshot()["history"], [.03] + [0.] * 58 + [.02])
        self.assertEqual(self.session()["rpm"], .03)
        self.assertEqual(self.session()["tpm"], 9000)
        self.now += .25
        self.assertEqual(self.session()["tpm"], 0)
        self.assertEqual(self.session()["rpm"], 0.)
        self.assertEqual(self.session()["status"], "idle")
        self.assertEqual(self.session("two")["status"], "active")
        self.assertEqual(self.session()["cost"], .03)
        self.assertEqual(e.snapshot()["history"], [0.] * 59 + [.02])

    def test_pause_and_inflight_charges(self):
        e = self.engine
        self.assertFalse(e.action("missing", "pause"))
        self.assertTrue(e.admit("one", "m"))
        self.assertTrue(e.action("one", "pause"))
        self.assertFalse(e.admit("one", "m"))
        self.assertEqual(self.session()["status"], "paused")
        e.record("one", "m", 0, 0, 300_000)
        self.assertEqual(self.session()["status"], "tripped")
        self.assertEqual(self.session()["cost"], 3.0)
        self.assertTrue(e.action("one", "resume"))
        self.assertEqual(self.session()["spent"], 0.)

    def test_quotas_events_and_snapshot_isolation(self):
        e = self.engine
        e.quota("week", 115, self.now + 1)
        e.quota("5h", 13, self.now + 2)
        e.quota("5h", 9, self.now + 2)
        e.notice("system", "first")
        e.notice("system", "second\x1b[0m\n")
        snapshot = e.snapshot()
        json.dumps(snapshot, allow_nan=False)
        self.assertNotIn("\x1b", snapshot["events"][0]["message"])
        self.assertEqual(snapshot["events"][1]["message"], "first")
        self.assertEqual([q["remaining"] for q in snapshot["quotas"]], [100, 9])
        snapshot["events"][0].clear()
        snapshot["quotas"][1].clear()
        self.now += 1
        self.assertEqual([q["remaining"] for q in e.snapshot()["quotas"]], [9])
        self.assertEqual(e.snapshot()["events"][0]["kind"], "info")

    def test_concurrent_duplicate_usage_and_single_trip(self):
        e = self.engine
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda i: e.record("one", "m", 0, 0, 20_000, event_id=str(i % 11)),
                          range(500)))
        self.assertEqual(self.session()["cost"], 2.2)
        self.assertEqual(sum(event["kind"] == "trip" for event in e.snapshot()["events"]), 1)

    def test_reject_invalid_settings(self):
        for settings in (dict(budget=0), dict(budget=float("nan")), dict(error_limit=0),
                         dict(window=-5), dict(prices={"*": [1, 2, 3, -1]}),
                         dict(prices={"*": [1, 2]})):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                Engine(**settings)

    def test_on_trip_callback_outside_lock_and_break_on_trip(self):
        calls = []

        def on_trip(sid, reason):
            # Must not deadlock when inspecting engine inside callback.
            self.assertEqual(e.reason(sid), reason)
            calls.append((sid, reason))

        e = Engine(budget=1.0, error_limit=2, clock=lambda: self.now, on_trip=on_trip)
        # Three identical errors in one batch should break immediately after the 2nd.
        self.assertFalse(e.admit("s1", "gpt-5", [("c1", "TS2322"), ("c2", "TS2322"), ("c3", "TS2322")]))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "s1")
        err_events = [ev for ev in e.snapshot()["events"] if ev["kind"] == "error"]
        self.assertEqual(len(err_events), 2)

        # Budget trip also fires on_trip outside lock.
        e.record("s2", "claude-sonnet-4", 0, 0, 100_000)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0], "s2")
        self.assertIn("Budget reached", e.reason("s2"))
        self.assertEqual(e.reason("missing"), "")

    def test_write_1h_cache_saved_blocked_saved_ctx_and_read_only(self):
        e = Engine(budget=10.0, clock=lambda: self.now)
        # claude-sonnet-4: (3.0, 0.3, 15.0, 3.75), 1h write = 6.0 / 1M.
        # 100k plain + 50k read + 20k write5m + 30k write1h = 200k input, 10k out.
        # Cost = 0.3 + 0.015 + 0.075 + 0.18 + 0.15 = 0.72
        # cache_saved = 50k*(3-0.3)/1M - 20k*(3.75-3)/1M - 30k*(6-3)/1M
        #             = 0.135 - 0.015 - 0.09 = 0.03
        self.assertTrue(e.admit("p1", "claude-sonnet-4"))
        e.record("p1", "claude-sonnet-4", 200_000, 50_000, 10_000, 20_000, write_1h_tokens=30_000)
        # Historical record with older timestamp must not move s.last backward.
        e.record("p1", "claude-sonnet-4", 10_000, 0, 0, historical_at=self.now - 500)
        # Pause and block a request -> blocked_saved averages recent_charges.
        self.assertTrue(e.action("p1", "pause"))
        self.assertFalse(e.admit("p1", "claude-sonnet-4"))
        # Read-only touch + observe.
        e.touch("ro1", "gpt-5", read_only=True)
        snap = e.snapshot()
        p1 = next(s for s in snap["sessions"] if s["id"] == "p1")
        ro1 = next(s for s in snap["sessions"] if s["id"] == "ro1")
        self.assertAlmostEqual(p1["cost"], 0.75, places=6)
        self.assertEqual(p1["cache_write"], 50_000)
        self.assertAlmostEqual(p1["cache_saved"], 0.03, places=6)
        self.assertEqual(p1["requests"], 2)
        self.assertFalse(p1["read_only"])
        self.assertEqual(p1["ctx_pct"], 100.0)
        self.assertEqual(p1["last"], self.now)
        self.assertAlmostEqual(p1["blocked_saved"], (0.72 + 0.03) / 2, places=6)
        self.assertAlmostEqual(snap["cache_saved"], 0.03, places=6)
        self.assertAlmostEqual(snap["blocked_saved"], (0.72 + 0.03) / 2, places=6)
        self.assertTrue(ro1["read_only"])
        self.assertEqual(ro1["ctx_pct"], 0.0)

        # Bool values and overflowed write_1h_tokens are rejected.
        with self.assertRaises(ValueError):
            e.record("p1", "claude-sonnet-4", True, 0, 0)
        with self.assertRaises(ValueError):
            e.record("p1", "claude-sonnet-4", 10, 0, 0, write_1h_tokens=True)
        with self.assertRaises(ValueError):
            e.record("p1", "claude-sonnet-4", 100, 50, 0, 30, write_1h_tokens=30)

    def test_session_and_quota_caps_and_codex_7d_without_observed_at(self):
        e = Engine(clock=lambda: self.now)
        # Session cap at 512, evicting oldest idle first.
        e.touch("oldest-idle", "m", at=self.now - 120)
        for i in range(515):
            e.touch(f"s-{i}", "m", at=self.now)
        snap = e.snapshot()
        self.assertEqual(len(snap["sessions"]), 512)
        self.assertNotIn("oldest-idle", {s["id"] for s in snap["sessions"]})

        # Quota cap at 32, pruning expired entries first.
        for i in range(40):
            e.quota(f"q-{i}", 50, self.now - 10 if i < 20 else self.now + 3600)
        self.assertLessEqual(len(e._quotas), 32)

        # Codex 7d feeds week history even when observed_at is None (clamped 0..100).
        e.quota("Codex 7d", 115, self.now + 86400)
        self.assertTrue(e.week.samples)
        point = next(iter(e.week.samples.values()))
        self.assertEqual(point[1], 100.0)

    def test_i18n_new_messages_and_diagnostics(self):
        from agentop.i18n import zh_message

        self.assertEqual(
            zh_message("Built-in rates active; unlisted models use sample rates"),
            "已启用内置费率，未收录模型采用示例费率",
        )
        self.assertEqual(zh_message("Tool error (2/5)"), "工具错误 (2/5)")
        self.assertEqual(zh_message("Tool error repeated 5 times in 180s"), "180 秒内出现 5 次 工具错误")
        self.assertEqual(zh_message("exit 1 repeated 3 times in 60s"), "60 秒内出现 3 次 退出码 1")
        self.assertEqual(zh_message("exit -11 (1/5)"), "退出码 -11 (1/5)")
        for label in (
            "compile:fatal", "compile:error", "link:error", "make:error",
            "go:compile", "go:test", "go:panic", "rust:panic", "cargo:test",
            "pytest:failed", "js:test", "shell:error", "signal:crash",
        ):
            with self.subTest(label=label):
                translated = zh_message(f"{label} repeated 3 times in 60s")
                self.assertIn("60 秒内出现 3 次", translated)
                self.assertNotIn(label, translated)
