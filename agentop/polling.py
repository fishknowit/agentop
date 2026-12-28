"""Independent, throttled account readers. One instance per provider, shared by all clients."""
import subprocess
import threading
import time


class QuotaWorker:
    def __init__(self, provider):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.checked = None
        self.busy = False
        self.next_manual = 0
        self.stopped = False
        self._proc = None
        self.worker = threading.Thread(target=self._run, name=provider + "-quota", daemon=True)

    def start(self):
        self.worker.start()

    def _set_proc(self, proc):
        kill = False
        with self.lock:
            if proc is None:
                self._proc = None
            elif self.stopped:
                self._proc = None
                kill = True
            else:
                self._proc = proc
        if kill and proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def close(self):
        with self.lock:
            self.stopped = True
            proc = self._proc
            self._proc = None
            self.wake.set()
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
        if self.worker.is_alive():
            self.worker.join(timeout=1)

    def refresh(self):
        with self.lock:
            if not self.busy and time.monotonic() >= self.next_manual:
                self.wake.set()

    def _run(self):
        while True:
            with self.lock:
                if self.stopped:
                    return
                self.busy = True
                self.wake.clear()
            try:
                result = self._fetch()
            except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
                result = None
            with self.lock:
                if self.stopped:
                    self.busy = False
                    return
                self.checked = time.time()
                self._store(result)
                self.next_manual = time.monotonic() + 10
                self.busy = False
            self.wake.wait(300)
