"""Find local CLI installations without running them or opening account files."""
import os
import stat
import sys
from pathlib import Path


_COMMANDS = {"claude": "claude", "antigravity": "agy", "codex": "codex"}
_OVERRIDES = {provider: f"AGENTOP_{command.upper()}_BIN"
              for provider, command in _COMMANDS.items()}
PROVIDERS = tuple(_COMMANDS)


def _npm_dirs(provider, prefix, arch):
    """Fixed native package layouts under a global npm prefix, never project modules."""
    if not prefix.is_absolute():
        return
    modules = prefix / "node_modules"
    if provider == "codex":
        package = modules / "@openai/codex"
        target = "aarch64" if arch == "arm64" else "x86_64"
        vendor = Path("vendor") / f"{target}-pc-windows-msvc"
        for leaf in ("bin", "codex"):
            for root in (package / "node_modules", modules):
                yield root / f"@openai/codex-win32-{arch}" / vendor / leaf
            yield package / vendor / leaf
    if provider == "claude":
        package = modules / "@anthropic-ai/claude-code"
        for root in (package / "node_modules", modules):
            yield root / f"@anthropic-ai/claude-code-win32-{arch}"
        yield package / "bin"


def _locations(provider):
    """Absolute PATH entries and known client installation directories only."""
    for entry in os.get_exec_path():
        if entry:
            yield Path(entry.strip('"'))
    home = Path.home()
    yield home / ".local/bin"
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        yield local / "Microsoft/WinGet/Links"
        yield home / "scoop/shims"
        yield local / "Volta/bin"
        yield local / "pnpm"
        if provider == "antigravity":
            yield local / "agy/bin"
        if provider == "codex":
            yield local / "Microsoft/WindowsApps"
            yield local / "Programs/Codex/resources"
        if provider in ("codex", "claude"):
            cpu = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE")
            arch = "arm64" if cpu and cpu.upper() == "ARM64" else "x64"
            roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
            yield from _npm_dirs(provider, roaming / "npm", arch)
            yield from _npm_dirs(provider, local / "Programs/nodejs", arch)
            yield from _npm_dirs(provider, home / ".npm-global", arch)
            if os.environ.get("ProgramFiles"):
                yield from _npm_dirs(provider, Path(os.environ["ProgramFiles"]) / "nodejs", arch)
    else:
        for folder in (".npm-global/bin", ".volta/bin", ".bun/bin",
                       ".local/share/pnpm", ".nix-profile/bin"):
            yield home / folder
        if provider == "codex":
            yield home / ".cargo/bin"
        yield Path("/usr/local/bin")
        yield Path("/usr/bin")
        if sys.platform == "darwin":
            yield Path("/opt/homebrew/bin")
            yield home / "Library/pnpm"
            if provider == "codex":
                yield Path("/Applications/Codex.app/Contents/Resources")
                yield home / "Applications/Codex.app/Contents/Resources"


def _candidate(candidate, cwd, skip_tree):
    # Avoid implicit current-directory search, script wrappers on Windows,
    # network shares, and redirects back into the invoking working directory.
    if not candidate.is_absolute() or str(candidate).startswith(("\\\\", "//")):
        return None
    if os.name == "nt" and candidate.suffix.lower() != ".exe":
        return None
    try:
        base = candidate.parent.resolve()
        if base == cwd or (skip_tree and cwd in base.parents):
            return None
        executable = candidate.resolve(strict=True)
        if executable.parent == cwd or str(executable).startswith(("\\\\", "//")):
            return None
        if skip_tree and cwd in executable.parents:
            return None
        if os.name == "nt" and executable.suffix.lower() != ".exe":
            return None
        info = executable.stat()
        if not stat.S_ISREG(info.st_mode) or not os.access(executable, os.X_OK):
            return None
        if os.name != "nt":
            if info.st_mode & stat.S_IWOTH or executable.parent.stat().st_mode & stat.S_IWOTH:
                return None
        return str(executable)
    except (OSError, ValueError, RuntimeError):
        return None


def discover_clients(providers=PROVIDERS):
    """Return local paths for internal use only, in the UI's canonical order."""
    found = {}
    cwd = Path.cwd().resolve()
    skip_tree = cwd != Path.home().resolve() and cwd != cwd.parent
    for provider, command in _COMMANDS.items():
        if provider not in providers:
            continue
        override = os.environ.get(_OVERRIDES[provider])
        if override is not None:
            # An invalid override must not silently launch another installation.
            candidates = (Path(override),)
        else:
            name = command + ".exe" if os.name == "nt" else command
            candidates = (directory / name for directory in _locations(provider))
        for candidate in candidates:
            binary = _candidate(candidate, cwd, skip_tree)
            if binary:
                found[provider] = binary
                break
    return found
