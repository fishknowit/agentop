import json
import unittest

from agentop.providers import UsageParser, extract_errors, parse_json, parse_quotas


def sse(*events):
    return "".join("data: " + json.dumps(event, ensure_ascii=False) + "\r\n\r\n"
                   for event in events).encode()


class ProviderUsageTests(unittest.TestCase):
    def test_chat_json_and_sse(self):
        response = dict(id="chat1", model="chat", usage={
            "prompt_tokens": 400, "prompt_tokens_details": {"cached_tokens": 50},
            "completion_tokens": 72,
        })
        expected = dict(model="chat", event_id="chat1", input_tokens=400, cached_tokens=50,
                        output_tokens=72, write_tokens=0)
        self.assertEqual(parse_json(json.dumps(response).encode(), "fallback"), expected)
        chunks = sse({"usage": None, "choices": [{"text": "流"}]}, response) + b"data: [DONE]\n\n"
        for size in (1, 2, 5, 37, 1000):
            parser = UsageParser("fallback")
            for i in range(0, len(chunks), size):
                parser.feed(chunks[i:i + size])
            self.assertEqual(parser.finish(), expected)

    def test_responses_json_and_sse(self):
        response = dict(id="resp_1", usage={
            "input_tokens": 8000, "input_tokens_details": {"cached_tokens": 4096},
            "output_tokens": 359, "output_tokens_details": {"reasoning_tokens": 77},
        })
        expected = dict(model="requested", event_id="resp_1", input_tokens=8000,
                        cached_tokens=4096, output_tokens=359, write_tokens=0)
        self.assertEqual(parse_json(json.dumps(response).encode(), "requested"), expected)
        parser = UsageParser("requested")
        parser.feed(b": ping\n\nevent: response.completed\n")
        parser.feed(sse({"type": "response.completed", "response": response}).rstrip())
        self.assertEqual(parser.finish(), expected)

    def test_anthropic_cache_accounting_and_cumulative_output(self):
        msg = dict(id="msg1", model="claude", usage={
            "input_tokens": 3, "output_tokens": 1, "cache_read_input_tokens": 300,
            "cache_creation_input_tokens": 20,
        })
        parser = UsageParser("fallback")
        parser.feed(sse({"type": "message_start", "message": msg},
                        {"type": "message_delta", "usage": {"output_tokens": 4}},
                        {"type": "message_delta", "usage": {"output_tokens": 9}},
                        {"type": "message_stop"}))
        expected = dict(model="claude", event_id="msg1", input_tokens=323, cached_tokens=300,
                        write_tokens=20, output_tokens=9)
        self.assertEqual(parser.finish(), expected)
        msg["usage"]["output_tokens"] = 9
        self.assertEqual(parse_json(json.dumps(msg).encode(), "fallback"), expected)

    def test_bad_or_missing_usage(self):
        for payload in (b"", b"\xff", b"[]", b'{"usage": null}', b'{"error": "failed"}'):
            self.assertIsNone(parse_json(payload, "m"))
        parser = UsageParser("m")
        parser.feed(b"data: invalid\n\ndata: [DONE]\n\n")
        self.assertIsNone(parser.finish())

    def test_multiline_sse_after_large_event(self):
        parser = UsageParser("m")
        parser.MAX_EVENT = 128
        parser.feed(b"data: " + b"x" * 256)
        parser.feed(b"\n\ndata: {\"usage\":\rdata: {\"output_tokens\": 60}}\r\r")
        self.assertEqual(parser.finish()["output_tokens"], 60)

    def test_monotonic_usage_never_wiped_by_zero_chunks(self):
        parser = UsageParser("claude")
        parser.feed(sse(
            {"type": "message_start", "message": {"id": "m1", "model": "claude",
                                                  "usage": {"input_tokens": 500, "output_tokens": 10}}},
            {"type": "message_delta", "usage": {"input_tokens": 0, "output_tokens": 42}},
            {"type": "message_delta", "usage": {"input_tokens": 0, "output_tokens": 0}},
        ))
        res = parser.finish()
        self.assertEqual(res["input_tokens"], 500)
        self.assertEqual(res["output_tokens"], 42)

    def test_anthropic_ephemeral_cache_creation_1h_and_5m(self):
        msg = {
            "id": "msg_cc",
            "model": "claude-sonnet-4-6",
            "usage": {
                "input_tokens": 10,
                "output_tokens": 25,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 500,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": 300,
                    "ephemeral_1h_input_tokens": 200,
                },
            },
        }
        expected = dict(
            model="claude-sonnet-4-6",
            event_id="msg_cc",
            input_tokens=610,
            cached_tokens=100,
            output_tokens=25,
            write_tokens=300,
            write_1h_tokens=200,
        )
        self.assertEqual(parse_json(json.dumps(msg).encode(), "fallback"), expected)
        # When 1h is 0, write_1h_tokens is omitted for backward compatibility.
        msg["usage"]["cache_creation"] = {"ephemeral_5m_input_tokens": 500, "ephemeral_1h_input_tokens": 0}
        res_5m = parse_json(json.dumps(msg).encode(), "fallback")
        self.assertNotIn("write_1h_tokens", res_5m)
        self.assertEqual(res_5m["write_tokens"], 500)

    def test_deepseek_prompt_cache_hit_tokens(self):
        payload = {
            "id": "ds_1",
            "model": "deepseek-chat",
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 80,
                "prompt_cache_hit_tokens": 750,
                "prompt_cache_miss_tokens": 250,
            },
        }
        self.assertEqual(
            parse_json(json.dumps(payload).encode(), "fallback"),
            dict(model="deepseek-chat", event_id="ds_1", input_tokens=1000,
                 cached_tokens=750, output_tokens=80, write_tokens=0),
        )

    def test_quotas(self):
        headers = {"X-Codex-Primary-Used-Percent": "34.5", "x-codex-primary-reset-at": "1999999999",
                   "x-codex-primary-window-minutes": "300", "x-codex-secondary-used-percent": "100",
                   "x-codex-secondary-reset-at": "2000000000", "x-codex-secondary-window-minutes": "10080"}
        self.assertEqual(parse_quotas(headers), [("Codex 5h", 65.5, 1999999999),
                                                ("Codex 7d", 0, 2000000000)])
        headers.pop("x-codex-primary-reset-at")
        headers["x-codex-secondary-used-percent"] = "nan"
        self.assertEqual(parse_quotas(headers), [])
        self.assertEqual(parse_quotas({"x-ratelimit-remaining-tokens": "10"}), [])


class ToolFailureTests(unittest.TestCase):
    def test_responses_compiler_diagnostics(self):
        for text in ("Exit code: 1\nOutput:\nTS2322 abc", "src/a.ts:55: error TS2322: private",
                     "error \033[31mTS2322\033[0m: secret"):
            result = {"type": "function_call_output", "call_id": "id", "output": text}
            self.assertEqual(extract_errors({"input": [result, result]}), [("id", "TS2322")])

    def test_anthropic_tool_results_only(self):
        results = [{"type": "text", "text": "error TS2322"},
                   {"type": "tool_result", "tool_use_id": "1", "is_error": True,
                    "content": [{"text": "Traceback\nTypeError: private value", "type": "text"}]},
                   {"type": "tool_result", "tool_use_id": "2", "is_error": True, "content": "secret"}]
        self.assertEqual(extract_errors({"messages": [{"role": "user", "content": results}]}),
                         [("1", "TypeError"), ("2", "tool error")])

    def test_chat_exit_status(self):
        for text in ("Command exited with code 1", "exit 1", "failed with status 1",
                     '{"exit_code":1,"stderr":"private"}'):
            result = {"role": "tool", "tool_call_id": "chat1", "content": text}
            self.assertEqual(extract_errors({"messages": [result]}), [("chat1", "exit 1")])

    def test_ignore_history_quoted_errors_and_successful_commands(self):
        old = {"role": "tool", "tool_call_id": "stale", "content": "exit 2"}
        user = {"role": "user", "content": "error TS2322"}
        ok = {"role": "tool", "tool_call_id": "fresh", "content": "Exit code: 0\nerror TS2322"}
        self.assertEqual(extract_errors({"messages": [old, user, ok]}), [])
        self.assertEqual(extract_errors({"input": "error TS2322"}), [])

    def test_false_positive_prevention(self):
        # Indented error variable, except ValueError, docstring, git diff context lines
        safe_samples = [
            "try:\n    parse()\nexcept ValueError:\n    pass\n",
            'def foo():\n    """Raises ValueError: if negative."""\n    error = None\n',
            "diff --git a/x.py b/x.py\n@@ -1,3 +1,3 @@\n error: context line\n+    error = None\n-ValueError: old\n",
            "See ticket TS2322 or issue E0308 for background.",
            '{"metadata": {"exit_code": 0}, "stdout": "error TS2322"}',
        ]
        for sample in safe_samples:
            with self.subTest(sample=sample[:40]):
                msg = {"role": "tool", "tool_call_id": "c1", "content": sample}
                self.assertEqual(extract_errors({"messages": [msg]}), [])

        # Read-only inspection tool (Read / read_file / grep) ignored when unflagged
        read_msgs = [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "r1", "name": "Read", "input": {}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "r1",
                 "content": "main.c:1:1: fatal error: missing.h\nTypeError: boom"}
            ]},
        ]
        self.assertEqual(extract_errors({"messages": read_msgs}), [])

        # Read tool WITH is_error=True still reports error
        read_err = [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "r2", "name": "Read", "input": {}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "r2", "is_error": True,
                 "content": "FileNotFoundError: missing.txt"}
            ]},
        ]
        self.assertEqual(extract_errors({"messages": read_err}), [("r2", "FileNotFoundError")])

        # Anthropic tool_result with explicit is_error=False
        non_shell_ok = [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "e1", "name": "Edit", "input": {}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "e1", "is_error": False, "content": "Exit code: 1\nerror TS2322"}
            ]},
        ]
        self.assertEqual(extract_errors({"messages": non_shell_ok}), [])

        shell_fail_despite_false = [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "b1", "name": "Bash", "input": {}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "b1", "is_error": False, "content": "Exit code: 1\nerror TS2322"}
            ]},
        ]
        self.assertEqual(extract_errors({"messages": shell_fail_despite_false}), [("b1", "TS2322")])

        # Trailing exit code wins over earlier exit 0; supports 10-digit Windows NTSTATUS
        trailing = {"role": "tool", "tool_call_id": "t1", "content": "step1: exit code 0\nstep2: exit code 1"}
        self.assertEqual(extract_errors({"messages": [trailing]}), [("t1", "exit 1")])
        ntstatus = {"role": "tool", "tool_call_id": "t2", "content": "Command exited with code -1073741819"}
        self.assertEqual(extract_errors({"messages": [ntstatus]}), [("t2", "exit -1073741819")])

        # OSC-8 hyperlinks stripped cleanly
        osc8 = "\x1b]8;;file:///src/a.ts\x1b\\src/a.ts:5: error TS2322: bad\x1b]8;;\x1b\\"
        self.assertEqual(extract_errors({"messages": [{"role": "tool", "tool_call_id": "o1", "content": osc8}]}),
                         [("o1", "TS2322")])

        # Structured JSON ok:false and isError:true
        self.assertEqual(
            extract_errors({"messages": [{"role": "tool", "tool_call_id": "j1", "content": '{"ok": false}'}]}),
            [("j1", "tool error")],
        )
        self.assertEqual(
            extract_errors({"messages": [{"role": "tool", "tool_call_id": "j2", "content": '{"isError": true}'}]}),
            [("j2", "tool error")],
        )

    def test_language_diagnostics(self):
        cases = [
            ("main.c:4:10: fatal error: missing.h: No such file or directory", "compile:fatal"),
            ("src/app.cpp:42:5: error: 'x' was not declared in this scope", "compile:error"),
            ("/usr/bin/ld: main.o: undefined reference to `foo'", "link:error"),
            ("make: *** [Makefile:12: build] Error 2", "make:error"),
            ("./main.go:10:5: undefined: bar", "go:compile"),
            ("--- FAIL: TestAdd (0.00s)\nFAIL\texample.com/pkg\t0.01s", "go:test"),
            ("panic: runtime error: index out of range [3] with length 2", "go:panic"),
            ("error[E0308]: mismatched types", "E0308"),
            ("thread 'main' panicked at src/main.rs:4:5:", "rust:panic"),
            ("test result: FAILED. 2 passed; 1 failed; 0 ignored", "cargo:test"),
            ("FAILED tests/test_math.py::test_add - assert 1 == 2\n=== 1 failed in 0.05s ===", "pytest:failed"),
            ("FAIL src/app.test.ts\nTests: 1 failed, 2 passed", "js:test"),
            (" Test Files  1 failed (1)\n      Tests  2 failed (2)", "js:test"),
            ("bash: foobar: command not found", "shell:error"),
            ("Segmentation fault (core dumped)", "signal:crash"),
            ("E   AttributeError: 'NoneType' object has no attribute 'x'", "AttributeError"),
            ("json.decoder.JSONDecodeError: Expecting value", "JSONDecodeError"),
            ("Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'foo'", "ERR_MODULE_NOT_FOUND"),
            ("Error: listen EADDRINUSE: address already in use :::3000", "EADDRINUSE"),
        ]
        for text, expected in cases:
            with self.subTest(expected=expected):
                msg = {"role": "tool", "tool_call_id": "d1", "content": text}
                self.assertEqual(extract_errors({"messages": [msg]}), [("d1", expected)])


if __name__ == "__main__":
    unittest.main()
