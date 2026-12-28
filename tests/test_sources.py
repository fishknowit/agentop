"""Registry and persistence checks with synthetic data, never CLI or real settings."""
import http.client
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agentop.engine import Engine
from agentop.forecast import WeeklyHistory
from agentop.server import LocalServer, Monitor, Panel
from agentop.sources import PROVIDERS, Sources


class SourcesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "agentop" / "sources.json"
        self.codex = self.enterContext(patch("agentop.sources.QuotaSync"))
        self.agy = self.enterContext(patch("agentop.sources.AgySync"))
        self.codex.return_value.apply.side_effect = lambda state: state.update(
            quota_sync={"checked": 10}, account_usage={"days": []},
            forecast={"status": "learning"}, quotas=["from-account"])
        self.agy.return_value.apply.side_effect = lambda state: state.update(
            antigravity={"groups": []})

    def test_empty_and_push_only_do_not_start_any_reader(self):
        with patch.dict(os.environ, APPDATA=str(self.root), XDG_CONFIG_HOME=str(self.root)):
            sources = Sources()
        self.assertEqual(sources.path, self.path)
        sources.start()
        self.assertFalse(self.path.parent.exists())
        self.assertEqual(sources.enabled, [])
        self.assertTrue(sources.set_enabled("claude", True))
        sources.enabled.clear()
        state = {"quotas": ["from-logs"]}
        sources.apply(state)
        self.assertEqual(state, {"enabled": ["claude"], "detected": [], "temporary": False, "quotas": ["from-logs"]})
        self.assertEqual(json.loads(self.path.read_text()), {"enabled": ["claude"]})
        sources.refresh()
        sources.close()
        self.codex.assert_not_called()
        self.agy.assert_not_called()

    def test_selection_persists_but_data_and_paths_do_not(self):
        sources = Sources(self.path, codex_binary="private", agy_binary="also-private")
        sources.start()
        sources.set_enabled("codex", True)
        sources.set_enabled("codex", True)
        sources.set_enabled("antigravity", True)
        sources.start()
        self.codex.return_value.start.assert_called_once()
        self.assertIsInstance(self.codex.call_args.kwargs["week"], WeeklyHistory)
        self.agy.assert_called_once_with("also-private")
        state = {}
        sources.apply(state)
        self.assertEqual(state["quotas"], ["from-account"])
        for key in ("account_usage", "forecast", "quota_sync", "antigravity"):
            self.assertIn(key, state)
        sources.set_enabled("codex", False)
        sources.refresh()
        self.codex.return_value.refresh.assert_not_called()
        self.agy.return_value.refresh.assert_called_once()
        self.codex.return_value.close.assert_called_once()
        state = {}
        sources.apply(state)
        self.assertEqual(state, {"enabled": ["antigravity"], "detected": [], "temporary": False, "quotas": [], "antigravity": {"groups": []}})
        sources.close()
        sources.close()
        self.agy.return_value.close.assert_called_once()
        self.assertEqual(json.loads(self.path.read_text()), {"enabled": ["antigravity"], "disabled": ["codex"]})
        again = Sources(self.path)
        self.assertEqual(again.enabled, ["antigravity"])
        again.start()
        self.agy.assert_called_with("auto")
        again.set_enabled("antigravity", False)
        again.close()
        self.assertEqual(Sources(self.path).enabled, [])

    def test_initial_and_volatile_modes_bypass_personal_config(self):
        week = WeeklyHistory()
        with patch("agentop.sources._read", side_effect=AssertionError), \
             patch("agentop.sources._write", side_effect=AssertionError):
            for options in ({"persist": False}, {"initial": []}, {"initial": ["codex"]}):
                sources = Sources(week=week, codex_binary="binary", **options)
                sources.start()
                self.assertEqual(sources.enabled, options.get("initial", []))
                sources.set_enabled("claude", True)
                sources.close()
        self.codex.assert_called_once_with("binary", week=week)

    def test_invalid_selection_never_starts_workers(self):
        self.path.parent.mkdir()
        for raw in ('{"enabled":["codex","unknown"]}', '{"enabled":"codex"}', 'not json',
                    '{"enabled":[{}]}', '{}', '[]', '{"enabled":["codex"],"extra":1}'):
            self.path.write_text(raw)
            sources = Sources(self.path)
            sources.start()
            self.assertEqual(sources.enabled, [])
            sources.close()
        for provider, flag in (("bad", True), ("codex", "true"), ("claude", 1), ([], True)):
            with self.assertRaises(ValueError):
                sources.set_enabled(provider, flag)
        self.agy.assert_not_called()
        self.codex.assert_not_called()

    def test_write_failure_leaves_choice_unchanged(self):
        sources = Sources(self.path)
        sources.start()
        sources.set_enabled("claude", True)
        with patch("agentop.sources.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                sources.set_enabled("codex", True)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(sources.enabled, ["claude"])
        self.assertEqual(Sources(self.path).enabled, ["claude"])
        self.codex.assert_not_called()
        sources.close()

    def test_concurrent_toggles_match_snapshot(self):
        sources = Sources(self.path)
        sources.start()

        def run(i):
            name = PROVIDERS[i % 3]
            sources.set_enabled(name, bool(i % 2))
            state = {}
            sources.apply(state)
            self.assertEqual("codex" in state["enabled"], "quota_sync" in state)
            self.assertEqual("antigravity" in state["enabled"], "antigravity" in state)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(run, range(24)))
        self.assertEqual(Sources(self.path).enabled, sources.enabled)
        sources.close()

    def test_api_removal_clears_push_data_and_stops_polls(self):
        sources = Sources(self.path)
        sources.start()
        self.addCleanup(sources.close)
        monitor = Monitor(Engine(clock=lambda: 1000), "watch", subscriptions=True, sources=sources)
        with LocalServer(0, Panel, monitor=monitor) as panel:
            def post(path, body):
                client = http.client.HTTPConnection(*panel.server_address, timeout=3)
                try:
                    client.request("POST", path, json.dumps(body), {"X-Agentop": "1"})
                    with client.getresponse() as response:
                        return response.status
                finally:
                    client.close()

            def choose(name, enabled):
                return post("/api/sources", {"provider": name, "enabled": enabled})

            data = {"rate_limits": {"five_hour": {"used_percentage": 35, "resets_at": 2000}}}
            self.assertEqual(monitor.snapshot()["enabled"], [])
            self.assertEqual(post("/api/claude/status", data), 409)
            self.assertEqual(choose("codex", 1), 400)
            self.assertEqual(choose("unknown", True), 400)
            self.assertEqual(choose("claude", True), 200)
            self.assertEqual(post("/api/claude/status", data), 200)
            self.assertEqual(monitor.snapshot()["claude"]["windows"]["five_hour"]["remaining"], 65)
            self.assertEqual(choose("claude", False), 200)
            self.assertIsNone(monitor.snapshot()["claude"])
            self.assertEqual(post("/api/claude/status", data), 409)
            self.assertEqual(choose("antigravity", True), 200)
            self.assertIn("antigravity", monitor.snapshot())
            self.assertEqual(choose("antigravity", False), 200)
            self.assertNotIn("antigravity", monitor.snapshot())
            self.agy.return_value.close.assert_called_once()
            self.codex.assert_not_called()

    def test_scan_runs_discovery_outside_lock_and_updates_worker_under_worker_lock(self):
        sources = Sources(self.path, discover=True)
        sources.start()
        self.addCleanup(sources.close)
        sources.set_enabled("codex", True)

        def check_unlocked():
            self.assertFalse(sources._lock.locked())
            return {"codex": "/usr/local/bin/codex"}

        with patch("agentop.sources.discover_clients", side_effect=check_unlocked):
            detected = sources.scan()
        self.assertEqual(detected, ["codex"])
        self.assertEqual(self.codex.return_value.binary, "/usr/local/bin/codex")
        self.codex.return_value.lock.__enter__.assert_called()

    def test_read_rejects_oversized_or_linked_sources_file(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b" " * 5000)
        sources = Sources(self.path)
        self.assertEqual(sources.enabled, [])