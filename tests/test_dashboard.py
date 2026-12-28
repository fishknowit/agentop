"""Static contract checks for the zero-dependency web dashboard."""
from collections import Counter
from html.parser import HTMLParser
import http.client
from importlib.resources import files
import json
import re
import socket
import unittest
from unittest.mock import patch

from agentop.engine import Engine
from agentop.server import LocalServer, Monitor, Panel
from agentop.sources import Sources


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = Counter()
        self.icons = []
        self.accounts = []
        self.decorative_svgs_missing_aria = []
        self.provider_five_bars = {}
        self._current_provider = None
        self._provider_depth = 0
        self._in_five_track = False

    def handle_starttag(self, tag, attrs):
        info = dict(attrs)
        classes = info.get("class", "").split()
        if "id" in info:
            self.names[info["id"]] += 1
        if tag == "use":
            self.icons.append(info["href"].removeprefix("#"))
        if "provider" in classes:
            self.accounts.append(info["id"])
            self._current_provider = info["id"]
            self._provider_depth = 1
            self.provider_five_bars[info["id"]] = False
        elif self._current_provider is not None:
            self._provider_depth += 1

        if tag == "svg" and "icon" in classes and info.get("aria-hidden") != "true":
            self.decorative_svgs_missing_aria.append(info)
        if self._current_provider is not None and "fiveTrack" in classes:
            self._in_five_track = True
        if self._current_provider is not None and self._in_five_track and "fiveFill" in classes:
            self.provider_five_bars[self._current_provider] = True

    def handle_endtag(self, tag):
        if tag == "svg" and self._in_five_track:
            self._in_five_track = False
        if self._current_provider is not None:
            self._provider_depth -= 1
            if self._provider_depth <= 0:
                self._current_provider = None


class DashboardTests(unittest.TestCase):
    def panel_state(self, port, monitor):
        with LocalServer(port, Panel, monitor=monitor) as panel:
            conn = http.client.HTTPConnection(*panel.server_address, timeout=3)
            try:
                conn.request("GET", "/api/state")
                with conn.getresponse() as response:
                    self.assertEqual(response.status, 200)
                    state = json.loads(response.read())
                self.assertEqual(state["panel_port"], panel.server_port)
                return state
            finally:
                conn.close()

    def test_setup_uses_actual_panel_port_and_requested_mode(self):
        monitor = Monitor(Engine(), "watch", subscriptions=True, sources=Sources(initial=[]))
        automatic = self.panel_state(0, monitor)
        self.assertTrue(automatic["ephemeral_port"])
        self.assertFalse(automatic["discovery_enabled"])
        # Pick an unused high port independently of the ephemeral range of this OS.
        for port in range(45871, 45971):
            with socket.socket() as sock:
                try:
                    sock.bind(("127.0.0.1", port))
                    break
                except OSError:
                    continue
        else:
            self.skipTest("No test port available")
        with patch("sys.argv", ["/private/bin/agentop.exe"]):
            fixed = self.panel_state(port, monitor)
        self.assertFalse(fixed["ephemeral_port"])
        self.assertEqual(fixed["panel_port"], port)
        self.assertTrue(fixed.get("portable") or fixed["console_entry"])
        self.assertNotIn("/private/bin", json.dumps(fixed))
        js = (files("agentop") / "static" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("32768", js)
        self.assertIn("state.ephemeral_port", js)
        self.assertIn("state.panel_port", js)

    def test_mixed_alerts_preserve_origin_in_event_stream(self):
        engine = Engine(error_limit=1)
        engine.observe("log", "m", [("tool1", "compile")])
        engine.admit("api", "m", [("tool2", "compile")])
        monitor = Monitor(engine, "proxy", watching=True, log_sources=["claude"])
        state = self.panel_state(0, monitor)
        events = {e["sid"]: bool(e.get("read_only")) for e in state["events"] if e["kind"] == "trip"}
        self.assertEqual(events, {"log": True, "api": False})

    def test_selectors_and_icons_resolve_unambiguously(self):
        assets = files("agentop") / "static"
        html = (assets / "index.html").read_text(encoding="utf-8")
        page = Page()
        page.feed(html)
        self.assertEqual(page.accounts, ["claude", "antigravity", "codex"])
        self.assertEqual({name for name, n in page.names.items() if n > 1}, set())
        script = (assets / "app.js").read_text(encoding="utf-8")
        for name in page.icons + re.findall(r'\$\("([\w-]+)"\)', script):
            self.assertEqual(page.names[name], 1, name)
        self.assertEqual(page.decorative_svgs_missing_aria, [])
        self.assertEqual(page.provider_five_bars, {"claude": True, "antigravity": True, "codex": True})
        self.assertNotIn('fill="#ffffff"', html)

    def test_offline_zero_cdn_and_css_cascade_contracts(self):
        assets = files("agentop") / "static"
        html = (assets / "index.html").read_text(encoding="utf-8")
        css = (assets / "app.css").read_text(encoding="utf-8")
        js = (assets / "app.js").read_text(encoding="utf-8")

        for name, content in (("index.html", html), ("app.css", css), ("app.js", js)):
            external = [
                url for url in re.findall(r"https?://[^\s'\"<>)]+", content)
                if not url.startswith("http://www.w3.org/")
            ]
            self.assertEqual(external, [], f"unexpected external URL in {name}: {external}")

        # Ensure top-level :root tokens are never re-declared after @media queries.
        first_media = css.find("@media")
        self.assertGreater(first_media, 0)
        self.assertIsNone(re.search(r"^:root\b", css[first_media:], re.MULTILINE))
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("tbody tr:has(.tripped)", css)
        self.assertIn(".fiveTrack > .fiveFill", css)
        self.assertIn("repeat(auto-fit, minmax(260px, 1fr))", css)

    def test_dashboard_js_resilience_contracts(self):
        assets = files("agentop") / "static"
        js = (assets / "app.js").read_text(encoding="utf-8")
        self.assertIn("prefers-color-scheme: dark", js)
        self.assertIn("navigator.language", js)
        self.assertIn("AbortController", js)
        self.assertIn("visibilitychange", js)
        self.assertIn("read_only", js)
        self.assertIn("log_sources", js)
        self.assertIn("cache_saved", js)
        self.assertIn("blocked_saved", js)
        self.assertIn("context_pct", js)
        self.assertIn("(! ", js)
