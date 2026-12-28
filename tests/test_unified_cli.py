"""Tests for unified CLI dispatch (`agentop run`, `--watch --proxy`, `--claude-logs`)."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentop.__main__ import _build_log_readers, main, parser
from agentop.claude_logs import ClaudeLogs
from agentop.codex_logs import CodexLogs
from agentop.engine import Engine


class UnifiedCLITests(unittest.TestCase):
    def test_forecast_cache_requires_a_live_reader(self):
        with patch("agentop.__main__.serve") as serve, contextlib.redirect_stderr(io.StringIO()):
            for mode in ("--watch", "--proxy", "--showcase", "--demo", "--agy-quota", "--claude-status"):
                with self.subTest(mode=mode), self.assertRaises(SystemExit):
                    main([mode, "--forecast-history", "desk"])
            serve.assert_not_called()
            main(["--watch", "--codex-quota", "--forecast-history", "desk"])
            self.assertEqual(serve.call_args.args[0].forecast_history, "desk")

    def test_profile_is_passed_without_forcing_discovery(self):
        with patch("agentop.__main__.Sources") as sources, patch("agentop.__main__.LocalServer"), \
                patch("agentop.__main__.tui.run"), patch("sys.stdin") as stdin, patch("sys.stdout") as stdout:
            stdin.isatty.return_value = stdout.isatty.return_value = True
            main(["--forecast-history", "desk", "--no-discover"])
        self.assertEqual(sources.call_args.kwargs["forecast_history"], "desk")
        self.assertFalse(sources.call_args.kwargs["discover"])

    def test_run_subcommand_dispatch(self):
        err = io.StringIO()
        with patch("sys.stderr", err):
            code = main(["run", "--budget", "1", "--", sys.executable, "-c", "import sys; sys.exit(7)"])
        self.assertEqual(code, 7)

    def test_unified_watch_and_proxy_flags_allowed(self):
        with patch("agentop.__main__.serve") as serve:
            main(["--watch", "--proxy", "--codex-quota", "--agy-quota"])
            args = serve.call_args.args[0]
            self.assertTrue(args.proxy)
            self.assertIsNotNone(args.watch)
            self.assertEqual((args.codex_quota, args.agy_quota), ("auto", "auto"))

    def test_claude_logs_and_watch_readers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            codex_dir = root / "codex_sessions"
            claude_dir = root / "claude_projects"
            codex_dir.mkdir()
            claude_dir.mkdir()
            args = parser().parse_args(["--watch", str(codex_dir), "--claude-logs", str(claude_dir)])
            readers = _build_log_readers(args, Engine(), since=None)
            self.assertEqual([type(r) for r in readers], [CodexLogs, ClaudeLogs])

    def test_exclusive_modes_still_rejected(self):
        with patch("agentop.__main__.serve") as serve, contextlib.redirect_stderr(io.StringIO()):
            for flags in (
                ["--demo", "--proxy"],
                ["--showcase", "--claude-logs"],
                ["--subscriptions", "--claude-logs"],
            ):
                with self.subTest(flags=flags), self.assertRaises(SystemExit) as exc:
                    main(flags)
                self.assertEqual(exc.exception.code, 2)
            serve.assert_not_called()

    def test_subprocess_exit_code_propagation_and_unified_http_state(self):
        import http.client
        import json
        import subprocess
        from agentop.server import LocalServer, Monitor, Panel
        from agentop.sources import Sources

        proc = subprocess.run(
            [sys.executable, "-B", "-m", "agentop", "run", "--budget", "1", "--",
             sys.executable, "-c", "import sys; sys.exit(7)"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 7)

        engine = Engine()
        sources = Sources(initial=["claude"], persist=False)
        monitor = Monitor(
            engine,
            "proxy",
            "http://127.0.0.1:8788/s/demo/v1",
            sources=sources,
            lang="en",
            log_sources=["claude"],
            watching=True,
        )
        with LocalServer(0, Panel, monitor=monitor, lang="en") as panel:
            conn = http.client.HTTPConnection("127.0.0.1", panel.server_port, timeout=5)
            try:
                conn.request("GET", "/api/state")
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                state = json.loads(resp.read())
                self.assertEqual(state["mode"], "proxy")
                self.assertEqual(state["lang"], "en")
                self.assertEqual(state["log_sources"], ["claude"])
                self.assertTrue(state["watching"])
                self.assertTrue(state["configurable"])

                for brand in ("claude", "antigravity", "codex"):
                    conn.request("GET", f"/brands/{brand}.png")
                    img = conn.getresponse()
                    raw = img.read()
                    self.assertEqual(img.status, 200)
                    self.assertEqual(img.getheader("Content-Type"), "image/png")
                    self.assertTrue(raw.startswith(b"\x89PNG"))
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
