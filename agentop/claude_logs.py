"""Read-only Claude Code JSONL watcher. No requests, subprocesses or saved transcripts."""

import hashlib
import heapq
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .fs_safe import is_link, is_link_info, open_regular as _open_regular
from .providers import extract_errors


DEFAULT_ROOT = Path.home() / ".claude" / "projects"

_WARM_BYTES = 1024 * 1024
_LINE_BYTES = 1024 * 1024
_POLL_BYTES = 2 * _LINE_BYTES
_MAX_FILES = 64
_MAX_DEPTH = 4
_SKIP_DIRS = frozenset({"tool-results", "memory", "model-calls"})
_SEEN_LIMIT = 4096
_MODEL_RE = re.compile(r"[a-zA-Z0-9._:/@-]{1,96}")


def _recent(root: Path):
    # Scan up to 4 levels under ~/.claude/projects, skipping links and old logs.
    cutoff = time.time() - 86400
    try:
        if is_link(root):
            return
        root_info = root.lstat()
        if is_link_info(root_info) or not stat.S_ISDIR(root_info.st_mode):
            return
    except OSError:
        return
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if is_link_info(info):
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            if depth < _MAX_DEPTH and entry.name not in _SKIP_DIRS:
                                stack.append((Path(entry.path), depth + 1))
                            continue
                        if not entry.name.endswith(".jsonl"):
                            continue
                        if info.st_mtime >= cutoff and stat.S_ISREG(info.st_mode):
                            yield info.st_mtime_ns, Path(entry.path)
                    except OSError:
                        continue
        except OSError:
            continue


def _session_id(root: Path, path: Path):
    try:
        key = path.relative_to(root).as_posix()
    except ValueError:
        key = path.name
    digest = hashlib.blake2s(os.fsencode(key), digest_size=5).hexdigest()
    return f"claude-{digest}"


def _count(value):
    return type(value) is int and 0 <= value <= 10**15


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _dedup_key(row, msg):
    for candidate in (msg.get("id"), row.get("requestId")):
        if isinstance(candidate, str) and 0 < len(candidate) <= 256:
            return candidate
    return None


@dataclass
class _Cursor:
    sid: str
    offset: int = 0
    model: str = "claude"
    skip: bool = False
    anchor: bytes = b""
    seen_usage: dict = field(default_factory=dict)

    def _delta(self, key, raw_vals):
        if key is None:
            if not any(raw_vals):
                return None, None
            return raw_vals, None
        prev = self.seen_usage.get(key, (0, 0, 0, 0, 0))
        deltas = tuple(max(0, cur - old) for cur, old in zip(raw_vals, prev))
        watermark = tuple(max(cur, old) for cur, old in zip(raw_vals, prev))
        if key not in self.seen_usage and len(self.seen_usage) >= _SEEN_LIMIT:
            del self.seen_usage[next(iter(self.seen_usage))]
        self.seen_usage[key] = watermark
        if not any(deltas):
            return None, None
        event_id = (
            f"claude:{key}:{watermark[0]}:{watermark[1]}:{watermark[2]}"
            f":{watermark[3]}:{watermark[4]}"
        )
        return deltas, event_id

    def consume(self, engine, row, warm, history=None, since=None, cutoff=None):
        if not isinstance(row, dict):
            return
        msg = row.get("message")
        if not isinstance(msg, dict):
            return
        stamp = _timestamp(row.get("timestamp"))
        row_warm = warm or (cutoff is not None and stamp is not None and stamp < cutoff)
        kind = row.get("type")
        if kind == "user":
            if row_warm or not isinstance(msg.get("content"), list):
                return
            user_msg = msg if msg.get("role") == "user" else {**msg, "role": "user"}
            errors = extract_errors({"messages": [user_msg]})
            if errors:
                engine.observe(self.sid, self.model, errors)
            return
        if kind != "assistant":
            return
        model = msg.get("model")
        if isinstance(model, str) and _MODEL_RE.fullmatch(model):
            self.model = model
        usage = msg.get("usage")
        if not isinstance(usage, dict):
            return
        in_tok = 0 if usage.get("input_tokens") is None else usage.get("input_tokens")
        read_tok = 0 if usage.get("cache_read_input_tokens") is None else usage.get("cache_read_input_tokens")
        out_tok = 0 if usage.get("output_tokens") is None else usage.get("output_tokens")
        total_write = (
            0 if usage.get("cache_creation_input_tokens") is None
            else usage.get("cache_creation_input_tokens")
        )
        if not all(_count(v) for v in (in_tok, read_tok, out_tok, total_write)):
            return
        cc = usage.get("cache_creation")
        if isinstance(cc, dict) and (
            "ephemeral_5m_input_tokens" in cc or "ephemeral_1h_input_tokens" in cc
        ):
            w5 = 0 if cc.get("ephemeral_5m_input_tokens") is None else cc.get("ephemeral_5m_input_tokens")
            w1h = 0 if cc.get("ephemeral_1h_input_tokens") is None else cc.get("ephemeral_1h_input_tokens")
            if not (_count(w5) and _count(w1h)):
                return
            if total_write > w5 + w1h:
                w5 = total_write - w1h
        else:
            w5, w1h = total_write, 0
        raw_vals = (in_tok, read_tok, out_tok, w5, w1h)
        deltas, event_id = self._delta(_dedup_key(row, msg), raw_vals)
        if deltas is None:
            return
        d_in, d_read, d_out, d_w5, d_w1h = deltas
        # Anthropic reports uncached, cache-read, and cache-write (5m + 1h) separately;
        # Engine.record expects total input including cache reads and writes.
        total_in = d_in + d_read + d_w5 + d_w1h
        if row_warm:
            if warm and history is not None and stamp is not None and since <= stamp <= engine.clock() + 5:
                history.append((stamp, self.sid, self.model, (total_in, d_read, d_out, d_w5, d_w1h), event_id))
        else:
            engine.record(
                self.sid,
                self.model,
                total_in,
                d_read,
                d_out,
                d_w5,
                event_id=event_id,
                response_id=msg.get("id"),
                write_1h_tokens=d_w1h,
                read_only=True,
            )

    def fingerprint(self, stream):
        # A short digest detects truncate-and-rewrite even if the file grew again.
        start = max(0, self.offset - 64)
        stream.seek(start)
        return hashlib.blake2s(stream.read(self.offset - start), digest_size=12).digest()

    def read(self, engine, stream, warm, history=None, since=None, cutoff=None):
        size = os.fstat(stream.fileno()).st_size
        if self.offset and (size < self.offset or self.anchor != self.fingerprint(stream)):
            self.offset, self.skip = 0, False
            self.seen_usage.clear()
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
            if warm and b'"assistant"' not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            self.consume(engine, row, warm, history, since, cutoff=cutoff)
        self.anchor = self.fingerprint(stream)


class ClaudeLogs:
    """Prime model/usage watermarks on the first poll, then count appended records only."""

    def __init__(self, root: Path, engine, *, since=None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.engine = engine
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
                stream = _open_regular(path)
                if stream is None:
                    continue
                with stream:
                    # Previously inactive large logs should not replay hours of costs.
                    warm = self._first or (
                        is_new and os.fstat(stream.fileno()).st_size > _POLL_BYTES
                    )
                    if cursor is None:
                        cursor = _Cursor(_session_id(self.root, path))
                    preload = history if history is not None and mtime / 1e9 >= self.since else None
                    cutoff = self._started_at if (is_new and not self._first and not warm) else None
                    cursor.read(self.engine, stream, warm, preload, self.since, cutoff=cutoff)
            except OSError:
                pass  # May have disappeared between listing and opening.
            if cursor is not None:
                cursors[path] = cursor
        if history:
            for stamp, sid, model, tokens, event_id in sorted(history, key=lambda x: x[0]):
                total_in, d_read, d_out, d_w5, d_w1h = tokens
                self.engine.record(
                    sid,
                    model,
                    total_in,
                    d_read,
                    d_out,
                    d_w5,
                    event_id=event_id,
                    write_1h_tokens=d_w1h,
                    historical_at=stamp,
                    read_only=True,
                )
        self._cursors, self._first = cursors, False
