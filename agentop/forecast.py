"""Use observed percentage points for runway. Daily token counts have different units."""

import math
import threading
from datetime import date, datetime, timedelta

DAY = 86400
WEEK = 7 * DAY


def parse_daily(result):
    """Keep only dated activity counts, never account IDs or thread metadata."""
    rows = result.get("dailyUsageBuckets") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return None
    days = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            day = date.fromisoformat(row.get("startDate"))
        except (ValueError, TypeError):
            continue
        tokens = row.get("tokens")
        if type(tokens) is int and 0 <= tokens < 2**53:
            days[day] = days.get(day, 0) + tokens
    return days or None


def activity(days, now):
    if not days:
        return None
    today = datetime.fromtimestamp(now).date()
    dates = [today - timedelta(days=i) for i in range(7, 0, -1)]
    values = [days[d] for d in dates if d in days]
    return dict(days=[dict(date=d.isoformat(), tokens=days.get(d)) for d in dates],
                reported=len(values), available=len(days), latest=max(days).isoformat(),
                mean=sum(values) / len(values) if values else None)


class WeeklyHistory:
    """Store up to two days of minute samples. Older or different reset cycles never mix."""

    def __init__(self):
        self.samples = {}
        self.lock = threading.Lock()

    def add(self, at, left, reset):
        if not (math.isfinite(at) and math.isfinite(left) and math.isfinite(reset)):
            return
        if not reset - WEEK - 300 <= at < reset:
            return
        left = max(0.0, min(100.0, float(left)))
        minute = int(at // 60)
        with self.lock:
            if minute not in self.samples or self.samples[minute][0] > at:
                self.samples[minute] = (at, left, reset)
            if len(self.samples) > 2880:
                del self.samples[min(self.samples)]

    def project(self, window, checked, now):
        reset, raw_left = window["reset_at"], window["remaining"]
        if not (checked and math.isfinite(checked) and math.isfinite(now)
                and math.isfinite(reset) and math.isfinite(raw_left)):
            return None
        if not (reset - WEEK - 300 <= checked <= now + 5 and checked < reset and now < reset) or now - checked > 600:
            return None
        left = max(0.0, min(100.0, float(raw_left)))
        # A given Codex window can have a one-second reset timestamp jitter.
        with self.lock:
            baseline = min((point for point in self.samples.values()
                            if checked - DAY <= point[0] <= checked
                            and abs(point[2] - reset) <= 3), default=(checked, left, reset))
        start, previous, _ = baseline
        span = checked - start
        delta = previous - left
        seconds = reset - now
        midnight = datetime.combine(datetime.fromtimestamp(now).date() + timedelta(days=1),
                                    datetime.min.time()).timestamp()
        per_day = left * DAY / seconds
        result = dict(remaining=left, reset_at=reset, checked=checked, start=start,
                      span=span, change=delta, daily_cap=min(left, per_day),
                      daily_buffered=max(0, left-10) * min(1, DAY / seconds),
                      today_cap=left * min(seconds, max(0, midnight-now)) / seconds,
                      pace=None, eta=None, cut=None, at_reset=None, early=False,
                      status="learning", sensitivity=False)
        if left <= 0:
            result.update(status="empty", eta=max(now, checked), at_reset=0)
        elif span >= 3600 and delta >= 1:
            rate = delta / span
            eta = max(now, checked + left / rate)
            early = eta < reset
            # Treat one point of reporting granularity as a sensitivity check, not a CI.
            threshold = left * span / (reset - checked)
            uncertain = delta - 1 <= threshold <= delta + 1
            result.update(status="short" if early else "ok", pace=rate * DAY,
                          eta=eta if early else None, early=early, sensitivity=uncertain,
                          cut=max(0, 100 * (1 - left / ((reset - checked) * rate))),
                          at_reset=max(0, left - rate * (reset - checked)))
        return result
