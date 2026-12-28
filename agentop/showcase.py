"""Reproducible, offline subscription dashboard for previews and screenshots."""
import threading
import time
from datetime import datetime, timedelta

from .engine import Engine
from .forecast import activity


_PROJECTS = (
    ("api-gateway", "gpt-6.3-astra"),
    ("web-dashboard", "gpt-6.3-astra"),
    ("search-index", "gpt-6.2-sol"),
    ("test-runner", "gpt-6.2-sol"),
    ("docs-site", "gpt-6-luna"),
    ("db-migration", "gpt-6.3-astra"),
)

# Thousands of tokens per minute. Ten uneven calls make up each minute.
_VOLUME = (
    21, 25, 19, 28, 38, 34, 48, 68, 51, 46,
    49, 37, 26, 31, 24, 29, 42, 59, 52, 65,
    83, 91, 74, 78, 57, 48, 54, 38, 27, 24,
    34, 29, 46, 58, 50, 57, 79, 106, 92, 81,
    88, 63, 54, 62, 44, 35, 40, 31, 45, 59,
    53, 65, 72, 94, 86, 73, 56, 61, 69, 76,
)
_WEIGHTS = (14, 5, 6, 13, 9, 17, 7, 9, 8, 12)


class Showcase:
    """Run a one-hour simulated afternoon, looping without any external input."""

    def __init__(self, clock=time.monotonic, epoch=None):
        self.lock = threading.Lock()
        self.clock = clock
        self.start = clock()
        # A local afternoon keeps the full history inside the sample day even
        # when a reader opens the demo just after midnight.
        self.base = (datetime.now().replace(hour=14, minute=28, second=54, microsecond=0).timestamp()
                     if epoch is None else epoch)
        today = datetime.fromtimestamp(self.base).date()
        self.since = datetime.combine(today, datetime.min.time()).timestamp()
        self.days = {today - timedelta(days=7-i): value * 1000 for i, value in enumerate(
            (4360, 7580, 5640, 10920, 8340, 13760, 9680))}
        self.cycle = None

    def _sync(self):
        cycle, offset = divmod(int(self.clock() - self.start), 3600)
        self.now = self.base + offset
        if self.cycle != cycle:
            self.cycle = cycle
            self.engine = Engine(clock=lambda: self.now)
            self.next_call = 0
        first = self.base - 3594
        while first + 6 * self.next_call <= self.now:
            i = self.next_call
            minute, slot = divmod(i, 10)
            total = _VOLUME[minute % 60] * _WEIGHTS[slot] * 10
            sid, model = _PROJECTS[i % (6 if minute < 49 else 4)]
            output = total * (4 + i % 7) // 100
            inputs = total - output
            cached = inputs * (70 + i % 25) // 100
            self.engine.record(sid, model, inputs, cached, output, historical_at=first + i * 6)
            self.next_call += 1

    def snapshot(self):
        with self.lock:
            self._sync()
            state = self.engine.snapshot()
            state["sessions"].sort(key=lambda s: -s["last"])
            checked = self.base + (self.now - self.base) // 300 * 300

            def window(left, hours, minutes):
                return dict(remaining=left, reset_at=self.base + hours * 3600 + minutes * 60)

            def group(name, weekly, short):
                return dict(name=name, windows={"weekly": weekly, "5h": short})

            weekly = dict(label="Codex 7d", minutes=10080, **window(68, 113, 24))
            short = dict(label="Codex 5h", minutes=300, **window(91, 3, 18))
            self.engine.week.add(self.base - 20 * 3600, 83, weekly["reset_at"])
            state.update(
                mode="watch", showcase=True, subscriptions=False,
                enabled=["claude", "antigravity", "codex"], since=self.since, proxy_url="",
                quotas=[short, weekly],
                quota_sync=dict(source="codex", checked=checked, busy=False, ready=False, weekly_only=False),
                forecast=self.engine.week.project(weekly, checked, self.now),
                account_usage=activity(self.days, self.now),
                claude=dict(checked=checked, windows=dict(
                    seven_day=window(82, 129, 36), five_hour=window(64, 2, 42))),
                antigravity=dict(checked=checked, busy=False, ready=False, failed=False, groups=[
                    group("Gemini Models", window(46, 57, 12), window(78, 4, 8)),
                    group("Claude and GPT models", window(73, 96, 25), window(89, 2, 16)),
                ]),
            )
            return state

    def action(self, sid, action):
        return False

    def replay(self):
        return False

    def refresh_quotas(self):
        # TUI refresh never opens an external client in this mode.
        pass
