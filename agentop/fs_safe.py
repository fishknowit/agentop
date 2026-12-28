"""Safe regular-file helpers resisting symlinks, junctions, and special files."""

import errno
import os
import stat
from pathlib import Path

_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def is_link_info(info) -> bool:
    """Return True if an lstat/stat result represents a symlink or Windows reparse point."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def is_link(path: Path) -> bool:
    """Return True if path is a symlink or Windows junction/reparse point."""
    try:
        info = Path(path).lstat()
    except FileNotFoundError:
        return False
    return is_link_info(info)


def open_regular(path: Path, *, max_bytes=None):
    """Safely open a regular non-link file in binary read mode, or return None."""
    target = Path(path)
    info = target.lstat()
    if is_link_info(info) or not stat.S_ISREG(info.st_mode):
        return None
    if max_bytes is not None and getattr(info, "st_size", 0) > max_bytes:
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None
        raise
    try:
        finfo = os.fstat(fd)
        if not stat.S_ISREG(finfo.st_mode):
            os.close(fd)
            return None
        l_ino = getattr(info, "st_ino", 0)
        f_ino = getattr(finfo, "st_ino", 0)
        if l_ino and f_ino and (getattr(info, "st_dev", 0), l_ino) != (finfo.st_dev, f_ino):
            os.close(fd)
            return None
        if max_bytes is not None and finfo.st_size > max_bytes:
            os.close(fd)
            return None
    except Exception:
        os.close(fd)
        raise
    try:
        return os.fdopen(fd, "rb")
    except Exception:
        os.close(fd)
        raise
