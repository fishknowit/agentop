import io
import json
import unittest
from datetime import datetime
from types import SimpleNamespace

from agentop.codex_quota import QuotaSync, _exchange, parse_windows
from agentop.engine import Engine
from agentop.forecast import DAY, WeeklyHistory, activity, parse_daily
from agentop.server import Monitor
from agentop.tui import render


NOW = datetime(2026, 12, 28, 12).timestamp()


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.week = WeeklyHistory()
        self.w = {"remaining": 90, "reset_at": NOW + 6*DAY}

    def read(self):
        return self.week.project(self.w, NOW, NOW)

    def test_pace_cut_daily_and_today(self):
        self.week.add(NOW - DAY/2, 100, self.w["reset_at"] + 1)
        f = self.read()
        self.assertEqual(f["pace"], 20)
        self.assertEqual(f["daily_cap"], 15)
        self.assertEqual(f["today_cap"], 7.5)
        self.assertAlmostEqual(f["daily_buffered"], 80/6)
        self.assertAlmostEqual(f["cut"], 25)
        self.assertEqual(f["eta"], NOW + 4.5*DAY)
        self.assertTrue(f["early"])

    def test_previous_reset_and_old_points_cannot_contaminate(self):
        self.w["reset_at"] = NOW + 3*DAY
        self.week.add(NOW - DAY, 99, self.w["reset_at"] - 3600)
        self.week.add(NOW - DAY - 1, 100, self.w["reset_at"])
        self.week.add(NOW - 90, 91, self.w["reset_at"])
        self.assertEqual(self.read()["status"], "learning")
        self.assertIsNone(self.read()["eta"])
        self.week.add(NOW - DAY/4, 92, self.w["reset_at"])
        f = self.read()
        self.assertEqual(f["pace"], 8)
        self.assertEqual(f["at_reset"], 66)
        self.assertFalse(f["early"])

    def test_uncertainty_no_change_and_exhaustion(self):
        self.week.add(NOW - 4*3600, 93, self.w["reset_at"])
        self.assertTrue(self.read()["sensitivity"])
        self.w["remaining"] = 93
        self.assertEqual(self.read()["status"], "learning")
        self.w["remaining"] = 0
        self.assertEqual(self.read()["status"], "empty")
        self.assertEqual(self.read()["daily_cap"], 0)

    def test_near_reset_and_stale(self):
        self.w["reset_at"] = NOW + 3600
        self.assertEqual(self.read()["daily_cap"], 90)
        self.assertEqual(self.read()["today_cap"], 90)
        self.assertIsNone(self.week.project(self.w, NOW-1000, NOW))
        self.w["reset_at"] = NOW
        self.assertIsNone(self.read())

    def test_missing_is_not_zero_and_partial_today_excluded(self):
        days = parse_daily({"dailyUsageBuckets": [
            {"startDate":"2026-12-27", "tokens":0}, {"startDate":"2026-12-26","tokens":100},
            {"startDate":"2026-12-26","tokens":100}, {"startDate":"2026-12-25","tokens":-2},
            {"startDate":"2026-12-28","tokens":8000}, {"startDate":"bad","tokens":123}]})
        a = activity(days, NOW)
        self.assertEqual(a["mean"], 100)
        self.assertEqual(a["reported"], 2)
        self.assertEqual([d["tokens"] for d in a["days"]], [None]*5+[200,0])
        self.assertIsNone(parse_daily({"dailyUsageBuckets": None}))

    def test_clock_skew_and_clamping(self):
        # Start-of-week tolerance up to 300s before reset - WEEK.
        reset = NOW + 7 * DAY
        self.week.add(reset - 7 * DAY - 250, 105, reset)
        self.assertEqual(len(self.week.samples), 1)
        self.assertEqual(next(iter(self.week.samples.values()))[1], 100.0)
        # Checked slightly ahead of now (<= 5s) and start-of-week skew allowed.
        f = self.week.project({"remaining": 105, "reset_at": reset}, NOW + 3, NOW)
        self.assertIsNotNone(f)
        self.assertEqual(f["remaining"], 100.0)
        # ETA is never in the past relative to now.
        w = {"remaining": 1, "reset_at": NOW + 3 * DAY}
        self.week.add(NOW - 4000, 50, w["reset_at"])
        f2 = self.week.project(w, NOW - 300, NOW)
        self.assertIsNotNone(f2)
        self.assertGreaterEqual(f2["eta"], NOW)

    def test_optional_usage_failure_does_not_hide_quota(self):
        q = {"primary":{"windowDurationMins":10080,"usedPercent":3,"resetsAt":int(NOW)+400000}}
        for reply in [{"error":{"message":"private"}}, {"result":{"threadUsage":["private"],
                      "dailyUsageBuckets":[{"startDate":"2026-12-27","tokens":30}]}}]:
            replies = [{"id":1,"result":{}}, {"id":2,"result":{"rateLimits":q}},dict(reply,id=3)]
            proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(
                b"".join(json.dumps(r).encode()+b"\n" for r in replies)))
            windows, days = _exchange(proc,include_usage=True)
            self.assertEqual(windows[0]["remaining"],97)
            self.assertNotIn("private",repr(days))
            self.assertEqual(days is None, "error" in reply)
            self.assertEqual(json.loads(proc.stdin.getvalue().splitlines()[-1])["method"],"account/usage/read")

    def test_forecast_on_terminal_and_web_state(self):
        e = Engine(clock=lambda: NOW)
        e.quota("Codex 7d", 100, self.w["reset_at"], observed_at=NOW-43200)
        sync = QuotaSync("auto", week=e.week)
        sync.windows = parse_windows({"rateLimits":{"primary":{"windowDurationMins":10080,
            "usedPercent":10,"resetsAt":int(self.w["reset_at"])}}})
        sync.checked = NOW
        s = Monitor(e, "watch", quota_sync=sync).snapshot()
        self.assertEqual(s["forecast"]["pace"],20)
        for width, height in ((56,21),(80,24),(134,39)):
            text = render(s, width, height, ansi=False)
            self.assertIn("Weekly forecast", text)
            self.assertIn("15.00 pp",text)
            self.assertTrue(all(len(line)==width for line in text.splitlines()))
