"""Opt-in Claude Code statusLine installation. No settings are read on import."""
import hashlib
import json
import os
import shlex
import stat
import sys
import tempfile
from pathlib import Path

from .fs_safe import is_link_info, open_regular


# -I excludes PYTHONPATH and the project where Claude happens to be running.
# The import root is either this distribution's directory or the zipapp itself.
_BOOT = ("import sys;sys.path.insert(0,sys.argv.pop(1));"
         "from agentop.__main__ import main;main() # agentop-status-v1-")
_MAX_SETTINGS_BYTES = 1024 * 1024


def _quote(path):
    if not path.is_absolute():
        raise ValueError("An absolute Python and agentop installation path is required")
    text = path.as_posix()
    if not text.isprintable() or any(c in text for c in "\r\n\x00"):
        raise ValueError("Unsupported characters in the installation path")
    if os.name == "nt":
        # Claude Code can use Git Bash, PowerShell or cmd on Windows.
        if any(c in text for c in '"$`%!\r\n\x00'):
            raise ValueError("Unsupported shell characters in the installation path")
        return f'"{text}"'
    return shlex.quote(text)


def _command(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Claude Code requires a fixed panel port between 1 and 65535")
    python = _quote(Path(sys.executable))
    root = _quote(Path(__file__).parent.parent)
    prefix = f'{python} -I -B -c "{_BOOT}'
    suffix = f'" {root} --claude-status --port {port}'
    # A checksum detects manual edits, including a changed port, on removal.
    check = hashlib.sha256((prefix + suffix).encode()).hexdigest()[:20]
    return {"type": "command", "command": prefix + check + suffix}


def _managed(entry):
    if not isinstance(entry, dict) or set(entry) != {"type", "command"}:
        return False
    cmd = entry["command"]
    if entry["type"] != "command" or not isinstance(cmd, str):
        return False
    before, marker, after = cmd.partition(_BOOT)
    if not marker or not after[20:].startswith('" '):
        return False
    original = before + marker + after[20:]
    return hashlib.sha256(original.encode()).hexdigest()[:20] == after[:20]


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys in Claude settings")
    return result


def _invalid(_):
    raise ValueError("Invalid JSON number in Claude settings")


def _read(path):
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return None
        if is_link_info(info):
            raise ValueError("Refusing to edit a symlink or junction in the Claude settings path")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a regular Claude settings file without hard links")
    if info.st_size > _MAX_SETTINGS_BYTES:
        raise ValueError("Claude settings file exceeds 1 MiB limit")
    stream = open_regular(path, max_bytes=_MAX_SETTINGS_BYTES)
    if stream is None:
        raise ValueError("Expected a regular Claude settings file within 1 MiB")
    with stream:
        finfo = os.fstat(stream.fileno())
        if finfo.st_nlink != 1:
            raise ValueError("Expected a regular Claude settings file without hard links")
        data = stream.read(_MAX_SETTINGS_BYTES + 1)
    if len(data) > _MAX_SETTINGS_BYTES:
        raise ValueError("Claude settings file exceeds 1 MiB limit")
    return data


def _replace(path, before, content):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".agentop-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if _read(path) != before:
            raise ValueError("Claude settings changed during the update. Please retry.")
        if before is None:
            # Windows rename refuses an existing destination, POSIX rename replaces it.
            if os.name == "nt":
                os.rename(name, path)
            else:
                os.link(name, path)
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def configure(port, *, remove=False, lang="zh", path=None):
    """Edit the user settings only when explicitly invoked by the CLI."""
    def say(zh, en):
        print(zh if lang == "zh" else en)

    if path is None:
        folder = os.environ.get("CLAUDE_CONFIG_DIR")
        path = (Path(folder).expanduser() if folder else Path.home() / ".claude") / "settings.json"
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Claude settings must use an absolute path")
    before = _read(path)
    raw = before.decode("utf-8-sig") if before is not None else "{}\n"
    try:
        data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid)
    except RecursionError as exc:
        raise ValueError("Claude settings nested too deeply") from exc
    if not isinstance(data, dict):
        raise ValueError("Claude settings must be a JSON object")
    if "statusLine" in data and not _managed(data["statusLine"]):
        raise ValueError("Existing custom statusLine left unchanged. See README for manual configuration.")
    if remove:
        if "statusLine" not in data:
            say("未安装 agentop 状态栏，无需改动。", "No agentop status line to remove.")
            return
        del data["statusLine"]
    else:
        entry = _command(port)
        if "statusLine" in data:
            if data["statusLine"] != entry:
                raise ValueError("Remove the existing agentop status line before changing its port or path")
            say("agentop 状态栏已安装。", "The agentop status line is already installed.")
            return
        data["statusLine"] = entry
    encoding = "utf-8-sig" if before and before.startswith(b"\xef\xbb\xbf") else "utf-8"
    updated = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    _replace(path, before, updated.encode(encoding))
    if remove:
        say("已移除 agentop 状态栏。", "Removed the agentop status line.")
    else:
        say(f"已配置 Claude Code 状态栏，面板端口为 {port}。请重新打开 Claude Code。",
            f"Configured Claude Code status line for port {port}. Restart Claude Code.")
