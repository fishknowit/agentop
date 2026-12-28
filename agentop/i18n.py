"""Localize the monitor's own diagnostics, leaving provider and session IDs intact."""

import re

MESSAGES = {
    "Alert acknowledged": "已确认只读告警",
    "Session capacity reached. Wait for in-flight requests to finish or resume a paused or tripped session.":
        "会话已满，请等待正在处理的请求完成，或恢复一个已暂停或已熔断的会话。",
    "Paused by operator": "已手动暂停",
    "Unlisted models use sample rates": "未配置单价的模型采用示例费率",
    "Built-in rates active; unlisted models use sample rates": "已启用内置费率，未收录模型采用示例费率",
    "No usage reported: request cost unknown": "未收到用量，无法估算本次费用",
    "Encoded provider response: usage unavailable": "上游响应已编码，无法读取用量",
    "Large JSON response: usage unavailable": "响应过大，无法读取用量",
    "Client disconnected: upstream stream closed": "客户端已断开，上游数据流已关闭",
    "Provider response incomplete": "上游响应不完整",
    "Client connection interrupted": "客户端连接中断",
    "Provider redirect refused": "已拒绝上游重定向",
    "Connection interrupted": "连接中断",
    "Provider unavailable": "上游服务不可用",
    "Request interrupted or invalid": "请求中断或无效",
    "tsc --noEmit / TS2322 type mismatch": "tsc --noEmit / TS2322 类型不匹配",
}

_DIAGNOSTIC_LABELS = {
    "compile:fatal": "编译致命错误",
    "compile:error": "编译错误",
    "link:error": "链接错误",
    "make:error": "构建失败",
    "go:compile": "Go 编译错误",
    "go:test": "Go 测试失败",
    "go:panic": "Go 运行时崩溃",
    "rust:panic": "Rust 崩溃",
    "cargo:test": "Cargo 测试失败",
    "pytest:failed": "pytest 测试失败",
    "js:test": "JS 测试失败",
    "shell:error": "命令执行失败",
    "signal:crash": "进程异常崩溃",
}

_LABEL_RE = re.compile(
    r"(?i:\btool error\b)|\bexit (-?\d+)\b|"
    + "|".join(re.escape(key) for key in _DIAGNOSTIC_LABELS)
)


def _localize_labels(text):
    def _replace(match):
        token = match.group(0)
        if token.lower() == "tool error":
            return "工具错误"
        if match.group(1) is not None:
            return f"退出码 {match.group(1)}"
        return _DIAGNOSTIC_LABELS.get(token, token)

    return _LABEL_RE.sub(_replace, text)


def zh_message(value):
    if value in MESSAGES:
        return MESSAGES[value]
    for pattern, text in (
        (r"([\d,]+) in / ([\d,]+) out  (.+)", r"输入 \1 · 输出 \2  \3"),
        (r"Budget reached  (.+)", r"已达到预算  \1"),
        (r"Request blocked \((\d+) total\)", r"已拦截请求，累计 \1 次"),
        (r"Resumed with a fresh (.+) budget", r"已重置，本轮预算 \1"),
        (r"(.+) repeated (\d+) times in (\d+)s", r"\3 秒内出现 \2 次 \1"),
        (r"Provider returned HTTP (\d+)", r"上游返回 HTTP \1"),
    ):
        match = re.fullmatch(pattern, value)
        if match:
            return _localize_labels(match.expand(text))
    return _localize_labels(value)
