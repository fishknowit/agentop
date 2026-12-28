"""Always-on-top quota companion with an optional Windows notification icon."""
from __future__ import annotations

import base64
import math
import os
import re
import sys
import threading
import time
import unicodedata
import webbrowser
from dataclasses import dataclass
from importlib.resources import files

_BG = "#101923"
_TEXT = "#f3f7fa"
_MUTED = "#a3b3c5"
_LINE = "#243241"
_BORDER = "#314353"
_HOVER = "#1d2b3a"
_TRACK = "#2d3e50"
_MINT = "#48d9b8"
_AMBER = "#ffb563"
_RED = "#ff6b73"
_ALERT_BG = "#2b1620"
_ALERT_BORDER = "#782b38"
_ALERT_PILL = "#4b1e29"
_ALERT_PILL_HOVER = "#662837"
_ALERT_TEXT = "#f5b8bf"
_COLORS = {"claude": "#fa986e", "antigravity": "#ae9cfd", "codex": _MINT}
_TITLE = {"claude": "Claude Code", "antigravity": "Antigravity", "codex": "Codex"}

_DUR_RE = re.compile(r"(\d+)\s*([dhm])\b", re.I)
_DRAG_THRESHOLD = 4
_TOAST_COOLDOWN = 30.0


@dataclass(frozen=True)
class Limit:
    left: float | None = None
    countdown: str = ""

    @property
    def pct(self):
        if self.left is None:
            return "—"
        if 0 < self.left < .1:
            return "<0.1%"
        if 99.9 < self.left < 100:
            return ">99.9%"
        return f"{self.left:.1f}".removesuffix(".0") + "%"


@dataclass(frozen=True)
class Row:
    source: str
    group: str = ""
    week: Limit = Limit()
    short: Limit = Limit()
    status: str = ""


@dataclass(frozen=True)
class TrippedAlert:
    sid: str
    reason: str = ""
    blocked: int = 0
    can_resume: bool = True
    count: int = 1


@dataclass(frozen=True)
class LiveStats:
    rpm: float = 0.0
    tpm: int = 0
    active: int = 0
    total: int = 0
    tripped: TrippedAlert | None = None


def _char_width(ch):
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _display_width(text):
    return sum(_char_width(ch) for ch in text)


def _clip(text, max_units=15):
    """Clip text using East Asian display width so CJK glyphs never overflow columns."""
    if max_units <= 0:
        return ""
    if _display_width(text) <= max_units:
        return text
    if max_units == 1:
        return "…"
    used = 0
    out = []
    for ch in text:
        w = _char_width(ch)
        if used + w > max_units - 1:
            break
        out.append(ch)
        used += w
    return "".join(out).rstrip() + "…"


def _severity_color(left, color):
    if left is None:
        return color
    if left <= 5:
        return _RED
    if left < 20:
        return _AMBER
    return color


def _expired(window, now):
    if not isinstance(window, dict):
        return False
    left, reset = window.get("remaining"), window.get("reset_at")
    return (type(left) in (int, float) and 0 <= left <= 100
            and type(reset) in (int, float) and reset <= now)


def _limit(window, now, zh):
    if not window:
        return Limit()
    left, reset = window.get("remaining"), window.get("reset_at")
    if type(left) not in (int, float) or not 0 <= left <= 100:
        return Limit()
    if reset is None:
        return Limit(left, "—")
    if type(reset) not in (int, float) or not now < reset < 253402300800:
        return Limit()
    seconds = math.ceil(reset - now)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        text = f"{days}天{hours}时" if zh else f"{days}d {hours}h"
    elif hours:
        text = f"{hours}时{minutes}分" if zh else f"{hours}h {minutes}m"
    elif minutes:
        text = f"{minutes}分" if zh else f"{minutes}m"
    else:
        text = "<1分" if zh else "<1m"
    return Limit(left, text)


def _quota_minutes(quota):
    minutes = quota.get("minutes")
    if type(minutes) in (int, float) and minutes > 0:
        return float(minutes)
    label = str(quota.get("label") or "").strip().lower()
    match = _DUR_RE.search(label)
    if match:
        amount = int(match.group(1))
        unit = match.group(2).lower()
        return float(amount * {"d": 1440, "h": 60, "m": 1}[unit])
    if "week" in label or "secondary" in label:
        return 10080.0
    if "primary" in label:
        return 300.0
    return None


def _codex_windows(quotas):
    """Match Codex weekly and short windows across explicit, fallback, and dynamic durations."""
    items = [q for q in (quotas or ()) if isinstance(q, dict)]
    if not items:
        return None, None
    weekly = None
    short = None
    used_ids = set()

    def norm(q):
        return str(q.get("label") or "").strip().lower()

    for idx, q in enumerate(items):
        mins = q.get("minutes")
        lbl = norm(q)
        if weekly is None and (mins == 10080 or lbl in ("codex 7d", "7d", "weekly", "codex weekly")):
            weekly = q
            used_ids.add(idx)
        elif short is None and (mins == 300 or lbl in ("codex 5h", "5h")):
            short = q
            used_ids.add(idx)

    for idx, q in enumerate(items):
        if idx in used_ids:
            continue
        lbl = norm(q)
        mins = _quota_minutes(q)
        if weekly is None and lbl in ("codex secondary", "secondary") and (mins is None or mins >= 1440):
            weekly = q
            used_ids.add(idx)
        elif short is None and lbl in ("codex primary", "primary") and (mins is None or mins < 1440):
            short = q
            used_ids.add(idx)

    remaining = [(idx, q) for idx, q in enumerate(items) if idx not in used_ids]
    if remaining and (weekly is None or short is None):
        remaining.sort(key=lambda pair: (
            _quota_minutes(pair[1]) if _quota_minutes(pair[1]) is not None else float("inf"),
            pair[1].get("reset_at") if type(pair[1].get("reset_at")) in (int, float) else 0,
        ))
        if weekly is None and short is None:
            if len(remaining) >= 2:
                short = remaining[0][1]
                weekly = remaining[-1][1]
            else:
                sole = remaining[0][1]
                mins = _quota_minutes(sole)
                if mins is not None and mins >= 1440:
                    weekly = sole
                else:
                    short = sole
        elif weekly is None:
            cand = remaining[-1][1]
            mins = _quota_minutes(cand)
            if mins is None or mins >= 1440 or short is not None:
                weekly = cand
        elif short is None:
            cand = remaining[0][1]
            mins = _quota_minutes(cand)
            if mins is None or mins < 1440 or weekly is not None:
                short = cand

    return weekly, short


def quota_rows(state, lang="zh"):
    """Build only enabled rows. The Antigravity pool is never native Claude usage."""
    zh = lang == "zh"
    now = state["now"]
    result = []
    waiting = "等待上报" if zh else "Waiting"
    resetting = "重置中" if zh else "Resetting"
    failed = "同步失败" if zh else "Sync failed"
    loading = "同步中" if zh else "Syncing"
    enabled = state.get("enabled")
    if enabled is None:
        enabled = [key for key, field in (("claude", "claude"), ("antigravity", "antigravity"),
                                         ("codex", "quota_sync")) if state.get(field)]
        if state.get("quotas") and "codex" not in enabled and not state.get("demo"):
            enabled.append("codex")

    if "log_sources" in state:
        auto_codex = "codex" in (state.get("log_sources") or ())
    else:
        auto_codex = bool(state.get("local_logs"))
    if auto_codex and "codex" not in enabled:
        enabled = [*enabled, "codex"]

    def add(source, weekly, short, group="", status=""):
        week = _limit(weekly, now, zh)
        five = _limit(short, now, zh)
        if week.left is None and five.left is None and not status:
            if _expired(weekly, now) or _expired(short, now):
                status = resetting
            else:
                status = waiting
        result.append(Row(source, group, week, five, status))

    for source in enabled:
        if source == "claude":
            windows = (state.get("claude") or {}).get("windows", {})
            add(source, windows.get("seven_day"), windows.get("five_hour"))
        elif source == "antigravity":
            ag = state.get("antigravity") or {}
            groups = ag.get("groups", [])
            if not groups:
                status = loading if ag.get("busy") else (failed if ag.get("failed") else loading)
                add(source, None, None, status=status)
            for group in groups:
                label = {"Gemini Models": "Gemini", "Claude and GPT models": "Claude & GPT"}.get(
                    group["name"], group["name"])
                windows = group["windows"]
                status = loading if ag.get("busy") else ""
                add(source, windows.get("weekly"), windows.get("5h"), label, status=status)
        elif source == "codex":
            sync = state.get("quota_sync") or {}
            quotas = state.get("quotas", [])
            weekly, short = _codex_windows(quotas)
            status = ""
            if sync.get("busy"):
                status = loading
            elif sync.get("source") == "logs" and sync.get("checked"):
                status = ("日志" if zh else "Logs") if weekly or short else failed
            add(source, weekly, short, status=status)
    return result


def _read_only(state, session):
    """A log session remains observational even when the proxy is also running."""
    return state.get("mode") == "watch" or bool(session.get("read_only"))


def live_stats(state, lang="zh"):
    """Summarize active burn rate and tripped circuit breakers from live sessions."""
    sessions = state.get("sessions") or ()
    if not sessions:
        return None
    rpm = 0.0
    tpm = 0
    active = 0
    tripped_sessions = []
    for s in sessions:
        if not isinstance(s, dict):
            continue
        rate = s.get("rpm") or 0.0
        if type(rate) in (int, float) and math.isfinite(rate) and rate > 0:
            rpm += float(rate)
        tokens = s.get("tpm") or 0
        if type(tokens) in (int, float) and math.isfinite(tokens) and tokens > 0:
            tpm += int(tokens)
        if s.get("status") == "active":
            active += 1
        elif s.get("status") == "tripped":
            tripped_sessions.append(s)

    tripped = None
    if tripped_sessions:
        # A log-only alert needs human intervention: the agent can still be spending.
        tripped_sessions.sort(
            key=lambda item: (_read_only(state, item), int(item.get("blocked") or 0),
                              float(item.get("last") or 0.0)),
            reverse=True,
        )
        top = tripped_sessions[0]
        sid = str(top.get("id") or "session")
        reason = (str(top.get("reason_zh") or top.get("reason") or "")
                  if lang == "zh" else str(top.get("reason") or ""))
        read_only = _read_only(state, top)
        blocked = 0 if read_only else max(0, int(top.get("blocked") or 0))
        tripped = TrippedAlert(
            sid=sid,
            reason=reason.strip(),
            blocked=blocked,
            can_resume=not read_only,
            count=len(tripped_sessions),
        )
    return LiveStats(rpm=round(rpm, 6), tpm=tpm, active=active, total=len(sessions), tripped=tripped)


def _fmt_rate(rpm):
    if rpm <= 0:
        return "$0/m"
    if rpm < 0.001:
        return "<$0.001/m"
    if rpm < 1:
        return f"${rpm:.3f}/m"
    return f"${rpm:.2f}/m"


def _fmt_tokens(tpm):
    if tpm >= 1_000_000:
        return f"{tpm / 1_000_000:.1f}".removesuffix(".0") + "M"
    if tpm >= 1_000:
        return f"{tpm / 1_000:.1f}".removesuffix(".0") + "k"
    return str(int(tpm))


def _burn_text(live, lang="zh"):
    active_label = f"{live.active} 活跃" if lang == "zh" else f"{live.active} active"
    return f"{_fmt_rate(live.rpm)} · {_fmt_tokens(live.tpm)} tok/m · {active_label}"


def _fit_tip(text, limit=127):
    """Truncate tooltip on line boundaries so percentages are never split."""
    if len(text) <= limit:
        return text
    lines = text.splitlines()
    if not lines:
        return text[:limit - 1] + "…"
    kept = []
    used = 0
    for line in lines:
        extra = len(line) + (1 if kept else 0)
        if used + extra <= limit - 2:
            kept.append(line)
            used += extra
        else:
            break
    if kept:
        return "\n".join(kept) + "\n…"
    return lines[0][:limit - 1] + "…"


def _tip(rows, lang, demo, live=None):
    title = "agentop"
    if demo:
        title += " · " + ("演示" if lang == "zh" else "Demo")
    lines = []
    if rows:
        lines.append(title + ("   周 / 5时" if lang == "zh" else "   7d / 5h"))
        for row in rows:
            label = "AG " + row.group if row.group else _TITLE[row.source]
            if row.week.left is None and row.short.left is None and row.status:
                lines.append(f"{label}  {row.status}")
            else:
                lines.append(f"{label}  {row.week.pct} / {row.short.pct}")
    else:
        lines.append(title)
    if live is not None:
        if live.tripped:
            tr = live.tripped
            if tr.can_resume:
                status = "已熔断" if lang == "zh" else "Tripped"
            else:
                status = "仅告警，未拦截" if lang == "zh" else "Alert only, no blocking"
            alert = f"! {status} · {tr.sid}"
            if tr.blocked:
                alert += f" ({tr.blocked}拦截)" if lang == "zh" else f" ({tr.blocked} blk)"
            lines.insert(1, alert)
        else:
            lines.append(_burn_text(live, lang))
    return _fit_tip("\n".join(lines), 127)


def _icons(tk, root, size):
    images = {}
    for key in _TITLE:
        try:
            path = files("agentop") / "static" / "brands" / (key + ".png")
            image = tk.PhotoImage(master=root, data=base64.b64encode(path.read_bytes()))
            images[key] = image.subsample(max(1, round(image.width() / size)))
        except (OSError, tk.TclError, KeyError):
            pass
    return images


class _Companion:
    width = 278

    def __init__(self, tk, root, monitor, url, lang):
        self.tk, self.root, self.monitor = tk, root, monitor
        self.zh, self.lang, self.url = lang == "zh", lang, url
        self.tray = None
        self.visible = True
        self.compact = False
        self.rows = []
        self.demo = False
        self.live = None
        self.drag = None
        self.last = None
        self.height = 0
        self.xy = None
        self.stopped = False
        self._dirty = False
        self._throttled = False
        self._hovered = None
        self._pressed = None
        self._press_root = None
        self._moved = False
        self._alert_rect = None
        self._footer_rect = None
        self._empty_rect = None
        self._timers = {}
        self._tripped_seen = set()
        self._last_toast_at = {}
        self._tk_menu = None
        root.withdraw()
        root.title("agentop")
        root.resizable(False, False)
        root.attributes("-topmost", True)
        root.configure(background=_BG)
        root.protocol("WM_DELETE_WINDOW", self.stop)
        root.bind("<Map>", self._on_map)
        root.bind("<Unmap>", self._on_unmap)
        self.scale = max(1, min(2.5, root.winfo_fpixels("1i") / 96)) if os.name == "nt" else 1
        self.canvas = tk.Canvas(root, bg=_BG, highlightthickness=1,
                                highlightbackground=_BORDER, highlightcolor=_MINT, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.icons = _icons(tk, root, 21 * self.scale)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Button-3>", lambda _: self.menu())
        if sys.platform == "darwin":
            self.canvas.bind("<Button-2>", lambda _: self.menu())
            self.canvas.bind("<Control-Button-1>", lambda _: self.menu())
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", self.leave)
        if os.name == "nt":
            from .tray_win import Notification
            try:
                self.tray = Notification()
            except OSError:
                # A normal taskbar window still allows minimize/restore on
                # desktops without a notification area.
                pass
        if self.tray:
            root.overrideredirect(True)

    def start(self):
        foreground = self.tray.foreground() if self.tray else None
        self.tick()
        self.show()
        if self.tray:
            self.tray.preserve_focus(self.root, foreground)
            self.poll()

    def t(self, zh, en):
        return zh if self.zh else en

    def px(self, n):
        return round(n * self.scale)

    def _schedule(self, name, delay_ms, callback):
        timers = getattr(self, "_timers", None)
        if timers is None:
            self._timers = timers = {}
        old = timers.pop(name, None)
        if old is not None:
            try:
                self.root.after_cancel(old)
            except Exception:
                pass
        if not getattr(self, "stopped", False):
            timers[name] = self.root.after(delay_ms, callback)

    def _on_map(self, event=None):
        if event is None or getattr(event, "widget", None) is self.root:
            self.visible = True
            if getattr(self, "_dirty", False):
                self._dirty = False
                self.draw()

    def _on_unmap(self, event=None):
        if event is None or getattr(event, "widget", None) is self.root:
            self.visible = False

    def _work_area(self, point=None):
        area = None
        if self.tray and hasattr(self.tray, "area"):
            try:
                area = self.tray.area(point)
            except TypeError:
                area = self.tray.area()
            except Exception:
                area = None
        if isinstance(area, tuple) and len(area) == 4 and all(type(v) in (int, float) for v in area):
            return int(area[0]), int(area[1]), int(area[2]), int(area[3])
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _clamp_xy(self, x, y, width, height, *, anchor=None):
        left, top, right, bottom = self._work_area(anchor)
        max_x = max(left, right - width)
        max_y = max(top, bottom - height)
        return max(left, min(int(x), max_x)), max(top, min(int(y), max_y))

    def _border_color(self):
        live = getattr(self, "live", None)
        return _RED if (live and live.tripped) else _BORDER

    def resize(self, height):
        width = self.px(self.width)
        self.height = self.px(height)
        if self.xy is None:
            left, top, right, bottom = self._work_area(None)
            x = right - width - self.px(18)
            y = min(top + self.px(82), bottom - self.height - self.px(12))
            self.xy = self._clamp_xy(x, y, width, self.height, anchor=None)
        else:
            cx = self.xy[0] + width // 2
            cy = self.xy[1] + self.height // 2
            self.xy = self._clamp_xy(self.xy[0], self.xy[1], width, self.height, anchor=(cx, cy))
        x, y = self.xy
        self.root.geometry(f"{width}x{self.height}+{x}+{y}")
        self.root.update_idletasks()
        if self.tray:
            self.tray.position(self.root, x, y, width, self.height, border=self._border_color())

    def show(self):
        self.visible = True
        if getattr(self, "_dirty", False):
            self._dirty = False
            self.draw()
        if self.tray:
            foreground = self.tray.foreground()
            self.tray.position(self.root, *self.xy, self.px(self.width), self.height,
                               border=self._border_color())
            self.tray.show(self.root)
            self.root.update_idletasks()
            self.tray.preserve_focus(self.root, foreground)
        else:
            self.root.deiconify()
        if getattr(self, "_throttled", False) and hasattr(self, "monitor") and not getattr(self, "stopped", False):
            self._throttled = False
            self._schedule("tick", 50, self.tick)

    def minimize(self):
        if self.tray:
            if self.tray.ready:
                self.visible = False
                self.root.withdraw()
        else:
            self.root.iconify()

    def _destroy_menu(self, menu=None):
        target = menu if menu is not None else getattr(self, "_tk_menu", None)
        if target is not None:
            try:
                target.destroy()
            except Exception:
                pass
            if target is getattr(self, "_tk_menu", None):
                self._tk_menu = None

    def stop(self):
        self.stopped = True
        timers = getattr(self, "_timers", None)
        if timers:
            for tid in list(timers.values()):
                try:
                    self.root.after_cancel(tid)
                except Exception:
                    pass
            timers.clear()
        self._destroy_menu()
        try:
            self.root.quit()
        except Exception:
            pass

    def poll(self):
        if getattr(self, "stopped", False):
            return
        try:
            while self.tray and self.tray.pending and not self.stopped:
                self.action(self.tray.pending.pop(0))
        except Exception:
            pass
        if not self.stopped:
            self._schedule("poll", 100, self.poll)

    def _notify_tripped(self, state):
        sessions = state.get("sessions") or ()
        seen = getattr(self, "_tripped_seen", None)
        if seen is None:
            self._tripped_seen = seen = set()
        last_toast = getattr(self, "_last_toast_at", None)
        if last_toast is None:
            self._last_toast_at = last_toast = {}

        now_tripped = {}
        for s in sessions:
            if isinstance(s, dict) and s.get("status") == "tripped":
                sid = str(s.get("id") or "")
                if sid:
                    now_tripped[sid, _read_only(state, s)] = s
        seen.intersection_update(now_tripped)
        if not now_tripped:
            return
        now_mono = time.monotonic()
        for key, stamp in list(last_toast.items()):
            if now_mono - stamp >= _TOAST_COOLDOWN:
                del last_toast[key]
        # A log warning and a proxy trip for a reused ID are distinct events.
        for key, s in now_tripped.items():
            if key in seen:
                continue
            seen.add(key)
            if key in last_toast:
                continue
            last_toast[key] = now_mono
            if self.tray and hasattr(self.tray, "notify"):
                sid, read_only = key
                reason = (str(s.get("reason_zh") or s.get("reason") or "")
                          if self.zh else str(s.get("reason") or ""))
                parts = [sid]
                if read_only:
                    title = self.t("agentop · 只读告警，未拦截", "agentop · Alert only, no blocking")
                    parts.append(self.t("请检查并手动停止会话", "Check the agent and stop it manually"))
                else:
                    title = self.t("agentop · 熔断告警", "agentop · Circuit tripped")
                    blocked = max(0, int(s.get("blocked") or 0))
                    if blocked:
                        parts.append(self.t(f"已拦截 {blocked} 次", f"{blocked} blocked"))
                if reason:
                    parts.append(reason)
                body = " · ".join(parts)
                try:
                    self.tray.notify(title, body, level="warning" if read_only else "error")
                except Exception:
                    pass

    def tick(self, *, schedule=True):
        if getattr(self, "stopped", False):
            return
        interval = 1000
        try:
            state = self.monitor.snapshot()
            self.rows = quota_rows(state, self.lang)
            self.demo = bool(state.get("showcase") or state.get("demo"))
            self.live = live_stats(state, self.lang)
            self._notify_tripped(state)
            key = (self.rows, self.demo, self.compact, self.live)
            if key != self.last:
                self.last = key
                if self.tray:
                    self.tray.tooltip(_tip(self.rows, self.lang, self.demo, self.live))
                if self.visible:
                    self._dirty = False
                    self.draw()
                else:
                    self._dirty = True
            idle_hidden = (not self.visible
                           and not (self.live and (self.live.active or self.live.tripped)))
            self._throttled = idle_hidden
            if idle_hidden:
                interval = 4000
        except Exception:
            interval = 2000
        if schedule and not getattr(self, "stopped", False):
            self._schedule("tick", interval, self.tick)

    def _open_url(self, target):
        # Offload OS browser handoff to a daemon thread so Tk stays responsive.
        # A brief join keeps fast mocks deterministic without blocking real launches.
        thread = threading.Thread(target=webbrowser.open, args=(target,), daemon=True)
        thread.start()
        thread.join(0.05)

    def menu(self):
        items = [
            (self.t("隐藏浮窗", "Hide window") if self.visible else self.t("显示浮窗", "Show window"), "toggle"),
            (self.t("完整模式", "Expanded") if self.compact else self.t("精简模式", "Compact"), "compact"),
            (self.t("打开面板", "Open dashboard"), "web"),
        ]
        if not self.demo:
            items.append((self.t("添加服务", "Add service"), "add"))
            if hasattr(self.monitor, "refresh_quotas"):
                items.append((self.t("刷新额度", "Refresh quotas"), "refresh"))
        items.extend([None, (self.t("退出 agentop", "Quit agentop"), "quit")])
        if self.tray:
            self.action(self.tray.popup(items))
            return
        self._destroy_menu()
        menu = self.tk.Menu(self.root, tearoff=False)
        self._tk_menu = menu
        for item in items:
            if item is None:
                menu.add_separator()
            else:
                menu.add_command(label=item[0], command=lambda key=item[1]: self.action(key))
        try:
            menu.tk_popup(*self.root.winfo_pointerxy())
        finally:
            try:
                menu.grab_release()
            finally:
                if os.name == "nt":
                    self._destroy_menu(menu)
                else:
                    try:
                        menu.bind("<Unmap>", lambda _e, m=menu: self.root.after_idle(lambda: self._destroy_menu(m)))
                    except Exception:
                        self._destroy_menu(menu)

    def action(self, key):
        if isinstance(key, tuple) and len(key) == 2 and key[0] == "resume":
            sid = key[1]
            if hasattr(self.monitor, "action"):
                self.monitor.action(sid, "resume")
                self.tick(schedule=False)
            return
        if key == "quit":
            self.stop()
        elif key == "menu":
            self.menu()
        elif key == "show":
            self.show()
        elif key == "toggle":
            self.minimize() if self.visible else self.show()
        elif key == "compact":
            self.compact = not self.compact
            self.draw()
            if not self.visible:
                self.show()
        elif key == "refresh":
            self.monitor.refresh_quotas()
        elif key in ("web", "add"):
            self._open_url(self.url + ("#add" if key == "add" else ""))

    @staticmethod
    def _in_rect(x, y, rect):
        return bool(rect) and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    def hit(self, event):
        x, y = event.x / self.scale, event.y / self.scale
        if y < 39:
            if x >= 243:
                return "menu"
            if x >= 214:
                return "toggle"
            if x >= 182:
                return "compact"
            return "drag"
        if self._in_rect(x, y, getattr(self, "_alert_rect", None)):
            live = getattr(self, "live", None)
            tripped = live.tripped if live else None
            if tripped and tripped.can_resume and hasattr(self.monitor, "action"):
                return ("resume", tripped.sid)
            return "web"
        if not getattr(self, "rows", None):
            if self._in_rect(x, y, getattr(self, "_empty_rect", None)):
                return "web" if getattr(self, "demo", False) else "add"
            return "drag"
        if not self.compact and self._in_rect(x, y, getattr(self, "_footer_rect", None)):
            return "web"
        return "drag"

    def _set_hover(self, key):
        prev = getattr(self, "_hovered", None)
        if key == prev:
            return
        self._hovered = key
        canvas = getattr(self, "canvas", None)
        if canvas is None:
            return
        for tag in ("compact", "toggle", "menu"):
            canvas.itemconfigure(f"hover_{tag}", state="normal" if key == tag else "hidden")
        if getattr(self, "_alert_rect", None):
            is_alert = (isinstance(key, tuple) and key[0] == "resume") or key == "alert"
            canvas.itemconfigure("alert_pill", fill=_ALERT_PILL_HOVER if is_alert else _ALERT_PILL)

    def hover(self, event):
        key = self.hit(event)
        self.canvas.configure(cursor="fleur" if key == "drag" else "hand2")
        hover_key = key
        if key == "web" and self._in_rect(event.x / self.scale, event.y / self.scale,
                                          getattr(self, "_alert_rect", None)):
            hover_key = "alert"
        self._set_hover(hover_key)

    def leave(self, _event=None):
        self._set_hover(None)

    def press(self, event):
        key = self.hit(event)
        self._pressed = key
        self._press_root = (event.x_root, event.y_root)
        self._moved = False
        if key == "drag":
            # Use the top-level window origin so dragging never jumps when an OS title bar exists.
            win_x = self.root.winfo_x()
            win_y = self.root.winfo_y()
            self.drag = (event.x_root - win_x, event.y_root - win_y)
        else:
            self.drag = None

    def move(self, event):
        press_root = getattr(self, "_press_root", None)
        if press_root is not None:
            if (abs(event.x_root - press_root[0]) >= _DRAG_THRESHOLD
                    or abs(event.y_root - press_root[1]) >= _DRAG_THRESHOLD):
                self._moved = True
        if self.drag is not None:
            raw_x = event.x_root - self.drag[0]
            raw_y = event.y_root - self.drag[1]
            width = self.px(self.width)
            height = self.height or self.px(96)
            x, y = self._clamp_xy(raw_x, raw_y, width, height, anchor=(event.x_root, event.y_root))
            self.xy = (x, y)
            self.root.geometry(f"+{x}+{y}")

    def release(self, event):
        pressed = getattr(self, "_pressed", None)
        moved = getattr(self, "_moved", False)
        self.drag = None
        self._pressed = None
        self._press_root = None
        self._moved = False
        if pressed and pressed != "drag" and not moved and self.hit(event) == pressed:
            self.action(pressed)

    def text(self, x, y, value, size=12, ink=_TEXT, bold=False, anchor="w"):
        face = ("Microsoft YaHei UI" if any(ord(ch) > 0x3000 for ch in value)
                else "Segoe UI") if os.name == "nt" else "Helvetica"
        self.canvas.create_text(self.px(x), self.px(y), text=value, anchor=anchor, fill=ink,
                                font=(face, -self.px(size), "bold" if bold else "normal"))

    def line(self, *coords, ink=_LINE, width=1):
        self.canvas.create_line(*map(self.px, coords), fill=ink, width=max(1, self.px(width)),
                                capstyle="round", joinstyle="round")

    def mark(self, x, y, source):
        if source in self.icons:
            self.canvas.create_image(self.px(x), self.px(y), image=self.icons[source])
        else:
            self.text(x, y, _TITLE[source][0], 15, _COLORS[source], True, "center")

    def limit(self, x, y, data, color):
        ink = _severity_color(data.left, color)
        self.text(x, y, data.pct, 14, ink, True)
        if not self.compact:
            self.line(x+1, y+14, x+55, y+14, ink=_TRACK, width=3)
            if data.left:
                self.line(x+1, y+14, x+1+max(.5, .54*data.left), y+14, ink=ink, width=3)
            self.text(x, y+29, data.countdown or "—", 10.5, _MUTED)

    def _draw_alert(self, y, tripped):
        cv = self.canvas
        can_resume = tripped.can_resume and hasattr(self.monitor, "action")
        pill_label = self.t("恢复", "Resume") if can_resume else self.t("查看", "Open")
        is_hover = (self._hovered == "alert"
                    or (isinstance(self._hovered, tuple) and self._hovered[0] == "resume"))
        pill_fill = _ALERT_PILL_HOVER if is_hover else _ALERT_PILL
        if self.compact:
            cv.create_rectangle(*map(self.px, (8, y + 5, self.width - 8, y + 33)),
                                fill=_ALERT_BG, outline=_ALERT_BORDER, width=1)
            cv.create_oval(*map(self.px, (15, y + 16, 21, y + 22)), fill=_RED, outline="")
            status = self.t("已熔断", "Tripped") if tripped.can_resume else self.t("未拦截", "Alert only")
            label = f"{status} · {tripped.sid}"
            self.text(26, y + 19, _clip(label, 21), 10.5, _TEXT, True)
            rect = (204, y + 9, 264, y + 29)
            cv.create_rectangle(*map(self.px, rect), fill=pill_fill, outline=_RED, width=1,
                                tags=("alert_pill",))
            self.text(234, y + 19, pill_label, 10, _TEXT, True, "center")
            self._alert_rect = rect
            return y + 38
        cv.create_rectangle(*map(self.px, (8, y + 6, self.width - 8, y + 54)),
                            fill=_ALERT_BG, outline=_ALERT_BORDER, width=1)
        cv.create_oval(*map(self.px, (15, y + 15.5, 22, y + 22.5)), fill=_RED, outline="")
        sid_label = f"{tripped.sid} +{tripped.count - 1}" if tripped.count > 1 else tripped.sid
        self.text(27, y + 19, _clip(sid_label, 20), 11, _TEXT, True)
        rect = (202, y + 10, 264, y + 29)
        cv.create_rectangle(*map(self.px, rect), fill=pill_fill, outline=_RED, width=1,
                            tags=("alert_pill",))
        self.text(233, y + 19.5, pill_label, 10.5, _TEXT, True, "center")
        if not tripped.can_resume:
            detail = self.t("只读告警，未拦截", "Alert only, no blocking")
            if tripped.reason:
                detail += f" · {tripped.reason}"
        elif tripped.blocked:
            prefix = self.t(f"已拦截 {tripped.blocked} 次", f"{tripped.blocked} blocked")
            detail = f"{prefix} · {tripped.reason}" if tripped.reason else prefix
        else:
            detail = tripped.reason or self.t("会话触发保护", "Circuit tripped")
        self.text(16, y + 40, _clip(detail, 36), 10, _ALERT_TEXT)
        self._alert_rect = rect
        return y + 60

    def _draw_live_strip(self, y, live):
        cv = self.canvas
        cy = y + 12
        dot_color = _RED if live.tripped else (_MINT if live.active else _MUTED)
        cv.create_oval(*map(self.px, (15.5, cy - 2.5, 20.5, cy + 2.5)), fill=dot_color, outline="")
        ink = _TEXT if (live.active or live.rpm > 0) else _MUTED
        self.text(27, cy, _clip(_burn_text(live, self.lang), 36), 10.5, ink)
        y += 24
        self.line(15, y, self.width - 15, y)
        return y

    def draw(self):
        cv = self.canvas
        cv.delete("all")
        cv.configure(highlightbackground=self._border_color())
        for shift in (0, 7):
            cv.create_polygon(*map(self.px, (14+shift, 26, 21+shift, 13, 26+shift, 13, 19+shift, 26)), fill=_MINT)
        cv.create_polygon(*map(self.px, (29, 26, 32, 21, 35, 26)), fill=_MINT)
        self.text(42, 19, "agentop", 16, _TEXT, True)
        if self.demo:
            self.text(116, 20, self.t("演示", "Demo"), 10.5, _MINT)
        for tag, bounds in (("compact", (183, 6, 213, 34)),
                            ("toggle", (215, 6, 242, 34)),
                            ("menu", (244, 6, 272, 34))):
            cv.create_rectangle(
                *map(self.px, bounds), fill=_HOVER, outline="",
                state="normal" if self._hovered == tag else "hidden",
                tags=(f"hover_{tag}",),
            )
        tip = 23 if self.compact else 16
        self.line(193, 39-tip, 198, tip, 203, 39-tip, ink=_MUTED, width=1.5)
        self.line(223, 20, 234, 20, ink=_MUTED, width=1.5)
        for x in (251, 256, 261):
            cv.create_oval(*map(self.px, (x-1.25, 19, x+1.25, 21.5)), fill=_MUTED, outline="")
        self.line(1, 39, self.width-1, 39)

        y = 39
        self._alert_rect = None
        self._footer_rect = None
        self._empty_rect = None
        if self.live and self.live.tripped:
            y = self._draw_alert(y, self.live.tripped)
        if self.live is not None:
            y = self._draw_live_strip(y, self.live)

        if not self.rows:
            cta = (self.t("打开面板", "Open dashboard") if self.demo
                   else self.t("＋ 添加服务", "+ Add service"))
            if self.live is None:
                self.text(self.width / 2, y + 28, cta, 13, _MINT, True, "center")
                self._empty_rect = (40, y + 10, self.width - 40, y + 46)
                self.resize(y + 57)
            else:
                self.text(self.width / 2, y + 20, cta, 12, _MINT, True, "center")
                self._empty_rect = (40, y + 4, self.width - 40, y + 36)
                self.resize(y + 40)
            return

        self.text(15, y + 17, self.t("剩余额度", "Quota left"), 11, _MUTED)
        self.text(137, y + 17, self.t("周额度", "Weekly"), 11, _MUTED)
        self.text(207, y + 17, self.t("5 小时", "5-hour"), 11, _MUTED)
        y += 30
        for row in self.rows:
            center = y + (16 if self.compact else 28)
            self.mark(25, center, row.source)
            title = _TITLE[row.source]
            if row.group and row.status:
                caption = f"{row.group} · {row.status}"
            else:
                caption = row.group or row.status
            self.text(42, center - (8 if caption else 0), title, 12, _TEXT, True)
            if caption:
                name = _clip(caption, 15)
                cap_ink = _AMBER if row.status in ("Sync failed", "同步失败") else _MUTED
                self.text(42, center + 8, name, 10.5, cap_ink)
            self.limit(137, y + 15, row.week, _COLORS[row.source])
            self.limit(207, y + 15, row.short, _COLORS[row.source])
            y += 34 if self.compact else 59
            self.line(15, y, self.width - 15, y)
        if not self.compact:
            self.text(15, y + 17, self.t("下方为重置倒计时", "Timers show next reset"), 10.5, _MUTED)
            self.text(261, y + 17, self.t("打开面板 ↗", "Dashboard ↗"), 11.5, _MINT, True, "e")
            self._footer_rect = (176, y + 4, 268, y + 30)
        self.resize(y + (6 if self.compact else 36))


def run(monitor, url, lang="zh"):
    """Run on the main thread. The caller owns the monitor and HTTP service."""
    try:
        import tkinter as tk
    except ImportError as exc:
        raise OSError("浮窗需要 Tkinter，请安装 Python 的 Tk 组件。" if lang == "zh" else
                      "The floating window requires Tkinter. Install the Tk component for Python.") from exc
    if os.name == "nt":
        from .tray_win import enable_dpi_awareness
        enable_dpi_awareness()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise OSError("无法打开浮窗，请检查桌面会话和 Tk 环境。" if lang == "zh" else
                      "Cannot open the floating window. Check the desktop session and Tk.") from exc
    panel = None
    try:
        panel = _Companion(tk, root, monitor, url, lang)
        panel.start()
        root.mainloop()
    finally:
        if panel:
            panel.stop()
            if panel.tray:
                panel.tray.close()
        try:
            root.destroy()
        except tk.TclError:
            pass
