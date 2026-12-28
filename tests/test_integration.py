"""Exercise the actual panel and gateway with a loopback-only fake provider."""

import http.client
import json
import unittest
from http.server import BaseHTTPRequestHandler

from agentop.demo import Demo, frame
from agentop.engine import Engine
from agentop.server import Gateway, LocalServer, Monitor, Panel, validate_origin


def exchange(server, path, data=None, **headers):
    conn = http.client.HTTPConnection(*server.server_address, timeout=3)
    try:
        conn.request("GET" if data is None else "POST", path,
                     None if data is None else json.dumps(data), headers)
        with conn.getresponse() as response:
            raw = response.read()
            if response.headers.get_content_type() == "application/json":
                raw = json.loads(raw)
            return response.status, raw
    finally:
        conn.close()


class FakeProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append(self.path)
        result = {"id": "resp-" + str(len(self.server.calls))}
        if self.path != "/v1/responses?missing":
            result["usage"] = {"input_tokens": 1000, "output_tokens": 500}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())


class EndToEnd(unittest.TestCase):
    def test_partial_estimates_are_visible(self):
        engine = Engine()
        with LocalServer(0, FakeProvider, calls=[]) as provider, \
                LocalServer(0, Gateway, engine=engine, origins={"openai": provider.url}) as relay:
            path = "/s/cli/v1/responses"
            self.assertEqual(exchange(relay, path + "?missing", {})[0], 200)
            self.assertEqual(exchange(relay, path, {})[0], 200)
            # A second admission on this same session waits for accounting.
            self.assertEqual(exchange(relay, path, {})[0], 200)
            session = engine.snapshot()["sessions"][0]
            self.assertTrue(session["sample_rate"])
            self.assertEqual(session["unmetered"], 1)

    def test_demo_timeline_and_replay(self):
        self.assertEqual(frame(14)["sessions"][0]["spent"], 1.90)
        trip = frame(15)["sessions"][0]
        self.assertEqual((trip["status"], trip["errors"], trip["spent"]), ("tripped", 4, 2))
        end = frame(20)["sessions"][0]
        self.assertEqual((end["spent"], end["blocked"]), (2, 3))
        clock = [0]
        with LocalServer(0, Panel, monitor=Demo(clock=lambda: clock[0])) as panel:
            for path in ("/", "/app.css", "/app.js", "/favicon.svg", "/api/state"):
                self.assertEqual(exchange(panel, path)[0], 200)
            clock[0] = 17
            self.assertEqual(exchange(panel, "/api/state")[1]["sessions"][0]["status"], "tripped")
            self.assertEqual(exchange(panel, "/api/replay", {})[0], 403)
            self.assertEqual(exchange(panel, "/api/replay", {}, **{"X-Agentop": "1"})[0], 200)
            self.assertEqual(exchange(panel, "/api/state")[1]["sessions"][0]["spent"], .5)

    def test_public_routes_control_real_admission(self):
        engine = Engine(budget=2, error_limit=2, prices={"mock": [1000, 0, 2000, 0]})
        with LocalServer(0, FakeProvider, calls=[]) as provider, \
                LocalServer(0, Gateway, engine=engine, origins={"openai": provider.url, "anthropic": provider.url}) as relay, \
                LocalServer(0, Panel, monitor=Monitor(engine, "proxy")) as panel:
            route = "/s/build/v1/responses"
            data = {"model": "mock", "input": "private text"}
            headers = {"X-Agentop": "1"}
            self.assertEqual(exchange(relay, route, data)[0], 200)
            self.assertEqual(exchange(relay, route, data)[0], 403)
            self.assertEqual(provider.calls, ["/v1/responses"])
            self.assertEqual(exchange(relay, "/v1/messages?beta=true", data, **{"X-Agentop-Session": "ui"})[0], 200)
            state = exchange(panel, "/api/state")[1]
            self.assertNotIn("private text", str(state))
            self.assertEqual(state["sessions"][0]["blocked"], 1)
            self.assertEqual(state["sessions"][0]["cost"], 2)
            self.assertEqual(exchange(panel, "/api/action", dict(sid="build", action="resume"), **headers)[0], 200)
            self.assertEqual(exchange(relay, route, data)[0], 200)
            self.assertEqual(exchange(relay, "/s/ui/v1/messages", data)[0], 403)
            self.assertEqual(provider.calls, ["/v1/responses", "/v1/messages?beta=true", "/v1/responses"])

    def test_errors_trip_before_upstream(self):
        engine = Engine(error_limit=2)
        with LocalServer(0, FakeProvider, calls=[]) as provider, \
                LocalServer(0, Gateway, engine=engine, origins={"openai": provider.url}) as relay:
            for i, status in ((1, 200), (1, 200), (2, 403)):
                data = {"model": "test", "messages": [
                    {"role": "tool", "tool_call_id": str(i), "content": "error TS2322: private text"}]}
                self.assertEqual(exchange(relay, "/s/a/v1/chat/completions", data)[0], status)
            self.assertEqual(len(provider.calls), 2)
            self.assertNotIn("private text", str(engine.snapshot()))
            self.assertIn("TS2322", engine.snapshot()["sessions"][0]["reason"])

    def test_local_boundaries(self):
        with LocalServer(0, Panel, monitor=Demo()) as panel, LocalServer(0, Gateway) as relay:
            self.assertEqual(exchange(panel, "/api/state", Host="foreign.example")[0], 403)
            self.assertEqual(exchange(panel, "/api/replay", {}, Origin="https://other.invalid",
                                      **{"X-Agentop": "1"})[0], 403)
            self.assertEqual(exchange(panel, "/../engine.py")[0], 404)
            self.assertEqual(exchange(relay, "/s/x/v1/messages", {}, Origin="null")[0], 403)
            self.assertEqual(exchange(relay, "/s/x/v1/files", {})[0], 404)
            self.assertEqual(exchange(relay, "/v1/responses", {})[0], 400)
        for origin in ("http://other.invalid", "https://key@host", "https://host/path", "file:///test"):
            with self.assertRaises(ValueError):
                validate_origin(origin)
        self.assertEqual(validate_origin("http://127.0.0.1:8000/"), "http://127.0.0.1:8000")
