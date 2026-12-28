"""Loopback-only tests with a real HTTP provider and real proxy sockets."""

import http.client
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agentop.engine import Engine
from agentop.proxy import forward


_REPLY = b'{"id":"resp_1","usage":{"input_tokens":20,"output_tokens":5}}'
_FIRST = b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
_LAST = (b'data: {"id":"chat_1","usage":{"prompt_tokens":60,"completion_tokens":12,'
         b'"prompt_tokens_details":{"cached_tokens":25}}}\n\ndata: [DONE]\n\n')


class QuietHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass


class Provider(QuietHandler):
    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, self.headers, data))
        if self.path.endswith("/redirect"):
            self.send_response(307)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Connection", "close, X-Hop")
        self.send_header("X-Hop", "discard")
        self.send_header("X-Codex-Primary-Used-Percent", "34.5")
        self.send_header("X-Codex-Primary-Reset-At", "1999999999")
        self.send_header("X-Codex-Primary-Window-Minutes", "300")
        if self.path.endswith("/chat/completions"):
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for chunk in (_FIRST, _LAST[:15], _LAST[15:], b""):
                self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                if chunk == _FIRST:
                    self.server.release.wait(5)
        else:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(_REPLY)))
            self.end_headers()
            self.wfile.write(_REPLY)


class Relay(QuietHandler):
    def end_headers(self):
        super().end_headers()
        if self.path.endswith("/disconnect"):
            # Deterministic broken pipe on the last downstream body write.
            write = self.wfile.write
            remaining = len(_REPLY)

            def disconnected(data):
                nonlocal remaining
                remaining -= len(data)
                if remaining <= 0:
                    raise BrokenPipeError()
                return write(data)

            self.wfile.write = disconnected

    def do_POST(self):
        sid = self.headers["X-Agentop-Session"]
        if sid == "one" and self.path == "/v1/responses":
            self.server.queued.set()
        forward(self, self.server.engine, self.server.upstream, sid, self.path)


class ProxyTests(unittest.TestCase):
    def serve(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        self.provider = self.serve(Provider)
        self.provider.received = []
        self.provider.release = threading.Event()
        self.relay = self.serve(Relay)
        self.relay.queued = threading.Event()
        self.relay.upstream = f"http://127.0.0.1:{self.provider.server_port}"
        self.relay.engine = Engine(budget=.0001, error_limit=1, clock=lambda: 1700000000)
        self.addCleanup(self.provider.release.set)

    def post(self, path="/v1/responses", sid="one", body=b'{"model":"test"}', **headers):
        conn = http.client.HTTPConnection(*self.relay.server_address, timeout=3)
        try:
            conn.request("POST", path, body, {"X-Agentop-Session": sid, **headers})
            with conn.getresponse() as res:
                return res.status, res.headers, res.read()
        finally:
            conn.close()

    def test_budget_denies_retry_before_upstream(self):
        body = b'{ "model": "test", "input": "private text" }'
        path = "/v1/responses?test=true"
        status, headers, result = self.post(path, body=body, **{
            "Authorization": "Bearer local-fixture", "Cookie": "drop",
            "Connection": "X-Local", "X-Local": "drop",
        })
        self.assertEqual((status, result), (200, _REPLY))
        self.assertNotIn("X-Hop", headers)
        self.assertEqual(self.post()[0], 403)
        self.assertEqual(len(self.provider.received), 1)
        route, incoming, data = self.provider.received[0]
        self.assertEqual((route, data), (path, body))
        self.assertEqual(incoming["Authorization"], "Bearer local-fixture")
        for key in ("X-Agentop-Session", "Cookie", "X-Local"):
            self.assertNotIn(key, incoming)
        snapshot = self.relay.engine.snapshot()
        self.assertNotIn("private text", str(snapshot))
        self.assertNotIn("local-fixture", str(snapshot))
        self.assertEqual(snapshot["quotas"][0]["remaining"], 65.5)
        self.assertEqual(snapshot["sessions"][0]["cost"], .0001)
        self.assertTrue(self.relay.engine.action("one", "resume"))
        self.assertEqual(self.post()[0], 200)

    def test_sse_first_event_is_live_and_retry_waits_for_usage(self):
        conn = http.client.HTTPConnection(*self.relay.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/v1/chat/completions", b'{"stream":true}',
                     {"X-Agentop-Session": "one"})
        with conn.getresponse() as res, ThreadPoolExecutor(1) as pool:
            self.assertEqual(res.read(len(_FIRST)), _FIRST)
            future = pool.submit(self.post)
            try:
                self.assertTrue(self.relay.queued.wait(1))
                self.assertEqual(self.post(sid="two")[0], 200)
                self.assertFalse(future.done())
            finally:
                self.provider.release.set()
            self.assertEqual(res.read(), _LAST)
            self.assertEqual(future.result()[0], 403)
        self.assertEqual(len(self.provider.received), 2)
        session = self.relay.engine.snapshot()["sessions"][0]
        self.assertEqual((session["input"], session["cached"], session["output"]), (60, 25, 12))

    def test_tool_error_intercepts_triggering_request(self):
        body = json.dumps({"messages": [
            {"role": "tool", "tool_call_id": "build", "content": "exit code: 1"},
        ]}).encode()
        self.assertEqual(self.post(body=body)[0], 403)
        self.assertEqual(self.provider.received, [])

    def test_disconnect_still_charges_received_usage(self):
        with self.assertRaises(http.client.IncompleteRead):
            self.post("/v1/disconnect")
        self.assertEqual(self.post()[0], 403)
        self.assertEqual(len(self.provider.received), 1)

    def test_invalid_uploads_and_redirects(self):
        self.assertEqual(self.post(body=b"!")[0], 400)
        self.assertEqual(self.post(**{"Content-Encoding": "gzip"})[0], 415)
        self.assertEqual(self.post(**{"Content-Length": "20000000"})[0], 413)
        self.assertEqual(self.provider.received, [])
        status, headers, _ = self.post("/v1/redirect")
        self.assertEqual(status, 502)
        self.assertNotIn("Location", headers)
        self.assertEqual(len(self.provider.received), 1)

    def test_chunked_post_upload_and_rejections(self):
        # Valid chunked POST works
        conn = http.client.HTTPConnection(*self.relay.server_address, timeout=3)
        try:
            body = b'{"model":"test"}'
            chunked_payload = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
            conn.putrequest("POST", "/v1/responses")
            conn.putheader("X-Agentop-Session", "chunked-ok")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.putheader("Content-Type", "application/json")
            conn.endheaders()
            conn.send(chunked_payload)
            with conn.getresponse() as res:
                self.assertEqual(res.status, 200)
                self.assertEqual(res.read(), _REPLY)
        finally:
            conn.close()

        # Both Transfer-Encoding and Content-Length -> 400
        conn = http.client.HTTPConnection(*self.relay.server_address, timeout=3)
        try:
            conn.putrequest("POST", "/v1/responses")
            conn.putheader("X-Agentop-Session", "both-headers")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.putheader("Content-Length", "2")
            conn.endheaders()
            conn.send(b"{}")
            with conn.getresponse() as res:
                self.assertEqual(res.status, 400)
        finally:
            conn.close()

        # Oversized chunk header -> 413 before buffering excess
        conn = http.client.HTTPConnection(*self.relay.server_address, timeout=3)
        try:
            conn.putrequest("POST", "/v1/responses")
            conn.putheader("X-Agentop-Session", "huge-chunk")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.endheaders()
            conn.send(b"1100000\r\n")
            with conn.getresponse() as res:
                self.assertEqual(res.status, 413)
        finally:
            conn.close()

    def test_chat_completions_stream_options_injection(self):
        self.provider.release.set()
        self.assertEqual(self.post("/v1/chat/completions", sid="s1",
                                   body=b'{"model":"gpt-4o","stream":true}')[0], 200)
        sent = json.loads(self.provider.received[-1][2])
        self.assertEqual(sent["stream_options"], {"include_usage": True})

        self.assertEqual(
            self.post("/v1/chat/completions", sid="s2",
                      body=b'{"model":"gpt-4o","stream":true,"stream_options":{"include_usage":false}}')[0],
            200,
        )
        sent2 = json.loads(self.provider.received[-1][2])
        self.assertEqual(sent2["stream_options"], {"include_usage": False})

    def test_reject_headers_and_reason_and_duplicate_request_headers(self):
        # Aggregate duplicate request headers with ", "
        conn = http.client.HTTPConnection(*self.relay.server_address, timeout=3)
        try:
            body = b'{"model":"test"}'
            conn.putrequest("POST", "/v1/responses")
            conn.putheader("X-Agentop-Session", "dup")
            conn.putheader("Anthropic-Beta", "beta-1")
            conn.putheader("Anthropic-Beta", "beta-2")
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            conn.send(body)
            with conn.getresponse() as res:
                self.assertEqual(res.status, 200)
                res.read()
        finally:
            conn.close()
        self.assertEqual(self.provider.received[-1][1]["Anthropic-Beta"], "beta-1, beta-2")

        # Next request on same session trips -> verify X-Should-Retry, top-level type, and reason()
        self.relay.engine.reason = lambda sid: "Budget reached  $0.00 / $0.00"
        status, headers, raw = self.post(sid="dup")
        self.assertEqual(status, 403)
        self.assertEqual(headers.get("X-Should-Retry"), "false")
        parsed = json.loads(raw)
        self.assertEqual(parsed["type"], "error")
        self.assertEqual(parsed["error"]["code"], "agentop_paused")
        self.assertIn("Budget reached", parsed["error"]["message"])


class AuxAndServerHardeningTests(unittest.TestCase):
    def test_gateway_passthrough_bare_messages_304_truncation_and_hardening(self):
        from agentop.server import Gateway, LocalServer, Monitor, Panel

        class AuxProvider(QuietHandler):
            def do_GET(self):
                self.server.calls.append(("GET", self.path, dict(self.headers.items())))
                if self.path == "/v1/models/not-modified":
                    self.send_response(304)
                    self.send_header("ETag", '"v1"')
                    self.end_headers()
                    return
                body = json.dumps({"object": "list", "path": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                cl = int(self.headers.get("Content-Length", "0"))
                if cl:
                    self.rfile.read(cl)
                self.server.calls.append(("POST", self.path, dict(self.headers.items())))
                if self.path == "/v1/responses?truncate":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    self.wfile.write(b"5\r\nhello\r\n")
                    self.wfile.flush()
                    return  # Close without 0\r\n\r\n
                body = b'{"id":"ok","usage":{"input_tokens":10,"output_tokens":5}}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        engine = Engine(budget=0.0001, error_limit=1)
        monitor = Monitor(engine, "proxy", lang="zh", log_sources=("codex",), watching=True)
        with LocalServer(0, AuxProvider, calls=[]) as openai_up, \
                LocalServer(0, AuxProvider, calls=[]) as anth_up, \
                LocalServer(0, Gateway, engine=engine,
                            origins={"openai": openai_up.url, "anthropic": anth_up.url}) as gw, \
                LocalServer(0, Panel, monitor=monitor) as panel:
            def call(server, method, path, body=None, **hdrs):
                conn = http.client.HTTPConnection(*server.server_address, timeout=3)
                try:
                    conn.request(method, path, body, hdrs)
                    with conn.getresponse() as res:
                        return res.status, res.headers, res.read()
                finally:
                    conn.close()

            # Bare /messages maps to /v1/messages on Anthropic and meters
            st, _, _ = call(gw, "POST", "/s/oc/messages", b'{"model":"claude"}')
            self.assertEqual(st, 200)
            self.assertEqual(anth_up.calls[-1][:2], ("POST", "/v1/messages"))

            # /v1/responses/compact routes to OpenAI and meters
            st, _, _ = call(gw, "POST", "/s/o2/v1/responses/compact", b'{"model":"gpt-4o"}')
            self.assertEqual(st, 200)
            self.assertEqual(openai_up.calls[-1][:2], ("POST", "/v1/responses/compact"))

            # Trip session 'oc' via pause; passthrough endpoints still succeed!
            self.assertTrue(engine.action("oc", "pause"))
            self.assertEqual(call(gw, "POST", "/s/oc/messages", b'{"model":"claude"}')[0], 403)
            self.assertEqual(call(gw, "GET", "/s/oc/v1/models")[0], 200)
            self.assertEqual(openai_up.calls[-1][:2], ("GET", "/v1/models"))
            self.assertEqual(call(gw, "GET", "/s/oc/v1/models", **{"anthropic-version": "2023-06-01"})[0], 200)
            self.assertEqual(anth_up.calls[-1][:2], ("GET", "/v1/models"))
            self.assertEqual(call(gw, "GET", "/s/oc/v1/models/not-modified")[0], 304)
            self.assertEqual(call(gw, "GET", "/s/oc/v1/responses/resp_123")[0], 200)
            self.assertEqual(call(gw, "POST", "/s/oc/v1/messages/count_tokens", b'{"model":"claude"}')[0], 200)
            self.assertEqual(call(gw, "POST", "/s/oc/v1/responses/input_tokens", b'{"model":"gpt-4o"}')[0], 200)
            self.assertEqual(call(gw, "POST", "/s/oc/v1/responses/resp_123/cancel")[0], 200)
            # Path traversal rejected
            self.assertEqual(call(gw, "GET", "/s/oc/v1/models/..")[0], 404)

            # Upstream truncated chunked stream does NOT look like clean EOF downstream
            with self.assertRaises(http.client.IncompleteRead):
                call(gw, "POST", "/s/trunc/v1/responses?truncate", b'{"model":"gpt-4o"}')

            # Monitor snapshot fields & read_only pause rejection
            st, _, raw = call(panel, "GET", "/api/state")
            self.assertEqual(st, 200)
            state = json.loads(raw)
            self.assertEqual(state["lang"], "zh")
            self.assertEqual(state["log_sources"], ["codex"])
            self.assertTrue(state["watching"])
            self.assertTrue(state["local_logs"])

            # Monitor.action rejects pause on read_only=True sessions
            orig_snapshot = engine.snapshot
            def ro_snapshot():
                snap = orig_snapshot()
                for s in snap["sessions"]:
                    if s["id"] == "o2":
                        s["read_only"] = True
                return snap
            engine.snapshot = ro_snapshot
            try:
                self.assertFalse(monitor.action("o2", "pause"))
            finally:
                engine.snapshot = orig_snapshot

            # Hardening: case-insensitive Sec-Fetch-Site, strict Content-Length, send_error headers
            self.assertEqual(call(panel, "GET", "/api/state", **{"Sec-Fetch-Site": "Cross-Site"})[0], 403)
            self.assertEqual(call(panel, "POST", "/api/action", b"{}",
                                  **{"X-Agentop": "1", "Content-Length": "+2"})[0], 400)
            st, hdrs, _ = call(panel, "DELETE", "/api/state")
            self.assertEqual(st, 501)
            self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(hdrs.get("Connection"), "close")

            # Concurrency saturation -> 503
            with LocalServer(0, Panel, monitor=monitor, max_concurrency=1) as limited:
                self.assertTrue(limited._slots.acquire(blocking=False))
                try:
                    st, hdrs, _ = call(limited, "GET", "/api/state")
                    self.assertEqual(st, 503)
                    self.assertEqual(hdrs.get("Connection"), "close")
                finally:
                    limited._slots.release()
