<div align="center">

<h1><img src="agentop/static/favicon.svg" width="36" alt="" align="absmiddle"> agentop</h1>

**[English](README.md) · [简体中文](README.zh-CN.md)**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20(stdlib%20only)-2ea44f)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Cross-Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-555555)](#try-in-10-seconds)

<p align="center"><strong>htop for AI Coding Agents — Live token burn, unified quota countdowns, and an active runaway-loop circuit breaker.</strong></p>

<br>

![agentop 10-second circuit breaker demo](demo.gif)

*4 parallel agents (`gpt-6.3-astra`, `claude-opus-5-6`, `claude-sonnet-5-6`, `gemini-4-neon`) → `TS2322` compile loop spikes burn → Circuit Breaker trips at `$2.00` and blocks runaway retries while 3 other agents keep shipping.*<br>
<sub>Accelerated 10s GIF (trips at 5s); interactive `agentop --demo` plays in real time and trips at 15s.</sub>

</div>

---

## Try in 10 Seconds

Requires **Python 3.11+** only — **zero third-party runtime dependencies**.

Choose **Code → Download ZIP** on this repository and extract the archive, or open your existing checkout. Run these commands from the directory containing `pyproject.toml`. The distribution is named `agentop-local` and installs the `agentop` command.

```sh
# Run the offline demo without accounts or keys
python -m agentop --demo

# Optional installation to use the agentop command below
pipx install .          # or uv tool install .

# Alternatively, build the portable app
python scripts/build.py dist/agentop.pyz
python dist/agentop.pyz --demo
```

### Everyday One-Liners

```sh
# Gate any API-key coding agent (OpenAI/Anthropic-compatible) with a $2.00 circuit breaker
agentop run --budget 2 --open -- claude "fix failing tests"
# Reuse an existing proxy with a separate session budget
agentop run --attach http://127.0.0.1:8788 -- codex

# Monitor subscription/OAuth sessions (local logs + 5h/7d quotas + web panel)
agentop --watch --open

# Unified mode: watch local subscription logs AND run the active circuit-breaker proxy together
agentop --watch --proxy --open

# Pin the always-on-top desktop floating widget
agentop --tray
```

> **API-key vs. Subscription/OAuth routing:** `agentop run` (and `--proxy`) actively gate **API-key OpenAI/Anthropic-compatible endpoints** by injecting loopback `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` / `OPENAI_API_BASE` overrides and returning `403 agentop_paused` when a session trips. Subscription/OAuth logins that bypass custom base URLs are tracked passively via `agentop --watch --open` (and `--claude-logs`).
>
> **Offline 3-provider preview:** Run `agentop --showcase --open --port 0` (or `agentop --showcase --tray --port 0`) to preview Claude Code, Antigravity, and Codex quota windows using simulated data — never touches real sessions or CLIs.

---

## Why agentop?

Running parallel coding agents shouldn't feel like flying blind with an uncapped credit card:

- **Per-session protection.** The proxy estimates spend from reported usage and rejects the next call after the budget runs out. Repeated tool errors can also trigger a block. Only supported requests routed through the proxy can be blocked.
- **Quotas and forecasts.** Each client supplies its own quota windows and reset times. The Codex weekly forecast uses observed percentage changes over the last 24 hours within the current reset cycle.
- **Multi-agent visibility everywhere** — Inspect live token velocity, cache hit ratios, and per-session USD burn in a crisp ANSI **TUI**, a dark/light **Web Dashboard**, or an always-on-top **Floating Desktop Widget**.

### How `agentop` Compares

Other tools in this space are genuinely great at what they focus on — here is an honest comparison:

| Capability | **agentop** | `ccusage` | `CodexBar` | `Claude-Code-Usage-Monitor` | Raw CLI `/stats` |
| --- | :---: | :---: | :---: | :---: | :---: |
| **Active `403` runaway-loop & budget circuit breaker** | **Yes** (`run` / `--proxy`) | No | No | No | No |
| **Unified 3-provider quotas** (Claude + Codex + Antigravity) | **Yes** | Claude & Codex logs | **Yes** (20+ providers) | Claude only | Per-tool only |
| **Live TUI + Web Dashboard + Floating Desktop Widget** | **All 3** | CLI tables / JSON / MCP | macOS menu bar | Terminal UI | Single terminal |
| **Cross-platform** (Windows / macOS / Linux) | **All 3** | All 3 (Node/Bun) | macOS native | All 3 (Python) | All 3 |
| **Zero external runtime dependencies** | **Yes** (stdlib + `.pyz`) | Node/npm packages | Native Swift app | Python deps | Built-in |
| **Where each shines** | Real-time guardrails + unified 3-view monitoring with zero deps | Fast historical billing tables, JSON exports & MCP integration | Native macOS menu-bar polish & broad provider coverage | Deep Claude Code burn-rate projections & terminal reports | Zero-setup snapshot inside one CLI |

---

## Visual Showcase

### 1. Unified Multi-Provider Quotas & Weekly Runway *(Dark & Light)*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview-dark.png">
  <img src="docs/overview.png" alt="agentop web dashboard showing Claude Code, Antigravity, and Codex quota windows, 5-hour bars, weekly runway, and burn-rate charts">
</picture>

### 2. Live Circuit Breaker, Sessions & Savings *(Dark & Light)*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/breaker-dark.png">
  <img src="docs/breaker-light.png" alt="agentop live circuit breaker dashboard showing tripped api-build session, blocked retries, cache savings, and active agents">
</picture>

*Per-session budget bars, crimson trip alerts with 1-click **Resume**, blocked-retry feed, prompt-cache net savings (`Cache saved`), estimated circuit-breaker stop-loss (`Est. saved`), and live context fill (`Ctx%`).*

### 3. Always-on-Top Desktop Floating Widget

<p align="center">
  <img src="docs/tray-en.png" width="300" alt="English desktop floating widget showing live burn rate, 3-provider quota windows, and reset countdowns">
</p>

Drag the compact `tkinter` widget anywhere on screen (or use the browser's Document Picture-in-Picture button). Shows live burn rate (`$/m`, `tok/m`, active count), per-provider Weekly & 5-hour countdowns, and a 1-click crimson **Resume** banner + Windows notification if a circuit breaker trips. On Windows, double-click `agentop-tray.cmd` (auto-detects system language, supports notification-area hide/restore), `demo.cmd`, or `showcase.cmd` — all `.cmd` launchers forward extra CLI flags (`%*`). On Linux, if system Python omits Tk, install it once (e.g. `sudo apt install python3-tk` on Debian/Ubuntu or `sudo dnf install python3-tkinter` on Fedora).

---

## How It Works

```mermaid
flowchart LR
    subgraph Agents["Parallel Coding Agents"]
        A1["Claude Code / Codex / Aider<br/>(API-key via agentop run)"]
        A2["Claude Code / Codex / agy<br/>(Subscription logs & quotas)"]
    end

    subgraph Core["agentop (127.0.0.1 · Zero Dependencies)"]
        GW["Loopback Gateway :8788<br/>403 Circuit Breaker"]
        LW["Passive Log Watchers<br/>& Quota Readers"]
        ENG["In-Memory Engine<br/>Pricing · Cache Saved · Loop Guard"]
    end

    subgraph Views["3 Live Views"]
        V1["btop-style TUI<br/>Braille Graph & Modal"]
        V2["Web Dashboard :8787<br/>Dark & Light + PiP"]
        V3["Floating Desktop Widget<br/>Tray & Trip Alerts"]
    end

    A1 -->|"ANTHROPIC / OPENAI_BASE_URL"| GW --> ENG
    A2 -->|"Read-only JSONL & CLI"| LW --> ENG
    ENG --> V1
    ENG --> V2
    ENG --> V3
```

---

## Supported Agents & Zero-Intrusion Sources

At startup, subscription mode detects installed CLIs even when the apps are closed. Enabled Codex and `agy` clients then query their providers. Claude Code needs a `statusLine` hook. Removed services stay off. Session logs are read only in log mode.

| Agent / Provider | Zero-Intrusion Source | What You Get |
| --- | --- | --- |
| **Claude Code** | Passive `$CLAUDE_CONFIG_DIR/projects` (default `~/.claude/projects`) JSONL logs + `statusLine` hook | Live session token/cost tracking (`--watch` or `--claude-logs [DIR]`) + 5h & 7d subscription quota countdowns (`agentop --install-claude-status --port 8787`) |
| **Codex CLI** | Passive `$CODEX_HOME/sessions/**/rollout-*.jsonl` logs + Codex App Server (`account/rateLimits/read`) | Per-session token velocity, cache hit rate, 5h/7d quotas, and 7-day daily history |
| **Antigravity (`agy`)** | `agy usage --json` | Gemini group & Claude/GPT shared pool remaining fractions and local-timezone reset countdowns |
| **Universal Local Proxy** | `--proxy` or `agentop run` (`Anthropic`, `OpenAI`, `Gemini API`, `DeepSeek`, `Qwen`, `OpenRouter`, `Ollama`) | Real-time per-session USD burn, SSE/JSON usage accounting, and automatic `403 agentop_paused` circuit breaker |

**Client missing?** Install the CLI. An editor extension or Windows script alone may be insufficient. Before launching, set `AGENTOP_CODEX_BIN`, `AGENTOP_AGY_BIN` or `AGENTOP_CLAUDE_BIN` to an absolute path to a trusted executable (native `.exe` on Windows). Invalid overrides disable fallback lookup. Restart or choose **Add service → Scan again**.

---

## Built-in Security & Privacy Guarantees

These controls assume a single-user workstation.

1. **Single-user loopback trust boundary (`127.0.0.1`)** — The dashboard (`Panel`) and API proxy (`Gateway`) bind exclusively to `127.0.0.1` on separate ports, and control endpoints never share the LLM proxy port. There is no per-user authentication on loopback: any local process on the same machine can access `127.0.0.1:<port>`, so **never expose or port-forward `agentop` to a LAN or public network** (intended for single-user workstations).
2. **Zero prompt, completion, or credential persistence** — Token counters, USD spend, and rolling error counts live in memory only. Request/response payloads and auth headers are never logged or written to disk.
3. **Strict CSRF, Host, Origin & CSP hardening** — Control routes enforce exact `Host`/`Origin`/`Sec-Fetch-Site` validation, require `X-Agentop: 1` on `POST`, cap control bodies at 2 KiB, and serve a strict `Content-Security-Policy` (`frame-ancestors 'none'`).
4. **Client paths.** Discovery skips the current directory, UNC paths and Windows script wrappers. Use trusted install directories and PATH entries. The app does not verify publisher signatures.
5. **No open relay** — Proxy upstreams are operator-configured only, require HTTPS for non-loopback hosts, strip local browser headers (`Cookie`, `Origin`, `Referer`), and reject browser `Origin` requests.
6. **Zero dependencies & zero telemetry** — 100% Python 3.11+ standard library with locally bundled assets and brand icons; zero CDNs, analytics, or outbound phone-home.

Read the full threat model and vulnerability disclosure policy in **[SECURITY.md](SECURITY.md)**.

---

## Detailed Guides & Reference

<details>
<summary><b><code>agentop run</code> &amp; Universal Proxy Routing (DeepSeek, Gemini, OpenRouter, Qwen, Ollama, Anthropic)</b></summary>

### Single-Command Wrapper (`agentop run`)

`agentop run` launches an ephemeral loopback proxy and dashboard (or attaches to an existing proxy via `--attach`), injects `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`, and `OPENAI_API_BASE` into the child process, and propagates the child's exact exit code.

With `--attach`, the shared proxy sets the budget and error limits. Each invocation gets its own name by default, such as `codex-8a27bdf80361`. Reusing an explicit `-s` name shares both counters.

```sh
# Ephemeral proxy + open browser dashboard for a single API-key agent
agentop run --budget 2 --error-limit 5 --window 180 --open -- claude "fix failing tests"

# Attach multiple agents to one shared proxy (`agentop --proxy --proxy-port 8788 --open`)
agentop run -s backend --attach http://127.0.0.1:8788 -- codex
agentop run -s docs    --attach http://127.0.0.1:8788 -- aider
```

### Standalone & Unified Proxy Mode

Run the proxy standalone, or combine `--watch --proxy` to monitor local subscription logs and active API traffic on the same dashboard:

```sh
agentop --watch --proxy --openai-base https://api.deepseek.com --proxy-port 8788 --port 8789 --open
```

Point your client's Base URL to `http://127.0.0.1:8788/s/<session-name>/v1` (or set header `X-Agentop-Session: <session-name>`). Use a distinct session name per agent to isolate budgets.

| Provider | `--openai-base` | Notes |
| --- | --- | --- |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) | `https://api.openai.com/v1` | Default upstream (flag optional) |
| [Gemini API](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai` | OpenAI-compatible endpoint with Gemini key |
| [DeepSeek](https://api-docs.deepseek.com/) | `https://api.deepseek.com` | Use DeepSeek API key |
| [OpenRouter](https://openrouter.ai/docs/quickstart) | `https://openrouter.ai/api/v1` | Include provider prefix in model ID |
| [Qwen / Model Studio](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope) | `https://WORKSPACE_ID.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | Replace workspace & region with your console URL |
| [Ollama](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1` | Local Ollama server |

- **Anthropic Messages:** Set Base URL to `http://127.0.0.1:8788/s/docs` (client appends `/v1/messages`). Customize upstream origin via `--anthropic`.
- **OpenAI Responses:** Set Base URL to `http://127.0.0.1:8788/s/test/v1` (client appends `/responses`).
- **Safety note:** Always stop old client traffic before switching `--openai-base` so credentials are never forwarded to a different vendor.
- **Limits:** Supports uncompressed JSON `POST` bodies up to 16 MiB (both `Content-Length` and `Transfer-Encoding: chunked`), JSON or SSE responses, automatic `stream_options.include_usage` injection for streaming Chat Completions, and unmetered passthrough for `/v1/messages/count_tokens`, `/v1/responses/input_tokens`, and `GET /v1/models`.

</details>

<details>
<summary><b>Claude Code <code>statusLine</code> Setup &amp; Troubleshooting</b></summary>

Configure Claude Code's 5h/7d quota feed in one command:

```sh
agentop --install-claude-status --port 8787
```

- **Safe by default:** `--install-claude-status` **refuses to overwrite an existing custom `statusLine`** in `$CLAUDE_CONFIG_DIR/settings.json` (default `~/.claude/settings.json`), leaving your existing setup untouched and prompting for manual configuration instead.
- Use `--port 8790` with `agentop-zh.cmd` and `agentop-tray.cmd`. Otherwise use the command generated by the open panel. To uninstall only agentop's managed hook: `agentop --remove-claude-status`.

**Manual `~/.claude/settings.json` snippet:**

```json
{
  "statusLine": {
    "type": "command",
    "command": "agentop --claude-status --port 8787"
  }
}
```

For the standalone zipapp, set `"command": "python \"/abs/path/to/agentop.pyz\" --claude-status --port 8787"`. The helper forwards only 5h/7d utilization percentages and reset timestamps to `127.0.0.1`. See [Claude Code status line docs](https://code.claude.com/docs/en/statusline).

</details>

<details>
<summary><b>Built-in 40+ Model Pricing Catalog, Custom <code>prices.json</code> &amp; Circuit Breaker Tuning</b></summary>

Prices are estimates. Provider, cache duration, context length, tool fees and discounts can change your actual bill. Review the [price sources and limitations](docs/PRICING.md) and supply your own rates when needed.

To override or add rates, copy [prices.example.json](prices.example.json) to `prices.json` and specify `[input, cache_read, output, cache_write]` in **USD per 1,000,000 tokens**:

```sh
agentop --proxy --port 8789 --prices prices.json --budget 2 --window 180 --error-limit 5 --open
```

**Pricing precedence**
1. Exact custom ID, including case and provider prefix.
2. The `:free` suffix selects a zero rate.
3. Explicit custom patterns ending in `*`, longest prefix first. A `gpt-5` entry leaves `gpt-5-mini` unchanged. Use `gpt-5-*` to override variants.
4. Normalized built-in ID, then longest separator-bounded prefix.
5. Custom global `*` fallback.
6. Example rates `[2.5, 0.25, 10.0, 3.125]`.

**Circuit breaker rules:**
- **Budget breaker (`--budget`):** Settles spend after each response and rejects the next request on that session with `403 agentop_paused` once reached.
- **Repeat-error breaker (`--error-limit` / `--window`):** Trips when `5` matching tool errors occur within `180` seconds, blocking the triggering retry.
- **Resume:** Press `r` twice in the TUI (or click Resume in the web dashboard) to start a fresh budget & error window while keeping cumulative spend intact.
- **Capacity and lifetime.** A process keeps up to 512 sessions. Paused and tripped sessions stay until explicitly resumed. When no slot can be reclaimed, new requests are refused. Exiting clears budgets and pauses.

</details>

<details>
<summary><b>Watch Mode, Claude Logs (<code>--claude-logs</code>), Unified Mode &amp; Quota Forecasts</b></summary>

| Goal | Command |
| --- | --- |
| Default subscription mode (auto-discover installed CLIs) | `agentop --open` |
| Skip auto-discovery, use manually chosen services only | `agentop --no-discover --open` |
| Query Antigravity & Codex CLIs for this run only | `agentop --agy-quota --codex-quota --open` |
| Read local Codex & Claude Code logs passively | `agentop --watch --open` |
| Watch only Claude Code JSONL transcripts (optional custom path) | `agentop --claude-logs --open` / `agentop --claude-logs /path/to/projects --open` |
| Combine passive local logs + active API proxy in one panel | `agentop --watch --proxy --open` |
| Preload today's local usage since midnight + Codex quotas | `agentop --watch --since-midnight --codex-quota --open` |

- **Claude Code logs:** Automatically discovers `$CLAUDE_CONFIG_DIR/projects` (default `~/.claude/projects`, up to depth 4 including `subagents/agent-*.jsonl` and 1h/5m prompt cache writes) when `--watch` or `--claude-logs` is used, or pass an explicit directory via `--claude-logs DIR`.
- **Codex logs:** Scans `$CODEX_HOME/sessions` (default `~/.codex/sessions`, override via `--watch "/path/to/sessions"`), tailing up to 64 recent `rollout-*.jsonl` files across active date folders (32 MiB cap per file with `--since-midnight`).
- **Weekly projection:** Computed from net percentage changes over the past 24 hours within the active reset cycle (requires >= 1 hour span and >= 1 percentage point of usage).
- **Daily budget pacing:** Spreads remaining quota evenly until reset (informational only; never trips the breaker).
- **Unified mode.** Within the in-memory window of 8,192 IDs or log increments, when both sources share a provider and response ID, the proxy takes precedence and the mirrored log usage is counted once. Without a shared ID, matching by time or token count could discard legitimate calls. Watch only directories outside the proxy traffic in that case. Read-only alerts require manual intervention.
- **Forecast across restarts.** Run `agentop --forecast-history work --open`. Add `--codex-quota` in proxy or log mode. Use a distinct local alias per account and workspace (1–48 ASCII letters, digits, underscores or hyphens). The app cannot detect account changes. The default is memory only.
- **Cache.** This opt-in feature stores only Codex quota timestamps, remaining percentages and reset times in `forecast/` under the configuration directory. Successful syncs retain the latest 24 hours within the current reset cycle. Write failures fall back to memory. Remove this folder after exiting to clear the cache.

</details>

<details>
<summary><b>Language (<code>AGENTOP_LANG</code>), Keyboard Shortcuts, Preferences &amp; Build / Test</b></summary>

### Language Auto-Detection

`agentop` auto-detects English (`en`) or Simplified Chinese (`zh`) in priority order: `--lang <en|zh>` -> `AGENTOP_LANG` -> `LC_ALL` / `LC_MESSAGES` / `LANG` -> OS UI locale (Windows `GetUserDefaultUILanguage()` / POSIX locale). Set `AGENTOP_LANG=en` or `AGENTOP_LANG=zh` in your shell profile to pin your preferred default.

### Terminal Controls

| Key | Action |
| --- | --- |
| `↑` / `↓` or `k` / `j` | Select a session |
| `s` | Cycle sort order (`Default` / `Spent` / `$/min` / `Tok/min` / `Errors`) |
| `g` / `t` | Toggle Braille vs. block graph / toggle `60s` vs. `60m` window |
| `u` / `l` | Refresh quotas / toggle terminal language (`EN` / `ZH`) |
| `p` / `r` twice (or `Enter`/`y`) | Pause / confirm resume with a fresh budget & error window |
| `a` twice / `Esc` | Acknowledge a read-only alert / close dialog |
| `?` / `d` / `q` | Open keybindings help / replay fault demo / quit |

### Preferences File

The preferences file `sources.json` stores only manually added and removed service names. Optional forecast samples are stored separately.
- **Windows:** `%APPDATA%/agentop/sources.json`
- **macOS / Linux:** `$XDG_CONFIG_HOME/agentop/sources.json` (default `~/.config/agentop/sources.json`)

### Build & Test

```sh
# Run the full offline test suite
python -m unittest discover -s tests -v

# Build a single-file portable zipapp (Python 3.11+ required to run)
python scripts/build.py dist/agentop.pyz
python -I dist/agentop.pyz --version
```

</details>

---

## Contributing & License

- Want support for **Gemini CLI, OpenCode, Cursor, Windsurf, Aider**, or another agent? Open an [Agent Request](.github/ISSUE_TEMPLATE/agent_request.md) or read **[CONTRIBUTING.md](CONTRIBUTING.md)** to add an adapter in minutes.
- Brand & icon attributions: [docs/BRANDS.md](docs/BRANDS.md).
- Released under the **[MIT License](LICENSE)**.
