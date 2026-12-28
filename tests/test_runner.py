"""Tests for locale auto-detection and the one-command agent wrapper."""

import contextlib
import io
import json
import os
import re
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from unittest.mock import MagicMock, patch

from agentop.engine import Engine
from agentop.locale_detect import default_lang
from agentop.runner import (
    derive_session_id,
    parse_run_args,
    run_wrapped,
    sanitize_session_id,
    validate_attach_url,
)
from agentop.server import Gateway, LocalServer, _SID


class FakeUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.server.calls.append((self.path, json.loads(body)))
        if self.path == "/v1/messages":
            payload = {
                "id": f"msg_{len(self.server.calls)}",
                "type": "message",
                "usage": {"input_tokens": 500, "output_tokens": 250},
            }
        else:
            payload = {
                "id": f"resp_{len(self.server.calls)}",
                "usage": {"input_tokens": 500, "output_tokens": 250},
            }
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)


class LocaleDetectTests(unittest.TestCase):
    def test_env_variables_and_precedence(self):
        self.assertEqual(default_lang({"AGENTOP_LANG": "zh"}), "zh")
        self.assertEqual(default_lang({"AGENTOP_LANG": "en", "LANG": "zh_CN.UTF-8"}), "en")
        self.assertEqual(default_lang({"AGENTOP_LANG": "zh_TW.UTF-8", "LANG": "en_US.UTF-8"}), "zh")
        self.assertEqual(default_lang({"LANG": "zh_CN.UTF-8"}), "zh")
        self.assertEqual(default_lang({"LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(default_lang({"LANG": "C"}), "en")
        self.assertEqual(default_lang({"LANG": "POSIX"}), "en")
        self.assertEqual(default_lang({"AGENTOP_LANG": "", "LC_ALL": "zh_CN.UTF-8"}), "zh")
        self.assertEqual(default_lang({"LC_MESSAGES": "en_GB.UTF-8", "LANG": "zh_CN.UTF-8"}), "en")

    def test_windows_api_fallback(self):
        fake_windll = MagicMock()
        with patch("agentop.locale_detect.os.name", "nt"), \
             patch("agentop.locale_detect.ctypes.windll", fake_windll, create=True):
            fake_windll.kernel32.GetUserDefaultUILanguage.return_value = 0x0804
            self.assertEqual(default_lang({}), "zh")
            fake_windll.kernel32.GetUserDefaultUILanguage.return_value = 0x0404
            self.assertEqual(default_lang({}), "zh")
            fake_windll.kernel32.GetUserDefaultUILanguage.return_value = 0x0409
            self.assertEqual(default_lang({}), "en")
            fake_windll.kernel32.GetUserDefaultUILanguage.side_effect = OSError("boom")
            with patch("agentop.locale_detect.locale.getlocale", return_value=("zh_CN", "UTF-8")):
                self.assertEqual(default_lang({}), "zh")

    def test_default_lang_reads_os_environ(self):
        with patch.dict(os.environ, {"AGENTOP_LANG": "zh"}, clear=True):
            self.assertEqual(default_lang(), "zh")
        with patch.dict(os.environ, {"LANG": "en_US.UTF-8"}, clear=True):
            self.assertEqual(default_lang(), "en")
        with patch.dict(os.environ, {"LANG": "C"}, clear=True):
            self.assertEqual(default_lang(), "en")

    def test_posix_locale_fallback(self):
        with patch("agentop.locale_detect.os.name", "posix"):
            with patch("agentop.locale_detect.locale.getlocale", return_value=("zh_CN", "UTF-8")):
                self.assertEqual(default_lang({}), "zh")
            with patch("agentop.locale_detect.locale.getlocale", return_value=("en_US", "UTF-8")):
                self.assertEqual(default_lang({}), "en")
            with patch("agentop.locale_detect.locale.getlocale", return_value=(None, None)):
                self.assertEqual(default_lang({}), "en")


class SessionAndValidationTests(unittest.TestCase):
    def test_attached_default_is_unique_bounded_and_preserves_explicit_ids(self):
        names = {derive_session_id(["codex.cmd"], attached=True) for _ in range(8)}
        self.assertEqual(len(names), 8)
        for name in names:
            self.assertRegex(name, r"^codex-[0-9a-f]{12}$")
        for command in ["a" * 150, "!!!", "b" + "-" * 100 + "c", "/tmp/tool.exe"]:
            name = derive_session_id([command], attached=True)
            self.assertIsNotNone(re.fullmatch(_SID, name))
        shared = "a" * 63
        self.assertEqual(derive_session_id(["codex"], shared, attached=True), shared)
        with self.assertRaises(ValueError):
            derive_session_id(["codex"], "invalid id", attached=True)

    def test_session_derivation_and_sanitization(self):
        self.assertEqual(derive_session_id(["claude", "fix tests"]), "claude")
        self.assertEqual(derive_session_id(["/usr/local/bin/codex", "refactor"]), "codex")
        self.assertEqual(derive_session_id([r"C:\Tools\aider.exe"]), "aider")
        self.assertEqual(derive_session_id(["codex.cmd"]), "codex")
        self.assertEqual(derive_session_id(["python3.11", "app.py"]), "python3.11")
        self.assertEqual(derive_session_id(["...my weird@agent!!"]), "my-weird-agent")
        self.assertEqual(derive_session_id(["!!!"]), "agent")
        long_sid = sanitize_session_id("a" * 100)
        self.assertEqual(len(long_sid), 63)
        self.assertIsNotNone(re.fullmatch(_SID, long_sid))
        self.assertEqual(derive_session_id(["claude"], session="build_1.2-rc"), "build_1.2-rc")

        for bad in ("", "-leading-dash", "../escape", "has space", "a" * 64):
            with self.assertRaises(ValueError):
                derive_session_id(["claude"], session=bad)

    def test_attach_loopback_validation(self):
        self.assertEqual(validate_attach_url("http://127.0.0.1:8788"), "http://127.0.0.1:8788")
        self.assertEqual(validate_attach_url("http://127.0.0.1:8788/"), "http://127.0.0.1:8788")
        self.assertEqual(validate_attach_url("http://localhost:9000"), "http://localhost:9000")

        bad_urls = (
            "http://example.com:8788",
            "http://192.168.1.5:8788",
            "http://0.0.0.0:8788",
            "https://127.0.0.1:8788",
            "http://127.0.0.1",
            "http://127.0.0.1:0",
            "http://127.0.0.1:70000",
            "http://127.0.0.1:8788/s/build",
            "http://user@127.0.0.1:8788",
            "http://127.0.0.1:8788?foo=1",
            "http://127.0.0.1:8788#frag",
            " http://127.0.0.1:8788",
            "",
        )
        for url in bad_urls:
            with self.assertRaises(ValueError, msg=f"expected rejection for {url!r}"):
                validate_attach_url(url)

    def test_parse_run_args(self):
        args = parse_run_args(["--budget", "3.00", "--session", "build", "--", "codex", "--help", "refactor"])
        self.assertEqual(args.budget, 3.0)
        self.assertEqual(args.session, "build")
        self.assertEqual(args.command, ["codex", "--help", "refactor"])

        args2 = parse_run_args(["--attach", "http://127.0.0.1:8788", "--budget", "2.00", "--", "aider"])
        self.assertEqual(args2.attach, "http://127.0.0.1:8788")
        self.assertEqual(args2.command, ["aider"])

        # Child command's own '--' must not fail when no outer '--' precedes the command
        args3 = parse_run_args(["--budget", "2", "npm", "test", "--", "--watch"])
        self.assertEqual(args3.budget, 2.0)
        self.assertEqual(args3.command, ["npm", "test", "--", "--watch"])

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_run_args(["--budget", "2.00", "--"])


class RunWrappedEndToEndTests(unittest.TestCase):
    def test_two_identical_attached_commands_get_independent_proxy_budgets(self):
        child_script = """
import os, urllib.error, urllib.request
base = os.environ["OPENAI_BASE_URL"]
assert base.endswith("/s/" + os.environ["AGENTOP_SESSION"] + "/v1")
req = urllib.request.Request(base + "/responses", data=b'{"model":"mock-model"}',
                             headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=5) as response:
    assert response.status == 200
    response.read()
try:
    urllib.request.urlopen(req, timeout=5)
except urllib.error.HTTPError as error:
    assert error.code == 403
    error.close()
else:
    raise AssertionError("Expected the shared proxy's $1 budget to trip")
"""
        engine = Engine(budget=1.0, prices={"mock-model": [1000, 0, 2000, 0]})
        with LocalServer(0, FakeUpstream, calls=[]) as upstream, \
                LocalServer(0, Gateway, engine=engine, origins={"openai": upstream.url}) as gateway:
            def launch(lang):
                output = io.StringIO()
                code = run_wrapped([sys.executable, "-c", child_script],
                                   attach=gateway.url, budget=2.0, lang=lang, stderr=output)
                self.assertEqual(code, 0, output.getvalue())
                return output.getvalue()

            with ThreadPoolExecutor(max_workers=2) as pool:
                en, zh = pool.map(launch, ["en", "zh"])
            self.assertEqual(len(upstream.calls), 2)
            sessions = engine.snapshot()["sessions"]
            self.assertEqual(len({s["id"] for s in sessions}), 2)
            for session in sessions:
                self.assertIn(session["id"], en + zh)
                self.assertEqual(session["cost"], 1.0)
                self.assertEqual(session["blocked"], 1)
            self.assertIn("shared proxy", en)
            self.assertIn("共享代理", zh)
            for output in (en, zh):
                self.assertIn("--budget", output)
                self.assertNotIn("$2.00", output)

    def test_end_to_end_budget_trip_and_summary(self):
        # Mock model rates: $1000 / 1M input, $2000 / 1M output ->
        # each FakeUpstream call (500 in, 250 out) costs $0.50 + $0.50 = $1.00.
        # Budget = $2.00 -> call 1 ($1.00, 200), call 2 ($2.00, 200 -> trips), call 3 (403 agentop_paused).
        child_script = """
import json, os, sys, urllib.error, urllib.request

openai_base = os.environ["OPENAI_BASE_URL"]
openai_api_base = os.environ["OPENAI_API_BASE"]
anthropic_base = os.environ["ANTHROPIC_BASE_URL"]
anthropic_api_base = os.environ["ANTHROPIC_API_BASE"]
anthropic_api_url = os.environ["ANTHROPIC_API_URL"]
no_proxy = os.environ["NO_PROXY"]
sid = os.environ["AGENTOP_SESSION"]
panel_url = os.environ["AGENTOP_PANEL_URL"]

assert openai_base == openai_api_base, (openai_base, openai_api_base)
assert anthropic_base == anthropic_api_base == anthropic_api_url, (anthropic_base, anthropic_api_base, anthropic_api_url)
assert "127.0.0.1" in no_proxy and "localhost" in no_proxy, no_proxy
assert openai_base.endswith(f"/s/{sid}/v1"), openai_base
assert anthropic_base.endswith(f"/s/{sid}"), anthropic_base

with urllib.request.urlopen(panel_url + "/api/state", timeout=3) as resp:
    assert resp.status == 200

def post(url):
    req = urllib.request.Request(
        url,
        data=json.dumps({"model": "mock-model"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())

s1, _ = post(openai_base + "/responses")
s2, _ = post(anthropic_base + "/v1/messages")
s3, body3 = post(openai_base + "/responses")

assert s1 == 200, s1
assert s2 == 200, s2
assert s3 == 403, (s3, body3)
assert body3["error"]["code"] == "agentop_paused", body3
assert body3["type"] == "error", body3
sys.exit(42)
"""
        err = io.StringIO()
        with LocalServer(0, FakeUpstream, calls=[]) as upstream:
            code = run_wrapped(
                [sys.executable, "-c", child_script],
                session="build-test",
                budget=2.0,
                error_limit=5,
                window=180,
                prices={"mock-model": [1000, 0, 2000, 0]},
                openai_origin=upstream.url,
                anthropic_origin=upstream.url,
                lang="en",
                stderr=err,
            )
            self.assertEqual(code, 42)
            self.assertEqual([path for path, _ in upstream.calls], ["/v1/responses", "/v1/messages"])

        output = err.getvalue()
        lines = [line for line in output.splitlines() if line.strip()]
        self.assertGreaterEqual(len(lines), 3, output)
        # Line 1 & 2: startup banner
        self.assertIn("build-test", lines[0])
        self.assertIn("$2.00", lines[0])
        self.assertIn("5 / 180s", lines[0])
        self.assertRegex(lines[1], r"http://127\.0\.0\.1:\d+")
        # Final line: post-exit summary
        self.assertIn("1,500 tokens", lines[-1])
        self.assertIn("$2.0000", lines[-1])
        self.assertIn("blocked 1", lines[-1])
        self.assertIn("TRIPPED", lines[-1])
        self.assertIn("Budget reached", lines[-1])

    def test_attach_mode_routes_to_existing_proxy(self):
        child_script = """
import json, os, sys, urllib.request

assert "AGENTOP_PANEL_URL" not in os.environ
sid = os.environ["AGENTOP_SESSION"]
assert sid == "attached-agent"
req = urllib.request.Request(
    os.environ["OPENAI_BASE_URL"] + "/responses",
    data=json.dumps({"model": "mock-model"}).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=3) as resp:
    assert resp.status == 200
sys.exit(7)
"""
        err = io.StringIO()
        engine = Engine(budget=5.0, prices={"mock-model": [1000, 0, 2000, 0]})
        with LocalServer(0, FakeUpstream, calls=[]) as upstream, \
                LocalServer(0, Gateway, engine=engine,
                            origins={"openai": upstream.url, "anthropic": upstream.url}) as gateway:
            with patch.dict(os.environ, {"AGENTOP_PANEL_URL": "http://127.0.0.1:9999"}):
                code = run_wrapped(
                    [sys.executable, "-c", child_script],
                    session="attached-agent",
                    attach=gateway.url,
                    lang="en",
                    stderr=err,
                )
            self.assertEqual(code, 7)
            self.assertEqual(len(upstream.calls), 1)
            snap = engine.snapshot()
            self.assertEqual(snap["sessions"][0]["id"], "attached-agent")
            self.assertEqual(snap["sessions"][0]["cost"], 1.0)
        self.assertIn("attached-agent", err.getvalue())

    def test_invalid_command_and_keyboard_interrupt(self):
        with self.assertRaises(ValueError):
            run_wrapped([])
        with self.assertRaises(ValueError):
            run_wrapped("claude fix")

        err = io.StringIO()
        with patch("agentop.runner.subprocess.Popen", side_effect=KeyboardInterrupt):
            code = run_wrapped(["claude", "task"], lang="zh", stderr=err)
        self.assertEqual(code, 130)
        self.assertIn("会话总结 (claude)", err.getvalue())

        # Interactive child survives first Ctrl+C and exits cleanly
        fake_proc = MagicMock()
        fake_proc.wait.side_effect = [KeyboardInterrupt, 0]
        fake_proc.poll.return_value = None
        err2 = io.StringIO()
        with patch("agentop.runner.subprocess.Popen", return_value=fake_proc):
            code2 = run_wrapped(["claude", "task"], lang="en", stderr=err2)
        self.assertEqual(code2, 0)
        self.assertEqual(fake_proc.wait.call_count, 2)

    @unittest.skipUnless(os.name == "nt", "requires Windows PATH and executable resolution")
    def test_windows_cmd_resolution(self):
        import tempfile
        from pathlib import Path
        from agentop.runner import _resolve_command

        with tempfile.TemporaryDirectory() as cwd_dir, tempfile.TemporaryDirectory() as bin_dir:
            decoy = Path(cwd_dir) / "mytool.cmd"
            decoy.write_text("@echo decoy\r\n", encoding="ascii")
            real = Path(bin_dir) / "mytool.cmd"
            real.write_text("@echo real\r\n", encoding="ascii")
            env = {"PATH": f".;;{bin_dir}"}
            with contextlib.chdir(cwd_dir):
                resolved = _resolve_command(["mytool", "ok-arg"], env)
                self.assertEqual(Path(resolved[0]).resolve(), real.resolve())
                self.assertEqual(resolved[1:], ["ok-arg"])
                with self.assertRaises(ValueError):
                    _resolve_command(["mytool", "bad\narg"], env)
                with self.assertRaises(ValueError):
                    _resolve_command(["mytool", "bad\rarg"], env)

    def test_no_proxy_and_exec_errors(self):
        from agentop.runner import _merge_no_proxy

        self.assertEqual(_merge_no_proxy("example.com,127.0.0.1"), "example.com,127.0.0.1,localhost")
        self.assertEqual(_merge_no_proxy(""), "127.0.0.1,localhost")

        # PermissionError and WinError 193 -> exit 126
        err = io.StringIO()
        with patch("agentop.runner.subprocess.Popen", side_effect=PermissionError("denied")):
            self.assertEqual(run_wrapped(["tool"], lang="en", stderr=err), 126)
        win193 = OSError("not a valid Win32 application")
        win193.winerror = 193
        with patch("agentop.runner.subprocess.Popen", side_effect=win193):
            self.assertEqual(run_wrapped(["tool"], lang="en", stderr=err), 126)

    def test_attach_ignored_flags_notice_and_summary_helpers(self):
        import tempfile
        from pathlib import Path
        from agentop.runner import _load_prices, _print_summary, _print_trip_alert

        err = io.StringIO()
        fake_proc = MagicMock()
        fake_proc.wait.return_value = 0
        with patch("agentop.runner.subprocess.Popen", return_value=fake_proc):
            code = run_wrapped(
                ["claude"],
                attach="http://127.0.0.1:8788",
                budget=5.0,
                open_browser=True,
                lang="en",
                stderr=err,
            )
        self.assertEqual(code, 0)
        self.assertIn("--budget", err.getvalue())
        self.assertIn("--open", err.getvalue())

        # RecursionError in _load_prices -> ValueError
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "deep.json"
            p.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
            with self.assertRaises(ValueError):
                _load_prices(p)

        # Summary includes cache_saved and blocked_saved when > 0
        fake_engine = MagicMock()
        fake_engine.snapshot.return_value = {
            "sessions": [{
                "id": "s1", "input": 1000, "output": 200, "cost": 0.1234,
                "blocked": 2, "cache_saved": 0.05, "blocked_saved": 0.25,
                "status": "active", "reason": "", "reason_zh": "",
            }]
        }
        buf = io.StringIO()
        _print_summary(buf, sid="s1", engine=fake_engine, proxy_base="", exit_code=0, lang="en")
        self.assertIn("cache saved $0.0500", buf.getvalue())
        self.assertIn("blocked saved $0.2500", buf.getvalue())

        # Trip alert emits bell only on TTY
        class FakeTTY(io.StringIO):
            def isatty(self):
                return True

        tty_buf = FakeTTY()
        _print_trip_alert(tty_buf, sid="s1", reason="Budget reached", lang="en")
        self.assertTrue(tty_buf.getvalue().startswith("\a"))
        plain_buf = io.StringIO()
        _print_trip_alert(plain_buf, sid="s1", reason="Budget reached", lang="en")
        self.assertFalse(plain_buf.getvalue().startswith("\a"))


if __name__ == "__main__":
    unittest.main()
