"""Read the installed Antigravity CLI's quota report, never session or auth files."""
import json
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import discovery
from .polling import QuotaWorker

_MAX_STDOUT = 4 * 1024 * 1024


def parse_usage(report):
    """Whitelist the fields used for display. Missing limits are not zeroes."""
    if not isinstance(report, dict) or report.get("status") != "SUCCESS":
        raise ValueError("No usage report")
    command = report.get("command")
    if not isinstance(command, dict) or command.get("name") != "usage":
        raise ValueError("Unexpected CLI command")
    data = command.get("data")
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        raise ValueError("No quota groups")
    out = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
            continue
        name = group.get("name")
        if not isinstance(name, str) or not name.strip() or not name.isprintable():
            continue
        windows = {}
        for bucket in group["buckets"]:
            if not isinstance(bucket, dict):
                continue
            window = bucket.get("window")
            if window not in ("weekly", "5h"):
                continue
            fraction = bucket.get("remaining_fraction")
            if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
                continue
            reset = bucket.get("reset_time")
            stamp = None
            if reset is not None and reset != "":
                if not isinstance(reset, str):
                    continue
                try:
                    parsed = datetime.fromisoformat(reset)
                    if parsed.tzinfo is None:
                        continue
                    stamp = parsed.timestamp()
                except (ValueError, OverflowError, OSError):
                    continue
            windows[window] = dict(remaining=round(fraction * 100, 4), reset_at=stamp)
        if windows:
            out.append(dict(name=name.strip()[:64], windows=windows))
    if not out:
        raise ValueError("No usable limits")
    return out


def read_usage(binary, *, on_proc=None):
    if binary == "auto":
        binary = discovery.discover_clients(["antigravity"]).get("antigravity")
    if not binary or not os.path.isabs(binary):
        raise FileNotFoundError("Antigravity CLI not found")
    cmd = [binary, "usage", "--json"]
    with subprocess.Popen(
        cmd,
        cwd=Path(binary).parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        if on_proc is not None:
            on_proc(proc)
        timed_out = threading.Event()

        def _timeout_kill():
            timed_out.set()
            try:
                proc.kill()
            except OSError:
                pass

        timer = threading.Timer(30, _timeout_kill)
        timer.start()
        try:
            data = proc.stdout.read(_MAX_STDOUT + 1)
            if len(data) > _MAX_STDOUT:
                try:
                    proc.kill()
                except OSError:
                    pass
                raise ValueError("Antigravity CLI output exceeds 4 MiB")
            try:
                code = proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
            if timed_out.is_set():
                raise subprocess.TimeoutExpired(cmd, 30)
            if code != 0:
                raise subprocess.CalledProcessError(code, cmd)
            return parse_usage(json.loads(data))
        finally:
            timer.cancel()
            if on_proc is not None:
                on_proc(None)
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass


class AgySync(QuotaWorker):
    def __init__(self, binary):
        super().__init__("antigravity")
        self.binary = binary
        self.groups = None

    def _fetch(self):
        with self.lock:
            binary = self.binary
        return read_usage(binary, on_proc=self._set_proc)

    def _store(self, result):
        self.groups = result

    def apply(self, state):
        with self.lock:
            groups = []
            for group in self.groups or []:
                windows = {key: value.copy() for key, value in group["windows"].items()
                           if value["reset_at"] is None or value["reset_at"] > state["now"]}
                groups.append(dict(name=group["name"], windows=windows))
            state["antigravity"] = dict(groups=groups, checked=self.checked,
                                        busy=self.busy or self.wake.is_set(),
                                        ready=time.monotonic() >= self.next_manual,
                                        failed=self.checked is not None and self.groups is None)
