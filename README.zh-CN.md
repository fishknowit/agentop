<div align="center">

<h1><img src="agentop/static/favicon.svg" width="36" alt="" align="absmiddle"> agentop</h1>

**[English](README.md) · [简体中文](README.zh-CN.md)**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20(%E7%BA%AF%E6%A0%87%E5%87%86%E5%BA%93)-2ea44f)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Cross-Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-555555)](#10-秒快速体验)

<p align="center"><strong>AI 编程智能体的 htop —— 实时 Token 消耗、统一订阅额度倒计时与死循环自动熔断器。</strong></p>

<br>

![agentop 10 秒自动熔断终端演示](demo.gif)

*4 个并行智能体（`gpt-6.3-astra`、`claude-opus-5-6`、`claude-sonnet-5-6`、`gemini-4-neon`）→ `TS2322` 编译死循环导致费用飙升 → 触及 `$2.00` 瞬间自动熔断并拦停后续重试，其余 3 个会话不受影响。*<br>
<sub>10 秒加速演示版在第 5 秒触发熔断；交互运行 `agentop --demo` 按原速播放并于第 15 秒触发熔断。</sub>

</div>

---

## 10 秒快速体验

仅需 **Python 3.11+** —— **运行时零第三方依赖**。

在本仓库选择 **Code → Download ZIP**，解压并进入包含 `pyproject.toml` 的文件夹。也可在已有的本地克隆中运行。发行包名为 `agentop-local`，安装后使用 `agentop` 命令。

```sh
# 离线演示，无需账号或密钥
python -m agentop --demo

# 可选安装，安装后即可使用下文的 agentop 命令
pipx install .          # 或 uv tool install .

# 或者生成单文件版
python scripts/build.py dist/agentop.pyz
python dist/agentop.pyz --demo
```

### 日常一条命令速查

```sh
# 给任意 API Key 编程智能体（OpenAI / Anthropic 兼容接口）套上 $2.00 预算熔断器
agentop run --budget 2 --open -- claude "fix failing tests"
# 复用已启动的代理，默认每次启动独立计费
agentop run --attach http://127.0.0.1:8788 -- codex

# 被动监听订阅/OAuth 会话（本机日志 + 5h/7d 额度倒计时 + 网页总览）
agentop --watch --open

# 统一模式：同时被动监听本机订阅日志 + 启用主动 API 代理熔断器
agentop --watch --proxy --open

# 开启桌面置顶小浮窗
agentop --tray
```

> **API Key 与订阅/OAuth 路由边界：** `agentop run`（及 `--proxy`）通过注入本地回环的 `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` / `OPENAI_API_BASE` 主动守护 **API Key OpenAI/Anthropic 兼容请求**，触发阈值后返回 `403 agentop_paused` 拦停失控循环。若使用绕过自定义 Base URL 的订阅/OAuth 登录，请通过 `agentop --watch --open`（及 `--claude-logs`）被动监听本机会话日志与额度。
>
> **离线三厂商效果预览：** 运行 `agentop --showcase --open --port 0`（或 `agentop --showcase --tray --port 0`），即可用模拟数据预览 Claude Code、Antigravity 与 Codex 额度卡片，不触碰真实会话或 CLI。

---

## 为什么需要 agentop？

同时开着多个 AI 编程智能体写代码，不该像蒙着眼睛刷无限额信用卡：

- **按会话止损**。代理根据响应中上报的用量估算支出，预算耗尽后拒绝下一次请求，重复工具错误达到阈值时也会拒绝重试。只有流经代理的支持请求可以被拦截。
- **额度与预测**。订阅面板显示各客户端上报的额度和重置时间。Codex 周额度预测使用当前重置周期内最近 24 小时的百分比变化。
- **多端实时可视化** —— 同源数据同时驱动低开销终端 **TUI**、明暗自适应 **网页总览** 与桌面置顶 **小浮窗**。

### 同类工具客观对比

社区已有不少优秀工具各自专注不同方向，下表做如实对比：

| 核心能力 | **agentop** | `ccusage` | `CodexBar` | `Claude-Code-Usage-Monitor` | 各家 CLI `/stats` |
| --- | :---: | :---: | :---: | :---: | :---: |
| **主动 `403` 死循环与预算熔断拦截** | **支持**（`run` / `--proxy`） | 不支持 | 不支持 | 不支持 | 不支持 |
| **统一三厂商额度**（Claude + Codex + Antigravity） | **支持** | Claude & Codex 日志 | **支持**（20+ 厂商） | 仅 Claude | 各自独立 |
| **TUI + 网页总览 + 桌面置顶浮窗** | **三端全支持** | CLI 报表 / JSON / MCP | macOS 菜单栏 | 终端界面 | 仅单终端 |
| **跨平台**（Windows / macOS / Linux） | **全平台** | 全平台（Node/Bun） | macOS 原生 | 全平台（Python） | 全平台 |
| **零第三方运行时依赖** | **纯标准库 + `.pyz`** | Node/npm 依赖 | 原生 Swift 应用 | Python 依赖 | 内置 |
| **各自最擅长场景** | 零依赖实时防烧钱熔断 + 三端统一监控 | 历史账单统计、JSON 导出与 MCP 集成 | macOS 菜单栏原生体验与超广厂商覆盖 | Claude Code 深度消耗预测与终端报表 | 单终端零配置快速查看 |

---

## 界面预览

### 1. 多厂商订阅额度与周消耗预测 *（明暗自适应）*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/overview-zh-dark.png">
  <img src="docs/overview-zh.png" alt="agentop 中文网页总览，展示 Claude Code、Antigravity 和 Codex 额度窗口、5 小时进度条、周消耗预测与实时曲线">
</picture>

### 2. 实时熔断告警、会话监控与节省统计 *（明暗自适应）*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/breaker-zh-dark.png">
  <img src="docs/breaker-zh-light.png" alt="agentop 实时熔断网页看板，展示已熔断的 api-build 会话、拦截记录、缓存节省与拦截止损金额">
</picture>

*按会话追踪预算进度条、红色熔断横幅一键**恢复**、实时拦截事件流、提示词缓存净节省（`缓存节省`）、熔断预估止损（`拦截节省`）与上下文窗口占比（`上下文占比`）。*

### 3. 桌面置顶小浮窗

<p align="center">
  <img src="docs/tray.png" width="300" alt="中文桌面置顶浮窗，显示实时烧钱速率、各模型组剩余额度与重置倒计时">
</p>

支持自由拖动定位（也可用网页右上角的浏览器文档画中画按钮），内置实时烧钱条（`$/m`、`tok/m`、活跃数）、周/5 小时重置倒计时，触发熔断时自动弹出红色一键**恢复**条与 Windows 原生通知。Windows 用户可直接双击 `agentop-tray.cmd`（自动跟随系统语言，支持通知区托盘隐藏/恢复）、`agentop-zh.cmd`、`codex-zh.cmd`、`demo.cmd` 或 `showcase.cmd`——全部 `.cmd` 脚本均支持透传额外命令行参数（`%*`）。Linux 若系统 Python 未自带 Tk，请先安装一次（如 Debian/Ubuntu 执行 `sudo apt install python3-tk`，Fedora 执行 `sudo dnf install python3-tkinter`）。

---

## 工作原理

```mermaid
flowchart LR
    subgraph Agents["并行编程智能体"]
        A1["Claude Code / Codex / Aider<br/>（API Key · agentop run）"]
        A2["Claude Code / Codex / agy<br/>（订阅日志与官方额度）"]
    end

    subgraph Core["agentop（127.0.0.1 · 零外部依赖）"]
        GW["本地代理网关 :8788<br/>403 自动熔断器"]
        LW["只读日志监听<br/>与订阅额度采集"]
        ENG["内存核算引擎<br/>内置费率 · 缓存省钱 · 死循环检测"]
    end

    subgraph Views["三端实时视图"]
        V1["btop 风格 TUI<br/>Braille 曲线与熔断弹窗"]
        V2["网页总览 :8787<br/>明暗自适应 + 画中画"]
        V3["桌面置顶浮窗<br/>托盘图标与告警弹窗"]
    end

    A1 -->|"ANTHROPIC / OPENAI_BASE_URL"| GW --> ENG
    A2 -->|"只读 JSONL 与 CLI"| LW --> ENG
    ENG --> V1
    ENG --> V2
    ENG --> V3
```

---

## 支持的智能体与零侵入数据源

默认订阅模式在每次启动时查找已安装的命令行客户端，不用提前打开应用。检测后，已启用的 Codex 和 `agy` 会通过本机客户端查询额度。Claude Code 还需配置 `statusLine`。手动移除的服务会保持关闭。只有显式开启日志模式才会读取会话日志。

| 智能体 / 服务 | 零侵入数据来源 | 提供的监控能力 |
| --- | --- | --- |
| **Claude Code** | 被动读取 `$CLAUDE_CONFIG_DIR/projects`（默认 `~/.claude/projects`）JSONL 日志 + `statusLine` 事件 | 实时会话 Token/费用监控（`--watch` 或 `--claude-logs [DIR]`）+ 5h/7d 订阅额度倒计时（`agentop --install-claude-status --port 8787`） |
| **Codex CLI** | 被动读取 `$CODEX_HOME/sessions/**/rollout-*.jsonl` 日志 + Codex App Server | 按会话统计 Token 速率、缓存命中率、5h/7d 额度窗口及 7 日用量历史 |
| **Antigravity (`agy`)** | `agy usage --json` | Gemini 组与 Claude/GPT 共享池剩余比例与本地时区重置倒计时 |
| **通用本地代理** | `--proxy` 或 `agentop run`（支持 Anthropic、OpenAI、Gemini API、DeepSeek、通义千问、OpenRouter、Ollama） | 按会话实时计费、JSON/SSE 流式用量解析、超预算或重复报错自动返回 `403 agentop_paused` 熔断 |

**检测不到客户端时**，请先确认已安装命令行客户端。单独安装编辑器扩展或 Windows 脚本可能无法识别。可在启动前设置环境变量 `AGENTOP_CODEX_BIN`、`AGENTOP_AGY_BIN`、`AGENTOP_CLAUDE_BIN`，指向可信的可执行文件绝对路径（Windows 需要原生 `.exe`）。路径无效时不会改用同名程序。安装后可重启，或在「添加服务」中点击「重新检测」。

---

## 内置安全与隐私保障

以下说明适用于本地单用户工作站。

1. **单用户本地回环信任边界（`127.0.0.1`）** —— 面板服务（`Panel`）与 API 代理（`Gateway`）严格绑定在 `127.0.0.1` 的不同端口上，控制接口绝不与模型代理共用端口。回环接口面向单用户个人工作站，不设独立登录态：同机任意本机进程均可访问 `127.0.0.1:<port>`，**严禁将端口暴露或转发到局域网及公网**。
2. **零提示词、零对话、零凭据落盘** —— Token 计数、费用估算与报错签名仅驻留内存；请求体、回复内容与认证头绝不写入磁盘，HTTP 访问日志默认关闭。
3. **严格 CSRF、Host、Origin 与 CSP 防护** —— 控制接口校验唯一精确 `Host`/`Origin`/`Sec-Fetch-Site`，所有写操作强制要求 `X-Agentop: 1` 请求头与 2 KiB 请求体上限，并启用严格 CSP（`frame-ancestors 'none'`）。
4. **客户端路径**。自动检测会跳过当前目录、网络共享和 Windows 包装脚本。程序不验证软件发布者的签名，请只使用可信的安装目录和 PATH。
5. **杜绝开放代理（No Open Relay）** —— 代理上游仅由启动参数固定指定，非回环地址强制 HTTPS，自动剥离浏览器本地头（`Cookie`、`Origin`、`Referer`）并拒绝带 `Origin` 的代理请求。
6. **零第三方依赖与零遥测上报** —— 100% Python 3.11+ 标准库，静态资源与图标全部本地内置，无外部 CDN、无统计埋点、无外联上报。

完整的威胁模型与安全漏洞私密披露流程见 **[SECURITY.md](SECURITY.md)**。

---

## 进阶配置与参考手册

<details>
<summary><b><code>agentop run</code> 与多厂商代理路由（DeepSeek、Gemini、OpenRouter、通义千问、Ollama、Anthropic）</b></summary>

### 单命令包裹模式（`agentop run`）

`agentop run` 会启动临时本地回环代理与面板（或通过 `--attach` 复用已有代理），自动向子进程注入 `ANTHROPIC_BASE_URL`、`OPENAI_BASE_URL` 与 `OPENAI_API_BASE`，并原样透传子进程退出码。

使用 `--attach` 时由共享代理设置预算和错误阈值。不同终端默认获得独立会话名，例如 `codex-8a27bdf80361`。显式重复使用相同的 `-s` 会合并预算与错误计数。

```sh
# 为单个 API Key 智能体启动临时代理并打开浏览器面板
agentop run --budget 2 --error-limit 5 --window 180 --open -- claude "fix failing tests"

# 将多个智能体接入同一个共享代理（先启动 agentop --proxy --proxy-port 8788 --open）
agentop run -s backend --attach http://127.0.0.1:8788 -- codex
agentop run -s docs    --attach http://127.0.0.1:8788 -- aider
```

### 独立代理与统一混合模式

既可独立启动代理，也可使用 `--watch --proxy` 在同一面板中同时监听本机订阅日志与代理流量：

```sh
agentop --watch --proxy --openai-base https://api.deepseek.com --proxy-port 8788 --port 8789 --open
```

将 API 客户端的 Base URL 指向 `http://127.0.0.1:8788/s/<会话名>/v1`（或传入请求头 `X-Agentop-Session: <会话名>`），不同终端使用不同会话名即可独立核算预算。

| 厂商 / 服务 | `--openai-base` | 配置说明 |
| --- | --- | --- |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/) | `https://api.openai.com/v1` | 默认上游，可省略参数 |
| [Gemini API](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai` | 使用 Gemini API Key 的 OpenAI 兼容接口 |
| [DeepSeek](https://api-docs.deepseek.com/) | `https://api.deepseek.com` | 使用 DeepSeek API Key |
| [OpenRouter](https://openrouter.ai/docs/quickstart) | `https://openrouter.ai/api/v1` | 模型 ID 需包含厂商前缀 |
| [通义千问 / 阿里云百炼](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope) | `https://WORKSPACE_ID.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | 请替换为控制台对应区域与工作空间地址 |
| [Ollama](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1` | 本机 Ollama 服务 |

- **Anthropic Messages：** 客户端 Base URL 填写 `http://127.0.0.1:8788/s/docs`（客户端自动拼接 `/v1/messages`），可用 `--anthropic` 指定上游源。
- **OpenAI Responses：** 客户端 Base URL 填写 `http://127.0.0.1:8788/s/test/v1`（自动拼接 `/responses`）。
- **安全提示：** 切换上游地址前请先停止旧客户端流量，避免将密钥转发给其他厂商。
- **格式说明：** 支持不超过 16 MiB 的未压缩 JSON `POST`（兼容 `Content-Length` 与 `Transfer-Encoding: chunked`）及 JSON/SSE 响应；Chat Completions 流式请求会自动补全 `stream_options.include_usage`，并透传 `/v1/messages/count_tokens`、`/v1/responses/input_tokens` 与 `GET /v1/models`。

</details>

<details>
<summary><b>Claude Code <code>statusLine</code> 状态栏配置与排查</b></summary>

一条命令配置 Claude Code 5h/7d 额度上报：

```sh
agentop --install-claude-status --port 8787
```

- **默认不覆盖已有配置：** 若 `$CLAUDE_CONFIG_DIR/settings.json`（默认 `~/.claude/settings.json`）中已存在自定义 `statusLine`，`--install-claude-status` 会**拒绝覆盖并安全退出**，原样保留你的自定义配置并提示手动集成方式。
- 使用 `agentop-zh.cmd` 或 `agentop-tray.cmd` 时端口为 `8790`，其他启动方式以面板生成的命令为准；如需仅卸载 agentop 添加的钩子，运行 `agentop --remove-claude-status`。

**手动写入 `~/.claude/settings.json` 示例：**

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
<summary><b>内置 40+ 模型价格库、自定义 <code>prices.json</code> 与熔断参数调优</b></summary>

内置费率用于估算，实际费用可能受销售渠道、缓存时长、上下文长度、工具费用和折扣影响。请查看[费率来源和适用范围](docs/PRICING.md)，并按自己的合同配置。

如需覆盖或新增费率，复制 [prices.example.json](prices.example.json) 为 `prices.json`，按 `[普通输入, 缓存读取, 输出, 缓存写入]` 顺序填写 **美元 / 百万 Token**：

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

**熔断规则：**
- **费用超限熔断（`--budget`）：** 每次响应后结算，达到上限后同会话下一次请求返回 `403 agentop_paused`。
- **重复报错熔断（`--error-limit` / `--window`）：** 180 秒内第 5 次检测到同类工具错误时立即拦截触发重试的请求。
- **恢复会话：** 终端连按两次 `r`（或在网页点击「恢复」）会重置本轮预算与报错计数，同时保留累计花费。
- **容量与时效**。单个进程最多保留 512 个会话。已暂停或熔断的会话会保留到手动恢复。无可回收名额时拒绝新请求。退出程序后预算和暂停状态会清空。

</details>

<details>
<summary><b>本地日志监听（<code>--watch</code> / <code>--claude-logs</code>）、统一模式与额度预测</b></summary>

| 使用场景 | 命令 |
| --- | --- |
| 默认订阅模式（自动发现本机已安装 CLI） | `agentop --open` |
| 跳过自动发现，仅启用手动选择的服务 | `agentop --no-discover --open` |
| 仅本次运行查询 Antigravity 与 Codex 额度 | `agentop --agy-quota --codex-quota --open` |
| 被动读取本机 Codex 与 Claude Code 日志 | `agentop --watch --open` |
| 仅监听 Claude Code JSONL 日志（支持自定义目录） | `agentop --claude-logs --open` / `agentop --claude-logs /path/to/projects --open` |
| 同一面板同时开启本地日志监听与主动代理 | `agentop --watch --proxy --open` |
| 回读今日零点以来的本机消耗 + 官方额度 | `agentop --watch --since-midnight --codex-quota --open` |

- **Claude Code 日志：** 使用 `--watch` 或 `--claude-logs` 时自动读取 `$CLAUDE_CONFIG_DIR/projects`（默认 `~/.claude/projects`，支持至第 4 层含 `subagents/agent-*.jsonl` 子代理日志与 1h/5m 缓存写入计费），也可通过 `--claude-logs DIR` 指定自定义目录。
- **Codex 日志：** 默认扫描 `$CODEX_HOME/sessions`（或 `~/.codex/sessions`，可用 `--watch "/路径"` 覆盖），跟踪活跃日期目录中最近 24 小时修改的最多 64 个 `rollout-*.jsonl` 文件（`--since-midnight` 单文件上限 32 MiB）。
- **周额度预测：** 基于当前重置周期内最近 24 小时的净消耗折算日均速度（样本跨度需满 1 小时且净消耗至少 1 个百分点）。
- **每日预算建议：** 将当前剩余额度均匀分摊至重置时刻，仅供参考，不触发熔断。
- **混合模式**。进程内按厂商和共同响应 ID 去重，代理记录优先（最近 8,192 个标识或日志增量），同一条日志用量不重复累计。没有共同 ID 时不会按时间或 Token 数猜测。为避免叠加，建议只监听未经过代理的日志目录。只读告警需要自行检查正在执行的任务。
- **跨重启预测**。运行 `agentop --forecast-history work --open`。开启日志或代理时还需加 `--codex-quota`。为每个账号和工作区使用不同的本地别名（1–48 位英文字母、数字、下划线或连字符），程序不会自动识别账号切换。默认仅使用内存。
- **缓存**。仅在启用后把 Codex 官方同步的采样时间、剩余百分比和重置时间写到配置目录的 `forecast/`。成功同步后保留同周期最近 24 小时的样本，写入失败时回退内存。退出程序后可移除该目录清空缓存。

</details>

<details>
<summary><b>语言设置（<code>AGENTOP_LANG</code>）、终端快捷键、偏好路径与构建 / 测试</b></summary>

### 自动语言检测

`agentop` 按以下优先级自动选择中文（`zh`）或英文（`en`）：`--lang <zh|en>` -> `AGENTOP_LANG` -> `LC_ALL` / `LC_MESSAGES` / `LANG` -> 操作系统界面语言（Windows `GetUserDefaultUILanguage()` / POSIX locale）。可在 Shell 配置中设置 `AGENTOP_LANG=zh` 或 `AGENTOP_LANG=en` 固定默认语言。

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
- **Windows：** `%APPDATA%/agentop/sources.json`
- **macOS / Linux：** `$XDG_CONFIG_HOME/agentop/sources.json`（默认 `~/.config/agentop/sources.json`）

### 构建与离线测试

```sh
# 运行全部离线单元测试（无需任何账号或密钥）
python -m unittest discover -s tests -v

# 打包为单文件便携版（运行仍需 Python 3.11+）
python scripts/build.py dist/agentop.pyz
python -I dist/agentop.pyz --version
```

</details>

---

## 参与贡献与开源协议

- 希望支持 **Gemini CLI、OpenCode、Cursor、Windsurf、Aider** 等更多编程智能体？欢迎提交 [智能体适配需求](.github/ISSUE_TEMPLATE/agent_request.md) 或阅读 **[CONTRIBUTING.md](CONTRIBUTING.md)** 快速贡献适配器。
- 品牌与产品图标权属说明见 [docs/BRANDS.md](docs/BRANDS.md)。
- 本项目基于 **[MIT License](LICENSE)** 开源。
