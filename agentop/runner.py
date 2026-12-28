"""One-command wrapper that runs any coding agent behind agentop's circuit breaker."""

import argparse
import errno
import inspect
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import webbrowser
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit

from .engine import Engine
from .i18n import zh_message
from .locale_detect import default_lang
from .server import Gateway, LocalServer, Monitor, Panel, _SID, validate_base, validate_origin

_SID_RE = re.compile(_SID)
_EXEC_SUFFIXES = {".exe", ".cmd", ".bat", ".com", ".ps1", ".sh"}
_WIN_EXEC_EXTS = (".exe", ".com", ".cmd", ".bat")
_WIN_BATCH_EXTS = (".cmd", ".bat")
_RUN_FLAGS = frozenset({"--open", "-h", "--help"})
_RUN_VALUE_OPTS = frozenset({
    "--budget", "--error-limit", "--window", "-s", "--session", "--attach",
    "--port", "--proxy-port", "--lang", "--prices", "--openai-base",
    "--openai", "--anthropic",
})


def sanitize_session_id(raw) -> str:
    """Derive a valid _SID token from an arbitrary command path or label."""
    text = str(raw or "").strip()
    if text:
        # Handle both POSIX and Windows separators regardless of host OS.
        base = re.split(r"[/\\]", text.rstrip("/\\"))[-1]
        stem, ext = os.path.splitext(base)
        if stem and ext.lower() in _EXEC_SUFFIXES:
            base = stem
    else:
        base = ""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", base)
    cleaned = re.sub(r"^[^A-Za-z0-9]+", "", cleaned).rstrip("-")
    cleaned = cleaned[:63]
    if not cleaned or not _SID_RE.fullmatch(cleaned):
        return "agent"
    return cleaned


def derive_session_id(command, session=None, *, attached=False) -> str:
    """Keep explicit IDs stable. Give each attached launch its own budget by default."""
    if session is not None:
        if not isinstance(session, str) or not _SID_RE.fullmatch(session):
            raise ValueError(
                "session must match [A-Za-z0-9][A-Za-z0-9._-]{0,62}"
            )
        return session
    name = sanitize_session_id(command[0])
    if attached:
        # The proxy can outlive a child and be shared across processes and terminals.
        suffix = secrets.token_hex(6)
        name = name[:62 - len(suffix)].rstrip("._-") + "-" + suffix
    return name


def validate_attach_url(value) -> str:
    """Validate that --attach points strictly to a loopback HTTP proxy origin."""
    if not isinstance(value, str) or not value or any(c.isspace() or c == "\\" for c in value):
        raise ValueError("attach URL must be http://127.0.0.1:<port> or http://localhost:<port>")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("attach URL must include a valid port (1..65535)") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or port is None
        or not (1 <= port <= 65535)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("attach URL must be http://127.0.0.1:<port> or http://localhost:<port>")
    return f"http://{parsed.hostname}:{port}"


def _load_prices(prices):
    if prices is None:
        return {}
    if isinstance(prices, dict):
        return prices
    path = Path(prices)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    except RecursionError as exc:
        raise ValueError("prices JSON is too deeply nested") from exc
    if not isinstance(loaded, dict):
        raise ValueError("prices must be a JSON object")
    return loaded


def _validate_command(command):
    if isinstance(command, (str, bytes)) or not command:
        raise ValueError("command must be a non-empty sequence of arguments")
    cmd = [str(part) for part in command]
    if not cmd[0].strip():
        raise ValueError("command executable must be non-empty")
    return cmd


def _merge_no_proxy(existing):
    items = [part.strip() for part in str(existing or "").split(",") if part.strip()]
    seen = {item.lower() for item in items}
    for host in ("127.0.0.1", "localhost"):
        if host not in seen:
            items.append(host)
            seen.add(host)
    return ",".join(items)


def _resolve_command(cmd, env):
    """Resolve Windows commands safely without implicit CWD hijacking."""
    if os.name != "nt":
        return list(cmd)
    exe = cmd[0]
    has_dir = (
        os.path.sep in exe
        or (os.path.altsep is not None and os.path.altsep in exe)
        or bool(os.path.splitdrive(exe)[0])
    )
    resolved = exe
    if not has_dir:
        raw_path = ""
        for k, v in env.items():
            if k.lower() == "path":
                raw_path = v
                break
        safe_dirs = []
        for entry in raw_path.split(os.pathsep):
            cleaned = entry.strip().strip('"')
            if not cleaned or cleaned in (".", ".\\", "./"):
                continue
            safe_dirs.append(cleaned)
        exe_ext = os.path.splitext(exe)[1].lower()
        found = None
        for directory in safe_dirs:
            candidate = os.path.join(directory, exe)
            hit = shutil.which(candidate)
            if hit and (exe_ext or os.path.splitext(hit)[1].lower() in _WIN_EXEC_EXTS):
                found = hit
                break
            if not exe_ext:
                for ext in _WIN_EXEC_EXTS:
                    hit = shutil.which(candidate + ext)
                    if hit:
                        found = hit
                        break
                if found:
                    break
        if found:
            resolved = found
    else:
        hit = shutil.which(exe)
        if hit:
            resolved = hit

    if resolved.lower().endswith(_WIN_BATCH_EXTS):
        for arg in cmd[1:]:
            if "\r" in arg or "\n" in arg:
                raise ValueError("arguments to .cmd/.bat commands cannot contain CR or LF")
    return [resolved, *cmd[1:]]


def _open_browser_async(url):
    def _worker():
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_worker, name="agentop-browser", daemon=True).start()


def _print_trip_alert(err, *, sid, reason, lang):
    bell = "\a" if hasattr(err, "isatty") and err.isatty() else ""
    if lang == "zh":
        detail = zh_message(reason) if reason else "已触发熔断"
        print(f"{bell}[agentop] 熔断告警 ({sid}): {detail}", file=err, flush=True)
    else:
        detail = reason or "Circuit breaker tripped"
        print(f"{bell}[agentop] TRIPPED ({sid}): {detail}", file=err, flush=True)


def _print_banner(err, *, sid, budget, error_limit, window, proxy_base, panel_url, lang):
    if panel_url:
        if lang == "zh":
            print(
                f"[agentop] 保护会话 '{sid}' | 预算 ${budget:.2f} | 错误上限 {error_limit} / {window}s",
                file=err,
                flush=True,
            )
            print(
                f"[agentop] 面板地址: {panel_url} | 代理地址: {proxy_base}/s/{sid}",
                file=err,
                flush=True,
            )
        else:
            print(
                f"[agentop] Protecting session '{sid}' | budget ${budget:.2f} | error limit {error_limit} / {window}s",
                file=err,
                flush=True,
            )
            print(
                f"[agentop] Dashboard: {panel_url} | Proxy: {proxy_base}/s/{sid}",
                file=err,
                flush=True,
            )
    else:
        if lang == "zh":
            print(
                f"[agentop] 已接入会话 '{sid}' -> {proxy_base}/s/{sid}\n"
                "[agentop] 预算和熔断规则由共享代理设置，--attach 忽略本地 --budget。",
                file=err,
                flush=True,
            )
        else:
            print(
                f"[agentop] Attached session '{sid}' -> {proxy_base}/s/{sid}\n"
                "[agentop] The shared proxy sets the budget and breaker policy. "
                "--attach ignores the local --budget.",
                file=err,
                flush=True,
            )


def _print_summary(err, *, sid, engine, proxy_base, exit_code, lang):
    if engine is None:
        if lang == "zh":
            print(
                f"[agentop] 会话 '{sid}' 已结束 (退出码 {exit_code}) | 代理 {proxy_base}",
                file=err,
                flush=True,
            )
        else:
            print(
                f"[agentop] Session '{sid}' exited (code {exit_code}) via {proxy_base}",
                file=err,
                flush=True,
            )
        return

    snap = engine.snapshot()
    session = next((s for s in snap["sessions"] if s["id"] == sid), None)
    inp = session["input"] if session else 0
    out = session["output"] if session else 0
    total_tokens = inp + out
    cost = session["cost"] if session else 0.0
    blocked = session["blocked"] if session else 0
    cache_saved = float(session.get("cache_saved", 0.0) or 0.0) if session else 0.0
    blocked_saved = float(session.get("blocked_saved", 0.0) or 0.0) if session else 0.0
    status = session["status"] if session else "idle"
    reason = session["reason"] if session else ""
    reason_zh = session["reason_zh"] if session else ""

    if lang == "zh":
        line = (
            f"[agentop] 会话总结 ({sid}): {total_tokens:,} tokens "
            f"(输入 {inp:,} / 输出 {out:,}) | 估算 ${cost:.4f} | 已拦截 {blocked}"
        )
        if cache_saved > 0:
            line += f" | 缓存省 ${cache_saved:.4f}"
        if blocked_saved > 0:
            line += f" | 拦截省 ${blocked_saved:.4f}"
        if status == "tripped" and reason_zh:
            line += f" | 已熔断: {reason_zh}"
    else:
        line = (
            f"[agentop] Summary ({sid}): {total_tokens:,} tokens "
            f"({inp:,} in / {out:,} out) | est. ${cost:.4f} | blocked {blocked}"
        )
        if cache_saved > 0:
            line += f" | cache saved ${cache_saved:.4f}"
        if blocked_saved > 0:
            line += f" | blocked saved ${blocked_saved:.4f}"
        if status == "tripped" and reason:
            line += f" | TRIPPED: {reason}"
    print(line, file=err, flush=True)


def run_wrapped(
    command,
    *,
    session=None,
    budget=2.0,
    error_limit=5,
    window=180,
    prices=None,
    port=0,
    proxy_port=0,
    attach=None,
    open_browser=False,
    openai_origin="https://api.openai.com",
    openai_base=None,
    anthropic_origin="https://api.anthropic.com",
    lang=None,
    stderr=None,
) -> int:
    """Run a child coding agent behind an ephemeral or attached agentop proxy."""
    cmd = _validate_command(command)
    sid = derive_session_id(cmd, session, attached=attach is not None)
    ui_lang = lang if lang in ("en", "zh") else default_lang()
    err = sys.stderr if stderr is None else stderr

    attach_url = validate_attach_url(attach) if attach is not None else None
    if attach_url is None and not all(
        type(p) is int and 0 <= p <= 65535 for p in (port, proxy_port)
    ):
        raise ValueError("ports must be 0..65535")

    with ExitStack() as stack:
        engine = None
        panel_url = None

        if attach_url is not None:
            proxy_base = attach_url
            ignored = []
            if error_limit != 5:
                ignored.append("--error-limit")
            if window != 180:
                ignored.append("--window")
            if prices is not None:
                ignored.append("--prices")
            if port != 0:
                ignored.append("--port")
            if proxy_port != 0:
                ignored.append("--proxy-port")
            if open_browser:
                ignored.append("--open")
            if openai_origin != "https://api.openai.com":
                ignored.append("--openai")
            if openai_base is not None:
                ignored.append("--openai-base")
            if anthropic_origin != "https://api.anthropic.com":
                ignored.append("--anthropic")
            if ignored:
                flags_str = ", ".join(ignored)
                notice = (
                    f"[agentop] 提示: --attach 模式下将忽略本地代理参数: {flags_str}"
                    if ui_lang == "zh"
                    else f"[agentop] Note: --attach ignores local-proxy options: {flags_str}"
                )
                print(notice, file=err, flush=True)
        else:
            loaded_prices = _load_prices(prices)
            validated_openai_base = validate_base(openai_base) if openai_base else None
            origins = {
                "openai": validate_origin(openai_origin),
                "anthropic": validate_origin(anthropic_origin),
            }
            engine_kwargs = dict(
                budget=budget,
                error_limit=error_limit,
                window=window,
                prices=loaded_prices,
            )
            if "on_trip" in inspect.signature(Engine.__init__).parameters:
                def _on_trip(tripped_sid, reason="", *_args, **_kwargs):
                    _print_trip_alert(err, sid=tripped_sid, reason=reason, lang=ui_lang)

                engine_kwargs["on_trip"] = _on_trip
            engine = Engine(**engine_kwargs)
            if "*" not in loaded_prices:
                engine.notice("agentop", "Built-in rates active; unlisted models use sample rates")
            gateway = stack.enter_context(
                LocalServer(
                    proxy_port,
                    Gateway,
                    engine=engine,
                    origins=origins,
                    openai_base=validated_openai_base,
                )
            )
            proxy_base = gateway.url
            monitor = Monitor(engine, "proxy", f"{proxy_base}/s/{sid}/v1")
            panel = stack.enter_context(LocalServer(port, Panel, monitor=monitor))
            panel_url = panel.url
            if open_browser:
                _open_browser_async(panel_url)

        _print_banner(
            err,
            sid=sid,
            budget=budget,
            error_limit=error_limit,
            window=window,
            proxy_base=proxy_base,
            panel_url=panel_url,
            lang=ui_lang,
        )

        env = os.environ.copy()
        env["ANTHROPIC_BASE_URL"] = f"{proxy_base}/s/{sid}"
        env["ANTHROPIC_API_BASE"] = f"{proxy_base}/s/{sid}"
        env["ANTHROPIC_API_URL"] = f"{proxy_base}/s/{sid}"
        env["OPENAI_BASE_URL"] = f"{proxy_base}/s/{sid}/v1"
        env["OPENAI_API_BASE"] = f"{proxy_base}/s/{sid}/v1"
        env["AGENTOP_SESSION"] = sid
        env["NO_PROXY"] = _merge_no_proxy(env.get("NO_PROXY") or env.get("no_proxy"))
        if os.name != "nt" or "no_proxy" in env:
            env["no_proxy"] = _merge_no_proxy(env.get("no_proxy") or env.get("NO_PROXY"))
        if panel_url is not None:
            env["AGENTOP_PANEL_URL"] = panel_url
        else:
            env.pop("AGENTOP_PANEL_URL", None)

        resolved_cmd = _resolve_command(cmd, env)

        exit_code = 130
        prev_sigterm = None
        installed_sigterm = False
        try:
            proc = subprocess.Popen(resolved_cmd, env=env, shell=False)
            if (
                os.name != "nt"
                and hasattr(signal, "SIGTERM")
                and threading.current_thread() is threading.main_thread()
            ):
                def _forward_sigterm(signum, frame):
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except OSError:
                            pass

                prev_sigterm = signal.signal(signal.SIGTERM, _forward_sigterm)
                installed_sigterm = True
            while True:
                try:
                    rc = proc.wait()
                    break
                except KeyboardInterrupt:
                    if proc.poll() is not None:
                        rc = proc.returncode
                        break
                    continue
            exit_code = 128 + (-rc) if rc < 0 and os.name != "nt" else rc
        except KeyboardInterrupt:
            exit_code = 130
        except FileNotFoundError:
            msg = (
                f"[agentop] 找不到命令: {cmd[0]}"
                if ui_lang == "zh"
                else f"[agentop] Command not found: {cmd[0]}"
            )
            print(msg, file=err, flush=True)
            exit_code = 127
        except PermissionError:
            msg = (
                f"[agentop] 无法执行命令(权限不足): {cmd[0]}"
                if ui_lang == "zh"
                else f"[agentop] Command not executable (permission denied): {cmd[0]}"
            )
            print(msg, file=err, flush=True)
            exit_code = 126
        except OSError as exc:
            if getattr(exc, "winerror", None) == 193 or exc.errno == errno.ENOEXEC:
                msg = (
                    f"[agentop] 无法执行命令(格式不受支持): {cmd[0]}"
                    if ui_lang == "zh"
                    else f"[agentop] Command is not a valid executable: {cmd[0]}"
                )
                print(msg, file=err, flush=True)
                exit_code = 126
            else:
                raise
        finally:
            if installed_sigterm:
                signal.signal(signal.SIGTERM, prev_sigterm)
            _print_summary(
                err,
                sid=sid,
                engine=engine,
                proxy_base=proxy_base,
                exit_code=exit_code,
                lang=ui_lang,
            )

        return exit_code


def add_run_arguments(cli: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach `agentop run` options to an ArgumentParser."""
    cli.add_argument("--budget", type=float, default=2.0, help="estimated USD per session (default 2.00)")
    cli.add_argument("--error-limit", type=int, default=5, help="trip on this many matching errors (default 5)")
    cli.add_argument("--window", type=int, default=180, help="rolling error window in seconds (default 180)")
    cli.add_argument("-s", "--session", default=None,
                     help="session ID (default: command name plus a unique suffix when attached). "
                          "Reuse an ID on the same proxy to share a budget.")
    cli.add_argument(
        "--attach",
        type=validate_attach_url,
        default=None,
        help="route through an existing local proxy (http://127.0.0.1:<port>) "
             "using its budget and breaker policy. Local --budget is ignored.",
    )
    cli.add_argument("--port", type=int, default=0, help="local dashboard port (default: auto)")
    cli.add_argument("--proxy-port", type=int, default=0, help="local proxy port (default: auto)")
    cli.add_argument("--open", action="store_true", dest="open_browser", help="open dashboard in browser")
    cli.add_argument("--lang", choices=("zh", "en"), default=None, help="output language (default: auto)")
    cli.add_argument("--prices", type=Path, default=None, help="JSON rates by model in USD per million tokens")
    target = cli.add_mutually_exclusive_group()
    target.add_argument(
        "--openai-base",
        type=validate_base,
        default=None,
        help="replace /v1 with this fixed Chat/Responses base URL",
    )
    target.add_argument(
        "--openai",
        type=validate_origin,
        default="https://api.openai.com",
        dest="openai_origin",
        help="Chat and Responses origin",
    )
    cli.add_argument(
        "--anthropic",
        type=validate_origin,
        default="https://api.anthropic.com",
        dest="anthropic_origin",
        help="Messages origin",
    )
    cli.add_argument("command", nargs=argparse.REMAINDER, help="command to run (pass after --)")
    return cli


def _split_run_tokens(tokens):
    """Split agentop run options from child command tokens without mis-splitting child '--'."""
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--":
            return tokens[:i], tokens[i + 1:]
        if tok in _RUN_FLAGS:
            i += 1
            continue
        if tok in _RUN_VALUE_OPTS:
            i += 2
            continue
        if tok.startswith("-") and "=" in tok and tok.split("=", 1)[0] in _RUN_VALUE_OPTS:
            i += 1
            continue
        if tok.startswith("-"):
            # Unknown option before command; leave in opt_tokens so argparse reports it.
            i += 1
            continue
        return tokens[:i], tokens[i:]
    return tokens, []


def parse_run_args(argv):
    """Parse arguments for `agentop run [options] -- <command> [args...]`."""
    cli = argparse.ArgumentParser(
        prog="agentop run",
        description="Run any coding agent behind agentop's local budget and error circuit breaker.",
    )
    add_run_arguments(cli)
    opt_tokens, cmd_tokens = _split_run_tokens(list(argv))
    args = cli.parse_args(opt_tokens)
    if args.command:
        cli.error(f"unrecognized arguments before command: {' '.join(args.command)}")
    args.command = cmd_tokens
    if not args.command:
        cli.error("missing command to run (usage: agentop run [options] -- <command> [args...])")
    if args.attach is None and not all(0 <= p <= 65535 for p in (args.port, args.proxy_port)):
        cli.error("ports must be 0..65535")
    return args


def run_subcommand(argv) -> int:
    """CLI entry point for `agentop run ...`."""
    args = parse_run_args(argv)
    try:
        return run_wrapped(
            args.command,
            session=args.session,
            budget=args.budget,
            error_limit=args.error_limit,
            window=args.window,
            prices=args.prices,
            port=args.port,
            proxy_port=args.proxy_port,
            attach=args.attach,
            open_browser=args.open_browser,
            openai_origin=args.openai_origin,
            openai_base=args.openai_base,
            anthropic_origin=args.anthropic_origin,
            lang=args.lang,
        )
    except (ValueError, OSError) as exc:
        print(f"agentop run: error: {exc}", file=sys.stderr, flush=True)
        return 2
