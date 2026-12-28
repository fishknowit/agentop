"""Command-line entry point for agentop."""

import argparse
import json
import os
import sys
import threading
import webbrowser
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from . import __version__, tui
from .claude_logs import ClaudeLogs
from .codex_logs import CodexLogs
from .demo import Demo
from .engine import Engine
from .locale_detect import default_lang
from .server import Gateway, LocalServer, Monitor, Panel, validate_base, validate_origin
from .sources import Sources


_WATCH_AUTO = object()
_CLAUDE_AUTO = object()


def parser():
    cli = argparse.ArgumentParser(
        prog="agentop",
        description=(
            "htop for AI Coding Agents — live token burn, quota countdowns, and "
            "runaway-loop circuit breaker. Use `agentop run --budget 2 -- <cmd>` "
            "to protect any agent in one command."
        ),
    )
    cli.add_argument("--version", action="version", version=__version__)
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--install-claude-status", action="store_true", help="configure Claude Code statusLine without overwriting an existing status line")
    modes.add_argument("--remove-claude-status", action="store_true", help="remove only agentop's Claude Code statusLine")
    modes.add_argument("--claude-status", action="store_true", help="read a Claude Code statusLine event from stdin")
    modes.add_argument("--subscriptions", action="store_true", help="monitor quotas without reading logs")
    modes.add_argument("--showcase", action="store_true", help="offline preview of three subscription providers")
    modes.add_argument("--demo", action="store_true", help="offline simulation with a $2 trip at 15s")
    cli.add_argument(
        "--watch",
        nargs="?",
        const=_WATCH_AUTO,
        default=None,
        type=Path,
        metavar="DIR",
        help="observe new Codex and Claude Code JSONL entries, without blocking traffic",
    )
    cli.add_argument(
        "--claude-logs",
        nargs="?",
        const=_CLAUDE_AUTO,
        default=None,
        type=Path,
        metavar="DIR",
        help="observe Claude Code JSONL transcripts (default: ~/.claude/projects)",
    )
    cli.add_argument("--proxy", action="store_true", help="enable request gating for explicitly routed sessions")
    cli.add_argument("--port", type=int, default=8787, help="local dashboard port (default 8787)")
    display = cli.add_mutually_exclusive_group()
    display.add_argument("--tray", action="store_true", help="show a floating desktop monitor instead of the terminal")
    display.add_argument("--headless", action="store_true", help="serve without a terminal UI")
    cli.add_argument("--lang", choices=("zh", "en"), default=default_lang(), help="terminal language (default: auto)")
    cli.add_argument("--no-discover", action="store_true", help="skip automatic additions and use manually selected sources")
    cli.add_argument("--forecast-history", metavar="PROFILE",
                     help="remember Codex weekly quota samples across restarts under a local alias "
                          "(use a different alias per account or workspace)")
    cli.add_argument("--open", action="store_true", help="open dashboard in the default browser")
    cli.add_argument("--since-midnight", action="store_true", help="preload observed tokens since local midnight in watch mode")
    cli.add_argument("--codex-quota", nargs="?", const="auto", metavar="ABSOLUTE_PATH",
                     help="read limits and daily usage via Codex app-server every 5 minutes")
    cli.add_argument("--agy-quota", "--antigravity-quota", nargs="?", const="auto", metavar="ABSOLUTE_PATH",
                     help="read Antigravity model quotas via agy usage --json")
    live = cli.add_argument_group("watch and proxy modes")
    live.add_argument("--budget", type=float, default=2.0, help="estimated USD per session (default 2)")
    live.add_argument("--error-limit", type=int, default=5, help="trip on this many matching errors (default 5)")
    live.add_argument("--window", type=int, default=180, help="rolling error window in seconds (default 180)")
    live.add_argument("--prices", type=Path, help="JSON rates by model in USD per million tokens")
    relay = cli.add_argument_group("proxy mode")
    relay.add_argument("--proxy-port", type=int, default=8788)
    target = relay.add_mutually_exclusive_group()
    target.add_argument("--openai-base", type=validate_base, help="replace /v1 with this fixed Chat/Responses base URL")
    target.add_argument("--openai", type=validate_origin, default="https://api.openai.com", help="Chat and Responses origin")
    relay.add_argument("--anthropic", type=validate_origin, default="https://api.anthropic.com", help="Messages origin")
    return cli


def _observe(readers, stop):
    while not stop.wait(1):
        for reader in readers:
            reader.poll()


def _default_codex_root():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"


def _default_claude_root():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def _build_log_readers(args, engine, since):
    readers = []
    if args.watch is not None:
        if args.watch is _WATCH_AUTO:
            codex_root = _default_codex_root().expanduser()
            claude_root = _default_claude_root().expanduser()
            if codex_root.is_dir():
                readers.append(CodexLogs(codex_root, engine, since=since))
            if args.claude_logs is None and claude_root.is_dir():
                readers.append(ClaudeLogs(claude_root, engine, since=since))
            if not readers and not args.proxy and args.claude_logs is None:
                raise ValueError(
                    f"no local session directory found ({codex_root} or {claude_root})"
                )
        else:
            root = args.watch.expanduser()
            if not root.is_dir():
                raise ValueError(f"session directory does not exist: {root}")
            readers.append(CodexLogs(root, engine, since=since))
    if args.claude_logs is not None:
        claude_root = (
            _default_claude_root().expanduser()
            if args.claude_logs is _CLAUDE_AUTO
            else args.claude_logs.expanduser()
        )
        if not claude_root.is_dir():
            raise ValueError(f"Claude Code session directory does not exist: {claude_root}")
        readers.append(ClaudeLogs(claude_root, engine, since=since))
    return readers


def serve(args):
    with ExitStack() as stack:
        stop = threading.Event()
        watching = args.watch is not None or args.claude_logs is not None
        if args.proxy or watching or args.subscriptions:
            prices = json.loads(args.prices.read_text(encoding="utf-8-sig")) if args.prices else {}
            if not isinstance(prices, dict):
                raise ValueError("prices must be a JSON object")
            engine = Engine(args.budget, args.error_limit, args.window, prices)
            since = None
            log_sources = []
            if watching:
                since = (
                    datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
                    if args.since_midnight
                    else None
                )
                readers = _build_log_readers(args, engine, since)
                log_sources = list(dict.fromkeys(
                    "codex" if isinstance(r, CodexLogs) else "claude" for r in readers
                ))
                if readers:
                    for reader in readers:
                        reader.poll()
                    observer = threading.Thread(target=_observe, args=(readers, stop), daemon=True)
                    observer.start()
                    stack.callback(observer.join, 2)
                    stack.callback(stop.set)

            sources = None
            want_sources = (
                args.subscriptions
                or watching
                or args.codex_quota is not None
                or args.agy_quota is not None
            )
            if want_sources:
                initial = None
                if watching or args.proxy or args.codex_quota or args.agy_quota:
                    initial = [
                        k for k, v in (
                            ("claude", "claude" in log_sources),
                            ("antigravity", args.agy_quota),
                            ("codex", args.codex_quota),
                        )
                        if v
                    ]
                sources = Sources(
                    initial=initial,
                    week=engine.week if watching else None,
                    discover=not args.no_discover and not args.proxy,
                    codex_binary=args.codex_quota or "auto",
                    agy_binary=args.agy_quota or "auto",
                    forecast_history=args.forecast_history,
                )
                stack.callback(sources.close)
                sources.start()

            if args.proxy:
                origins = {"openai": args.openai, "anthropic": args.anthropic}
                gateway = stack.enter_context(
                    LocalServer(
                        args.proxy_port,
                        Gateway,
                        engine=engine,
                        origins=origins,
                        openai_base=args.openai_base,
                    )
                )
                monitor = Monitor(
                    engine,
                    "proxy",
                    gateway.url + "/s/my-agent/v1",
                    since=since,
                    subscriptions=False,
                    sources=sources,
                    lang=args.lang,
                    log_sources=log_sources,
                    watching=watching,
                )
            else:
                monitor = Monitor(
                    engine,
                    "watch",
                    since=since,
                    subscriptions=args.subscriptions,
                    sources=sources,
                    lang=args.lang,
                    log_sources=log_sources,
                    watching=watching,
                )

            if "*" not in prices and not args.subscriptions:
                engine.notice("agentop", "Built-in rates active; unlisted models use sample rates")
        elif args.showcase:
            from .showcase import Showcase
            monitor = Showcase()
        else:
            monitor = Demo()

        panel = stack.enter_context(LocalServer(args.port, Panel, monitor=monitor, lang=args.lang))
        if args.proxy:
            print(f"代理地址   {monitor.proxy_url}   (请设置唯一会话名)" if args.lang == "zh" else
                  f"Proxy   {monitor.proxy_url}   (choose a unique agent name)", flush=True)
        print(f"网页面板   {panel.url}" if args.lang == "zh" else f"Panel   {panel.url}", flush=True)
        if args.open:
            webbrowser.open(panel.url)
        if args.tray:
            from .tray import run
            run(monitor, panel.url, args.lang)
        elif args.headless or not (sys.stdin.isatty() and sys.stdout.isatty()):
            print("按 Ctrl+C 停止服务。" if args.lang == "zh" else "Press Ctrl+C to stop.", flush=True)
            while not stop.wait(1):
                pass
        else:
            tui.run(monitor, panel.url, args.lang)


def main(argv=None):
    tokens = sys.argv[1:] if argv is None else list(argv)
    if tokens and tokens[0] == "run":
        from .runner import run_subcommand
        return run_subcommand(tokens[1:])
    cli = parser()
    args = cli.parse_args(tokens)
    watching = args.watch is not None or args.claude_logs is not None
    exclusive = (
        args.install_claude_status
        or args.remove_claude_status
        or args.claude_status
        or args.subscriptions
        or args.showcase
        or args.demo
    )
    if exclusive and (watching or args.proxy):
        cli.error("--watch, --claude-logs and --proxy cannot be combined with standalone modes")
    if args.forecast_history is not None:
        if (args.demo or args.showcase or args.claude_status
                or args.install_claude_status or args.remove_claude_status):
            cli.error("--forecast-history requires a live Codex quota reader")
        if (watching or args.proxy or args.agy_quota) and not args.codex_quota:
            cli.error("add --codex-quota to use --forecast-history in this mode")
    if args.install_claude_status or args.remove_claude_status:
        from .claude_setup import configure
        if not 1 <= args.port <= 65535:
            cli.error("A fixed dashboard port (1..65535) is required")
        try:
            return configure(args.port, remove=args.remove_claude_status, lang=args.lang)
        except (ValueError, OSError) as exc:
            cli.error(str(exc))
    if not any((watching, args.proxy, args.demo, args.showcase, args.claude_status)):
        args.subscriptions = True
    if args.tray and (args.demo or args.claude_status):
        cli.error("--tray cannot be combined with --demo or --claude-status")
    if args.since_midnight and not watching:
        cli.error("--since-midnight requires --watch or --claude-logs")
    if args.agy_quota is not None:
        if not (watching or args.subscriptions or args.proxy):
            cli.error("--agy-quota requires --watch, --proxy or --subscriptions")
        if args.agy_quota != "auto" and not Path(args.agy_quota).is_absolute():
            cli.error("pass an absolute agy CLI path or omit it for auto-detection")
    if args.codex_quota and not (watching or args.subscriptions or args.proxy):
        cli.error("--codex-quota requires --watch, --proxy or --subscriptions")
    if args.codex_quota and args.codex_quota != "auto" and not Path(args.codex_quota).is_absolute():
        cli.error("pass an absolute Codex CLI path or omit it for auto-detection")
    if not all(0 <= port <= 65535 for port in (args.port, args.proxy_port)):
        cli.error("ports must be 0..65535")
    if args.claude_status:
        from .claude_status import send_status
        return send_status(args.port)
    try:
        serve(args)
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as exc:
        cli.error(str(exc))


def _cli():
    raise SystemExit(main())


if __name__ == "__main__":
    _cli()
