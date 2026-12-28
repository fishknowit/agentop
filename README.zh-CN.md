<div align="center">

<h1><img src="agentop/static/favicon.svg" width="36" alt="" align="absmiddle"> agentop</h1>

**AI 编程助手的 htop**<br>
在同一面板查看 Claude Code、Codex 和 Antigravity 的额度，跟踪会话消耗与异常重试。

**[在线体验](https://fishknowit.github.io/agentop/?lang=zh#demo)** · **[下载单文件版](https://github.com/fishknowit/agentop/releases/download/v0.5.1/agentop.pyz)** · [项目官网](https://fishknowit.github.io/agentop/?lang=zh) · [English](README.md)

![四个模拟会话并行运行，api-build 触及 2 美元预算后，代理拦截了下一次重试。](demo.gif)

<sub>10 秒模拟演示 · 一个会话反复遇到 TS2322 编译错误，费用达到 2 美元后，代理拦截下一次重试。其余三个会话继续运行。</sub>

</div>

## 快速开始

**Windows · macOS · Linux** &nbsp; / &nbsp; Python 3.11+ &nbsp; / &nbsp; 运行时仅用标准库 &nbsp; / &nbsp; [MIT](LICENSE)

可以直接用模拟数据[在线体验](https://fishknowit.github.io/agentop/?lang=zh#demo)。要在本机试用，请下载 [agentop.pyz](https://github.com/fishknowit/agentop/releases/download/v0.5.1/agentop.pyz)，在下载目录打开终端，运行下方命令。

```sh
python agentop.pyz --showcase --open --port 0 --lang zh
```

这条命令用模拟数据展示 Claude Code、Codex 和 Antigravity 的额度，无需账号或 API 密钥。部分系统需将 `python` 换成 `python3`。切换模式前，在终端按 `q` 或 `Ctrl+C` 退出。

| 想体验什么 | 终端命令 |
| --- | --- |
| 观看第 15 秒触及预算、第 16 秒拦截重试的离线演示 | `python agentop.pyz --demo` |
| 查看自己的订阅额度 | `python agentop.pyz --open` |
| 在编辑器上方常驻额度浮窗 | `python agentop.pyz --tray` |
| 监听本机 Codex 和 Claude Code 会话 | `python agentop.pyz --watch --open` |
| 为使用兼容 API 密钥的客户端设置 2 美元预算 | `python agentop.pyz run --budget 2 --open -- claude "fix failing tests"` |

> **哪些请求能拦截？** 读取日志只能告警。熔断器仅拦截经过本地代理的受支持请求，使用订阅账号登录的客户端可能绕过代理。费用在每次响应后[按用量估算](docs/PRICING.md)，单次调用可能超出剩余预算，缺少用量数据也可能导致熔断延迟。

[安装指南](https://fishknowit.github.io/agentop/?lang=zh#install) · [v0.5.1 公开测试版与校验文件](https://github.com/fishknowit/agentop/releases/tag/v0.5.1) · [进阶配置](#进阶配置) · [安全说明](SECURITY.md)

<details>
<summary><b>从源码运行或安装 <code>agentop</code> 命令</b></summary>

克隆仓库或解压[源码 ZIP](https://github.com/fishknowit/agentop/releases/download/v0.5.1/agentop-0.5.1-source.zip)。进入包含 `pyproject.toml` 的文件夹，运行 `python -m agentop --demo`，或用 `pipx install .` 或 `uv tool install .` 安装发行包 `agentop-local`。安装后即可使用 `agentop` 命令。

Windows 用户也可以双击源码目录中的 `agentop-tray.cmd`、`agentop-zh.cmd`、`codex-zh.cmd`、`demo.cmd` 或 `showcase.cmd`。这些启动脚本都支持传入额外参数。

</details>

## 接入本机工具

运行 `python agentop.pyz --open` 时，程序会查找已安装的命令行客户端，不用提前打开应用。登录后，已启用的 Codex 和 Antigravity 会通过本机客户端查询额度。Claude Code 需先配置一次状态栏。手动移除的服务会保持关闭。如需自行选择服务，请在启动时加上 `--no-discover`。

| 数据源 | 如何接入 | 可以看到什么 |
| --- | --- | --- |
| **Claude Code** | 按面板给出的命令配置对应端口的 `statusLine`。用 `--watch` 或 `--claude-logs` 读取 JSONL 会话日志。 | 客户端上报的 5 小时和周额度、重置时间、会话费用估算 |
| **Codex** | 通过 App Server 调用 `account/rateLimits/read`，可用时还会调用 `account/usage/read`。用 `--watch` 读取会话日志。 | 可用的额度窗口、周额度预测、每日 Token 历史和会话用量 |
| **Antigravity** | 本机 `agy usage --json` | 各模型组的剩余额度、共享额度池和重置时间 |
| **API 客户端** | 使用 `agentop run` 或 `--proxy` 转发兼容 OpenAI 或 Anthropic 的请求 | 各会话的 Token 消耗速率、缓存命中率、预估费用和重试拦截记录 |

**检测不到客户端？** 请先确认已安装命令行工具。仅有编辑器扩展或 Windows 脚本可能无法识别。可设置 `AGENTOP_CODEX_BIN`、`AGENTOP_AGY_BIN` 或 `AGENTOP_CLAUDE_BIN`，指向可信可执行文件的绝对路径（Windows 需要原生 `.exe`）。路径无效时程序不会改用同名工具。安装后可重启，或在「添加服务」中点击「重新检测」。

## 网页面板和桌面浮窗

### 剩余额度能撑到下次重置吗？

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview-zh-dark.png">
  <img src="docs/overview-zh.png" alt="面板展示三个客户端的订阅额度，并根据消耗速度估算 Codex 剩余额度还能用多久。">
</picture>

周额度预测采用 Codex 当前重置周期内最近 24 小时的额度变化。每日建议用量将剩余额度均匀分配到重置时刻，仅供参考，不会触发熔断。

### 哪个会话一直在重试？

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/breaker-zh-dark.png">
  <img src="docs/breaker-zh-light.png" alt="api-build 已触发熔断，面板展示拦截记录、各会话预算与估算节省金额。">
</picture>

对照各会话的预算、缓存节省、预估拦截节省和上下文占比。修复问题后点击「恢复」，即可重置本轮预算和错误计数，累计费用仍保留。

### 写代码时也能随时看额度

<p align="center">
  <img src="docs/tray.png" width="300" alt="桌面置顶浮窗显示活跃会话数、Token 消耗速率、费用、额度与重置倒计时。">
</p>

可将浮窗拖到编辑器旁，或在支持画中画的浏览器里打开小窗。Windows 还支持系统通知和托盘隐藏。运行 `python agentop.pyz --showcase --tray --port 0` 即可离线预览。

桌面浮窗需要 Tk。若 Linux 系统的 Python 未自带 Tk，Debian 和 Ubuntu 可运行 `sudo apt install python3-tk`，Fedora 可运行 `sudo dnf install python3-tkinter`。

## 进阶配置

以下示例使用安装后的 `agentop` 命令。单文件版请将命令开头的 `agentop` 换成 `python agentop.pyz`。

<details>
<summary><b>读取本地日志、合并用量与预测 Codex 周额度</b></summary>

| 使用场景 | 命令 |
| --- | --- |
| 默认订阅模式（自动发现本机已安装 CLI） | `agentop --open` |
| 跳过自动发现，仅启用手动选择的服务 | `agentop --no-discover --open` |
| 仅本次运行查询 Antigravity 与 Codex 额度 | `agentop --agy-quota --codex-quota --open` |
| 被动读取本机 Codex 与 Claude Code 日志 | `agentop --watch --open` |
| 仅监听 Claude Code JSONL 日志（支持自定义目录） | `agentop --claude-logs --open` / `agentop --claude-logs /path/to/projects --open` |
| 同一面板同时开启本地日志监听与主动代理 | `agentop --watch --proxy --open` |
| 回读今日零点以来的本机消耗 + 官方额度 | `agentop --watch --since-midnight --codex-quota --open` |

- **Claude Code 日志**<br>
  使用 `--watch` 或 `--claude-logs` 时自动读取 `$CLAUDE_CONFIG_DIR/projects`（默认 `~/.claude/projects`，支持至第 4 层含 `subagents/agent-*.jsonl` 子代理日志与 1h/5m 缓存写入计费），也可通过 `--claude-logs DIR` 指定自定义目录。
- **Codex 日志**<br>
  默认扫描 `$CODEX_HOME/sessions`（或 `~/.codex/sessions`，可用 `--watch "/路径"` 覆盖），跟踪活跃日期目录中最近 24 小时修改的最多 64 个 `rollout-*.jsonl` 文件（`--since-midnight` 单文件上限 32 MiB）。
- **周额度预测**<br>
  基于当前重置周期内最近 24 小时的净消耗折算日均速度（样本跨度需满 1 小时且净消耗至少 1 个百分点）。每日 Token 数单独显示，不参与额度预测。
- **每日预算建议**<br>
  将当前剩余额度均匀分摊至重置时刻，仅供参考，不触发熔断。
- **混合模式**<br>
  进程内按厂商和共同响应 ID 去重，代理记录优先（最近 8,192 个标识或日志增量），同一条日志用量不重复累计。没有共同 ID 时不会按时间或 Token 数猜测。为避免叠加，建议只监听未经过代理的日志目录。只读告警需要自行检查正在执行的任务。
- **跨重启预测**<br>
  运行 `agentop --forecast-history work --open`。开启日志或代理时还需加 `--codex-quota`。为每个账号和工作区使用不同的本地别名（1–48 位英文字母、数字、下划线或连字符），程序不会自动识别账号切换。默认仅使用内存。
- **缓存**<br>
  仅在启用后把 Codex 官方同步的采样时间、剩余百分比和重置时间写到配置目录的 `forecast/`。成功同步后保留同周期最近 24 小时的样本，写入失败时回退内存。退出程序后可移除该目录清空缓存。

</details>

<details>
<summary><b>Claude Code <code>statusLine</code> 状态栏配置与排查</b></summary>

请用面板给出的命令配置 Claude Code 的 5 小时和周额度上报。使用默认端口时，运行以下命令。

```sh
agentop --install-claude-status --port 8787
```

- **默认不覆盖已有配置**<br>
  若 `$CLAUDE_CONFIG_DIR/settings.json`（默认 `~/.claude/settings.json`）中已存在自定义 `statusLine`，`--install-claude-status` 会**拒绝覆盖并安全退出**，原样保留你的自定义配置并提示手动集成方式。
- 使用 `agentop-zh.cmd` 或 `agentop-tray.cmd` 时端口为 `8790`，其他启动方式以面板生成的命令为准。如需仅卸载 agentop 添加的钩子，运行 `agentop --remove-claude-status`。

**手动配置 `~/.claude/settings.json`**

```json
{
  "statusLine": {
    "type": "command",
    "command": "agentop --claude-status --port 8787"
  }
}
```

若使用单文件 `.pyz` 版，可将 `command` 改为 `"python \"/绝对路径/agentop.pyz\" --claude-status --port 8787"`。状态栏进程仅向 `127.0.0.1` 推送 5h/7d 已用百分比与重置时间戳。参考 [Claude Code 状态栏文档](https://code.claude.com/docs/en/statusline)。

</details>

<details>
<summary><b>通过 <code>agentop run</code> 或共享代理接入多家 API</b></summary>

### 启动客户端

`agentop run` 会启动临时本地回环代理与面板（或通过 `--attach` 复用已有代理），自动向子进程注入 `ANTHROPIC_BASE_URL`、`OPENAI_BASE_URL` 与 `OPENAI_API_BASE`，并原样透传子进程退出码。

使用 `--attach` 时由共享代理设置预算和错误阈值。不同终端默认获得独立会话名，例如 `codex-8a27bdf80361`。显式重复使用相同的 `-s` 会合并预算与错误计数。

```sh
# 为单个 API Key 智能体启动临时代理并打开浏览器面板
agentop run --budget 2 --error-limit 5 --window 180 --open -- claude "fix failing tests"

# 将多个智能体接入同一个共享代理（先启动 agentop --proxy --proxy-port 8788 --open）
agentop run -s backend --attach http://127.0.0.1:8788 -- codex
agentop run -s docs    --attach http://127.0.0.1:8788 -- aider
```

### 接入其他服务商

既可独立启动代理，也可使用 `--watch --proxy` 在同一面板中同时监听本机订阅日志与代理流量。下面的命令将兼容 OpenAI 的请求转发到 DeepSeek。

```sh
agentop --watch --proxy --openai-base https://api.deepseek.com --proxy-port 8788 --port 8789 --open
```

将兼容 OpenAI 的客户端 Base URL 指向 `http://127.0.0.1:8788/s/<会话名>/v1`，或使用 `http://127.0.0.1:8788/v1` 并传入请求头 `X-Agentop-Session: <会话名>`。使用对应服务商的凭据。不同终端使用不同会话名即可独立核算预算。

| 厂商 / 服务 | `--openai-base` | 配置说明 |
| --- | --- | --- |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) | `https://api.openai.com/v1` | 默认上游，可省略参数 |
| [Gemini API](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai` | 使用 Gemini API Key 的 OpenAI 兼容接口 |
| [DeepSeek](https://api-docs.deepseek.com/) | `https://api.deepseek.com` | 使用 DeepSeek API Key |
| [OpenRouter](https://openrouter.ai/docs/quickstart) | `https://openrouter.ai/api/v1` | 模型 ID 需包含厂商前缀 |
| [通义千问 / 阿里云百炼](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope) | `https://WORKSPACE_ID.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | 请替换为控制台对应区域与工作空间地址 |
| [Ollama](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1` | 本机 Ollama 服务 |

- **Anthropic Messages**<br>
  客户端 Base URL 填写 `http://127.0.0.1:8788/s/docs`（客户端自动拼接 `/v1/messages`），可用 `--anthropic` 指定上游源。
- **OpenAI Responses**<br>
  客户端 Base URL 填写 `http://127.0.0.1:8788/s/test/v1`（客户端自动拼接 `/responses`）。
- **安全提示**<br>
  切换上游地址前请先停止旧客户端流量，避免将密钥转发给其他厂商。
- **格式说明**<br>
  支持不超过 16 MiB 的未压缩 JSON `POST`（兼容 `Content-Length` 与 `Transfer-Encoding: chunked`）及 JSON/SSE 响应。Chat Completions 流式请求会自动补全 `stream_options.include_usage`，并透传 `/v1/messages/count_tokens`、`/v1/responses/input_tokens` 与 `GET /v1/models`。

</details>

<details>
<summary><b>设置模型费率、会话预算与重复报错阈值</b></summary>

内置费率用于估算，实际费用可能受销售渠道、缓存时长、上下文长度、工具费用和折扣影响。请查看[费率来源和适用范围](docs/PRICING.md)，并按自己的合同配置。

如需覆盖或新增费率，复制 [prices.example.json](prices.example.json) 为 `prices.json`，按 `[普通输入, 缓存读取, 输出, 缓存写入]` 顺序填写 **美元 / 百万 Token**。

```sh
agentop --proxy --port 8789 --prices prices.json --budget 2 --window 180 --error-limit 5 --open
```

**费率匹配顺序**
1. 自定义完整 ID 精确匹配，区分大小写，保留厂商前缀。
2. `:free` 后缀按免费计算。
3. 以 `*` 结尾的自定义前缀规则，最长优先。单独配置 `gpt-5` 不会修改 `gpt-5-mini`，需要覆盖同系列可用 `gpt-5-*`。
4. 内置标准化 ID 和最长分隔符前缀。
5. 自定义全局 `*` 兜底。
6. 示例费率 `[2.5, 0.25, 10.0, 3.125]`。

**熔断规则**
- **费用超限熔断（`--budget`）**<br>
  每次响应后结算，达到上限后同会话下一次请求返回 `403 agentop_paused`。
- **重复报错熔断（`--error-limit` / `--window`）**<br>
  默认情况下，代理会拦截 180 秒内第 5 次报告同类工具错误的重试请求。
- **恢复会话**<br>
  终端连按两次 `r`（或在网页点击「恢复」）会重置本轮预算与报错计数，同时保留累计花费。
- **容量与时效**<br>
  单个进程最多保留 512 个会话。已暂停或熔断的会话会保留到手动恢复。无可回收名额时拒绝新请求。退出程序后预算和暂停状态会清空。

</details>

<details>
<summary><b>语言设置、终端快捷键、偏好文件、构建与测试</b></summary>

### 自动语言检测

`agentop` 选择中文（`zh`）或英文（`en`）时，优先使用 `--lang <zh|en>`，其次是 `AGENTOP_LANG` 和 `LC_ALL` / `LC_MESSAGES` / `LANG`，最后检查操作系统界面语言（Windows `GetUserDefaultUILanguage()` / POSIX locale）。可在 Shell 配置中设置 `AGENTOP_LANG=zh` 或 `AGENTOP_LANG=en` 固定默认语言。

### 终端快捷键

| 按键 | 操作 |
| --- | --- |
| `↑` / `↓` 或 `k` / `j` | 选择会话 |
| `s` | 切换排序方式（默认 / 花费 / 美元每分 / Token 每分 / 错误数） |
| `g` / `t` | 切换 Braille 点阵 / 方块图，或切换 `60s` / `60m` 窗口 |
| `u` / `l` | 刷新订阅额度 / 切换终端语言（中 / 英） |
| `p` / 连按两次 `r`（或 `Enter`/`y`） | 暂停会话 / 确认恢复（开启新一轮预算与错误计数） |
| 连按两次 `a` / `Esc` | 确认只读告警 / 关闭弹窗 |
| `?` / `d` / `q` | 打开快捷键帮助 / 重播离线熔断演示 / 退出 |

### 服务偏好文件

服务偏好文件 `sources.json` 仅保存手动添加和移除的服务名称。可选的额度预测缓存单独存放。
- **Windows** `%APPDATA%/agentop/sources.json`
- **macOS / Linux** `$XDG_CONFIG_HOME/agentop/sources.json`（默认 `~/.config/agentop/sources.json`）

### 构建与离线测试

```sh
# 运行全部离线单元测试（无需任何账号或密钥）
python -m unittest discover -s tests -v

# 打包为单文件便携版（运行仍需 Python 3.11+）
python scripts/build.py dist/agentop.pyz
python -I dist/agentop.pyz --version
```

</details>

## 隐私和本地访问

面板和代理分别监听 `127.0.0.1` 的不同端口，不提供独立用户登录。同机其他进程可以读取会话状态和操作面板。**请在单用户电脑上运行，不要把这些端口转发到局域网或公网。**

- **保存内容。** 费用和错误计数只在内存中保存。agentop 不保存提示词、模型回复或凭据。手动选择的服务和可选的额度预测样本保存在本机。程序内置静态资源，不上报使用统计。
- **网络访问。** 查询实时额度时，本机 CLI 可能连接对应服务商。代理会把请求内容和认证头发往配置的上游，请只使用可信地址。非回环上游要求 HTTPS。代理拒绝带浏览器 `Origin` 的请求，并移除本地浏览器请求头。
- **客户端检测。** 自动检测时跳过当前目录、网络共享和 Windows 包装脚本。程序不验证软件发布者签名，请只使用可信的安装目录和 PATH。
- **网页控制。** 面板校验 `Host`、`Origin` 和 `Sec-Fetch-Site`，启用严格 CSP。控制接口要求 `POST` 携带 `X-Agentop: 1`，请求体上限为 2 KiB。

威胁模型和私密报告安全问题的流程见 [SECURITY.md](SECURITY.md)。

<details>
<summary><b>数据如何到达终端、网页和桌面浮窗</b></summary>

```mermaid
flowchart LR
    API["API 密钥客户端"] --> Proxy["本地代理 :8788<br/>会话预算与重试限制"]
    Clients["Claude Code / Codex / agy"] --> Readers["CLI 额度和可选日志监听"]
    Proxy --> Engine["内存核算"]
    Readers --> Engine
    Engine --> Terminal["终端"]
    Engine --> Panel["网页面板 :8787"]
    Engine --> Widget["桌面浮窗"]
```

</details>

## 参与贡献

想接入 Gemini CLI、OpenCode、Cursor、Windsurf、Aider 或其他工具？欢迎[提交适配需求](https://github.com/fishknowit/agentop/issues/new?template=agent_request.md)，也可以参考[需求模板](.github/ISSUE_TEMPLATE/agent_request.md)和[贡献指南](CONTRIBUTING.md)自行添加适配器。

[MIT 协议](LICENSE) · [品牌和图标说明](docs/BRANDS.md) · [项目官网](https://fishknowit.github.io/agentop/?lang=zh)
