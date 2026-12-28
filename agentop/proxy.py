"""Loopback HTTP relay. The destination comes from configuration, never the client."""

import http.client
import json
import socket
import threading
import weakref
from urllib.parse import urlsplit

from .providers import UsageParser, extract_errors, parse_json, parse_quotas


_MAX_JSON = 16 * 1024 * 1024
_UPSTREAM_TIMEOUT = 600
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "proxy-connection", "te", "trailer", "transfer-encoding", "upgrade",
    "content-length",
}
_LOCAL = {"host", "cookie", "origin", "referer", "accept-encoding", "expect"}
_gates = weakref.WeakValueDictionary()
_gates_lock = threading.Lock()


class _BodyTooLarge(Exception):
    pass


class _BadChunked(Exception):
    pass


def _session_gate(sid):
    # A queued retry must see the preceding response's spend before it can
    # reach the provider. Different sessions can still run in parallel.
    with _gates_lock:
        return _gates.setdefault(sid, threading.Lock())


def _hop(headers):
    return _HOP | {
        h.strip().lower()
        for value in headers.get_all("Connection", [])
        for h in value.split(",")
    }


def _forward_headers(raw_headers, skip):
    grouped = {}
    names = {}
    for key, value in raw_headers.items():
        low = key.lower()
        if low in skip or low.startswith("x-agentop"):
            continue
        if low in grouped:
            grouped[low].append(value)
        else:
            names[low] = key
            grouped[low] = [value]
    return {names[low]: ", ".join(vals) for low, vals in grouped.items()}


def _reject(handler, status, code, message):
    payload = json.dumps({
        "type": "error",
        "error": {"code": code, "message": message, "type": "agentop_error"},
    }).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("X-Should-Retry", "false")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(payload)
    if status in (400, 411, 413, 415):
        finish_rejection(handler)


def finish_rejection(handler):
    """Prevent unread POST bytes from resetting a local Windows TCP connection."""
    try:
        handler.connection.shutdown(socket.SHUT_WR)
        handler.connection.settimeout(.1)
        # Do not let an untrusted Content-Length dictate the time or bytes read.
        for _ in range(4):
            if not handler.rfile.read1(65536):
                break
    except OSError:
        pass


def _read_exact(rfile, size):
    buf = bytearray()
    while len(buf) < size:
        chunk = rfile.read(size - len(buf))
        if not chunk:
            raise _BadChunked
        buf.extend(chunk)
    return bytes(buf)


def _read_chunked(rfile, limit):
    buf = bytearray()
    while True:
        line = rfile.readline(8192)
        if not line or not line.endswith(b"\n"):
            raise _BadChunked
        size_part = line.strip().split(b";", 1)[0].strip()
        if not size_part or len(size_part) > 16:
            raise _BadChunked
        try:
            size = int(size_part, 16)
        except ValueError as exc:
            raise _BadChunked from exc
        if size < 0:
            raise _BadChunked
        if size == 0:
            for _ in range(64):
                trailer = rfile.readline(8192)
                if not trailer or not trailer.endswith(b"\n"):
                    raise _BadChunked
                if trailer in (b"\r\n", b"\n"):
                    return bytes(buf)
            raise _BadChunked
        if len(buf) + size > limit:
            raise _BodyTooLarge
        buf.extend(_read_exact(rfile, size))
        crlf = _read_exact(rfile, 2)
        if crlf != b"\r\n":
            raise _BadChunked


def _read_body(handler, *, require_body=True):
    headers = handler.headers
    te_values = headers.get_all("Transfer-Encoding", [])
    cl_values = headers.get_all("Content-Length", [])
    if te_values and cl_values:
        _reject(handler, 400, "bad_length", "Do not send both Transfer-Encoding and Content-Length.")
        return None
    if te_values:
        codings = [c.strip().lower() for v in te_values for c in v.split(",") if c.strip()]
        if codings != ["chunked"]:
            _reject(handler, 415, "unsupported_encoding", "Only chunked Transfer-Encoding is supported.")
            return None
        try:
            return _read_chunked(handler.rfile, _MAX_JSON)
        except _BodyTooLarge:
            _reject(handler, 413, "body_too_large", "JSON body exceeds 16 MiB.")
            return None
        except _BadChunked:
            _reject(handler, 400, "bad_chunked", "Invalid chunked request body.")
            return None
    if not cl_values:
        if require_body:
            _reject(handler, 411, "length_required", "Send one Content-Length header.")
            return None
        return b""
    if len(cl_values) != 1:
        _reject(handler, 400, "bad_length", "Send one Content-Length header.")
        return None
    length = cl_values[0].strip()
    if not length.isascii() or not length.isdecimal():
        _reject(handler, 400, "bad_length", "Invalid Content-Length.")
        return None
    if len(length) > 10 or int(length) > _MAX_JSON:
        _reject(handler, 413, "body_too_large", "JSON body exceeds 16 MiB.")
        return None
    size = int(length)
    data = handler.rfile.read(size)
    if len(data) != size:
        _reject(handler, 400, "bad_length", "Incomplete request body.")
        return None
    return data


def _read_request(handler, path=""):
    headers = handler.headers
    if headers.get("Content-Encoding", "identity").lower() != "identity":
        return _reject(handler, 415, "unsupported_encoding", "Send uncompressed JSON.")
    data = _read_body(handler, require_body=True)
    if data is None:
        return None
    try:
        body = json.loads(data)
        if not isinstance(body, dict):
            raise ValueError
        model = body.get("model", "unknown")
        if not isinstance(model, str):
            raise ValueError
        errors = extract_errors(body)
        if path.partition("?")[0].endswith("/chat/completions") and body.get("stream") is True:
            existing = body.get("stream_options")
            if existing is None:
                body["stream_options"] = {"include_usage": True}
                data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            elif isinstance(existing, dict) and existing.get("include_usage") is not False and existing.get("include_usage") is not True:
                body["stream_options"] = {**existing, "include_usage": True}
                data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        return data, model, errors
    except (ValueError, RecursionError):
        return _reject(handler, 400, "bad_json", "Expected a JSON object.")


def _record_usage(engine, sid, usage):
    if "write_1h_tokens" in usage:
        try:
            engine.record(sid, **usage)
            return
        except TypeError:
            fallback = dict(usage)
            fallback["write_tokens"] = fallback.get("write_tokens", 0) + fallback.pop("write_1h_tokens", 0)
            engine.record(sid, **fallback)
            return
    engine.record(sid, **usage)


def _relay(handler, response, engine, sid, model, *, meter_enabled=True):
    for quota in parse_quotas(response.headers):
        engine.quota(*quota)
    skip = _hop(response.headers) | {"date", "server", "set-cookie", "alt-svc"}
    has_body = response.status not in (204, 304) and not (100 <= response.status < 200)
    chunked = has_body and response.length is None
    handler.send_response(response.status)
    for name, value in response.getheaders():
        if name.lower() not in skip and not name.lower().startswith("access-control-"):
            handler.send_header(name, value)
    if has_body and response.length is not None:
        handler.send_header("Content-Length", str(response.length))
    elif chunked:
        handler.send_header("Transfer-Encoding", "chunked")
    handler.send_header("Connection", "close")
    handler.end_headers()

    notice_sid = sid or "gateway"
    meter = meter_enabled and 200 <= response.status < 300 and has_body
    if meter_enabled and not (200 <= response.status < 300):
        engine.notice(notice_sid, f"Provider returned HTTP {response.status}")
    if meter and response.getheader("Content-Encoding", "identity").lower() != "identity":
        meter = False
        engine.unmetered(sid, "Encoded provider response: usage unavailable")
    stream = meter and response.headers.get_content_type() == "text/event-stream"
    parser = UsageParser(model) if stream else None
    buffer = bytearray()
    completed = False
    try:
        if has_body:
            while chunk := response.read1(65536):
                if stream:
                    parser.feed(chunk)
                elif meter:
                    if len(buffer) + len(chunk) <= _MAX_JSON:
                        buffer.extend(chunk)
                    else:
                        meter = False
                        engine.unmetered(sid, "Large JSON response: usage unavailable")
                try:
                    if chunked:
                        handler.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    else:
                        handler.wfile.write(chunk)
                except OSError:
                    engine.notice(notice_sid, "Client disconnected: upstream stream closed")
                    break
            else:
                if response.length:
                    engine.notice(notice_sid, "Provider response incomplete")
                else:
                    completed = True
        if chunked and completed:
            try:
                handler.wfile.write(b"0\r\n\r\n")
            except OSError:
                engine.notice(notice_sid, "Client disconnected: upstream stream closed")
    finally:
        if meter:
            usage = parser.finish() if stream else parse_json(bytes(buffer), model)
            if usage is not None:
                _record_usage(engine, sid, usage)
            else:
                engine.unmetered(sid, "No usage reported: request cost unknown")


def forward(handler, engine, upstream, sid, path):
    """Forward a validated POST path to the configured origin, with no redirects."""
    handler.close_connection = True
    try:
        _forward(handler, engine, upstream, sid, path)
    except OSError:
        # A local caller can close while uploading or reading a denial.
        engine.notice(sid, "Client connection interrupted")


def _forward(handler, engine, upstream, sid, path):
    request = _read_request(handler, path)
    if request is None:
        return
    data, model, errors = request
    origin = urlsplit(upstream)
    transport = http.client.HTTPSConnection if origin.scheme == "https" else http.client.HTTPConnection
    headers = _forward_headers(handler.headers, _hop(handler.headers) | _LOCAL)
    headers.update({"Accept-Encoding": "identity", "Connection": "close"})
    with _session_gate(sid), engine.forwarding(sid, model, errors) as allowed:
        if not allowed:
            reason_fn = getattr(engine, "reason", None)
            detail = reason_fn(sid) if callable(reason_fn) else ""
            msg = "Session paused by agentop. Review it in the local dashboard."
            if detail:
                msg = f"Session paused by agentop ({detail}). Review it in the local dashboard."
            return _reject(handler, 403, "agentop_paused", msg)
        conn = transport(origin.hostname, origin.port, timeout=_UPSTREAM_TIMEOUT)
        started = False
        try:
            conn.request("POST", path, data, headers)
            with conn.getresponse() as response:
                started = True
                if response.status in _REDIRECT_STATUSES:
                    engine.notice(sid, "Provider redirect refused")
                    return _reject(handler, 502, "redirect_refused", "Check the upstream origin.")
                _relay(handler, response, engine, sid, model)
        except (OSError, http.client.HTTPException, ValueError):
            # Never log the exception: it may contain a header or response body.
            engine.notice(sid, "Connection interrupted" if started else "Provider unavailable")
            if not started:
                _reject(handler, 502, "upstream_error", "Could not reach the provider.")
        finally:
            conn.close()


def passthrough(handler, engine, upstream, sid, method, path):
    """Forward an unmetered auxiliary request without gating or metering."""
    handler.close_connection = True
    notice_sid = sid or "gateway"
    try:
        data = None
        if method == "POST":
            data = _read_body(handler, require_body=False)
            if data is None:
                return
        origin = urlsplit(upstream)
        transport = http.client.HTTPSConnection if origin.scheme == "https" else http.client.HTTPConnection
        headers = _forward_headers(handler.headers, _hop(handler.headers) | _LOCAL)
        headers.update({"Accept-Encoding": "identity", "Connection": "close"})
        conn = transport(origin.hostname, origin.port, timeout=_UPSTREAM_TIMEOUT)
        started = False
        try:
            conn.request(method, path, data, headers)
            with conn.getresponse() as response:
                started = True
                if response.status in _REDIRECT_STATUSES:
                    engine.notice(notice_sid, "Provider redirect refused")
                    return _reject(handler, 502, "redirect_refused", "Check the upstream origin.")
                _relay(handler, response, engine, sid, "unknown", meter_enabled=False)
        except (OSError, http.client.HTTPException, ValueError):
            engine.notice(notice_sid, "Connection interrupted" if started else "Provider unavailable")
            if not started:
                _reject(handler, 502, "upstream_error", "Could not reach the provider.")
        finally:
            conn.close()
    except OSError:
        engine.notice(notice_sid, "Client connection interrupted")
