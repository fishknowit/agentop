"""No account, user settings or real Codex installation required."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentop.codex_quota import QuotaSync
from agentop.forecast import DAY, WeeklyHistory
from agentop.forecast_cache import CachedWeek
from agentop.sources import Sources


NOW = 1_798_500_000
RESET = NOW + 3 * DAY


class CacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "agentop"

    def snapshot(self, profile, checked, left, reset=RESET):
        logs = WeeklyHistory()
        logs.add(checked - DAY, 100, reset)
        sources = Sources(self.root / "sources.json", initial=["codex"],
                          week=logs, forecast_history=profile)
        with patch.object(QuotaSync, "start"):
            sources.start()
        self.addCleanup(sources.close)
        worker = sources._workers["codex"]
        worker.checked = checked
        worker._store(([dict(minutes=10080, remaining=left, reset_at=reset)], None))
        state = dict(now=checked)
        sources.apply(state)
        return state

    def test_restart_recovers_only_matching_official_profile_and_reset(self):
        first = self.snapshot("office", NOW - DAY // 2, 88)
        self.assertEqual(first["forecast"]["status"], "learning")
        self.assertEqual(first["quota_sync"]["history"], "saved")
        self.assertNotIn("office", json.dumps(first))
        other = self.snapshot("personal", NOW - DAY // 4, 97)
        self.assertEqual(other["forecast"]["status"], "learning")
        restarted = self.snapshot("office", NOW, 78, RESET + 1)
        self.assertEqual(restarted["forecast"]["pace"], 20)
        self.assertEqual(restarted["forecast"]["start"], NOW - DAY // 2)
        cache = CachedWeek(self.root, "office").path
        self.assertNotIn("office", cache.name)
        self.assertEqual(json.loads(cache.read_text()),
                         [[NOW - DAY // 2, 88, RESET], [NOW, 78, RESET + 1]])
        if os.name != "nt":
            self.assertEqual(cache.stat().st_mode & 0o077, 0)
            self.assertEqual(cache.parent.stat().st_mode & 0o077, 0)
        changed = self.snapshot("office", NOW + 3600, 60, RESET + DAY)
        self.assertEqual(changed["forecast"]["status"], "learning")
        self.assertEqual(len(json.loads(cache.read_text())), 1)

    def test_default_no_files_or_history_on_bad_profile_or_no_weekly_window(self):
        self.assertNotIn("history", self.snapshot(None, NOW, 50)["quota_sync"])
        for alias in ("", "user@example.invalid", "../bad", "x" * 49, 1):
            with self.assertRaises(ValueError):
                Sources(self.root / "sources.json", forecast_history=alias)
        week = CachedWeek(self.root, "work")
        sync = QuotaSync("auto", week=week)
        sync.checked = NOW
        sync._store(([dict(minutes=300, remaining=53, reset_at=NOW + 3600)], None))
        self.assertEqual(week.status, "pending")
        self.assertFalse(self.root.exists())

    def test_corrupted_oversized_or_stale_samples_never_break_live_quotas(self):
        cache = CachedWeek(self.root, "work")
        cache.add(NOW - DAY - 1, 100, RESET)
        path = cache.path
        bad_rows = [None, "bad", [True, 1, 3], [NOW, 3], [NOW - 5000, float("nan"), RESET],
                    [NOW - DAY - 1, 100, RESET], [NOW + DAY, 100, RESET], [NOW, 100, 10**400]]
        for raw in (b"corrupt", b"x" * 150000, json.dumps(bad_rows).encode()):
            path.write_bytes(raw)
            state = self.snapshot("work", NOW, 60)
            self.assertEqual(state["quotas"][0]["remaining"], 60)
            self.assertEqual(state["forecast"]["status"], "learning")
            self.assertEqual(json.loads(path.read_text()), [[NOW, 60, RESET]])

    def test_failed_replace_and_linked_cache_fall_back_to_memory(self):
        cache = CachedWeek(self.root, "work")
        cache.add(NOW - 7200, 75, RESET)
        before = cache.path.read_bytes()
        with patch("agentop.forecast_cache.os.replace", side_effect=PermissionError):
            cache.add(NOW, 70, RESET)
        self.assertEqual(cache.status, "memory")
        self.assertEqual(cache.path.read_bytes(), before)
        self.assertEqual(len(cache.samples), 2)
        self.assertEqual(len(list(cache.path.parent.iterdir())), 2)
        # Simulate a hard link even when the test filesystem disallows linking.
        original = Path.lstat
        linked = SimpleNamespace(st_mode=cache.path.stat().st_mode, st_nlink=2)
        with patch.object(Path, "lstat", lambda p: linked if p == cache.path else original(p)):
            cache.add(NOW + 3600, 65, RESET)
        self.assertEqual(cache.status, "memory")
        self.assertEqual(cache.path.read_bytes(), before)

    def test_overlapping_writers_merge_atomic_samples(self):
        # Distinct writer objects exercise the file lock, not a shared Python lock.
        a = CachedWeek(self.root, "work")
        b = CachedWeek(self.root, "work")
        a.add(NOW - 3600, 60, RESET)
        b.add(NOW - 1800, 59, RESET)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda history: history.add(NOW, 58, RESET), [a, b]))
        self.assertEqual(json.loads(a.path.read_text()),
                         [[NOW - 3600, 60, RESET], [NOW - 1800, 59, RESET], [NOW, 58, RESET]])
        self.assertEqual(a.status, "saved")
        self.assertEqual(b.status, "saved")
