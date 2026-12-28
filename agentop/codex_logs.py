"""Read-only Codex rollout watcher. No requests, subprocesses or saved transcripts."""

import hashlib
import heapq
import json
import os
import re
import stat
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .fs_safe import is_link, is_link_info, open_regular
from .providers import extract_errors, parse_quotas


_WARM_BYTES = 1024 * 1024
_LINE_BYTES = 1024 * 1024
_POLL_BYTES = 2 * _LINE_BYTES
_MAX_FILES = 64
_MAX_DATE_DIRS = 90
_MODEL_RE = re.compile(r"[a-zA-Z0-9._:/@-]{1,96}")


def _numeric_subdirs(folder: Path, width: int):
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if len(entry.name) != width or not entry.name.isdecimal():
                        continue
                    if entry.is_symlink():
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if is_link_info(info) or not stat.S_ISDIR(info.st_mode):
                        continue
                    found.append((entry.name, Path(entry.path)))
                except OSError:
                    continue
    except OSError:
        return []
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def _scan_rollouts(folder: Path, cutoff: float):
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if not (entry.name.startswith("rollout-") and entry.name.endswith(".jsonl")):
                        continue
                    if entry.is_symlink():
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if is_link_info(info) or not stat.S_ISREG(info.st_mode):
                        continue
                    if info.st_mtime >= cutoff:
                        yield info.st_mtime_ns, Path(entry.path)
                except OSError:
                    continue
    except OSError:
        return


def _recent(root: Path):
    # Walk root plus the latest 90 existing YYYY/MM/DD date folders so resumed
    # >2-day-old sessions stay tracked without walking unbounded archives.
    cutoff = time.time() - 86400
    try:
        if is_link(root):
            return
        root_info = root.lstat()
        if is_link_info(root_info) or not stat.S_ISDIR(root_info.st_mode):
            return
    except OSError:
        return

    yield from _scan_rollouts(root, cutoff)

    date_folders = []
    for _, year_dir in _numeric_subdirs(root, 4):
        for _, month_dir in _numeric_subdirs(year_dir, 2):
            for _, day_dir in _numeric_subdirs(month_dir, 2):
                date_folders.append(day_dir)
                if len(date_folders) >= _MAX_DATE_DIRS:
                    break
            if len(date_folders) >= _MAX_DATE_DIRS:
                break
        if len(date_folders) >= _MAX_DATE_DIRS:
            break

    for folder in date_folders:
        yield from _scan_rollouts(folder, cutoff)


def _count(value):
    return type(value) is int and 0 <= value <= 10**15


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _quotas(engine, limits, stamp):
    if not isinstance(limits, dict) or limits.get("limit_id") not in (None, "codex"):
        return
    headers = {}
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        prefix = f"x-codex-{key}-"
        headers[prefix + "used-percent"] = window.get("used_percent")
        headers[prefix + "reset-at"] = window.get("resets_at")
        headers[prefix + "window-minutes"] = window.get("window_minutes")
    for args in parse_quotas(headers):
        engine.quota(*args, observed_at=stamp)


@dataclass
class _Cursor:
    sid: str
    offset: int = 0
    model: str = "codex"
    skip: bool = False
    previous_total: int | None = None
    prev_totals: tuple | None = None
    anchor: bytes = b""

    def _set_model(self, model):
        if isinstance(model, str) and _MODEL_RE.fullmatch(model):
            self.model = model

    def consume(self, engine, row, warm, history=None, since=None, cutoff=None):
        if not isinstance(row, dict):
            return
        stamp = _timestamp(row.get("timestamp"))
        row_warm = warm or (cutoff is not None and stamp is not None and stamp < cutoff)
        if row.get("type") == "token_usage_record":
            payload = row.get("payload")
            if isinstance(payload, dict):
                self._set_model(payload.get("model"))
            self._set_model(row.get("model"))
            return
        data = row.get("payload")
        if not isinstance(data, dict):
            return
        if row.get("type") == "turn_context":
            self._set_model(data.get("model"))
            return
        if row.get("type") == "event_msg" and data.get("type") == "token_usage_record":
            self._set_model(data.get("model"))
            return
        if row.get("type") == "response_item" and not row_warm:
            if data.get("type") in ("function_call_output", "custom_tool_call_output"):
                errors = extract_errors({"input": [data]})
                if errors:
                    engine.observe(self.sid, self.model, errors)
            return
        if row.get("type") != "event_msg" or data.get("type") != "token_count":
            return
        self._set_model(data.get("model"))
        _quotas(engine, data.get("rate_limits"), stamp)
        info = data.get("info")
        if not isinstance(info, dict):
            return
        self._set_model(info.get("model"))
        total, last = info.get("total_token_usage"), info.get("last_token_usage")
        count = total.get("total_tokens") if isinstance(total, dict) else None
        if isinstance(total, dict) and count is None:
            inputs, outputs = total.get("input_tokens"), total.get("output_tokens")
            if _count(inputs) and _count(outputs):
                count = inputs + outputs
        event_id = None
        if _count(count):
            if count == self.previous_total:
                return  # Codex can repeat the last usage when only limits changed.
            if self.previous_total is not None and count < self.previous_total:
                return
            self.previous_total = count
            event_id = f"codex:{count}"

        totals = None
        if isinstance(total, dict) and _count(total.get("input_tokens")) and _count(total.get("output_tokens")):
            t_in = total["input_tokens"]
            t_cached = 0 if total.get("cached_input_tokens") is None else total.get("cached_input_tokens")
            t_out = total["output_tokens"]
            if _count(t_cached) and t_cached <= t_in:
                totals = (t_in, t_cached, t_out)

        tokens = None
        if totals is not None:
            if self.prev_totals is not None:
                d_in = max(0, totals[0] - self.prev_totals[0])
                d_cached = min(d_in, max(0, totals[1] - self.prev_totals[1]))
                d_out = max(0, totals[2] - self.prev_totals[2])
                self.prev_totals = tuple(max(cur, old) for cur, old in zip(totals, self.prev_totals))
                tokens = [d_in, d_cached, d_out]
            else:
                self.prev_totals = totals
                if isinstance(last, dict):
                    cand = [
                        0 if last.get(k) is None else last.get(k)
                        for k in ("input_tokens", "cached_input_tokens", "output_tokens")
                    ]
                    if all(map(_count, cand)) and cand[1] <= cand[0]:
                        tokens = cand
                if tokens is None:
                    tokens = list(totals)
        elif isinstance(last, dict):
            cand = [
                0 if last.get(k) is None else last.get(k)
                for k in ("input_tokens", "cached_input_tokens", "output_tokens")
            ]
            if all(map(_count, cand)) and cand[1] <= cand[0]:
                tokens = cand

        if tokens is not None and any(tokens):
            if row_warm:
                if warm and history is not None and stamp is not None and since <= stamp <= engine.clock() + 5:
                    history.append((stamp, self.sid, self.model, tokens, event_id))
            else:
                # Never associate a multi-response cumulative catch-up with the
                # last response alone. Many rollouts have no response ID at all.
                response_id = None
                if isinstance(last, dict) and tokens == [
                    last.get("input_tokens", 0), last.get("cached_input_tokens", 0),
                    last.get("output_tokens", 0)
                ]:
                    response_id = (data.get("response_id") or info.get("response_id")
                                   or last.get("response_id"))
                engine.record(self.sid, self.model, *tokens, event_id=event_id, read_only=True,
                              response_id=response_id)

    def fingerprint(self, stream):
        # A short digest detects truncate-and-rewrite even if the file grew again.
        start = max(0, self.offset - 64)
        stream.seek(start)
        return hashlib.blake2s(stream.read(self.offset - start), digest_size=12).digest()

    def read(self, engine, stream, warm, history=None, since=None, cutoff=None):
        size = os.fstat(stream.fileno()).st_size
        if self.offset and (size < self.offset or self.anchor != self.fingerprint(stream)):
            self.offset, self.skip = 0, False
            self.previous_total = None
            self.prev_totals = None
        limit = 32 * 1024 * 1024 if history is not None else _WARM_BYTES
        if warm and size > limit:
            self.offset = size - limit
            stream.seek(self.offset - 1)
            self.skip = stream.read(1) != b"\n"
        stream.seek(self.offset)
        end = size if history is not None else min(size, self.offset + _POLL_BYTES)
        while self.offset < end:
            line = stream.readline(min(_LINE_BYTES, end - self.offset))
            if not line:
                break
            if not line.endswith(b"\n"):
                # Retry partial writes on the next poll. Discard overlong records.
                if len(line) == _LINE_BYTES or self.skip:
                    self.offset += len(line)
                    self.skip = True
                    continue
                break
            self.offset += len(line)
            if self.skip:
                self.skip = False
                continue
            if warm and (
                b'"token_count"' not in line
                and b'"turn_context"' not in line
                and b'"token_usage_record"' not in line
            ):
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            self.consume(engine, row, warm, history, since, cutoff=cutoff)
        self.anchor = self.fingerprint(stream)


class CodexLogs:
    """Prime model/quotas on the first poll, then count appended records only."""

    def __init__(self, root: Path, engine, *, since=None):
        self.root, self.engine = Path(root), engine
        self.since = since
        self._cursors = {}
        self._first = True
        self._started_at = engine.clock()

    def poll(self):
        cursors = {}
        history = [] if self._first and self.since is not None else None
        for mtime, path in reversed(heapq.nlargest(_MAX_FILES, _recent(self.root))):
            cursor = self._cursors.get(path)
            is_new = cursor is None
            try:
                stream = open_regular(path)
                if stream is None:
                    continue
                with stream:
                    # Previously inactive large logs should not replay hours of costs.
                    warm = self._first or (
                        is_new and os.fstat(stream.fileno()).st_size > _POLL_BYTES
                    )
                    if cursor is None:
                        sid = hashlib.blake2s(os.fsencode(path.name), digest_size=5).hexdigest()
                        cursor = _Cursor(f"log-{sid}")
                    preload = history if history is not None and mtime / 1e9 >= self.since else None
                    cutoff = self._started_at if (is_new and not self._first and not warm) else None
                    cursor.read(self.engine, stream, warm, preload, self.since, cutoff=cutoff)
            except OSError:
                pass  # May have disappeared between listing and opening.
            if cursor is not None:
                cursors[path] = cursor
        if history:
            for stamp, sid, model, tokens, event_id in sorted(history, key=lambda x: x[0]):
                self.engine.record(
                    sid, model, *tokens, event_id=event_id, historical_at=stamp, read_only=True
                )
        self._cursors, self._first = cursors, False
