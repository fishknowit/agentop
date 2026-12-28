"""Loopback HTTP listeners. Control requests never share the provider port."""

import json
import re
import socket
import sys
import threading
import zipimport
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from . import claude_status
from .proxy import finish_rejection, forward, passthrough


_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    **{f"/brands/{name}.png": (f"brands/{name}.png", "image/png")
       for name in ("claude", "antigravity", "codex")},
}
_SID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}"
_ENDPOINT = re.compile(
    rf"(?:/s/(?P<sid>{_SID}))?(?P<path>(?:/v1)?/messages|/v1/(?:chat/completions|responses|responses/compact))"
)
_PASSTHROUGH_POST = re.compile(
    rf"(?:/s/(?P<sid>{_SID}))?(?P<path>/v1/messages/count_tokens|/v1/responses/input_tokens|/v1/responses/[A-Za-z0-9._-]+/cancel)"
)
_PASSTHROUGH_GET = re.compile(
    rf"(?:/s/(?P<sid>{_SID}))?(?P<path>/v1/models(?:/[A-Za-z0-9._:@-]+)?|/v1/responses/[A-Za-z0-9._-]+)"
)


def validate_origin(value):
    """Only fixed origins. Non-loopback provider traffic must use TLS."""
    origin = urlsplit(value)
    if (origin.scheme not in ("https", "http") or not origin.hostname
            or origin.username is not None or origin.query or origin.fragment
            or origin.path not in ("", "/") or origin.port == 0
            or any(c.isspace() or c == chr(92) for c in value)):
        raise ValueError("provider URL must be an origin such as https://api.openai.com")
    if origin.scheme == "http" and origin.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("only a loopback provider may use plain HTTP")
    return value.rstrip("/")


def validate_base(value):
    """The base path is operator-supplied. Never accept a destination from a request."""
    url = urlsplit(value)
    validate_origin(f"{url.scheme}://{url.netloc}")
    if (url.query or url.fragment or not re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)*/?", url.path)
            or any(part in (".", "..") for part in url.path.split("/"))
            or value != url.geturl()):
        raise ValueError("invalid upstream base path")
    return value.rstrip("/")


class Monitor:
    def __init__(self, engine, mode, proxy_url="", since=None, quota_sync=None, agy_sync=None, subscriptions=False,
                 sources=None, lang=None, log_sources=(), watching=False):
        self.sources = sources
        self.source_lock = threading.RLock()
        self.preview = None
        self.claude = None
        self.subscriptions = subscriptions
        self.engine = engine
        self.quota_sync = quota_sync
        self.agy_sync = agy_sync
        self.since = since
        self.mode = mode
        self.proxy_url = proxy_url
        self.lang = lang
        self.log_sources = tuple(log_sources) if log_sources else ()
        self.watching = bool(watching)

    def snapshot(self):
        state = self.engine.snapshot()
        if self.mode == "watch" or self.sources is not None:
            with self.source_lock:
                if self.sources is not None:
                    self.sources.apply(state)
                    state["configurable"] = True
                    state["local_logs"] = bool(self.watching) or (not self.subscriptions and self.mode == "watch")
                state["claude"] = claude_status.snapshot(self.claude, state["now"])
            state["subscriptions"] = self.subscriptions
        if self.log_sources:
            state["local_logs"] = bool(self.watching)
        elif not self.subscriptions and self.mode == "watch" and self.sources is None:
            state["local_logs"] = bool(self.watching)
        state["log_sources"] = list(self.log_sources)
        state["watching"] = bool(self.watching)
        if self.lang is not None:
            state["lang"] = self.lang
        if self.quota_sync:
            self.quota_sync.apply(state)
        if self.agy_sync:
            self.agy_sync.apply(state)
        if self.since is not None:
            state["since"] = self.since
            state["sessions"].sort(key=lambda s: -s["last"])
        return dict(state, mode=self.mode, proxy_url=self.proxy_url)

    def select_source(self, provider, enabled):
        with self.source_lock:
            self.sources.set_enabled(provider, enabled)
            if provider == "claude" and not enabled:
                self.claude = None

    def refresh_quotas(self):
        if self.sources is not None:
            self.sources.refresh()
        for worker in (self.quota_sync, self.agy_sync):
            if worker:
                worker.refresh()

    def action(self, sid, action):
        if self.mode == "watch" and action != "resume":
            return False
        if action == "pause":
            snap = self.engine.snapshot()
            for session in snap.get("sessions", ()):
                if session.get("id") == sid and session.get("read_only"):
                    return False
        return self.engine.action(sid, action)

    def replay(self):
        return False


class _LocalHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "agentop"
    sys_version = ""
    timeout = 20

    def log_message(self, *args):
        pass  # Never log paths, query strings or credentials.

    def _local(self):
        port = self.server.server_port
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        sec_fetch = [
            part.strip().lower()
            for val in self.headers.get_all("Sec-Fetch-Site", [])
            for part in val.split(",")
        ]
        return (len(self.headers.get_all("Host", [])) == 1
                and self.headers["Host"] in hosts
                and all(s not in ("cross-site", "same-site") for s in sec_fetch)
                and all(o == "http://" + self.headers["Host"]
                        for o in self.headers.get_all("Origin", [])))

    def _send(self, status, data, mime="application/json; charset=utf-8"):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, allow_nan=False).encode())

    def send_error(self, code, message=None, explain=None):
        try:
            self._json(code, {"ok": False})
        except OSError:
            pass

    def _error(self, status):
        self._json(status, {"ok": False})
        if self.command == "POST":
            finish_rejection(self)


class Panel(_LocalHandler):
    def _snapshot(self, monitor):
        state = monitor.snapshot()
        state["panel_port"] = self.server.server_port
        state["ephemeral_port"] = self.server.ephemeral_port
        if state.get("configurable"):
            state["discovery_enabled"] = bool(getattr(monitor.sources, "discovery_enabled", False))
        if getattr(self.server, "lang", None) in ("en", "zh"):
            state.setdefault("lang", self.server.lang)
        if isinstance(__loader__, zipimport.zipimporter):
            state["portable"] = True
        elif sys.argv and Path(sys.argv[0]).name.lower() in ("agentop", "agentop.exe"):
            # pipx / uv may expose the CLI only, outside the user's active Python.
            state["console_entry"] = True
        return self._json(200, state)

    def do_GET(self):
        if not self._local():
            return self._error(403)
        path = self.path.partition("?")[0]
        if path == "/api/state":
            return self._snapshot(self.server.monitor)
        if path == "/api/preview":
            monitor = self.server.monitor
            if getattr(monitor, "sources", None) is None:
                return self._error(409)
            from .showcase import Showcase
            with monitor.source_lock:
                if monitor.preview is None:
                    monitor.preview = Showcase()
            return self._snapshot(monitor.preview)
        if path in _ASSETS:
            file, mime = _ASSETS[path]
            asset = files("agentop") / "static" / file
            if asset.is_file():
                return self._send(200, asset.read_bytes(), mime)
        self._error(404)

    def do_POST(self):
        if not self._local() or self.headers.get("X-Agentop") != "1":
            return self._error(403)
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) > 1:
            return self._error(400)
        raw_length = self.headers.get("Content-Length", "0").strip()
        if not raw_length.isascii() or not raw_length.isdecimal():
            return self._error(400)
        if len(raw_length) > 10 or int(raw_length) > 2048:
            return self._error(413)
        size = int(raw_length)
        raw = self.rfile.read(size) if size else b""
        if len(raw) != size:
            return self._error(400)
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            return self._error(400)
        if self.path == "/api/sources/scan":
            sources = getattr(self.server.monitor, "sources", None)
            if sources is None:
                return self._error(409)
            if body != {}:
                return self._error(400)
            return self._json(200, dict(ok=True, detected=sources.scan()))
        if self.path == "/api/sources":
            monitor = self.server.monitor
            if getattr(monitor, "sources", None) is None:
                return self._error(409)
            if (not isinstance(body, dict) or set(body) != {"provider", "enabled"}
                    or body.get("provider") not in ("claude", "antigravity", "codex")
                    or type(body.get("enabled")) is not bool):
                return self._error(400)
            try:
                monitor.select_source(body["provider"], body["enabled"])
            except (OSError, ValueError):
                return self._error(503)
            ok = True
        elif self.path == "/api/claude/status":
            monitor = self.server.monitor
            if not isinstance(monitor, Monitor) or (monitor.mode != "watch" and monitor.sources is None):
                return self._error(409)
            now = monitor.engine.clock()
            windows = claude_status.limits(body, now)
            if not windows:
                return self._error(400)
            with monitor.source_lock:
                if monitor.sources is not None and "claude" not in monitor.sources.enabled:
                    return self._error(409)
                monitor.claude = (now, windows)
            ok = True
        elif self.path == "/api/quota/refresh":
            monitor = self.server.monitor
            if not (getattr(monitor, "quota_sync", None) or getattr(monitor, "agy_sync", None)
                    or getattr(monitor, "sources", None)):
                return self._error(409)
            monitor.refresh_quotas()
            ok = True
        elif self.path == "/api/replay":
            ok = self.server.monitor.replay()
        elif self.path == "/api/action":
            if (not isinstance(body, dict) or not isinstance(body.get("sid"), str)
                    or body.get("action") not in ("pause", "resume")):
                return self._error(400)
            ok = self.server.monitor.action(body["sid"], body["action"])
        else:
            return self._error(404)
        self._json(200 if ok else 409, {"ok": ok})


class Gateway(_LocalHandler):
    timeout = 600

    def _resolve_target(self, provider, target):
        origins = getattr(self.server, "origins", {})
        upstream = origins.get(provider)
        base = getattr(self.server, "openai_base", None)
        if provider == "openai" and base:
            upstream = base
            target = urlsplit(base).path.rstrip("/") + target.removeprefix("/v1")
        return upstream, target

    def do_GET(self):
        if not self._local() or "Origin" in self.headers:
            return self._error(403)
        path, sep, query = self.path.partition("?")
        route = _PASSTHROUGH_GET.fullmatch(path)
        if not route:
            return self._error(404)
        target = route["path"]
        if any(part in (".", "..") for part in target.split("/")):
            return self._error(404)
        sid = route["sid"] or self.headers.get("X-Agentop-Session")
        if sid is not None and not re.fullmatch(_SID, sid):
            return self._json(400, {"error": {"message": "Use /s/<agent>/v1/... or X-Agentop-Session"}})
        if target.startswith("/v1/models"):
            provider = "anthropic" if "anthropic-version" in self.headers else "openai"
        else:
            provider = "openai"
        upstream, target = self._resolve_target(provider, target)
        if not upstream:
            return self._error(404)
        passthrough(self, self.server.engine, upstream, sid, "GET", target + sep + query)

    def do_POST(self):
        if not self._local() or "Origin" in self.headers:
            return self._error(403)
        path, sep, query = self.path.partition("?")
        route = _ENDPOINT.fullmatch(path)
        if route:
            sid = route["sid"] or self.headers.get("X-Agentop-Session")
            if not sid or not re.fullmatch(_SID, sid):
                self._json(400, {"error": {"message": "Use /s/<agent>/v1/... or X-Agentop-Session"}})
                return finish_rejection(self)
            raw_path = route["path"]
            if raw_path in ("/messages", "/v1/messages"):
                provider = "anthropic"
                target = "/v1/messages"
            else:
                provider = "openai"
                target = raw_path
            upstream, target = self._resolve_target(provider, target)
            if not upstream:
                return self._error(404)
            return forward(self, self.server.engine, upstream, sid, target + sep + query)

        pass_route = _PASSTHROUGH_POST.fullmatch(path)
        if not pass_route:
            return self._error(404)
        target = pass_route["path"]
        if any(part in (".", "..") for part in target.split("/")):
            return self._error(404)
        sid = pass_route["sid"] or self.headers.get("X-Agentop-Session")
        if sid is not None and not re.fullmatch(_SID, sid):
            self._json(400, {"error": {"message": "Use /s/<agent>/v1/... or X-Agentop-Session"}})
            return finish_rejection(self)
        provider = "anthropic" if target.startswith("/v1/messages/") else "openai"
        upstream, target = self._resolve_target(provider, target)
        if not upstream:
            return self._error(404)
        passthrough(self, self.server.engine, upstream, sid, "POST", target + sep + query)


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    max_concurrency = 64

    def __init__(self, port, handler, **options):
        super().__init__(("127.0.0.1", port), handler)
        vars(self).update(options)
        self.ephemeral_port = port == 0
        self._slots = threading.BoundedSemaphore(self.max_concurrency)
        self.url = f"http://127.0.0.1:{self.server_port}"

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.settimeout(0.2)
                try:
                    request.recv(4096)
                except OSError:
                    pass
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json\r\n"
                    b"Content-Length: 12\r\n"
                    b"Connection: close\r\n"
                    b"Cache-Control: no-store\r\n"
                    b"X-Content-Type-Options: nosniff\r\n\r\n"
                    b'{"ok":false}'
                )
                try:
                    request.shutdown(socket.SHUT_WR)
                    request.recv(4096)
                except OSError:
                    pass
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def __enter__(self):
        self.thread = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1},
                                       name=self.RequestHandlerClass.__name__, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.shutdown()
        self.thread.join()
        self.server_close()

    def handle_error(self, request, client_address):
        if hasattr(self, "engine"):
            self.engine.notice("gateway", "Request interrupted or invalid")
