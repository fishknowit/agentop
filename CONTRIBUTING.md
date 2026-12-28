# Contributing to agentop

Thanks for your interest in `agentop`! We welcome bug reports, new coding-agent adapters, model pricing updates, UI improvements, and documentation fixes.

## Guiding Principles

- **Zero runtime dependencies:** `agentop` runs on the **Python 3.11+ standard library only**. Keep third-party packages out of `agentop/` (dev/asset scripts such as `scripts/render_demo.py` may use optional tools like Pillow).
- **Security & privacy first:** Never persist prompts, completions, or credentials; bind to `127.0.0.1` only; never use `shell=True`; keep every test offline with local fixtures.
- **Keep it crisp and fast:** Low overhead, predictable memory bounds, and clean terminal/web/tray ergonomics.

## Architecture Overview

| Module | Responsibility |
| --- | --- |
| `agentop/__main__.py` | CLI argument parsing, mode dispatch (`--demo`, `--showcase`, `--watch`, `--proxy`, `run`, `--tray`, `--claude-status`), and lifecycle wiring |
| `agentop/engine.py` | Shared in-memory accounting: per-session token/cache/cost ledger, rolling error-window tracking, quota storage, and circuit-breaker admission |
| `agentop/proxy.py` | Loopback HTTP relay for OpenAI Chat Completions, Responses, and Anthropic Messages APIs with per-session serialization and JSON/SSE usage extraction |
| `agentop/pricing.py` | Model pricing catalog (USD per million input, cache-read, output, and cache-write tokens) and custom `prices.json` loading |
| `agentop/claude_logs.py` | Passive reader for local Claude Code (`~/.claude/projects`) JSONL session logs |
| `agentop/codex_logs.py` | Passive reader for local Codex CLI (`$CODEX_HOME/sessions/**/rollout-*.jsonl`) session logs |
| `agentop/runner.py` | One-shot wrapper (`agentop run --budget <USD> -- <cmd>`) that spawns an ephemeral loopback proxy and injects provider base URLs for a child agent |
| `agentop/tui.py` | Zero-dependency ANSI terminal UI (`htop`-style live burn bars, quota countdowns, sparklines, and interactive session controls) |
| `agentop/server.py` | Loopback `Panel` HTTP dashboard + `Gateway` proxy server with strict `Host`/`Origin`/`Sec-Fetch-Site`, `X-Agentop` CSRF, and CSP enforcement |
| `agentop/tray.py` | Always-on-top `tkinter` desktop floating widget (`tray_win.py` adds Windows notification-area integration) |
| `agentop/providers.py` | Protocol parsers for usage fields, quota headers, and tool-error signatures across OpenAI/Anthropic payloads |
| `agentop/discovery.py` | Safe, hijack-resistant discovery of locally installed agent CLIs (`claude`, `agy`, `codex`) without running them |
| `agentop/sources.py` | Persistent enabled/disabled provider preferences (`sources.json`) and background quota polling orchestration |
| `agentop/claude_status.py` | Claude Code `statusLine` stdin helper and quota payload validator (`claude_setup.py` manages non-destructive `~/.claude/settings.json` hooks) |
| `agentop/codex_quota.py` | Codex CLI App Server reader (`account/rateLimits/read`, `account/usage/read`) |
| `agentop/agy_quota.py` | Antigravity CLI (`agy usage --json`) quota reader |
| `agentop/forecast.py` | 24-hour rolling burn-rate projection and daily quota pacing calculations |
| `agentop/demo.py` / `showcase.py` | Deterministic offline circuit-breaker fault simulation (`--demo`, rendered as a 10s GIF) and 3-provider quota preview (`--showcase`) |
| `agentop/i18n.py` | English / Simplified Chinese localization strings |

## Development Workflow

Use **Code → Local → HTTPS** on the GitHub project page to copy the clone URL for your fork. Open the cloned directory containing `pyproject.toml` in a terminal and use **Python 3.11+**. An extracted ZIP also works for running the tests.

### Run the Test Suite

All tests are strictly offline and require no provider accounts or API keys:

```sh
python -m unittest discover -s tests -v
```

### Build the Standalone `.pyz` Zipapp

```sh
python scripts/build.py dist/agentop.pyz
python -I dist/agentop.pyz --version
```

You can also verify the zipapp runs cleanly without importing from your source checkout:

```sh
PYTHONPATH=dist/agentop.pyz python -P -m unittest discover -s tests -p test_integration.py -v
```

### Regenerate `demo.gif`

Regenerating the terminal demo GIF requires [Pillow](https://python-pillow.org/) and a monospace font with box-drawing characters (such as Cascadia Mono, DejaVu Sans Mono, or Menlo):

```sh
python scripts/render_demo.py
# Or specify a font explicitly:
python scripts/render_demo.py --font /path/to/CascadiaMono.ttf
```

## Adding a New Coding Agent Adapter

We love adapters for additional coding agents (Gemini CLI, OpenCode, Cursor, Windsurf, Aider, Cline, Goose, etc.). Depending on how the agent exposes data, pick the cleanest integration path:

1. **Passive Local Log Reader** (preferred when the agent writes local JSONL/SQLite telemetry):
   - Follow the pattern in `agentop/codex_logs.py` and `agentop/claude_logs.py`.
   - Enforce bounded file scanning, incremental offsets, byte caps (e.g., 32 MiB per file for `--since-midnight`), and never retain prompt/response text.
   - Feed normalized `(sid, model, input_tokens, cached_tokens, output_tokens, ...)` records into `Engine`.
2. **Quota / Subscription Reader**:
   - Add a dedicated reader module (like `agentop/codex_quota.py` or `agentop/agy_quota.py`) using `subprocess` with `shell=False` and strict timeouts.
   - Register binary discovery rules in `agentop/discovery.py` (respecting CWD, symlink, and permission checks) and wire polling in `agentop/sources.py`.
3. **Proxy / `agentop run` Environment Injection**:
   - Check whether the agent respects standard `OPENAI_BASE_URL` / `ANTHROPIC_BASE_URL` (or similar) environment variables and wire its convention cleanly in `agentop/runner.py`.
4. **Add Offline Tests**:
   - Add `tests/test_<agent>.py` using synthetic fixtures only—never require a live CLI installation or real account in CI.

## Adding or Updating a Model Price Entry

Model rates are expressed as a 4-element array of **USD per 1,000,000 tokens** in exact order:

```json
{
  "model-id": [input_usd, cache_read_usd, output_usd, cache_write_usd]
}
```

- Exact model IDs take precedence over prefix/wildcard fallbacks (`*`).
- Update built-in defaults in `agentop/pricing.py` (or `prices.example.json` for user-facing templates) and include a link to the vendor's official pricing page in your PR description.
- Add or update unit tests verifying cost arithmetic with `Decimal` precision.

## Pull Request Checklist

- [ ] `python -m unittest discover -s tests -v` passes with zero warnings or skipped offline assertions.
- [ ] `node --check agentop/static/app.js` passes (if editing frontend JS).
- [ ] `python scripts/build.py dist/agentop.pyz` succeeds, `python -I dist/agentop.pyz --version` works, and `agentop run` exit codes propagate.
- [ ] Runtime code in `agentop/` uses only Python 3.11+ standard library modules.
- [ ] Any new user-facing copy includes English and Simplified Chinese entries where applicable (`agentop/i18n.py` / web UI).
- [ ] Security invariants in [SECURITY.md](SECURITY.md) are preserved (loopback-only, no shell execution, no persisted prompts/secrets).
