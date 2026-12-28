# Security Policy

This guide describes what agentop stores, which processes can reach its controls, and which actions the proxy can block.

## Security Architecture & Guarantees

| Guarantee | Implementation |
| --- | --- |
| **Loopback-only binding** | Both the dashboard (`Panel`) and the optional API proxy (`Gateway`) bind strictly to `127.0.0.1` (`LocalServer`) on separate ports. Control APIs never share the proxy listener port. |
| **Local storage** | Session costs and error counts stay in memory. The app does not save prompts, responses or credentials. `sources.json` holds manual provider choices. The optional `--forecast-history PROFILE` cache stores weekly quota samples under a digest of a user-chosen local alias. Samples contain only a timestamp, percentage remaining and reset time. Use separate aliases for each account or workspace. See the status line setup below for changes to Claude Code settings. |
| **CSRF, Host, Origin & CSP hardening** | Every dashboard request validates a single exact `Host` header (`127.0.0.1:<port>` or `localhost:<port>`), rejects cross-site/same-site `Sec-Fetch-Site` and mismatched `Origin` headers, and sets strict response headers (`Content-Security-Policy: default-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: no-store`). All state-changing `POST` endpoints require `X-Agentop: 1` and enforce a 2 KiB body cap. |
| **No open-relay proxy** | The API gateway rejects any request carrying a browser `Origin` header, strips hop-by-hop and local browser headers (`Cookie`, `Referer`, `Origin`, etc.), enforces a 16 MiB uncompressed JSON payload cap with a single `Content-Length` header, and only forwards to operator-configured upstream origins. Non-loopback upstreams require HTTPS. |
| **Client discovery** | The app checks absolute PATH entries, common installation directories and per-provider overrides. It skips relative paths, the current directory, UNC paths and Windows script wrappers during discovery. It does not authenticate publishers. Only use trusted install paths. Use `--no-discover` to skip automatic additions. |
| **Zero telemetry & zero third-party dependencies** | The runtime uses only the Python 3.11+ standard library and ships all UI assets and icons locally. `agentop` never phones home, loads external CDNs, or sends analytics. |

## Threat Model & Operator Responsibilities

- **Single-user loopback trust boundary:** `agentop` is designed for single-user developer workstations. The loopback dashboard (`127.0.0.1:<port>`) has no per-user authentication—any local process running on the same machine can connect to read session status or pause/resume sessions. **Never expose or port-forward `agentop` ports to a LAN, Docker bridge, or public network.**
- **Proxy upstreams:** In `--proxy` and `agentop run` modes, `agentop` forwards your client's authorization headers and request payloads to the upstream URL you configure. Only point `--openai`, `--openai-base`, or `--anthropic` at trusted endpoints, and stop existing clients before switching upstreams so credentials are never sent to the wrong provider.
- **Claude Code status line:** `--install-claude-status` edits `$CLAUDE_CONFIG_DIR/settings.json` (default `~/.claude/settings.json`) and refuses to overwrite an existing custom `statusLine` (leaving custom setups untouched). The status helper transmits only 5-hour and 7-day usage percentages and reset timestamps to `127.0.0.1`.
- **Circuit breaker scope:** Budget enforcement settles after each response and blocks subsequent requests; a single request can exceed the remaining budget. If the provider omits usage data or prices differ, the estimate can be wrong. Stopping the process clears session budgets and breaker state. Read-only log watching (`--watch`) alerts only and cannot block requests.

## Supported Versions

Security fixes are applied to the latest release on the `main` branch.

| Version | Supported |
| --- | --- |
| Latest (`main`) | Yes |
| Older versions | No |

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

1. Use **GitHub Private Vulnerability Reporting** under the repository's **Security -> Advisories -> Report a vulnerability** tab.
2. Include:
   - Affected `agentop` version (`agentop --version`), OS, and Python version
   - The mode involved (default dashboard, `--watch`, `--proxy`, `agentop run`, `--tray`, or `--claude-status`)
   - Clear reproduction steps or a minimal proof of concept
   - Expected impact
3. **Never include real API keys, bearer tokens, session transcripts, or private provider responses** in your report.

We aim to acknowledge reports within **48 hours** and provide a fix or remediation plan within **7 days** for confirmed vulnerabilities.
