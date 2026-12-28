<div align="center">

<h1><img src="agentop/static/favicon.svg" width="36" alt="" align="absmiddle"> agentop</h1>

**htop for AI Coding Agents**<br>
Track token burn, quota resets and retry loops across Claude Code, Codex and Antigravity.

**[Try the live demo](https://fishknowit.github.io/agentop/?lang=en#demo)** · **[Download agentop.pyz](https://github.com/fishknowit/agentop/releases/download/v0.5.1/agentop.pyz)** · [Website](https://fishknowit.github.io/agentop/?lang=en) · [简体中文](README.zh-CN.md)

![Four simulated agents run in parallel. The proxy blocks the next retry after api-build reaches its $2 budget.](demo.gif)

<sub>10-second simulation · One session keeps hitting TS2322. Its next retry is blocked at $2.00 while the other three keep running.</sub>

</div>

## Quick start

**Windows · macOS · Linux** &nbsp; / &nbsp; Python 3.11+ &nbsp; / &nbsp; No third-party runtime packages &nbsp; / &nbsp; [MIT](LICENSE)

[Try it in your browser](https://fishknowit.github.io/agentop/?lang=en#demo) with simulated data. To run locally, [download the single file](https://github.com/fishknowit/agentop/releases/download/v0.5.1/agentop.pyz) and run this in the download directory.

```sh
python agentop.pyz --showcase --open --port 0
```

This offline preview uses sample quotas for Claude Code, Codex and Antigravity. It needs no account or API key. Use `python3` if needed. Press `q` in the terminal or `Ctrl+C` to stop before trying another mode.

| What you want to do | Run in a terminal |
| --- | --- |
| Watch the budget trip at 15s and the next retry fail at 16s | `python agentop.pyz --demo` |
| Check your own subscription quotas | `python agentop.pyz --open` |
| Keep a floating quota widget above your editor | `python agentop.pyz --tray` |
| Track local Codex and Claude Code sessions | `python agentop.pyz --watch --open` |
| Set a $2 budget for a compatible API-key client | `python agentop.pyz run --budget 2 --open -- claude "fix failing tests"` |

> **What can be blocked?** Log monitoring raises alerts only. The circuit breaker rejects supported requests routed through the local proxy. Subscription sign-ins may bypass it. Costs are [estimates](docs/PRICING.md) calculated after each response, so a call can exceed the remaining budget and missing usage can delay a trip.

[Installation guide](https://fishknowit.github.io/agentop/?lang=en#install) · [v0.5.1 Public Beta, packages and checksums](https://github.com/fishknowit/agentop/releases/tag/v0.5.1) · [Configuration](#configuration) · [Security](SECURITY.md)

<details>
<summary><b>Run from source or install the <code>agentop</code> command</b></summary>

Clone the repository or extract [the source ZIP](https://github.com/fishknowit/agentop/releases/download/v0.5.1/agentop-0.5.1-source.zip). From the folder containing `pyproject.toml`, run `python -m agentop --demo` or install the `agentop-local` distribution with `pipx install .` or `uv tool install .`. Either installer adds the `agentop` command.

Windows launchers in the source folder accept extra CLI flags. Double-click `agentop-tray.cmd`, `agentop-zh.cmd`, `codex-zh.cmd`, `demo.cmd` or `showcase.cmd`.

</details>

## Connect your tools

Run `python agentop.pyz --open` to discover installed CLIs, even when their apps are closed. Already signed in? Enabled Codex and Antigravity clients query their providers. Claude Code needs a one-time status line setup. A removed service stays off. To choose services manually, start with `--no-discover`.

| Source | How it connects | What you see |
| --- | --- | --- |
| **Claude Code** | The dashboard gives you a `statusLine` setup command for its port. Use `--watch` or `--claude-logs` for JSONL sessions. | Reported 5-hour and weekly windows, reset times and session estimates |
| **Codex** | App Server calls `account/rateLimits/read` and, when available, `account/usage/read`. Use `--watch` for session logs. | Available quota windows, weekly forecast, daily token history and session usage |
| **Antigravity** | Local `agy usage --json` | Remaining quota and reset times by model group, including shared pools |
| **API clients** | `agentop run` or `--proxy` for OpenAI- or Anthropic-compatible requests | Per-session token rates, cache hits, estimated cost and blocked retries |

**Missing a client?** Install its CLI. An editor extension or Windows script alone may be insufficient. Set `AGENTOP_CODEX_BIN`, `AGENTOP_AGY_BIN` or `AGENTOP_CLAUDE_BIN` to an absolute path to a trusted executable (native `.exe` on Windows). Invalid overrides disable fallback lookup. Restart or choose **Add service → Scan again**.

## Dashboard and widget

### Will your quota last until reset?

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview-dark.png">
  <img src="docs/overview.png" alt="The dashboard compares three providers and estimates how long the remaining Codex quota will last.">
</picture>

The weekly forecast uses observed changes in Codex quota over the last 24 hours of the current cycle. The daily allowance shows how much you can use each day until reset. It never triggers a block.

### Which session keeps retrying?

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/breaker-dark.png">
  <img src="docs/breaker-light.png" alt="The api-build session has tripped. The dashboard shows blocked retries, remaining budgets and estimated savings.">
</picture>

Compare session budgets, cache savings, estimated savings from blocked retries and context use. After fixing the error, choose **Resume** to start a fresh budget and error window. The cumulative cost stays visible.

### Keep quotas in view

<p align="center">
  <img src="docs/tray-en.png" width="300" alt="Floating widget showing session activity, token and cost rates, quotas and reset countdowns.">
</p>

Drag the widget over your editor or use Picture-in-Picture in a supported browser. Windows also supports notifications and hiding the widget in the system tray. Preview it offline with `python agentop.pyz --showcase --tray --port 0`.

The widget requires Tk. If your Linux installation omits it, use `sudo apt install python3-tk` on Debian or Ubuntu, or `sudo dnf install python3-tkinter` on Fedora.

## Configuration

Examples use the installed `agentop` command. With the portable file, use `python agentop.pyz` instead.

<details>
<summary><b>Read logs, combine sources and forecast weekly Codex usage</b></summary>

| Goal | Command |
| --- | --- |
| Default subscription mode (auto-discover installed CLIs) | `agentop --open` |
| Skip auto-discovery, use manually chosen services only | `agentop --no-discover --open` |
| Query Antigravity & Codex CLIs for this run only | `agentop --agy-quota --codex-quota --open` |
| Read local Codex & Claude Code logs passively | `agentop --watch --open` |
| Watch only Claude Code JSONL transcripts (optional custom path) | `agentop --claude-logs --open` / `agentop --claude-logs /path/to/projects --open` |
| Combine passive local logs + active API proxy in one panel | `agentop --watch --proxy --open` |
| Preload today's local usage since midnight + Codex quotas | `agentop --watch --since-midnight --codex-quota --open` |

- **Claude Code logs**<br>
  Automatically discovers `$CLAUDE_CONFIG_DIR/projects` (default `~/.claude/projects`, up to depth 4 including `subagents/agent-*.jsonl` and 1h/5m prompt cache writes) when `--watch` or `--claude-logs` is used, or pass an explicit directory via `--claude-logs DIR`.
- **Codex logs**<br>
  Scans `$CODEX_HOME/sessions` (default `~/.codex/sessions`, override via `--watch "/path/to/sessions"`), tailing up to 64 recent `rollout-*.jsonl` files across active date folders (32 MiB cap per file with `--since-midnight`).
- **Weekly projection**<br>
  Computed from net percentage changes over the past 24 hours within the active reset cycle once observations span at least an hour and usage increases by at least one percentage point. Daily token counts are separate from this projection.
- **Daily budget pacing**<br>
  Spreads remaining quota evenly until reset as guidance only. The daily suggestion never trips the breaker.
- **Unified mode**<br>
  Within the in-memory window of 8,192 IDs or log increments, when both sources share a provider and response ID, the proxy takes precedence and the mirrored log usage is counted once. Without a shared ID, matching by time or token count could discard legitimate calls. Watch only directories outside the proxy traffic in that case. Read-only alerts require manual intervention.
- **Forecast across restarts**<br>
  Run `agentop --forecast-history work --open`. Add `--codex-quota` in proxy or log mode. Use a distinct local alias per account and workspace (1–48 ASCII letters, digits, underscores or hyphens). The app cannot detect account changes. The default is memory only.
- **Cache**<br>
  This opt-in feature stores only Codex quota timestamps, remaining percentages and reset times in `forecast/` under the configuration directory. Successful syncs retain the latest 24 hours within the current reset cycle. Write failures fall back to memory. Remove this folder after exiting to clear the cache.

</details>

<details>
<summary><b>Set up the Claude Code <code>statusLine</code></b></summary>

Use the command shown in your dashboard to set up 5-hour and weekly reporting. For the default port, run the following command.

```sh
agentop --install-claude-status --port 8787
```

- **Safe by default**<br>
  `--install-claude-status` **refuses to overwrite an existing custom `statusLine`** in `$CLAUDE_CONFIG_DIR/settings.json` (default `~/.claude/settings.json`), leaving your existing setup untouched and prompting for manual configuration instead.
- Use `--port 8790` with `agentop-zh.cmd` and `agentop-tray.cmd`. Otherwise use the command generated by the open panel. Run `agentop --remove-claude-status` to remove only the managed hook.

**Manual setup in `~/.claude/settings.json`**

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
<summary><b>Route API requests through <code>agentop run</code> or a shared proxy</b></summary>

### Launch a client

`agentop run` launches an ephemeral loopback proxy and dashboard (or attaches to an existing proxy via `--attach`), injects `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`, and `OPENAI_API_BASE` into the child process, and propagates the child's exact exit code.

With `--attach`, the shared proxy sets the budget and error limits. Each invocation gets its own name by default, such as `codex-8a27bdf80361`. Reusing an explicit `-s` name shares both counters.

```sh
# Ephemeral proxy + open browser dashboard for a single API-key agent
agentop run --budget 2 --error-limit 5 --window 180 --open -- claude "fix failing tests"

# Attach multiple agents to one shared proxy (`agentop --proxy --proxy-port 8788 --open`)
agentop run -s backend --attach http://127.0.0.1:8788 -- codex
agentop run -s docs    --attach http://127.0.0.1:8788 -- aider
```

### Connect other providers

Run the proxy standalone, or combine `--watch --proxy` to monitor local subscription logs and active API traffic on the same dashboard. This example routes OpenAI-compatible requests to DeepSeek.

```sh
agentop --watch --proxy --openai-base https://api.deepseek.com --proxy-port 8788 --port 8789 --open
```

Point your OpenAI-compatible client at `http://127.0.0.1:8788/s/<session-name>/v1` or use `http://127.0.0.1:8788/v1` with `X-Agentop-Session: <session-name>`. Use the selected provider’s credentials. Use a distinct session name per agent to isolate budgets.

| Provider | `--openai-base` | Notes |
| --- | --- | --- |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) | `https://api.openai.com/v1` | Default upstream (flag optional) |
| [Gemini API](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai` | OpenAI-compatible endpoint with Gemini key |
| [DeepSeek](https://api-docs.deepseek.com/) | `https://api.deepseek.com` | Use DeepSeek API key |
| [OpenRouter](https://openrouter.ai/docs/quickstart) | `https://openrouter.ai/api/v1` | Include provider prefix in model ID |
| [Qwen / Model Studio](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope) | `https://WORKSPACE_ID.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | Replace workspace & region with your console URL |
| [Ollama](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1` | Local Ollama server |

- **Anthropic Messages**<br>
  Set Base URL to `http://127.0.0.1:8788/s/docs` (client appends `/v1/messages`). Customize upstream origin via `--anthropic`.
- **OpenAI Responses**<br>
  Set Base URL to `http://127.0.0.1:8788/s/test/v1` (client appends `/responses`).
- **Safety note**<br>
  Always stop old client traffic before switching `--openai-base` so credentials are never forwarded to a different vendor.
- **Limits**<br>
  Supports uncompressed JSON `POST` bodies up to 16 MiB (both `Content-Length` and `Transfer-Encoding: chunked`), JSON or SSE responses, automatic `stream_options.include_usage` injection for streaming Chat Completions, and unmetered passthrough for `/v1/messages/count_tokens`, `/v1/responses/input_tokens`, and `GET /v1/models`.

</details>

<details>
<summary><b>Set model rates, budgets and repeat-error limits</b></summary>

Prices are estimates. Provider, cache duration, context length, tool fees and discounts can change your actual bill. Review the [price sources and limitations](docs/PRICING.md) and supply your own rates when needed.

To override or add rates, copy [prices.example.json](prices.example.json) to `prices.json` and specify `[input, cache_read, output, cache_write]` in **USD per 1,000,000 tokens**.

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

**Circuit breaker rules**
- **Budget breaker (`--budget`)**<br>
  Settles spend after each response and rejects the next request on that session with `403 agentop_paused` once reached.
- **Repeat-error breaker (`--error-limit` / `--window`)**<br>
  By default, the proxy blocks the retry that reports the fifth matching tool error in 180 seconds.
- **Resume**<br>
  Press `r` twice in the TUI (or click Resume in the web dashboard) to start a fresh budget & error window while keeping cumulative spend intact.
- **Capacity and lifetime**<br>
  A process keeps up to 512 sessions. Paused and tripped sessions stay until explicitly resumed. When no slot can be reclaimed, new requests are refused. Exiting clears budgets and pauses.

</details>

<details>
<summary><b>Language, keyboard shortcuts, preferences, build and test commands</b></summary>

### Language Auto-Detection

`agentop` auto-detects English (`en`) or Simplified Chinese (`zh`) using `--lang <en|zh>` first, then `AGENTOP_LANG`, `LC_ALL` / `LC_MESSAGES` / `LANG` and finally the OS UI locale (Windows `GetUserDefaultUILanguage()` / POSIX locale). Set `AGENTOP_LANG=en` or `AGENTOP_LANG=zh` in your shell profile to pin your preferred default.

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
- **Windows** `%APPDATA%/agentop/sources.json`
- **macOS / Linux** `$XDG_CONFIG_HOME/agentop/sources.json` (default `~/.config/agentop/sources.json`)

### Build & Test

```sh
# Run the full offline test suite
python -m unittest discover -s tests -v

# Build a single-file portable zipapp (Python 3.11+ required to run)
python scripts/build.py dist/agentop.pyz
python -I dist/agentop.pyz --version
```

</details>

## Privacy and local access

The dashboard and proxy listen on separate ports on `127.0.0.1`. There is no per-user sign-in. **Use a single-user workstation and never forward these ports to a network.** Other processes on the same machine can read session status and use the controls.

- **Storage**<br>
  Costs and error counts stay in memory. agentop does not save prompts, completions or credentials. Manual service choices and optional forecast samples are stored locally. The app bundles its own assets and sends no analytics.
- **Network**<br>
  Live quota checks can contact providers through their CLIs. The proxy forwards payloads and authorization headers to the upstreams you configure. Use trusted addresses. Remote upstreams require HTTPS. The proxy rejects browser `Origin` requests and strips local browser headers.
- **Discovery**<br>
  The app skips the current directory, UNC paths and Windows script wrappers. It does not verify publisher signatures. Use trusted installation directories and PATH entries.
- **Dashboard**<br>
  Controls validate `Host`, `Origin` and `Sec-Fetch-Site`, enforce a strict CSP, require `X-Agentop: 1` for `POST` and limit control bodies to 2 KiB.

See [SECURITY.md](SECURITY.md) for the threat model and private reporting process.

<details>
<summary><b>How data reaches the terminal, dashboard and widget</b></summary>

```mermaid
flowchart LR
    API["API-key clients"] --> Proxy["Local proxy :8788<br/>Session budgets and retry limits"]
    Clients["Claude Code / Codex / agy"] --> Readers["CLI quotas and optional log readers"]
    Proxy --> Engine["In-memory accounting"]
    Readers --> Engine
    Engine --> Terminal["Terminal"]
    Engine --> Panel["Dashboard :8787"]
    Engine --> Widget["Desktop widget"]
```

</details>

## Contributing

[Request an integration](https://github.com/fishknowit/agentop/issues/new?template=agent_request.md) for Gemini CLI, OpenCode, Cursor, Windsurf, Aider or another agent. See the [request template](.github/ISSUE_TEMPLATE/agent_request.md) or the [contributor guide](CONTRIBUTING.md) to add an adapter yourself.

[MIT license](LICENSE) · [Brand credits](docs/BRANDS.md) · [Project website](https://fishknowit.github.io/agentop/?lang=en)
