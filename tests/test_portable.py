"""Quota bridge and configurable provider tests, with synthetic data on loopback only."""

import contextlib
import http.client
import io
import json
import subprocess
import sys
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from agentop import claude_status
from agentop.__main__ import main, parser
from agentop.engine import Engine
from agentop.server import Gateway, LocalServer, Monitor, Panel, validate_base


ROOT = Path(__file__).resolve().parents[1]


def request(server, path, body=None, **headers):
    conn = http.client.HTTPConnection(*server.server_address, timeout=3)
    try:
        conn.request("GET" if body is None else "POST", path,
                     None if body is None else json.dumps(body), headers)
        with conn.getresponse() as response:
            return response.status, json.loads(response.read())
    finally:
        conn.close()


class RecordingPanel(Panel):
    """Inspect precisely what the subprocess sends, before server-side filtering."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.payloads.append(json.loads(body))
        with patch.object(self, "rfile", io.BytesIO(body)):
            super().do_POST()


class ClaudeStatusTests(unittest.TestCase):
    def test_cli_to_watch_panel_filters_before_sending_and_expires_each_window(self):
        now = int(time.time())
        clock = [now]
        monitor = Monitor(Engine(clock=lambda: clock[0]), "watch", subscriptions=True)
        fields = {"five_hour": {"used_percentage": 12.5, "resets_at": now + 3600},
                  "seven_day": {"used_percentage": 100, "resets_at": now + 90000}}
        data = {"transcript_path": "private-path", "session_id": "private-id",
                "workspace": {"current_dir": "private-directory"},
                "rate_limits": {**fields, "spend_limit": {"private": "billing"},
                                "five_hour": dict(fields["five_hour"], extra="private-value")}}
        with LocalServer(0, RecordingPanel, monitor=monitor, payloads=[]) as panel:
            cli = subprocess.run([sys.executable, "-B", "-m", "agentop", "--claude-status",
                                  "--port", str(panel.server_port)], cwd=ROOT, timeout=10,
                                 input=json.dumps(data), text=True, capture_output=True, check=True)
            self.assertIn("87.5%", cli.stdout)
            self.assertIn("0.0%", cli.stdout)
            self.assertNotIn("private", cli.stdout + cli.stderr)
            self.assertEqual(panel.payloads, [{"rate_limits": fields}])
            _, state = request(panel, "/api/state")
            self.assertTrue(state["subscriptions"])
            self.assertEqual(state["quotas"], [])
            self.assertEqual(state["sessions"], [])
            self.assertNotIn("private", json.dumps(state))
            self.assertEqual(state["claude"]["windows"], {
                "five_hour": {"remaining": 87.5, "reset_at": now + 3600},
                "seven_day": {"remaining": 0, "reset_at": now + 90000},
            })
            clock[0] += 3600
            self.assertEqual(set(monitor.snapshot()["claude"]["windows"]), {"seven_day"})
            clock[0] += 90000
            self.assertFalse((monitor.snapshot()["claude"] or {}).get("windows"))

    def test_partial_or_malformed_status(self):
        valid = {"used_percentage": 0, "resets_at": 2000}
        for bad in [None, [], {}, dict(valid, resets_at=1000), dict(valid, resets_at=True),
                    dict(valid, resets_at="2000"), dict(valid, used_percentage=False),
                    dict(valid, used_percentage=-1), dict(valid, used_percentage=100.1),
                    dict(valid, used_percentage=float("nan"))]:
            with self.subTest(bad=bad):
                fields = {"five_hour": bad, "seven_day": valid}
                self.assertEqual(claude_status.limits({"rate_limits": fields}, 1000),
                                 {"seven_day": valid})
        for data in [None, [], {}, {"rate_limits": 1}]:
            self.assertFalse(claude_status.limits(data, 1000))

    def test_timeout_keeps_local_status_and_missing_limits_do_not_send(self):
        data = {"rate_limits": {"five_hour": {"used_percentage": 25, "resets_at": time.time() + 60}}}
        for raw in [json.dumps(data).encode(), b"{}", b"not-json"]:
            with self.subTest(raw=raw), patch("sys.stdin") as stdin, \
                    patch("http.client.HTTPConnection") as client, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                stdin.buffer = io.BytesIO(raw)
                client.return_value.getresponse.side_effect = TimeoutError
                claude_status.send_status(8790)
                if b"rate_limits" in raw:
                    self.assertIn("75.0%", output.getvalue())
                    self.assertIn("offline", output.getvalue())
                    self.assertLessEqual(client.call_args.kwargs["timeout"], 1)
                    client.return_value.close.assert_called_once()
                else:
                    client.assert_not_called()
                    self.assertIn("unavailable", output.getvalue())

    def test_status_is_local_watch_only(self):
        limits = {"rate_limits": {"seven_day": {"used_percentage": 4, "resets_at": 2000}}}
        path = "/api/claude/status"
        monitor = Monitor(Engine(clock=lambda: 1000), "watch")
        h = {"X-Agentop": "1"}
        with LocalServer(0, Panel, monitor=monitor) as panel:
            self.assertEqual(request(panel, path, limits)[0], 403)
            self.assertEqual(request(panel, path, limits, Origin="https://example.invalid", **h)[0], 403)
            self.assertEqual(request(panel, path, {}, **h)[0], 400)
            self.assertIsNone(monitor.snapshot()["claude"])
            self.assertEqual(request(panel, path, limits, **h)[0], 200)
            self.assertEqual(monitor.snapshot()["claude"]["windows"]["seven_day"]["remaining"], 96)
        with LocalServer(0, Panel, monitor=Monitor(Engine(), "proxy")) as panel:
            self.assertEqual(request(panel, path, limits, **h)[0], 409)


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), data))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"model":"test","usage":{"prompt_tokens":15,"completion_tokens":9}}')


class ProviderBaseTests(unittest.TestCase):
    def test_explicit_base_replaces_v1_and_does_not_change_messages(self):
        engine = Engine()
        payload = {"model": "test", "messages": [{"role": "user", "content": "private-prompt"}]}
        token = "Bearer test-only"
        with LocalServer(0, Provider, calls=[]) as custom, LocalServer(0, Provider, calls=[]) as default:
            origins = {"openai": default.url, "anthropic": default.url}
            for prefix, endpoint in (("/v1beta/openai", "/chat/completions"),
                                     ("/compatible-mode/v1", "/chat/completions"),
                                     ("/api/v1", "/responses"), ("", "/chat/completions")):
                args = parser().parse_args(["--proxy", "--openai-base", custom.url + prefix + "/"])
                with self.subTest(prefix=prefix), LocalServer(
                    0, Gateway, engine=engine, origins=origins, openai_base=args.openai_base
                ) as relay:
                    status, reply = request(relay, "/s/worker/v1" + endpoint + "?test=yes",
                                            payload, Authorization=token)
                    self.assertEqual(status, 200)
                    self.assertEqual(reply["usage"]["prompt_tokens"], 15)
                    self.assertEqual(default.calls, [])
                    self.assertEqual(custom.calls.pop(), (prefix + endpoint + "?test=yes", token, payload))
                    self.assertEqual(request(relay, "/s/other/v1/messages", payload)[0], 200)
                    self.assertEqual(default.calls.pop(), ("/v1/messages", None, payload))
                    self.assertEqual(custom.calls, [])
        state = engine.snapshot()
        worker = next(s for s in state["sessions"] if s["id"] == "worker")
        self.assertEqual((worker["input"], worker["output"]), (60, 36))
        self.assertNotIn(token, json.dumps(state))
        self.assertNotIn("private-prompt", json.dumps(state))

    def test_base_validation_and_cli_modes(self):
        self.assertEqual(validate_base("https://example.invalid/api/v1/"), "https://example.invalid/api/v1")
        for base in ("http://example.invalid/api", "https://user@example.invalid",
                     "https://example.invalid/a/../b", "https://example.invalid/a?x=1",
                     "https://example.invalid/a#x", "https://example.invalid//a", "file:///x"):
            with self.subTest(base=base), self.assertRaises(ValueError):
                validate_base(base)
        with patch("agentop.__main__.serve") as serve, contextlib.redirect_stderr(io.StringIO()):
            for flags in (["--claude-status", "--watch"], ["--subscriptions", "--proxy"],
                          ["--subscriptions", "--since-midnight"], ["--claude-status", "--agy-quota"],
                          ["--openai", "https://example.invalid", "--openai-base", "https://example.invalid/a"]):
                with self.subTest(flags=flags), self.assertRaises(SystemExit) as exc:
                    main(flags)
                self.assertEqual(exc.exception.code, 2)
            serve.assert_not_called()
            main(["--subscriptions", "--agy-quota", "--codex-quota"])
            args = serve.call_args.args[0]
            self.assertTrue(args.subscriptions)
            self.assertIsNone(args.watch)
            self.assertEqual((args.agy_quota, args.codex_quota), ("auto", "auto"))
