"""A deterministic workload. It exercises the same accounting and gate as live traffic."""

import threading
import time

from .engine import Engine


_BUILD = "api-build"
_MODEL = "gpt-6.3-astra"
_BACKGROUND = (
    ("web-ui", "claude-opus-5-6", 5, 1, (8400, 6200, 1160)),
    ("db-review", "claude-sonnet-5-6", 7, 3, (4400, 2800, 420)),
    ("docs", "gemini-4-neon", 11, 5, (3100, 850, 370)),
)


class Demo:
    """Drive synthetic calls on demand, including while the web UI is used alone."""

    def __init__(self, clock=time.monotonic, epoch=None):
        self.lock = threading.RLock()
        self.clock = clock
        self.epoch = epoch
        self.replay()

    def replay(self):
        with self.lock:
            self.started = None
            self.base = int(time.time()) if self.epoch is None else self.epoch
            self.second = -61
            self.engine = Engine(demo=True, clock=lambda: self.base + self.second)
            self._tick(0)
            return True

    def _tick(self, target):
        # Bound catch-up after a laptop has been asleep.
        if self.second >= 20:
            self.second = max(self.second, target - 60)
        while self.second < target:
            self.second += 1
            t = self.second
            if t == -60:
                self.engine.quota("5h", 64, self.base + 8236)
                self.engine.quota("Weekly", 38, self.base + 192384)
            if t in (-60, -43, -27, -14, -5) or 0 <= t <= 15:
                # Five warm-up calls at $0.08 and 16 calls at $0.10 reach $2 exactly.
                errors = [(str(t), "TS2322")] if t in (2, 6, 10, 14) else []
                if self.engine.admit(_BUILD, _MODEL, errors):
                    cents = 8 if t < 0 else 10
                    self.engine.record(_BUILD, _MODEL, 3600*cents, 2000*cents, 550*cents)
                    if t in (1, 5, 9, 13):
                        self.engine.notice(_BUILD, "tsc --noEmit / TS2322 type mismatch")
            for name, model, period, offset, counts in _BACKGROUND:
                if t % period == offset and self.engine.admit(name, model):
                    scale = 1 + (t // period) % 3
                    self.engine.record(name, model, *(n * scale for n in counts))
            if t in (16, 18, 20) and self.engine.admit(_BUILD, _MODEL):
                self.engine.record(_BUILD, _MODEL, 36000, 20000, 5500)
            if t == 20 and target > 80:
                self.second = target - 60

    def _sync(self):
        now = self.clock()
        if self.started is None:
            self.started = now
        self._tick(int(now - self.started))

    def snapshot(self):
        with self.lock:
            self._sync()
            return dict(self.engine.snapshot(), mode="demo", proxy_url="")

    def action(self, sid, action):
        with self.lock:
            self._sync()
            return self.engine.action(sid, action)


def frame(seconds):
    """Reproducible state for recordings and tests, without a running HTTP server."""
    demo = Demo(clock=lambda: seconds, epoch=1780323060)
    demo.started = 0
    return demo.snapshot()
