"""Shared in-memory usage accounting and request admission for agentop."""

import math
import threading
import time
import weakref
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .forecast import WeeklyHistory
from .i18n import zh_message
from .pricing import DEFAULT_RATES, context_window, resolve_provider, resolve_rates


_DEFAULT_RATES = DEFAULT_RATES
_ID_LIMIT = 8192
_SESSION_LIMIT = 512
_CAPACITY = "Session capacity reached. Wait for in-flight requests to finish or resume a paused or tripped session."
_QUOTA_LIMIT = 32
_ZERO = Decimal(0)


def _text(value, limit=160):
    """Keep terminal and event rows single-line, without escape sequences."""
    return "".join(c if c.isprintable() else " " for c in str(value)[:limit]).strip()


def _money(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Invalid USD amount") from exc
    if not amount.is_finite() or amount < 0 or not math.isfinite(float(amount)):
        raise ValueError("USD amounts must be finite and non-negative")
    return amount


def _duplicate(seen, key):
    # Each new request can carry old tool results in its conversation history.
    # Only IDs are retained, never the underlying tool output or message body.
    if key is None or key == "":
        return False
    if key in seen:
        return True
    if len(seen) >= _ID_LIMIT:
        del seen[next(iter(seen))]
    seen[key] = None
    return False


def _mirror_key(kind, model, identity):
    """Only explicit shared provider IDs can tie a log to a proxy observation."""
    if not isinstance(identity, str) or not 0 < len(identity) <= 256:
        return None
    family = resolve_provider(model)
    if family == "other":
        family = _text(model).lower()
    return kind, family, identity


@dataclass
class _LogEntry:
    """Reversible log increment. Never hold a session alive after eviction."""
    session: weakref.ReferenceType
    epoch: int
    event: dict
    point: tuple
    counts: tuple | None = None
    saved: Decimal = _ZERO
    sample: bool = False


@dataclass
class _Session:
    sid: str
    model: str
    last: float
    state: str = "active"
    reason: str = ""
    blocked: int = 0
    blocked_saved: Decimal = _ZERO
    unmetered: int = 0
    sample_requests: int = 0
    read_only: bool = False
    admitted: int = 0
    in_flight: int = 0
    requests: int = 0
    last_input: int = 0
    input: int = 0
    cached: int = 0
    cache_write: int = 0
    output: int = 0
    cost: Decimal = _ZERO
    spent: Decimal = _ZERO
    cache_saved: Decimal = _ZERO
    recent_charges: deque = field(default_factory=lambda: deque(maxlen=5))
    usage_ids: dict = field(default_factory=dict)
    tool_ids: dict = field(default_factory=dict)
    usage: deque = field(default_factory=deque)
    failures: deque = field(default_factory=deque)
    counts: Counter = field(default_factory=Counter)
    epoch: int = 0
    trip_event: dict | None = None

    @property
    def evictable(self):
        return self.state == "active" and not self.in_flight

    def expire(self, now, window):
        while self.usage and self.usage[0][0] <= now - 60:
            self.usage.popleft()
        while self.failures and self.failures[0][0] <= now - window:
            _, label = self.failures.popleft()
            self.counts[label] -= 1
            if not self.counts[label]:
                del self.counts[label]


class Engine:
    """Serialize each admission, charge, control action and snapshot.

    Network I/O occurs outside the engine. A completed response is charged even
    if another request tripped the breaker while this one was in flight.
    """

    def __init__(self, budget=2.0, error_limit=5, window=180, prices=None,
                 demo=False, clock=time.time, on_trip=None):
        self.budget = _money(budget)
        if not self.budget or any(type(n) is not int or n <= 0 for n in (error_limit, window)):
            raise ValueError("Budget, error limit and window must be positive")
        self.error_limit = error_limit
        self.window = window
        self.demo = demo
        self.clock = clock
        self._on_trip = on_trip
        self._custom_rates = {}
        for model, rates in (prices or {}).items():
            if not isinstance(rates, (list, tuple)) or len(rates) != 4:
                raise ValueError("Expected four USD rates per model")
            self._custom_rates[model] = tuple(_money(rate) for rate in rates)
        self._fallback = tuple(_money(rate) for rate in _DEFAULT_RATES)
        self._sessions = {}
        self._events = deque(maxlen=100)
        self._minutes = {}
        self._proxy_ids = {}
        self._log_entries = {}
        self._log_order = deque()
        self._quotas = {}
        self._quota_times = {}
        self.week = WeeklyHistory()
        self._lock = threading.Lock()

    def _session(self, sid, model, now):
        sid = _text(sid)
        if sid not in self._sessions:
            if len(self._sessions) >= _SESSION_LIMIT:
                # Keep every pause/trip addressable by the dashboard until resume.
                # The least recent active session is also the oldest idle one, if any.
                victim = min((item for item in self._sessions.values() if item.evictable),
                             key=lambda item: item.last, default=None)
                if victim is None:
                    return None
                del self._sessions[victim.sid]
            self._sessions[sid] = _Session(sid, _text(model), now)
        session = self._sessions[sid]
        session.expire(now, self.window)
        return session

    def _event(self, now, sid, kind, message, *, read_only=None):
        event = dict(time=now, sid=_text(sid), kind=kind, message=_text(message),
                     zh=zh_message(_text(message)))
        if read_only is not None:
            event["read_only"] = read_only
        self._events.appendleft(event)

    def _trip(self, session, now, reason):
        if session.state != "tripped":
            session.state = "tripped"
            session.reason = reason
            self._event(now, session.sid, "trip", reason, read_only=session.read_only)
            session.trip_event = self._events[0]
            return True
        return False

    def _remember_log(self, key, entry):
        # A streaming response may emit many different cumulative watermarks.
        # Bound the number of increments, not just the number of message IDs.
        if len(self._log_order) >= _ID_LIMIT:
            oldest, head = self._log_order.popleft()
            entries = self._log_entries.get(oldest)
            if entries and entries[0] is head:
                entries.popleft()
                if not entries:
                    del self._log_entries[oldest]
        self._log_order.append((key, entry))
        self._log_entries.setdefault(key, deque()).append(entry)

    def _claim_proxy(self, key, owner):
        """Under the accounting lock, replace any earlier log increments atomically."""
        _duplicate(self._proxy_ids, key)
        for entry in self._log_entries.pop(key, ()):
            s = entry.session()
            if entry.counts is not None:
                stamp, tokens, charge, _ = entry.point
                minute = self._minutes.get(int(stamp // 60))
                if minute is not None:
                    minute[0] -= tokens
                    minute[1] -= charge
            self._events = deque((e for e in self._events if e is not entry.event), maxlen=100)
            if s is None or self._sessions.get(s.sid) is not s:
                continue
            if entry.counts is not None:
                inputs, cached, outputs, writes, writes_1h = entry.counts
                s.requests -= 1
                s.sample_requests -= int(entry.sample)
                s.input -= inputs
                s.cached -= cached
                s.output -= outputs
                s.cache_write -= writes + writes_1h
                s.cost -= charge
                s.cache_saved -= entry.saved
                if s.epoch == entry.epoch:
                    s.spent -= charge
                s.usage = deque(p for p in s.usage if p is not entry.point)
                s.recent_charges = deque((c for c in s.recent_charges if c is not charge), maxlen=5)
                if s.last == stamp:
                    s.last_input = s.usage[-1][3] if s.usage else 0
                corrected = s.reason.startswith("Budget reached ") and s.spent < self.budget
            else:
                _, label = entry.point
                before = len(s.failures)
                s.failures = deque(p for p in s.failures if p is not entry.point)
                if len(s.failures) < before:
                    s.counts[label] -= 1
                    if not s.counts[label]:
                        del s.counts[label]
                corrected = s.reason.startswith(label + " repeated ") and s.counts[label] < self.error_limit
            # Only retract a provisional log alert. Never resume a proxy or undo
            # a manual pause, nor subtract old spend from a fresh budget.
            if s.read_only and s.state == "tripped" and s.epoch == entry.epoch and corrected:
                s.state, s.reason = "active", ""
                self._events = deque((e for e in self._events if e is not s.trip_event), maxlen=100)
                s.trip_event = None
                if s.spent >= self.budget:
                    self._trip(s, entry.point[0], f"Budget reached  ${s.spent:.2f} / ${self.budget:.2f}")
            if s is not owner and s.read_only and not s.requests and not s.failures and s.state == "active":
                del self._sessions[s.sid]

    def reason(self, sid) -> str:
        """Return the admission denial reason for a session, or an empty string."""
        with self._lock:
            s = self._sessions.get(_text(sid))
            if s:
                return s.reason
            if (len(self._sessions) >= _SESSION_LIMIT
                    and not any(item.evictable for item in self._sessions.values())):
                return _CAPACITY
            return ""

    def touch(self, sid, model, at=None, read_only=True):
        """Record non-usage liveness for a session without charging tokens."""
        with self._lock:
            now = self.clock() if at is None else at
            s = self._session(sid, model, now)
            if s is None:
                self._event(now, sid, "info", _CAPACITY)
                return
            if model:
                s.model = _text(model)
            s.last = max(s.last, now)
            if read_only and s.admitted == 0:
                s.read_only = True
            elif not read_only:
                s.read_only = False

    def admit(self, sid, model, errors=()):
        """Check tool failures before forwarding. Count even the triggering denial."""
        return self._check(sid, model, errors, intercept=True)

    @contextmanager
    def forwarding(self, sid, model, errors=()):
        """Pin the budget between admission and settlement, including disconnects."""
        sid = _text(sid)
        allowed = self._check(sid, model, errors, intercept=True, reserve=True)
        try:
            yield allowed
        finally:
            if allowed:
                with self._lock:
                    self._sessions[sid].in_flight -= 1

    def observe(self, sid, model, errors=()):
        """Check failures from read-only logs without claiming to block a call."""
        return self._check(sid, model, errors, intercept=False)

    def _check(self, sid, model, errors, intercept, *, reserve=False):
        tripped = None
        with self._lock:
            now = self.clock()
            if not intercept and errors:
                errors = [(cid, label) for cid, label in errors
                          if _mirror_key("tool", model, cid) not in self._proxy_ids]
                if not errors:
                    return True
            s = self._session(sid, model, now)
            if s is None:
                # Fail closed without allocating unbounded per-denial state.
                self._event(now, sid, "block" if intercept else "info", _CAPACITY)
                return False
            if intercept:
                s.admitted += 1
                s.read_only = False
            elif s.admitted == 0:
                s.read_only = True
            if s.state == "active":
                s.last = max(s.last, now)
                s.model = _text(model)
                for call_id, label in errors:
                    if _duplicate(s.tool_ids, call_id):
                        continue
                    key = _mirror_key("tool", model, call_id)
                    if key and intercept:
                        self._claim_proxy(key, s)
                    label = _text(label, 96) or "Tool error"
                    s.failures.append((now, label))
                    s.counts[label] += 1
                    count = s.counts[label]
                    self._event(now, s.sid, "error", f"{label} ({count}/{self.error_limit})")
                    if key and not intercept:
                        self._remember_log(key, _LogEntry(weakref.ref(s), s.epoch, self._events[0], s.failures[-1]))
                    if count >= self.error_limit:
                        reason = f"{label} repeated {count} times in {self.window}s"
                        if self._trip(s, now, reason):
                            tripped = (s.sid, reason)
                        break
            if s.state != "active" and intercept:
                s.blocked += 1
                if s.recent_charges:
                    s.blocked_saved += sum(s.recent_charges, _ZERO) / len(s.recent_charges)
                self._event(now, s.sid, "block", f"Request blocked ({s.blocked} total)")
            active = s.state == "active"
            if active and reserve:
                s.in_flight += 1
        if tripped and self._on_trip is not None:
            self._on_trip(*tripped)
        return active

    def _resolve_rates(self, model):
        if self.demo:
            if isinstance(model, str) and model != "*" and model in self._custom_rates:
                raw = self._custom_rates[model]
            else:
                raw = self._custom_rates.get("*", self._fallback)
            is_sample = False
        else:
            raw, is_sample = resolve_rates(model, self._custom_rates, self._fallback)
        rates = tuple(
            (r if isinstance(r, Decimal) else _money(r)) / 1_000_000 for r in raw
        )
        return rates, is_sample

    def record(self, sid, model, input_tokens, cached_tokens, output_tokens,
               write_tokens=0, event_id=None, *, write_1h_tokens=0,
               historical_at=None, read_only=None, response_id=None):
        """Charge a completed call. Input includes both cache reads and writes."""
        raw_counts = (input_tokens, cached_tokens, output_tokens, write_tokens, write_1h_tokens)
        if any(type(n) is not int or n < 0 for n in raw_counts):
            raise ValueError("Invalid token usage")
        plain = input_tokens - cached_tokens - write_tokens - write_1h_tokens
        if plain < 0:
            raise ValueError("Invalid token usage")
        rates, is_sample = self._resolve_rates(model)
        r_in, r_read, r_out, r_write = rates
        r_write_1h = r_in * 2
        charge = (
            plain * r_in
            + cached_tokens * r_read
            + output_tokens * r_out
            + write_tokens * r_write
            + write_1h_tokens * r_write_1h
        )
        cache_saved = (
            cached_tokens * (r_in - r_read)
            - write_tokens * (r_write - r_in)
            - write_1h_tokens * (r_write_1h - r_in)
        )
        tripped = None
        with self._lock:
            now = self.clock() if historical_at is None else historical_at
            # Local watermark IDs are per-file and never identify proxy traffic.
            # Historical preload predates this proxy, even if IDs are reused.
            key = None if historical_at is not None else _mirror_key(
                "usage", model, response_id if read_only else event_id
            )
            if key and read_only and key in self._proxy_ids:
                return
            s = self._session(sid, model, now)
            if s is None:
                self._event(now, sid, "info", _CAPACITY)
                return
            if _duplicate(s.usage_ids, event_id):
                return
            if key and not read_only:
                self._claim_proxy(key, s)
            if read_only is True and s.admitted == 0:
                s.read_only = True
            elif read_only is False:
                s.read_only = False
            if is_sample:
                s.sample_requests += 1
            s.model = _text(model)
            if now >= s.last or s.last_input == 0:
                s.last_input = input_tokens
            s.last = max(s.last, now)
            s.requests += 1
            s.input += input_tokens
            s.cached += cached_tokens
            s.cache_write += write_tokens + write_1h_tokens
            s.output += output_tokens
            s.cost += charge
            s.cache_saved += cache_saved
            s.recent_charges.append(charge)
            if historical_at is None:
                s.spent += charge
            s.usage.append((now, input_tokens + output_tokens, charge, input_tokens))
            minute = int(now // 60)
            point = self._minutes.setdefault(minute, [0, _ZERO])
            point[0] += input_tokens + output_tokens
            point[1] += charge
            if len(self._minutes) > 60:
                del self._minutes[min(self._minutes)]
            self._event(now, s.sid, "usage",
                        f"{input_tokens:,} in / {output_tokens:,} out  +${charge:.4f}")
            if key and read_only:
                self._remember_log(key, _LogEntry(weakref.ref(s), s.epoch, self._events[0],
                                                   s.usage[-1], raw_counts, cache_saved, is_sample))
            if historical_at is None and s.spent >= self.budget:
                reason = f"Budget reached  ${s.spent:.2f} / ${self.budget:.2f}"
                if self._trip(s, now, reason):
                    tripped = (s.sid, reason)
        if tripped and self._on_trip is not None:
            self._on_trip(*tripped)

    def unmetered(self, sid, message):
        """Mark a forwarded call with no reliable usage, even after events roll off."""
        with self._lock:
            now = self.clock()
            s = self._session(sid, "unknown", now)
            if s is None:
                self._event(now, sid, "info", _CAPACITY)
                return
            s.unmetered += 1
            self._event(now, sid, "info", message)

    def notice(self, sid, message):
        """Publish a caller-supplied diagnostic. Callers must omit sensitive data."""
        with self._lock:
            self._event(self.clock(), sid, "info", message)

    def quota(self, label, remaining_pct, reset_at, *, observed_at=None):
        remaining, reset = float(remaining_pct), float(reset_at)
        if not math.isfinite(remaining) or not math.isfinite(reset):
            return
        clamped = max(0.0, min(100.0, remaining))
        label = _text(label)
        with self._lock:
            now_clock = self.clock()
            stamp = now_clock if observed_at is None else observed_at
            if label == "Codex 7d":
                self.week.add(stamp, clamped, reset)
            if stamp < self._quota_times.get(label, float("-inf")):
                return
            if label not in self._quotas and len(self._quotas) >= _QUOTA_LIMIT:
                expired = [k for k, q in self._quotas.items() if q["reset_at"] <= now_clock]
                for k in expired:
                    del self._quotas[k]
                    self._quota_times.pop(k, None)
                if len(self._quotas) >= _QUOTA_LIMIT:
                    oldest = min(self._quotas, key=lambda k: self._quota_times.get(k, float("-inf")))
                    del self._quotas[oldest]
                    self._quota_times.pop(oldest, None)
            self._quota_times[label] = stamp
            self._quotas[label] = dict(label=label, remaining=clamped, reset_at=reset)

    def action(self, sid, action):
        with self._lock:
            s = self._sessions.get(_text(sid))
            if not s:
                return False
            if action == "pause" and s.state == "active":
                s.state = "paused"
                s.reason = "Paused by operator"
                message = s.reason
            elif action == "resume" and s.state in ("paused", "tripped"):
                s.state = "active"
                s.reason = ""
                s.epoch += 1
                s.spent = _ZERO
                s.failures.clear()
                s.counts.clear()
                message = ("Alert acknowledged" if s.read_only else
                           f"Resumed with a fresh ${self.budget:.2f} budget")
            else:
                return False
            self._event(self.clock(), s.sid, "info", message)
            return True

    def snapshot(self):
        with self._lock:
            now = self.clock()
            sessions = []
            total = [_ZERO] * 60
            token_series = [0] * 60
            total_cache_saved = _ZERO
            total_blocked_saved = _ZERO
            for s in self._sessions.values():
                s.expire(now, self.window)
                history = [_ZERO] * 60
                tpm = 0
                for timestamp, tokens, cost, _ in s.usage:
                    # Ignore expired samples stranded behind a newer one if
                    # the system clock moved backwards during collection.
                    index = 59 - max(0, int(now - timestamp))
                    if index < 0:
                        continue
                    history[index] += cost
                    total[index] += cost
                    token_series[index] += tokens
                    tpm += tokens
                status = s.state
                if status == "active" and now - s.last >= 60:
                    status = "idle"
                total_cache_saved += s.cache_saved
                total_blocked_saved += s.blocked_saved
                ctx_pct = (
                    min(100.0, round(100.0 * s.last_input / context_window(s.model), 1))
                    if s.last_input else 0.0
                )
                sessions.append(dict(
                    id=s.sid, model=s.model, status=status, input=s.input, cached=s.cached,
                    cache_write=s.cache_write, output=s.output, cost=float(s.cost),
                    spent=float(s.spent), cache_saved=float(s.cache_saved),
                    blocked_saved=float(s.blocked_saved), requests=s.requests,
                    read_only=s.read_only, ctx_pct=ctx_pct,
                    rpm=float(sum(history)), tpm=tpm, errors=max(s.counts.values(), default=0),
                    reason=s.reason, reason_zh=zh_message(s.reason), blocked=s.blocked, last=s.last,
                    history=list(map(float, history)),
                    sample_rate=bool(s.sample_requests), unmetered=s.unmetered,
                ))
            quotas = [q.copy() for q in self._quotas.values() if q["reset_at"] > now]
            minute = int(now // 60)
            points = [self._minutes.get(i, (0, 0)) for i in range(minute-59, minute+1)]
            return dict(now=now, demo=self.demo, budget=float(self.budget),
                        second_tokens=token_series, minute_tokens=[p[0] for p in points],
                        minute_cost=[float(p[1]) for p in points],
                        cache_saved=float(total_cache_saved),
                        blocked_saved=float(total_blocked_saved),
                        error_limit=self.error_limit, window=self.window,
                        sessions=sessions, quotas=quotas, events=[e.copy() for e in self._events],
                        history=list(map(float, total)))
