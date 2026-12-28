"""Interactive, true-colour terminal monitor. The renderer is independent of I/O."""
from __future__ import annotations

import contextlib
import math
import os
import re
import shutil
import sys
import time
import unicodedata
from dataclasses import dataclass, field

BG = "0e121a"
HEADER = "182230"
PANEL = "141b26"
EDGE = "374558"
SHADE = "263347"
ROW = "213747"
INK = "edf3fc"
MUTED = "9aaec5"
MINT = "59e3b1"
IRIS = "a1aaff"
AMBER = "ffc170"
RED = "ff6b73"
ALERT = "351f2a"
PILL_RED = "4c1d28"
STATUS = {"active": MINT, "idle": MUTED, "paused": AMBER, "tripped": RED}
STATUS_ICON = {"active": "●", "idle": "○", "paused": "‖", "tripped": "×"}
EVENTS = {"usage": MINT, "error": AMBER, "trip": RED, "block": RED, "info": IRIS}
BARS = " ▏▎▍▌▋▊▉█"
GRAPH = " ▁▂▃▄▅▆▇█"
_BRAILLE_L = (0x00, 0x40, 0x44, 0x46, 0x47)
_BRAILLE_R = (0x00, 0x80, 0xA0, 0xB0, 0xB8)
_SORT_ORDER = ("default", "spent", "rpm", "tpm", "errors")


def _safe(value):
    # Allow printable ASCII and common CJK/Latin punctuation; strip controls & bidi overrides.
    return re.sub(r"[^ -~·—…\u4e00-\u9fff，。？：、（）！]", "?", str(value))


def _width(ch):
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _cells(text):
    return len(text) if text.isascii() else sum(map(_width, text))


def _clip(s, n):
    if n <= 0:
        return ""
    if _cells(s) <= n:
        return s
    used = 0
    for i, ch in enumerate(s):
        used += _width(ch)
        if used >= n:
            return s[:i] + "~"
    return s


def _num(value):
    for scale, suffix in ((1e9, "b"), (1e6, "m"), (1e3, "k")):
        if value >= scale:
            return f"{value / scale:.1f}{suffix}"
    return str(value)


def _cost(value, precision=2):
    if 0 < value < 10 ** -precision:
        return "<$" + f"{10 ** -precision:.{precision}f}"
    return f"${value:.{precision}f}"


def _countdown(seconds):
    m, s = divmod(max(math.ceil(seconds), 0), 60)
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)
    return (f"{d}d " if d else "") + f"{h:02}:{m:02}:{s:02}"


def _time(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def _severity(ratio):
    return RED if ratio >= .9 else AMBER if ratio >= .7 else MINT


def _lerp_hex(c1, c2, t):
    t = max(0.0, min(1.0, t))
    a, b = bytes.fromhex(c1), bytes.fromhex(c2)
    return "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def _spark_colour(frac):
    """Smooth truecolour vertical gradient: MINT -> IRIS -> AMBER -> RED."""
    f = max(0.0, min(1.0, frac))
    if f < 0.40:
        return _lerp_hex(MINT, IRIS, f / 0.40)
    if f < 0.78:
        return _lerp_hex(IRIS, AMBER, (f - 0.40) / 0.38)
    return _lerp_hex(AMBER, RED, (f - 0.78) / 0.22)


def _ansi(code, colour):
    return f"\x1b[{code};2;{';'.join(map(str, bytes.fromhex(colour)))}m"


def _sorted_sessions(sessions, sort="default"):
    if sort == "spent":
        return sorted(sessions, key=lambda s: (-s["spent"], -s["cost"], s["id"]))
    if sort == "rpm":
        return sorted(sessions, key=lambda s: (-s["rpm"], -s["spent"], s["id"]))
    if sort == "tpm":
        return sorted(sessions, key=lambda s: (-s["tpm"], -s["spent"], s["id"]))
    if sort == "errors":
        return sorted(sessions, key=lambda s: (-s["errors"], -s["spent"], s["id"]))
    return list(sessions)


def _is_share_mode(state):
    return state.get("since") is not None and state.get("mode") != "proxy"


def _is_unified(state):
    return state.get("mode") == "proxy" and bool(state.get("watching") or state.get("log_sources"))


class _Screen:
    """Fixed cells make clipping, overlays and ANSI output deterministic."""

    def __init__(self, width, height, lang="en"):
        self.zh = lang == "zh"
        self.watch = False
        self.w, self.h = width, height
        self.rows = [[(" ", INK, BG, 0)] * width for _ in range(height)]

    def t(self, en, zh):
        return zh if self.zh else en

    def status(self, value, *, observe=None):
        obs = self.watch if observe is None else observe
        zh_map = {
            "active": "活跃",
            "idle": "空闲",
            "tripped": "已告警" if obs else "已熔断",
            "paused": "已暂停",
        }
        en = "ALERT" if obs and value == "tripped" else str(value).upper()
        return self.t(en, zh_map.get(value, str(value)))

    def put(self, x, y, s, colour=INK, bg=None, *, bold=False, dim=False):
        if not 0 <= y < self.h:
            return
        row = self.rows[y]
        attr = 1 if bold else 2 if dim else 0
        # Empty strings mark the second cell of a wide glyph. Clear both
        # halves when a popup or another label crosses a glyph boundary.
        for ch in s:
            end = x + _width(ch)
            if end > self.w:
                break
            if x >= 0:
                if x and row[x][0] == "":
                    row[x - 1] = (" ", colour, row[x - 1][2], 0)
                if end < self.w and row[end][0] == "":
                    row[end] = (" ", colour, row[end][2], 0)
                fill = bg or row[x][2]
                row[x] = (ch, colour, fill, attr)
                if end == x + 2:
                    row[x + 1] = ("", colour, fill, attr)
            x = end

    def right(self, end, y, s, colour=INK, bg=None, *, bold=False, dim=False):
        self.put(end - _cells(s), y, s, colour, bg, bold=bold, dim=dim)

    def bar(self, x, y, width, ratio, colour):
        if width <= 0:
            return
        full, part = divmod(round(min(1, max(0, ratio)) * width * 8), 8)
        self.put(x, y, "░" * width, SHADE)
        if full:
            self.put(x, y, "█" * full, colour, SHADE)
        if part and full < width:
            self.put(x + full, y, BARS[part], colour, SHADE)

    def box(self, x, y, w, h, title, tint=MINT, label="", bg=PANEL, edge=EDGE):
        if w < 2 or h < 2:
            return
        for i in range(y + 1, y + h - 1):
            self.put(x, i, "│" + " " * (w - 2) + "│", edge, bg)
        self.put(x, y, "╭" + "─" * (w - 2) + "╮", edge, bg)
        self.put(x, y + h - 1, "╰" + "─" * (w - 2) + "╯", edge, bg)
        self.put(x + 2, y, " " + _clip(title, w - 6) + " ", tint, bold=True)
        if label and _cells(title) + _cells(label) + 10 <= w:
            self.right(x + w - 2, y, " " + label + " ", MUTED)

    def output(self, ansi, *, rich_sgr=True):
        lines = []
        for row in self.rows:
            fg = bg = None
            cur_attr = 0
            line = []
            for ch, col, fill, attr in row:
                if ch == "":
                    continue
                if ansi and fill != bg:
                    line.append(_ansi(48, fill))
                    bg = fill
                if ansi and ch != " ":
                    if rich_sgr and attr != cur_attr:
                        if cur_attr:
                            line.append("\x1b[22m")
                        if attr == 1:
                            line.append("\x1b[1m")
                        elif attr == 2:
                            line.append("\x1b[2m")
                        cur_attr = attr
                    if col != fg:
                        line.append(_ansi(38, col))
                        fg = col
                line.append(ch)
            if ansi:
                line.append("\x1b[0m")
            lines.append("".join(line))
        return "\n".join(lines)


def _summary(c, state, h, *, graph="braille", span="60s"):
    # Split the upper band into traffic and quota panels.
    width = c.w - min(50, max(26, c.w * 2 // 5)) - 1
    span_label = c.t("Last 60m", "最近 60 分钟") if span == "60m" else c.t("Last 60s", "最近 60 秒")
    c.box(0, 1, width, h, c.t("Burn rate", "本机用量"), label=span_label)
    sessions = state["sessions"]
    share_mode = _is_share_mode(state)
    total = sum(s["cost"] for s in sessions)
    rate = _cost(sum(s["rpm"] for s in sessions), 3) + c.t("/min", "/分")
    tokens = _num(sum(s["tpm"] for s in sessions)) + c.t(" tok/min", " Token/分")
    cost = _cost(total) + c.t(" total", " 累计")
    if share_mode:
        rate = _num(sum(s["input"] + s["output"] for s in sessions)) + c.t(" tokens", " Token")
        cost = "since " + time.strftime("%b %d", time.localtime(state["since"]))
        if c.zh:
            cost = time.strftime("%m-%d", time.localtime(state["since"])) + " 零点起"
    x = 3
    for s, colour in ((rate, MINT), (tokens, IRIS), (cost, INK)):
        if x + _cells(s) <= width - 2:
            c.put(x, 2, s, colour, bold=True)
            x += _cells(s) + 4
    if span == "60m":
        a = (state.get("minute_tokens") if share_mode else state.get("minute_cost")) or (
            state.get("second_tokens") if share_mode else state["history"]) or [0]
    else:
        a = (state.get("second_tokens") if share_mode else state["history"]) or [0]
    cols = max(1, width - 6)
    rows = max(1, h - 3)
    if graph == "braille":
        n_pts = cols * 2
        if n_pts < len(a):
            samples = [max(a[i * len(a) // n_pts:(i + 1) * len(a) // n_pts]) for i in range(n_pts)]
        else:
            samples = [a[i * len(a) // n_pts] for i in range(n_pts)]
        peak_raw = max(samples)
        peak = peak_raw or 1
        for i in range(cols):
            vl, vr = samples[2 * i], samples[2 * i + 1]
            hl = max(1 if vl > 0 else 0, round(vl / peak * 4 * rows))
            hr = max(1 if vr > 0 else 0, round(vr / peak * 4 * rows))
            for j in range(rows):
                dl = min(4, max(0, hl - j * 4))
                dr = min(4, max(0, hr - j * 4))
                bits = _BRAILLE_L[dl] | _BRAILLE_R[dr]
                if bits:
                    frac = (j / (rows - 1)) if rows > 1 else (max(vl, vr) / peak)
                    c.put(i + 3, h - j - 1, chr(0x2800 + bits), _spark_colour(frac))
                else:
                    c.put(i + 3, h - j - 1, "·" if j == 0 else " ", EDGE)
    else:
        # Preserve spikes when shrinking to a narrower terminal.
        values = [max(a[i * len(a) // cols:(i + 1) * len(a) // cols])
                  if cols < len(a) else a[i * len(a) // cols] for i in range(cols)]
        peak_raw = max(values)
        peak = peak_raw or 1
        for i, v in enumerate(values):
            blocks = max(1 if v else 0, round(v / peak * 8 * rows))
            for j in range(rows):
                level = min(8, max(0, blocks - j * 8))
                char = GRAPH[level] if level else ("·" if j == 0 else " ")
                frac = (j / (rows - 1)) if rows > 1 else (v / peak)
                colour = _spark_colour(frac) if level else EDGE
                c.put(i + 3, h - j - 1, char, colour)
    if peak_raw > 0 and cols >= 14:
        peak_str = _num(round(peak_raw)) if share_mode else _cost(peak_raw, 2 if peak_raw >= 0.05 else 3)
        c.right(width - 2, 3, " " + peak_str, MUTED, dim=True)

    x = width + 1
    w = c.w - x
    quotas = state["quotas"]
    sync = state.get("quota_sync")
    source = c.t("Resets in", "距重置")
    if sync:
        source = c.t("Account", "账号") if sync["source"] == "codex" else c.t("Logs", "日志")
        if sync["busy"] or not sync["checked"]:
            source = c.t("Syncing", "同步中")
        elif sync["source"] == "logs":
            source = c.t("Logs (sync failed)", "同步失败 · 日志")
        else:
            source += " " + _time(sync["checked"])
    is_codex_box = bool(state.get("antigravity"))
    c.box(x, 1, w, h, c.t("Codex quota", "Codex 额度") if is_codex_box else c.t("Quota left", "剩余额度"), IRIS, source)
    if not quotas:
        c.put(x + 2, 2, _clip(c.t("No quota reported", "尚未上报额度"), w - 4), MUTED)
        return
    step = 3 if h >= 7 and len(quotas) <= 2 else 2 if h - 2 >= 2 * len(quotas) else 1
    for i, q in enumerate(quotas[:max(0, (h - 2) // step)]):
        y = 2 + i * step
        pct = q["remaining"]
        colour = _severity(1 - pct / 100)
        t = _countdown(q["reset_at"] - state["now"])
        if c.zh:
            t = t.replace("d ", "天 ")
        right = c.w - 2
        if step == 1:
            c.right(right - _cells(t) - 1, y, f"{pct:.0f}%", colour)
        else:
            c.bar(x + 2, y + 1, w - 11, pct / 100, colour)
            c.right(right, y + 1, f"{pct:.0f}%", colour)
        raw_label = q["label"]
        en_label = _safe(raw_label.removeprefix("Codex ") if is_codex_box else raw_label)
        zh_label = {"5h": "5 小时", "Weekly": "周额度",
                    "Codex 7d": "周额度", "Codex 5h": "5 小时"}.get(raw_label, _safe(raw_label))
        c.put(x + 2, y, _clip(c.t(en_label, zh_label), w - 5 - _cells(t) - 5 * (step == 1)))
        c.right(right, y, t, MUTED)
    if sync and sync["weekly_only"] and h >= 6:
        note = c.t("Weekly only", "仅上报周额度") if w < 37 else c.t("Weekly only · No separate 5h cap", "仅上报周额度，未返回 5 小时额度")
        c.put(x + 2, 5, _clip(note, w - 4), MUTED)
        if h >= 7:
            reset_str = c.t("Resets ", "重置于 ") + time.strftime("%Y-%m-%d %H:%M", time.localtime(quotas[0]["reset_at"]))
            c.put(x + 2, 6, _clip(reset_str, w - 4), IRIS)


def _source_panels(c, state):
    """Keep the native Claude status line independent of Antigravity's shared pool."""
    panels = []
    only = state.get("subscriptions")
    claude = state.get("claude")
    if claude:
        windows = {label: claude["windows"][key]
                   for key, label in (("seven_day", "weekly"), ("five_hour", "5h"))
                   if key in claude["windows"]}
        status = c.t("Last report ", "上次上报 ") + _time(claude["checked"])
        panels.append(("Claude Code", status, [("Claude Code", windows)] if windows else [],
                       c.t("Expired · waiting for statusLine", "已过期，等待状态栏上报")))
    elif "claude" in state.get("enabled", ()):
        panels.append(("Claude Code", "statusLine", [],
                       c.t("Waiting for statusLine · see README", "等待状态栏上报，配置步骤见 README")))
    ag = state.get("antigravity")
    if ag:
        status = (c.t("Syncing", "同步中") if ag["busy"] or not ag["checked"] else
                  c.t("Sync failed", "同步失败") if ag["failed"] else _time(ag["checked"]))
        names = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude & GPT"}
        rows = [(names.get(g["name"], _safe(g["name"])), g["windows"]) for g in ag["groups"]]
        panels.append(("Antigravity", status, rows,
                       c.t("Check agy usage and sign-in", "请检查 agy usage 和登录状态")
                       if ag["failed"] else c.t("Reading quotas...", "正在读取模型组额度...")))
    if only and state.get("quota_sync"):
        sync = state["quota_sync"]
        loading = sync["busy"] or not sync["checked"]
        status = (c.t("Syncing", "同步中") if loading else
                  _time(sync["checked"]) if sync["source"] == "codex" else c.t("Sync failed", "同步失败"))
        windows = {key: q for q in state["quotas"] for key, duration in (("weekly", 10080), ("5h", 300))
                   if q.get("minutes") == duration}
        panels.append(("Codex", status, [("Codex", windows)] if windows else [],
                       c.t("Reading quotas...", "正在读取额度...") if loading else
                       c.t("Check codex login status", "请检查 codex login status")))
    return panels


def _draw_sources(c, state, panels, y, limit, *, compact=False):
    if compact and len(panels) > 1:
        entries = []
        statuses = []
        for title, status, rows, empty in panels:
            if status:
                statuses.append(status)
            if rows:
                for name, windows in rows:
                    entries.append((name, windows, None))
            else:
                entries.append((title, None, empty))
        avail_rows = limit - y - 2
        if avail_rows < 1:
            if y < limit:
                c.put(3, y, _clip(c.t("Resize for more quotas", "请增加终端行数查看其余额度"), c.w - 6), AMBER)
                return y + 1
            return y
        shown = entries[:avail_rows]
        height = 2 + len(shown)
        status_label = _clip(" · ".join(statuses), max(0, c.w - 28))
        c.box(0, y, c.w, height, c.t("Subscriptions", "订阅额度"), IRIS, status_label)
        for i, (name, windows, empty) in enumerate(shown):
            if windows is not None:
                _quota_row(c, state["now"], y + i + 1, name, windows)
            else:
                c.put(3, y + i + 1, _clip(f"{name}  {empty}", c.w - 6), MUTED)
        return y + height

    for title, status, rows, empty in panels:
        height = 2 + max(1, len(rows))
        if y + height > limit:
            if y < limit:
                c.put(3, y, _clip(c.t("Resize for more quotas", "请增加终端行数查看其余额度"), c.w - 6), AMBER)
                y += 1
            break
        c.box(0, y, c.w, height, title, IRIS, status)
        if not rows:
            c.put(3, y + 1, _clip(empty, c.w - 6), MUTED)
        for i, (name, windows) in enumerate(rows):
            _quota_row(c, state["now"], y + i + 1, name, windows)
        y += height
    return y


def _quota_row(c, now, line, name, windows):
    start = 22 if c.w >= 88 else 16
    size = (c.w - start - 2) // 2
    c.put(3, line, _clip(name, start - 4))
    for j, key in enumerate(("weekly", "5h")):
        x = start + j * size
        q = windows.get(key)
        label = c.t("Weekly", "周额度") if not j else c.t("5 hour", "5 小时")
        if size < 29:
            label = c.t("W", "周") if not j else "5h"
        c.put(x, line, label, MUTED)
        if not q:
            c.put(x + _cells(label) + 1, line, "-", MUTED)
            continue
        left, reset = q["remaining"], q["reset_at"]
        pct = ("<0.1%" if 0 < left < .1 else ">99.9%" if 99.9 < left < 100
               else f"{left:.1f}".removesuffix(".0") + "%")
        colour = _severity(1 - left / 100)
        wait = _countdown(reset - now) if reset else c.t("N/A", "未提供")
        if c.zh:
            wait = wait.replace("d ", "天 ")
        if size < 29:
            wait = wait[:-3] if reset else "-"
            if " " in wait:
                wait = wait.split()[0]
        xbar = x + (7 if size >= 29 else 3)
        end = x + size - 2
        value_end = end - max(8 if size >= 29 else 5, _cells(wait)) - 1
        if value_end - xbar >= 11:
            c.bar(xbar, line, value_end - xbar - 7, left / 100, colour)
        c.right(value_end, line, pct, colour)
        c.right(end, line, wait, MUTED)


def _forecast(c, state, y):
    f = state.get("forecast")
    usage = state.get("account_usage")
    label = c.t("pp = weekly percentage points", "单位为周额度百分点")
    c.box(0, y, c.w, 4, ("Codex " if state.get("antigravity") or state.get("subscriptions") else "") + c.t("Weekly forecast", "周额度预测"), IRIS, label)
    if not f:
        c.put(3, y + 1, c.t("Waiting for a current weekly account reading", "等待账号返回本周额度"), MUTED)
    else:
        status = f["status"]
        runway = {"empty": "Depleted", "learning": "Learning pace", "ok": "Through reset"}.get(status)
        if f["early"]:
            hours = max(0, int((f["eta"] - state["now"]) / 3600))
            runway = f"~{hours // 24}d {hours % 24}h left" if hours else "<1h left"
        unit = "day" if f["reset_at"] - state["now"] >= 86400 else "to reset"
        text = f'{runway}   Budget {f["daily_cap"]:.2f} pp/{unit}   Today {f["today_cap"]:.2f} pp'
        if f["pace"] is not None:
            text += f'   Pace {f["pace"]:.1f} pp/day over {f["span"] / 3600:.1f}h'
        if f["early"]:
            text += f'   Cut ~{math.ceil(f["cut"])}%'
        if f["sensitivity"]:
            text += "   Low precision"
        if c.zh:
            runway = {"empty": "已用尽", "learning": "采样中", "ok": "可用至重置"}.get(status)
            if f["early"]:
                runway = f"约剩 {hours // 24} 天 {hours % 24} 小时" if hours else "不足 1 小时"
            cap = "每日预算" if unit == "day" else "重置前预算"
            text = f'{runway}   {cap} {f["daily_cap"]:.2f}   今日剩余预算 {f["today_cap"]:.2f}'
            if f["pace"] is not None:
                text += f'   日均 {f["pace"]:.1f} (近 {f["span"] / 3600:.1f} 小时)'
            if f["early"]:
                text += f'   建议减速 {math.ceil(f["cut"])}%'
            if f["sensitivity"]:
                text += "   预测有波动"
        c.put(3, y + 1, _clip(text, c.w - 6), AMBER if status in ("empty", "short") else MINT)
    history = c.t("Daily account tokens unavailable", "暂无账号每日用量")
    if usage:
        days = usage["days"]
        has_missing = any(d["tokens"] is None for d in days)
        suffix = c.t("    - missing", "    - 未上报") if has_missing else ""
        full = c.t("Account tokens  ", "账号用量  ") + "  ".join(
            d["date"][5:] + " " + (_num(d["tokens"]) if d["tokens"] is not None else "-")
            for d in days) + suffix
        if _cells(full) > c.w - 6:
            full = c.t("Last 7 dates   ", "近 7 天  ") + " ".join(
                _num(d["tokens"]) if d["tokens"] is not None else "-" for d in days) + suffix
        history = full
    c.put(3, y + 2, _clip(history, c.w - 6), MUTED)


def _sessions(c, state, y, capacity, selected, *, sort="default", sessions=None):
    sessions = _sorted_sessions(state["sessions"], sort) if sessions is None else sessions
    share_mode = _is_share_mode(state)
    start = max(0, selected - capacity + 1)
    title = c.t("Sessions", "会话列表") + f"  {len(sessions)}"
    limit = _cost(state["budget"])
    label = c.t(f"{limit} per session", f"每会话 {limit}")
    if share_mode:
        label = c.t("Share of tokens", "Token 占比")
    # Reserve the most important columns first, then add monitoring metrics.
    fields = [("Agent", 12), ("State", 10), ("$/min", 8), ("Budget", 10), ("Spent", 8)]
    if c.w >= 70:
        fields.insert(2, ("Tok/min", 9))
    if c.w >= 80:
        fields.insert(2, ("Cache", 8))
    if c.w >= 96:
        fields.insert(1, ("Model", 19 if c.w >= 110 else 17))
    if c.w >= 110:
        k = fields.index(("Cache", 8))
        fields[k:k] = [("In", 8), ("Out", 8)]
    if c.w >= 126:
        fields.insert(-2, ("Errors", 8))
    extra = c.w - 6 - sum(n for _, n in fields)
    add = min(extra // 2, 14)
    fields[0] = ("Agent", 12 + add)
    fields[-2] = ("Budget", 10 + extra - add)
    sort_col = {"spent": "Spent", "rpm": "$/min", "tpm": "Tok/min", "errors": "Errors"}.get(sort)
    if sort != "default" and sort_col not in {col for col, _ in fields}:
        sort_name = c.t({"spent": "Spent", "rpm": "$/min", "tpm": "Tok/min", "errors": "Errors"}[sort],
                        {"spent": "费用", "rpm": "美元/分", "tpm": "Token/分", "errors": "错误"}[sort])
        label = f"{sort_name}▼  ·  " + label
    if len(sessions) > capacity:
        label = f"{start + 1}-{start + capacity} / {len(sessions)}  ·  " + label
    c.box(0, y, c.w, capacity + 3, title, INK, label)
    x = 4
    for col_key, size in fields:
        display_col = {"Budget": "Share", "Spent": "Tokens"}.get(col_key, col_key) if share_mode else col_key
        name = c.t(display_col, {"Agent": "会话", "Model": "模型", "State": "状态", "In": "输入", "Out": "输出",
                                 "Cache": "缓存", "Errors": "错误", "Budget": "预算", "Share": "占比",
                                 "Tokens": "总量", "Spent": "费用", "Tok/min": "Token/分", "$/min": "美元/分"}[display_col])
        is_sorted = (col_key == sort_col)
        if is_sorted:
            name = _clip(name + "▼", size)
        hdr_col = MINT if is_sorted else MUTED
        if display_col in ("Agent", "Model", "State", "Budget", "Share"):
            c.put(x + int(display_col in ("Budget", "Share")), y + 1, name, hdr_col, bold=is_sorted)
        else:
            c.right(x + size, y + 1, name, hdr_col, bold=is_sorted)
        x += size
    if not sessions:
        url = state.get("proxy_url")
        message = c.t("Route traffic to ", "接入地址 ") + url if url else c.t("Waiting for agent activity", "等待会话活动")
        c.put(3, y + 2, _clip(_safe(message), c.w - 6), INK)
        return
    total_tokens = max(1, sum(row["input"] + row["output"] for row in sessions))
    for idx, s in enumerate(sessions[start:start + capacity], start):
        line = y + 2 + idx - start
        is_sel = (selected == idx)
        if is_sel:
            c.put(1, line, " " * (c.w - 2), INK, ROW)
            c.put(2, line, "›", MINT, bold=True)
        ratio = s["spent"] / state["budget"]
        if share_mode:
            ratio = (s["input"] + s["output"]) / total_tokens
        cache = f'{100 * s["cached"] / s["input"]:.0f}%' if s["input"] else "-"
        st_key = s["status"]
        observe = c.watch or bool(s.get("read_only"))
        icon = "!" if observe and st_key == "tripped" else STATUS_ICON.get(st_key, "·")
        st_text = f"{icon} {c.status(st_key, observe=observe)}"
        st_col = STATUS.get(st_key, MUTED)
        values = {
            "Agent": (_safe(s["id"]), INK),
            "Model": (_safe(s["model"]), MUTED),
            "State": (st_text, st_col),
            "In": (_num(s["input"]), INK),
            "Out": (_num(s["output"]), INK),
            "Cache": (cache, IRIS),
            "Tok/min": (_num(s["tpm"]), INK),
            "$/min": (_cost(s["rpm"], 3), INK),
            "Errors": (str(s["errors"]), AMBER if s["errors"] else MUTED),
            "Spent": ((_num(s["input"] + s["output"]), MINT) if share_mode
                      else (_cost(s["spent"]), _severity(ratio))),
        }
        x = 4
        for col_key, size in fields:
            if col_key == "Budget":
                bar_col = IRIS if share_mode else _severity(ratio)
                c.bar(x + 1, line, size - 1, ratio, bar_col)
            else:
                value, col = values[col_key]
                value = _clip(value, size - 1)
                if col_key in ("Agent", "Model", "State"):
                    c.put(x, line, value, col, bold=is_sel and col_key != "Model")
                else:
                    c.right(x + size, line, value, col, bold=is_sel)
            x += size


def _activity(c, state, y, h, session, watch):
    if h < 2:
        return
    sidebar = min(46, max(32, c.w * 2 // 5)) if session and c.w >= 82 and h >= 8 else 0
    width = c.w - sidebar - bool(sidebar)
    c.box(0, y, width, h, c.t("Activity", "实时活动"), IRIS, c.t("Newest first", "最新优先"))
    if not state["events"] and h >= 3:
        c.put(3, y + 1, c.t("Listening for events", "等待新活动"), MUTED)
    log_ids = {s["id"] for s in state["sessions"] if s.get("read_only")}
    for i, ev in enumerate(state["events"][:max(0, h - 2)]):
        line = y + 1 + i
        col = EVENTS.get(ev["kind"], MUTED)
        c.put(2, line, _time(ev["time"]), MUTED, dim=True)
        kind = ev["kind"]
        if kind == "trip" and (watch or ev.get("read_only", ev["sid"] in log_ids)):
            kind = "alert"
        c.put(12, line, c.t(kind.upper(), {"usage": "用量", "error": "错误", "trip": "熔断",
                                      "alert": "告警", "block": "拦截", "info": "提示"}.get(kind, kind)), col)
        c.put(19, line, _clip(_safe(ev["sid"]), 12), INK)
        c.put(33, line, _clip(_safe(ev.get("zh", ev["message"]) if c.zh else ev["message"]), width - 35),
              col if ev["kind"] in ("error", "block", "trip") else MUTED)
    if not sidebar:
        return
    x = width + 1
    observe = watch or bool(session.get("read_only"))
    c.box(x, y, sidebar, h, c.t("Circuit breaker", "告警阈值" if observe else "熔断策略"),
          MINT, c.t("Observe only", "只读监听") if observe else c.t("Policy", "当前规则"))
    c.put(x + 2, y + 1, _clip(_safe(session["id"]), sidebar - 14), bold=True)
    st_col = STATUS.get(session["status"], MUTED)
    c.right(c.w - 2, y + 1, c.status(session["status"], observe=observe), st_col)
    for offset, label, amount, ratio in [
        (2, c.t("Spend", "本轮费用"), f'{_cost(session["spent"])} / {_cost(state["budget"])}',
         session["spent"] / state["budget"]),
        (4, c.t(f'Repeat errors · {state["window"]}s', f'重复错误 · {state["window"]}秒'), f'{session["errors"]} / {state["error_limit"]}',
         session["errors"] / state["error_limit"]),
    ]:
        c.put(x + 2, y + offset, _clip(label, sidebar - _cells(amount) - 5), MUTED)
        c.right(c.w - 2, y + offset, amount, _severity(ratio))
        c.bar(x + 2, y + offset + 1, sidebar - 4, ratio, _severity(ratio))
    data = []
    if not observe and session["blocked"]:
        data.append((c.t("Requests blocked", "已拦截请求"), str(session["blocked"]), RED))
    if not observe and session.get("blocked_saved", 0) > 0:
        data.append((c.t("Est. saved", "预计节省"), "~" + _cost(session["blocked_saved"]), MINT))
    if session.get("ctx_pct"):
        ctx_pct = session["ctx_pct"]
        data.append((c.t("Ctx%", "上下文"), f"{ctx_pct:.0f}%", _severity(ctx_pct / 100)))
    if session.get("cache_saved", 0) > 0:
        data.append((c.t("Cache saved", "缓存节省"), _cost(session["cache_saved"]), MINT))
    if not observe and not session["blocked"]:
        data.append((c.t("Requests blocked", "已拦截请求"), "0", INK))
    data.extend([
        (c.t("Session total", "累计费用"), _cost(session["cost"]), INK),
        (c.t("Input / output", "输入 / 输出"), f'{_num(session["input"])} / {_num(session["output"])}', INK),
        (c.t("Cache reads", "缓存读取"), _num(session["cached"]), IRIS),
        (c.t("Last activity", "最近活动"), _time(session["last"]), MUTED),
    ])
    for i, (name, value, vcol) in enumerate(data[:max(0, h - 7)]):
        c.put(x + 2, y + 6 + i, _clip(name, sidebar - _cells(value) - 5), MUTED)
        c.right(c.w - 2, y + 6 + i, value, vcol)


def _dialog(c, state, session, watch, confirm, activity_y):
    observe = watch or bool(session.get("read_only"))
    w = min(64, c.w - 4)
    h = 9
    x = (c.w - w) // 2
    y = max(1, min(c.h - 1 - h, (c.h - 1 - h + activity_y) // 2))
    for row in range(max(1, min(y, activity_y)), c.h - 1):
        c.rows[row] = [(ch, EDGE, BG, 0) for ch, _, _, _ in c.rows[row]]
    for row in range(max(1, y - 1), min(c.h - 1, y + h + 1)):
        c.put(x - 1, row, " " * (w + 2), INK, BG)
    edge = AMBER if confirm else RED
    title = (c.t("Acknowledge alert?", "确认告警并重置统计？") if observe else c.t("Resume session?", "恢复当前会话？")) if confirm else (
        c.t("Threshold reached", "已触发告警") if observe else c.t("Circuit Breaker Triggered", "已触发熔断"))
    c.box(x, y, w, h, title, edge, c.t("ALERT", "告警") if observe else c.t("PAUSED", "已暂停"), ALERT, edge)
    c.put(x + 3, y + 1, _clip(_safe(session["id"]), w - 25), INK, bold=True)
    c.right(x + w - 3, y + 1, c.t("OBSERVE ONLY", "仅监听") if observe else c.t("REQUESTS BLOCKED", "已拦截请求"), edge, bold=True)
    by_errors = ("repeated" in (session.get("reason") or "")
                 or (session["errors"] >= state["error_limit"] and session["spent"] < state["budget"]))
    if by_errors:
        amount = f'{c.t("Errors", "错误")} {session["errors"]} / {state["error_limit"]}'
        bar_ratio = session["errors"] / max(1, state["error_limit"])
    else:
        amount = f'{_cost(session["spent"])} / {_cost(state["budget"])}'
        bar_ratio = session["spent"] / max(1e-9, state["budget"])
    bar_w = w - 8 - _cells(amount)
    if bar_w > 0:
        c.bar(x + 3, y + 3, bar_w, bar_ratio, edge)
    c.right(x + w - 3, y + 3, amount)
    why = session["reason"] or "Manual pause"
    if why.startswith("Budget reached"):
        why = "Session budget reached"
    if c.zh:
        why = session.get("reason_zh") or "手动暂停"
    c.put(x + 3, y + 2, _clip(_safe(why), w - 6), edge)
    if confirm:
        message = (c.t("Reset alert counters. The agent may still be running.", "仅重置告警计数，智能体仍可能在运行。") if observe
                   else c.t("Reset the error window and grant a fresh budget.", "将清空本轮错误计数并重置预算。"))
        action = c.t("[a] Acknowledge", "[a] 确认告警") if observe else c.t("[r] Confirm resume", "[r] 确认恢复")
    else:
        saved = session.get("blocked_saved", 0)
        saved_en = f" (~{_cost(saved)} saved)" if saved > 0 else ""
        saved_zh = f"（约省 {_cost(saved)}）" if saved > 0 else ""
        message = (c.t("Logs cannot block traffic. Stop the agent manually.", "日志监听无法拦截请求，请手动停止会话。") if observe else
                   c.t(f'Further requests are blocked  ·  {session["blocked"]} refused{saved_en}',
                       f'暂停转发该会话，已拦截 {session["blocked"]} 次请求{saved_zh}'))
        action = c.t("[a] Acknowledge", "[a] 确认告警") if observe else c.t("[r] Resume", "[r] 恢复")
    c.put(x + 3, y + 5, _clip(message, w - 6))
    c.put(x + 3, y + 7, c.t("[Esc] Cancel", "[Esc] 取消") if confirm else c.t("[Esc] Dismiss", "[Esc] 关闭"), MUTED)
    c.right(x + w - 3, y + 7, action, INK, bold=True)


def _help_dialog(c, state, watch, activity_y):
    items = [
        ("↑ / ↓, j / k", c.t("Select session", "切换选中会话")),
        ("s", c.t("Cycle sort (Default/Spent/$/min/Tok/Errors)", "切换排序（默认/费用/速率/Token/错误）")),
        ("g", c.t("Toggle Burn-rate graph (Braille / Bars)", "切换用量图表（盲文折线 / 柱状图）")),
        ("t", c.t("Toggle Burn-rate window (60s / 60m)", "切换时间窗口（60 秒 / 60 分钟）")),
    ]
    if not watch:
        items.append(("p", c.t("Pause active proxy session", "暂停当前代理会话")))
        items.append(("r", c.t("Resume session (Enter/y confirm)", "恢复会话（Enter/y 确认）")))
    if watch or _is_unified(state) or any(s.get("read_only") for s in state["sessions"]):
        items.append(("a", c.t("Acknowledge alert (Enter/y confirm)", "确认告警（Enter/y 确认）")))
    if not state.get("showcase") and (state.get("quota_sync") or state.get("antigravity")):
        items.append(("u", c.t("Refresh subscription quotas", "刷新订阅额度")))
    if state.get("demo"):
        items.append(("d", c.t("Replay demo timeline", "重播演示流程")))
    items.extend([
        ("l", c.t("Toggle language (EN / 中文)", "切换界面语言（EN / 中文）")),
        ("? / Esc", c.t("Toggle or close this help", "打开或关闭此帮助弹窗")),
        ("q", c.t("Quit agentop", "退出 agentop")),
    ])
    w = min(60, c.w - 4)
    max_rows = max(1, c.h - 6)
    shown = items[:max_rows]
    h = len(shown) + 4
    x = (c.w - w) // 2
    y = max(1, (c.h - 1 - h) // 2)
    for row in range(1, c.h - 1):
        c.rows[row] = [(ch, EDGE, BG, 0) for ch, _, _, _ in c.rows[row]]
    for row in range(max(1, y - 1), min(c.h - 1, y + h + 1)):
        c.put(x - 1, row, " " * (w + 2), INK, BG)
    c.box(x, y, w, h, c.t("Keybindings", "快捷键帮助"), IRIS, c.t("Help", "帮助"), PANEL, IRIS)
    key_col = 14
    for i, (k, desc) in enumerate(shown):
        c.put(x + 3, y + 1 + i, _clip(k, key_col - 1), MINT, bold=True)
        c.put(x + 3 + key_col, y + 1 + i, _clip(desc, w - 6 - key_col), INK)
    c.put(x + 3, y + h - 2, _clip(c.t("[? / Esc] Close", "[? / Esc] 关闭"), w - 6), MUTED)


def _trip(state, dismissed):
    return next((s for s in state["sessions"] if s["status"] == "tripped"
                 and s["id"] not in dismissed), None)


def render(state, width, height, selected=0, *, url="", dismissed=(), confirm=False, ansi=True, lang="en",
           graph="braille", span="60s", sort="default", show_help=False, rich_sgr=True):
    """Render a fully padded frame without cursor motion or trailing newline."""
    c = _Screen(max(0, width), max(0, height), lang)
    sessions = _sorted_sessions(state["sessions"], sort)
    demo = state["demo"]
    watch = state.get("mode") == "watch"
    unified = _is_unified(state)
    c.watch = watch
    trip = _trip(state, dismissed)
    if width < 56 or height < 15:
        c.put(0, 0, c.t("agentop  |  Resize to 56 x 15  |  q quit", "agentop  |  请放大至 56 x 15  |  q 退出"), AMBER)
        if trip:
            obs = watch or bool(trip.get("read_only"))
            c.put(0, 1, c.t("Threshold reached", "已触发告警") if obs else c.t("Circuit Breaker Triggered", "已触发熔断"), RED)
            c.put(0, 2, _safe(trip["id"]))
        return c.output(ansi, rich_sgr=rich_sgr)
    selected = min(max(0, selected), max(0, len(sessions) - 1))
    session = sessions[selected] if sessions else None
    c.put(0, 0, " " * width, INK, HEADER)
    c.put(2, 0, "▂▄▆█", MINT, HEADER)
    c.put(8, 0, "agentop", INK, HEADER, bold=True)
    active = sum(s["status"] == "active" for s in sessions)
    only = state.get("subscriptions")
    active_str = c.t("Quotas", "订阅额度") if only else c.t(f"{active} active", f"{active} 个活跃")
    c.put(18, 0, active_str, MINT, HEADER)
    left_end = 18 + _cells(active_str)
    if demo or state.get("showcase"):
        marker, marker_col = c.t("● DEMO", "● 模拟演示"), AMBER
    elif watch:
        marker, marker_col = c.t("● Observe only", "● 只读监听"), AMBER
    elif unified:
        marker, marker_col = c.t("● WATCH+PROXY", "● 监听+代理"), MINT
    else:
        marker, marker_col = c.t("● PROXY", "● 代理模式"), MINT
    marker_start = width - 13 - _cells(marker)
    trips = [s for s in sessions if s["status"] == "tripped"]
    if trips and not only:
        alerts = sum(watch or bool(s.get("read_only")) for s in trips)
        blocked = len(trips) - alerts
        parts = []
        if alerts:
            parts.append(c.t(f"{alerts} ALERT" + ("S" if alerts > 1 else ""), f"{alerts} 已告警"))
        if blocked:
            parts.append(c.t(f"{blocked} TRIPPED", f"{blocked} 已熔断"))
        pill = " ▲ " + " · ".join(parts) + " "
        pill_x = left_end + 2
        if alerts and blocked and pill_x + _cells(pill) + 2 > marker_start:
            pill = c.t(f" ▲ {len(trips)} ALERTS ", f" ▲ {len(trips)} 条提醒 ")
        if pill_x + _cells(pill) + 2 <= marker_start:
            c.put(pill_x, 0, pill, RED, PILL_RED, bold=True)
            left_end = pill_x + _cells(pill)
    c.right(width - 13, 0, marker, marker_col, HEADER, bold=True)
    c.right(width - 2, 0, _time(state["now"]), INK, HEADER)
    if url:
        end = marker_start - 3
        web_url = url
        prefix = c.t("Web  ", "网页 ")
        if end - _cells(prefix + _safe(web_url)) < left_end + 2:
            web_url = web_url.removeprefix("http://")
        label_url = prefix + _safe(web_url)
        if end - _cells(label_url) >= left_end + 2:
            c.right(end, 0, label_url, MUTED, HEADER)
    panels = _source_panels(c, state)
    resize_notice = False
    if only:
        if not panels:
            c.box(0, 1, width, 5, c.t("Get started", "开始使用"), MINT)
            c.put(3, 2, _clip(c.t("Add a service in the dashboard", "在网页面板添加第一个服务"), width - 6))
            c.put(3, 4, _clip(_safe(url) + "/#add", width - 6), IRIS)
        y = _draw_sources(c, state, panels, 1, height - 1)
        if (state.get("forecast") or state.get("account_usage")) and y + 4 <= height - 1:
            _forecast(c, state, y)
            y += 4
        if y < height - 1:
            hint = c.t("Remaining / resets in · local logs off", "剩余量 / 距重置 · 未读取本机日志")
            c.put(3, y, hint, MUTED)
        core_keys = []
    else:
        footer_y = height - 1
        want_forecast = "forecast" in state
        h = 8 if height >= 26 else 6 if height >= 21 else 4
        if height <= 32 and panels and (want_forecast or len(panels) >= 2) and height >= 26:
            h = 6
        _summary(c, state, h, graph=graph, span=span)
        cursor_y = 1 + h
        if panels and height >= 19:
            uncompacted_h = sum(max(1, len(rows)) + 2 for _, _, rows, _ in panels)
            compacted_h = 2 + sum(max(1, len(rows)) for _, _, rows, _ in panels)
            compact = len(panels) > 1 and (
                height <= 32 or cursor_y + uncompacted_h + (4 if want_forecast else 0) + 14 > footer_y
            )
            need_h = compacted_h if compact else uncompacted_h
            reserve_below = 14 if (height >= 26 and cursor_y + need_h + (4 if want_forecast else 0) + 14 <= footer_y) else 8
            src_limit = max(cursor_y, footer_y - reserve_below - (4 if want_forecast and height >= 26 else 0))
            if src_limit <= cursor_y:
                src_limit = max(cursor_y, footer_y - 8)
            cursor_y = _draw_sources(c, state, panels, cursor_y, src_limit, compact=compact)
        elif panels:
            resize_notice = True
        if want_forecast and cursor_y + 4 + 7 <= footer_y:
            _forecast(c, state, cursor_y)
            cursor_y += 4
        avail = max(7, footer_y - cursor_y)
        min_act = 8 if (height >= 26 and avail >= 13) else 4 if avail >= 8 else 3
        max_cap = max(1, avail - min_act - 3)
        n = min(max(2, len(sessions)), max_cap)
        _sessions(c, state, cursor_y, n, selected, sort=sort, sessions=sessions)
        y = cursor_y + n + 3
        _activity(c, state, y, footer_y - y, session, watch)
        core_keys = [("↑↓", c.t("Select", "选择"))]
        focus = session if confirm else trip or session
        observe = watch or bool(focus and focus.get("read_only"))
        if not observe:
            core_keys.append(("p", c.t("Pause", "暂停")))
        core_keys.append(("a", c.t("Acknowledge", "确认")) if observe else ("r", c.t("Resume", "恢复")))
    optional_keys = []
    if not state.get("showcase") and (state.get("quota_sync") or state.get("antigravity")) and (width >= 64 or only):
        optional_keys.append(("u", c.t("Sync quota", "刷新额度")))
    if demo:
        optional_keys.append(("d", c.t("Replay", "重播")))
    if not only and width >= 88:
        optional_keys.append(("s", c.t("Sort", "排序")))
    if not only and width >= 104:
        optional_keys.append(("g", c.t("Graph", "图表")))
    if not only and width >= 114:
        optional_keys.append(("t", "60m" if span == "60s" else "60s"))
    if width >= 80 or only:
        optional_keys.append(("l", c.t("Lang", "EN")))
    if width >= 72 or only:
        optional_keys.append(("?", c.t("Help", "帮助")))
    quit_key = ("q", c.t("Quit", "退出"))
    quit_w = _cells(quit_key[0]) + 1 + _cells(quit_key[1])
    keys = list(core_keys)
    used_x = 2 + sum(_cells(k) + 3 + _cells(lbl) for k, lbl in keys)
    for item in optional_keys:
        item_w = _cells(item[0]) + 3 + _cells(item[1])
        if used_x + item_w + quit_w + 2 <= width:
            keys.append(item)
            used_x += item_w
    keys.append(quit_key)
    x = 2
    for k, label in keys:
        c.put(x, height - 1, k, MINT, bold=True)
        c.put(x + _cells(k) + 1, height - 1, label, MUTED)
        x += _cells(k) + 3 + _cells(label)
    if resize_notice:
        notice = c.t("Resize to 19 rows", "增至19行看额度")
        if x + _cells(notice) + 2 <= width:
            c.right(width - 2, height - 1, notice, AMBER)
    elif any(s.get("unmetered") for s in sessions):
        c.right(width - 2, height - 1, c.t("Usage missing", "用量缺失") if x + 15 <= width else "USD?", RED)
    elif any(s.get("sample_rate") for s in sessions):
        c.right(width - 2, height - 1, c.t("Sample USD rates", "使用示例费率") if x + 19 <= width else c.t("Sample", "示例"), AMBER)
    elif not only and x + 24 <= width:
        c.right(width - 2, height - 1, c.t("Estimated costs · USD", "预估费用 · 美元"), MUTED)
    if show_help:
        _help_dialog(c, state, watch, y)
    elif confirm and session:
        _dialog(c, state, session, watch, True, y)
    elif trip:
        _dialog(c, state, trip, watch, False, y)
    return c.output(ansi, rich_sgr=rich_sgr)


@dataclass
class _Controls:
    selected: int = 0
    selected_id: str | None = None
    dismissed: set = field(default_factory=set)
    pending: str | None = None
    sort: str = "default"
    graph: str = "braille"
    span: str = "60s"
    show_help: bool = False

    def sync(self, state):
        sessions = _sorted_sessions(state["sessions"], self.sort)
        self.dismissed.intersection_update(s["id"] for s in sessions if s["status"] == "tripped")
        if not sessions:
            self.selected = 0
            self.selected_id = None
            self.pending = None
            return
        if self.selected_id is not None:
            idx = next((i for i, s in enumerate(sessions) if s["id"] == self.selected_id), None)
            if idx is not None:
                self.selected = idx
            else:
                self.selected = min(self.selected, len(sessions) - 1)
                self.selected_id = sessions[self.selected]["id"]
        else:
            self.selected = min(self.selected, len(sessions) - 1)
            self.selected_id = sessions[self.selected]["id"]
        if self.pending and (sessions[self.selected]["id"] != self.pending
                             or sessions[self.selected]["status"] not in ("paused", "tripped")):
            self.pending = None
        trip = _trip(state, self.dismissed)
        if trip and not self.pending:
            self.selected = next(i for i, s in enumerate(sessions) if s["id"] == trip["id"])
            self.selected_id = trip["id"]

    def key(self, key, state, monitor):
        """Handle the displayed snapshot; return False to quit."""
        if key in ("q", "\x03", "\x04"):
            return False
        if key == "?":
            self.show_help = not self.show_help
            return True
        if self.show_help:
            if key == "\x1b":
                self.show_help = False
            return True
        if key == "g":
            self.graph = "bars" if self.graph == "braille" else "braille"
            return True
        if key == "t":
            self.span = "60m" if self.span == "60s" else "60s"
            return True
        if key == "u" and not state.get("showcase") and (state.get("quota_sync") or state.get("antigravity")):
            monitor.refresh_quotas()
            return True
        if key == "d" and state["demo"]:
            monitor.replay()
            self.selected = 0
            self.selected_id = None
            self.dismissed.clear()
            self.pending = None
            return True
        sessions = _sorted_sessions(state["sessions"], self.sort)
        if key == "s" and sessions:
            self.sort = _SORT_ORDER[(_SORT_ORDER.index(self.sort) + 1) % len(_SORT_ORDER)]
            resorted = _sorted_sessions(state["sessions"], self.sort)
            if self.selected_id is not None:
                idx = next((i for i, s in enumerate(resorted) if s["id"] == self.selected_id), 0)
                self.selected = idx
            return True
        if not sessions:
            return True
        self.selected = min(max(0, self.selected), len(sessions) - 1)
        s = sessions[self.selected]
        sid = s["id"]
        self.selected_id = sid
        watch = state.get("mode") == "watch"
        observe = watch or bool(s.get("read_only"))
        resume = "a" if observe else "r"
        if self.pending:
            if key in (resume, "\r", "\n", "y") and self.pending == sid:
                monitor.action(sid, "resume")
                self.dismissed.discard(sid)
                self.pending = None
            elif key in ("\x1b", "n"):
                self.pending = None
        elif key == resume and s["status"] in ("paused", "tripped"):
            self.pending = sid
        elif _trip(state, self.dismissed):
            if key == "\x1b":
                self.dismissed.add(sid)
        elif key in ("k", "j"):
            self.selected = (self.selected + (1 if key == "j" else -1)) % len(sessions)
            self.selected_id = sessions[self.selected]["id"]
        elif key == "p" and not observe and s["status"] in ("active", "idle"):
            monitor.action(sid, "pause")
        return True


@contextlib.contextmanager
def _terminal():
    """Enable character input and VT output, restoring both on every exit."""
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetConsoleMode.restype = wintypes.BOOL
        kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.SetConsoleMode.restype = wintypes.BOOL
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdout.fileno()))
        mode = wintypes.DWORD()
        changed = bool(kernel.GetConsoleMode(handle, ctypes.byref(mode)))
        if changed:
            if not kernel.SetConsoleMode(handle, mode.value | 4 | 8):
                if not kernel.SetConsoleMode(handle, mode.value | 4):
                    raise OSError("Enable VT output or use Windows Terminal")

        def read(timeout):
            end = time.monotonic() + timeout
            while not msvcrt.kbhit():
                if time.monotonic() >= end:
                    return ""
                time.sleep(.015)
            char = msvcrt.getwch()
            if char in ("\x00", "\xe0"):
                return {"H": "k", "P": "j"}.get(msvcrt.getwch(), "")
            if char == "\x1b":
                seq_end = time.monotonic() + .03
                while not msvcrt.kbhit() and time.monotonic() < seq_end:
                    time.sleep(.005)
                if msvcrt.kbhit():
                    nxt = msvcrt.getwch()
                    if nxt in ("[", "O"):
                        buf = ""
                        while len(buf) < 16:
                            t_end = time.monotonic() + .02
                            while not msvcrt.kbhit() and time.monotonic() < t_end:
                                time.sleep(.003)
                            if not msvcrt.kbhit():
                                break
                            ch = msvcrt.getwch()
                            buf += ch
                            if "@" <= ch <= "~":
                                break
                        if buf.endswith("A"):
                            return "k"
                        if buf.endswith("B"):
                            return "j"
                        return ""
                    return ""
                return "\x1b"
            return char.lower()

        try:
            yield read
        finally:
            if changed:
                kernel.SetConsoleMode(handle, mode.value)
    else:
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        attrs = termios.tcgetattr(fd)

        def read(timeout):
            if not select.select([fd], [], [], timeout)[0]:
                return ""
            key = os.read(fd, 1)
            if not key:
                return "q"
            if key == b"\x1b" and select.select([fd], [], [], .03)[0]:
                nxt = os.read(fd, 1)
                if nxt == b"[":
                    seq = bytearray()
                    while len(seq) < 32 and select.select([fd], [], [], .03)[0]:
                        b = os.read(fd, 1)
                        if not b:
                            break
                        seq.extend(b)
                        if 0x40 <= b[0] <= 0x7E:
                            break
                    return {ord("A"): "k", ord("B"): "j"}.get(seq[-1] if seq else 0, "")
                if nxt == b"O" and select.select([fd], [], [], .03)[0]:
                    b = os.read(fd, 1)
                    return {b"A": "k", b"B": "j"}.get(b, "")
                return ""
            return key.decode("ascii", "ignore").lower()

        try:
            tty.setcbreak(fd)
            yield read
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, attrs)


def run(monitor, url, lang="en"):
    """Run on a foreground terminal. Pipelines receive a single plain frame."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        frame = render(monitor.snapshot(), 118, 33, url=url, ansi=False, lang=lang, graph="bars")
        try:
            print(frame)
        except UnicodeEncodeError:
            sys.stdout.buffer.write((frame + "\n").encode("utf-8"))
        return
    controls = _Controls()
    with _terminal() as read:
        try:
            # Alternate buffer, hidden cursor, no wrap for full-width rows.
            sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[?7l")
            previous = None
            prev_size = None
            while True:
                state = monitor.snapshot()
                controls.sync(state)
                w, h = shutil.get_terminal_size((100, 30))
                screen = render(state, w, h, controls.selected, url=url, lang=lang,
                                dismissed=controls.dismissed, confirm=bool(controls.pending),
                                graph=controls.graph, span=controls.span, sort=controls.sort,
                                show_help=controls.show_help)
                resized = prev_size is not None and (w, h) != prev_size
                if screen != previous or resized:
                    prefix = "\x1b[2J\x1b[H" if resized else "\x1b[H"
                    sys.stdout.write(prefix + screen.replace("\n", "\x1b[1E"))
                    sys.stdout.flush()
                    previous = screen
                    prev_size = (w, h)
                key = read(.25)
                if key == "l":
                    lang = "en" if lang == "zh" else "zh"
                    continue
                if key and not controls.key(key, state, monitor):
                    return
        except KeyboardInterrupt:
            return
        finally:
            sys.stdout.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
