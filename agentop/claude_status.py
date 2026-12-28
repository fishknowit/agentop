"""Claude Code statusLine bridge. Only quota fields leave the subprocess."""
import http.client
import json
import sys
import time


def limits(payload, now):
    raw = payload.get("rate_limits") if isinstance(payload, dict) else None
    windows = {}
    if isinstance(raw, dict):
        for name in ("five_hour", "seven_day"):
            window = raw.get(name)
            if not isinstance(window, dict):
                continue
            used, reset = window.get("used_percentage"), window.get("resets_at")
            if (type(used) in (float, int) and 0 <= used <= 100
                    and type(reset) in (float, int) and now < reset < 253402300800):
                windows[name] = dict(used_percentage=used, resets_at=reset)
    return windows


def send_status(port):
    """Output one short local line even when the dashboard is stopped."""
    try:
        data = json.loads(sys.stdin.buffer.read(1024 * 1024))
        windows = limits(data, time.time())
    except (ValueError, RecursionError, OSError):
        windows = {}
    if not windows:
        print("Claude Code | quota unavailable")
        return
    line = ["Claude Code"]
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        if key in windows:
            line.append(f'{label} {100 - windows[key]["used_percentage"]:.1f}% left')
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.4)
    try:
        conn.request("POST", "/api/claude/status", json.dumps({"rate_limits": windows}),
                     {"X-Agentop": "1", "Content-Type": "application/json"})
        if conn.getresponse().status != 200:
            line.append("agentop unavailable")
    except (OSError, http.client.HTTPException):
        line.append("agentop offline")
    finally:
        conn.close()
    print(" | ".join(line))


def snapshot(report, now):
    if not report:
        return None
    checked, windows = report
    return dict(checked=checked, windows={
        key: dict(remaining=round(100 - w["used_percentage"], 3), reset_at=w["resets_at"])
        for key, w in windows.items() if w["resets_at"] > now
    })
