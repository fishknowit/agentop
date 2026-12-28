"""Read the Codex subscription window through the official app-server protocol."""

import json
import os
import subprocess
import threading
import time
from pathlib import Path

from . import __version__, discovery
from .polling import QuotaWorker
from .forecast import activity, parse_daily
from .forecast_cache import CachedWeek


def parse_windows(result):
    """Keep only the Codex bucket. Other product allowances are not interchangeable."""
    if not isinstance(result, dict):
        raise ValueError("Invalid response")
    groups = result.get("rateLimitsByLimitId")
    bucket = groups.get("codex") if isinstance(groups, dict) else None
    if bucket is None:
        bucket = result.get("rateLimits")
    if not isinstance(bucket, dict) or bucket.get("limitId") not in (None, "codex"):
        raise ValueError("No Codex bucket")
    windows = {}
    for key in ("primary", "secondary"):
        item = bucket.get(key)
        if not isinstance(item, dict):
            continue
        minutes = item.get("windowDurationMins")
        used = item.get("usedPercent")
        reset = item.get("resetsAt")
        if (type(minutes) is not int or not 1 <= minutes <= 999999
                or type(used) not in (int, float) or not 0 <= used <= 100
                or type(reset) is not int or not 0 < reset < 253402300800):
            raise ValueError("Invalid quota fields")
        size, suffix = next((size, unit) for size, unit in ((1440, "d"), (60, "h"), (1, "m"))
                            if minutes % size == 0)
        windows[minutes] = dict(label=f"Codex {minutes // size}{suffix}",
                                remaining=100 - used, reset_at=reset, minutes=minutes)
    if not windows:
        raise ValueError("No usable windows")
    return [windows[n] for n in sorted(windows)]


def _exchange(proc, *, include_usage=False):
    def request(method, params=None, number=None):
        message = {"method": method}
        if params is not None:
            message["params"] = params
        if number is not None:
            message["id"] = number
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        proc.stdin.flush()
        if number is None:
            return
        while True:
            line = proc.stdout.readline(8 * 2**20)
            if not line.endswith(b"\n"):
                raise ValueError("Incomplete Codex response")
            reply = json.loads(line)
            if isinstance(reply, dict) and "method" not in reply and reply.get("id") == number:
                if "error" in reply or "result" not in reply:
                    raise ValueError("Codex refused the request")
                return reply["result"]

    request("initialize", {"clientInfo": {"name": "agentop", "title": "agentop",
                                          "version": __version__}}, 1)
    request("initialized", {})
    windows = parse_windows(request("account/rateLimits/read", number=2))
    if not include_usage:
        return windows
    try:
        days = parse_daily(request("account/usage/read", number=3))
    except (OSError, ValueError, RecursionError):
        days = None  # Quota remains usable when the optional history call fails.
    return windows, days


def read_windows(binary, *, include_usage=False, on_proc=None):
    # Never use a shell, project-local executable or a credential file.
    if binary == "auto":
        binary = discovery.discover_clients(["codex"]).get("codex")
    if not binary or not os.path.isabs(binary):
        raise FileNotFoundError("Codex CLI not found")
    with subprocess.Popen([binary, "app-server", "--listen", "stdio://"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd=Path(binary).parent,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        if on_proc is not None:
            on_proc(proc)
        timer = threading.Timer(20, proc.kill)
        timer.start()
        try:
            return _exchange(proc, include_usage=include_usage)
        finally:
            timer.cancel()
            if on_proc is not None:
                on_proc(None)
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()


class QuotaSync(QuotaWorker):
    def __init__(self, binary, *, week=None):
        super().__init__("codex")
        self.binary = binary
        self.week = week
        self.days = None
        self.windows = None

    def _fetch(self):
        with self.lock:
            binary = self.binary
        if self.week is not None:
            return read_windows(binary, include_usage=True, on_proc=self._set_proc)
        return read_windows(binary, on_proc=self._set_proc), None

    def _store(self, result):
        self.windows, self.days = result or (None, None)
        if self.week is not None:
            for q in self.windows or ():
                if q["minutes"] == 10080:
                    self.week.add(self.checked, q["remaining"], q["reset_at"])

    def apply(self, state):
        with self.lock:
            active = [q.copy() for q in (self.windows or []) if q["reset_at"] > state["now"]]
            if active:
                state["quotas"] = active
            if self.week is not None:
                state["account_usage"] = activity(self.days, state["now"])
                weekly = next((q for q in active if q["minutes"] == 10080), None)
                state["forecast"] = self.week.project(weekly, self.checked, state["now"]) if weekly else None
            state["quota_sync"] = dict(
                source="codex" if active else "logs", checked=self.checked,
                busy=self.busy or self.wake.is_set(), ready=time.monotonic() >= self.next_manual,
                weekly_only=bool(active and len(self.windows) == 1 and active[0]["minutes"] == 10080),
            )
            if isinstance(self.week, CachedWeek):
                state["quota_sync"]["history"] = self.week.status
