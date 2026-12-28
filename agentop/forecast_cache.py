"""Opt-in, profile-scoped persistence of Codex weekly percentage samples."""

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .forecast import DAY, WEEK, WeeklyHistory
from .fs_safe import is_link_info, open_regular


_LIMIT = 128 * 1024


def _check_path(path, *, folder=False):
    info = path.lstat()
    regular = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)
    if not regular or is_link_info(info) or (not folder and info.st_nlink != 1):
        raise OSError("Unsafe forecast cache path")
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise OSError("Expected a private forecast cache")


@contextmanager
def _exclusive(path):
    """Keep the lock inode stable across atomic replacements and process exits."""
    directory = path.parent
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if is_link_info(directory.parent.lstat()):
        raise OSError("Unsafe configuration directory")
    directory.mkdir(mode=0o700, exist_ok=True)
    _check_path(directory, folder=True)
    lock = path.with_suffix(".lock")
    try:
        lock.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass
    _check_path(lock)
    with lock.open("r+b") as handle:
        # A stale lock file is harmless. Closing the descriptor releases the lock.
        for retry in range(10):
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if retry == 9:
                    raise
                time.sleep(0.01)
        yield


def _read(path):
    try:
        _check_path(path)
        stream = open_regular(path, max_bytes=_LIMIT)
    except FileNotFoundError:
        return []
    if stream is None:
        return []
    with stream:
        try:
            rows = json.loads(stream.read(_LIMIT + 1))
        except (ValueError, RecursionError):
            return []
    return rows if isinstance(rows, list) and len(rows) <= 1441 else []


def _save(path, rows):
    staged = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with staged:
            staged.write(json.dumps(rows, separators=(",", ":"), allow_nan=False).encode())
        os.replace(staged.name, path)
    finally:
        Path(staged.name).unlink(missing_ok=True)


def _valid(row):
    if not isinstance(row, (tuple, list)) or len(row) != 3:
        return False
    at, left, reset = row
    return (all(type(v) in (float, int) for v in row)
            and 0 <= left <= 100 and 0 < at < reset < 253402300800
            and reset - WEEK - 300 <= at)


class CachedWeek(WeeklyHistory):
    """One local alias per account/workspace. Load only after a live quota read."""

    def __init__(self, base, profile):
        super().__init__()
        if not isinstance(profile, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", profile):
            raise ValueError("--forecast-history expects a local profile name (1-48 letters, digits, _ or -)")
        key = hashlib.blake2s(profile.encode(), digest_size=16).hexdigest()
        self.path = Path(base) / "forecast" / (key + ".json")
        self.status = "pending"

    def add(self, at, left, reset):
        if not _valid((at, left, reset)):
            return
        super().add(at, left, reset)
        with self.lock:
            try:
                with _exclusive(self.path):
                    rows = [tuple(row) for row in _read(self.path) if _valid(row)]
                    # Preserve newer samples when a concurrent writer finished first.
                    rows.extend(self.samples.values())
                    rows.append((at, left, reset))
                    latest = max(t for t, _, r in rows if abs(r - reset) <= 3 and t <= at + 5)
                    merged = {}
                    for row in sorted(rows):
                        t, _, r = row
                        if latest - DAY <= t <= latest and abs(r - reset) <= 3:
                            merged.setdefault(int(t // 60), row)
                    self.samples = merged
                    _save(self.path, list(merged.values()))
                self.status = "saved"
            except (OSError, ValueError, ImportError):
                # Disk access is optional and must never suppress a live forecast.
                self.status = "memory"
