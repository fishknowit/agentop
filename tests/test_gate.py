"""Paused sessions survive pressure on the bounded session table."""

import http.client
import json
import unittest
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch

from agentop.engine import Engine
from agentop.server import Gateway, LocalServer, Monitor, Panel


def _request(server, path, body=None):
    conn = http.client.HTTPConnection(*server.server_address, timeout=3)
    try:
        if body is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(body),
                         {"Content-Type": "application/json", "X-Agentop": "1"})
        with conn.getresponse() as response:
            return response.status, json.loads(response.read())
    finally:
        conn.close()


class GateCapacityTests(unittest.TestCase):
    @patch("agentop.engine._SESSION_LIMIT", 2)
    def test_gateway_keeps_previous_spend_during_upstream_call(self):
        engine = Engine(prices={"mock": [1, 0, 0, 0]})
        engine.record("build", "mock", 1_000_000, 0, 0)
        engine.admit("pause", "m")
        engine.action("pause", "pause")

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                # Another request arrives while the first call is in flight.
                self.server.results.append(engine.admit("other", "mock"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"usage":{"input_tokens":1000000}}')

        with LocalServer(0, Provider, results=[]) as provider, \
                LocalServer(0, Gateway, engine=engine, origins={"openai": provider.url}) as relay:
            path = "/s/build/v1/responses"
            self.assertEqual(_request(relay, path, {"model": "mock"})[0], 200)
            self.assertEqual(_request(relay, path, {"model": "mock"})[0], 403)
            self.assertEqual(provider.results, [False])
            self.assertIn("Budget reached", engine.reason("build"))
            self.assertTrue(engine.action("build", "resume"))
            self.assertTrue(engine.admit("other", "mock"))

    @patch("agentop.engine._SESSION_LIMIT", 1)
    def test_aborted_request_releases_its_slot(self):
        engine = Engine()
        with self.assertRaises(ConnectionResetError):
            with engine.forwarding("one", "mock") as allowed:
                self.assertTrue(allowed)
                self.assertFalse(engine.admit("other", "mock"))
                raise ConnectionResetError
        self.assertTrue(engine.admit("other", "mock"))

    def test_budget_error_and_operator_pauses_survive_session_churn(self):
        now = [1000.]
        engine = Engine(clock=lambda: now[0], prices={"m": [2, 0, 1, 1]}, error_limit=1)
        self.assertTrue(engine.admit("budget", "m"))
        engine.record("budget", "m", 1_000_000, 0, 0)
        self.assertFalse(engine.admit("retry", "m", [("tool", "TS2322")]))
        self.assertTrue(engine.admit("operator", "m"))
        self.assertTrue(engine.action("operator", "pause"))
        for i in range(600):
            now[0] += 0.01
            self.assertTrue(engine.admit(str(i), "m"))
        now[0] += 3600
        engine.touch("log", "m")
        for sid in ("budget", "retry", "operator"):
            self.assertFalse(engine.admit(sid, "m"))
        state = {s["id"]: s for s in engine.snapshot()["sessions"]}
        self.assertEqual(len(state), 512)
        self.assertEqual(state["budget"]["spent"], 2)
        self.assertEqual(state["retry"]["status"], "tripped")
        self.assertEqual(state["operator"]["status"], "paused")
        self.assertTrue(engine.action("operator", "resume"))
        self.assertTrue(engine.admit("operator", "m"))
        self.assertFalse(engine.admit("budget", "m"))

    @patch("agentop.engine._SESSION_LIMIT", 2)
    def test_full_table_fails_closed_and_recovers_through_panel(self):
        engine = Engine(error_limit=1)
        engine.admit("paused", "m")
        engine.action("paused", "pause")
        self.assertFalse(engine.admit("tripped", "m", [("tool", "exit 1")]))
        # Exercise every non-admission path with no replaceable session.
        engine.touch("logs", "m")
        engine.record("logs", "m", 30, 0, 1, read_only=True)
        engine.unmetered("another", "No usage")
        self.assertFalse(engine.observe("other-log", "m"))
        for i in range(150):
            self.assertFalse(engine.admit(str(i), "m"))
        self.assertLessEqual(len(engine.snapshot()["events"]), 100)
        # The gateway must deny the request before contacting the loopback origin.
        with LocalServer(0, Panel, monitor=Monitor(engine, "proxy")) as panel, \
                LocalServer(0, Gateway, engine=engine, origins={"openai": panel.url}) as relay:
            code, body = _request(relay, "/s/new/v1/responses", {"model": "m"})
            self.assertEqual(code, 403)
            self.assertIn("capacity", body["error"]["message"])
            state = _request(panel, "/api/state")[1]
            self.assertEqual({s["id"] for s in state["sessions"]}, {"paused", "tripped"})
            self.assertEqual(state["events"][0]["kind"], "block")
            code, _ = _request(panel, "/api/action", {"sid": "paused", "action": "resume"})
            self.assertEqual(code, 200)
            self.assertTrue(engine.admit("new", "m"))
            self.assertFalse(engine.admit("tripped", "m"))
            self.assertEqual(len(engine.snapshot()["sessions"]), 2)

    def test_events_distinguish_alarms_from_interception_after_resume(self):
        engine = Engine(error_limit=1)
        engine.observe("logs", "m", [("log-tool", "TS2322")])
        engine.admit("proxy", "m", [("proxy-tool", "TS2322")])
        self.assertTrue(engine.action("logs", "resume"))
        events = engine.snapshot()["events"]
        self.assertEqual(events[0]["message"], "Alert acknowledged")
        self.assertEqual({e["sid"]: e["read_only"] for e in events if e["kind"] == "trip"},
                         {"logs": True, "proxy": False})
