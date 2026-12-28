"""Subscription readers with provider preferences and optional forecast history."""
import json
import os
import tempfile
import threading
from pathlib import Path

from .agy_quota import AgySync
from .codex_quota import QuotaSync
from .discovery import PROVIDERS, discover_clients
from .forecast import WeeklyHistory
from .forecast_cache import CachedWeek
from .fs_safe import open_regular


def _default_path():
    root = os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME")
    if not root or not os.path.isabs(root):
        root = Path.home() / ("AppData/Roaming" if os.name == "nt" else ".config")
    return Path(root) / "agentop" / "sources.json"


def _validated(names):
    if not isinstance(names, (list, tuple, set)) or not all(item in PROVIDERS for item in names):
        raise ValueError("Invalid source selection")
    return [provider for provider in PROVIDERS if provider in names]


def _read(path):
    try:
        stream = open_regular(path, max_bytes=4096)
        if stream is None:
            return [], list(PROVIDERS)
        with stream:
            data = stream.read(4097)
        if len(data) <= 4096:
            obj = json.loads(data)
            if isinstance(obj, dict) and set(obj) in ({"enabled"}, {"enabled", "disabled"}):
                enabled = _validated(obj["enabled"])
                disabled = _validated(obj.get("disabled", []))
                if not set(enabled).intersection(disabled):
                    return enabled, disabled
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        pass
    # Malformed preferences must never cause automatic activation.
    return [], list(PROVIDERS)


def _write(path, manual, disabled=()):
    choices = {"enabled": manual}
    if disabled:
        choices["disabled"] = disabled
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Replace atomically, on the same filesystem, after closing the file on Windows.
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write((json.dumps(choices) + "\n").encode())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


class Sources:
    """Keep the saved choices, worker lifetimes and published snapshots consistent."""

    def __init__(self, path=None, *, persist=True, week=None,
                 codex_binary="auto", agy_binary="auto", initial=None, discover=False,
                 forecast_history=None):
        self.path = None
        self.temporary = initial is not None or not persist
        self._detected = {}
        self._discover = discover and initial is None
        self._manual, self._disabled = [], []
        if forecast_history is not None:
            # Log entries are not tied to an account. Persist official samples only.
            base = _default_path() if path is None else Path(path)
            week = CachedWeek(base.parent, forecast_history)
        if initial is not None:
            self._active = _validated(initial)
        else:
            if persist:
                self.path = _default_path() if path is None else Path(path)
            saved = _read(self.path) if self.path is not None else None
            self._manual, self._disabled = saved or ([], [])
            if self._discover:
                # Detect new installs on each launch. Never revive a removed reader.
                candidates = [key for key in PROVIDERS if key not in self._disabled]
                if candidates:
                    self._detected = discover_clients(candidates)
                if saved is None and self.path is not None:
                    try:
                        _write(self.path, [])
                    except OSError:
                        self.path = None
                        self.temporary = True
            self._active = _validated(set(self._manual).union(self._detected) - set(self._disabled))
        self._week = week
        self._codex_binary = codex_binary
        self._agy_binary = agy_binary
        self._lock = threading.Lock()
        self._workers = {}
        self._running = False

    @property
    def discovery_enabled(self):
        return self._discover

    @property
    def enabled(self):
        with self._lock:
            return self._active.copy()

    def _binary(self, provider):
        configured = self._codex_binary if provider == "codex" else self._agy_binary
        if configured != "auto" or (not self._discover and provider not in self._detected):
            return configured
        # A missing CLI should report unavailable, never fall back to a
        # different PATH search that could accidentally execute a local file.
        return self._detected.get(provider)

    def scan(self):
        """Refresh installation hints. Never change which services are enabled."""
        detected = discover_clients()
        with self._lock:
            self._detected = detected
            # Each worker reads its configured path under its own lock before polling.
            updates = [(worker, self._binary(provider))
                       for provider, worker in self._workers.items()]
            result = _validated(list(self._detected))
        for worker, binary in updates:
            with worker.lock:
                worker.binary = binary
        return result

    def _start_worker(self, provider):
        if provider == "codex":
            week = self._week if self._week is not None else WeeklyHistory()
            worker = QuotaSync(self._binary(provider), week=week)
        elif provider == "antigravity":
            worker = AgySync(self._binary(provider))
        else:
            return  # Claude Code pushes updates from its status line.
        worker.start()
        self._workers[provider] = worker

    def start(self):
        with self._lock:
            if self._running:
                return
            try:
                for provider in self._active:
                    self._start_worker(provider)
            except Exception:
                self._stop_workers()
                raise
            self._running = True

    def _stop_workers(self):
        for worker in self._workers.values():
            worker.close()
        self._workers.clear()
        self._running = False

    def close(self):
        with self._lock:
            self._stop_workers()

    def set_enabled(self, provider, enabled):
        if provider not in PROVIDERS or type(enabled) is not bool:
            raise ValueError("Invalid provider or enabled flag")
        with self._lock:
            if (provider in self._active) == enabled:
                return True
            selected = set(self._active)
            if enabled:
                selected.add(provider)
            else:
                selected.remove(provider)
            active = _validated(selected)
            manual = _validated((set(self._manual) - {provider}) | ({provider} if enabled else set()))
            disabled = _validated((set(self._disabled) - {provider}) | (set() if enabled else {provider}))
            if enabled and self._discover and provider not in self._detected:
                self._detected.update(discover_clients([provider]))
            if self.path is not None:
                _write(self.path, manual, disabled)
            if self._running and enabled:
                try:
                    self._start_worker(provider)
                except Exception:
                    if self.path is not None:
                        _write(self.path, self._manual, self._disabled)
                    raise
            elif provider in self._workers:
                self._workers.pop(provider).close()
            self._manual, self._disabled = manual, disabled
            self._active = active
            return True

    def refresh(self):
        with self._lock:
            for worker in self._workers.values():
                worker.refresh()

    def apply(self, state):
        """Overlay enabled readers on a fresh engine snapshot, preserving log quotas."""
        with self._lock:
            state["enabled"] = self._active.copy()
            state["detected"] = _validated(list(self._detected))
            state["temporary"] = self.temporary
            state.setdefault("quotas", [])
            for worker in self._workers.values():
                worker.apply(state)
