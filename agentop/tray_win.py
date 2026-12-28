"""Small Win32 notification-area adapter for the optional Tk quota window."""
import ctypes as c
from ctypes import wintypes as w
import os
import time


_NIM_ADD = 0
_NIM_MODIFY = 1
_NIM_DELETE = 2

_NIF_MESSAGE = 0x01
_NIF_ICON = 0x02
_NIF_TIP = 0x04
_NIF_INFO = 0x10
_NIF_BASE = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP

_NIIF_WARNING = 0x02
_NIIF_ERROR = 0x03

_WM_CLOSE = 0x0010
_WM_ENDSESSION = 0x0016
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205

_SWP_NOACTIVATE = 0x10
_SWP_FRAMECHANGED = 0x20

_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34

_MONITOR_DEFAULTTOPRIMARY = 1
_MONITOR_DEFAULTTONEAREST = 2

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


class _NotifyIcon(c.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT),
        ("uFlags", w.UINT), ("uCallbackMessage", w.UINT), ("hIcon", w.HICON),
        ("szTip", w.WCHAR * 128), ("dwState", w.DWORD), ("dwStateMask", w.DWORD),
        ("szInfo", w.WCHAR * 256), ("uVersion", w.UINT),
        ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
        ("guidItem", c.c_byte * 16), ("hBalloonIcon", w.HICON),
    ]


class _MonitorInfo(c.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("rcMonitor", w.RECT),
        ("rcWork", w.RECT),
        ("dwFlags", w.DWORD),
    ]


def _api(dll, name, result, *args):
    func = getattr(dll, name)
    func.argtypes, func.restype = args, result
    return func


def _colorref(color):
    """Convert #RRGGBB to Win32 COLORREF (0x00BBGGRR)."""
    raw = str(color).lstrip("#")
    if len(raw) != 6:
        raise ValueError("Expected #RRGGBB color")
    r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    return r | (g << 8) | (b << 16)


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
        # Reserve 2 chars for "\n…" when subsequent lines are omitted.
        if used + extra <= limit - 2:
            kept.append(line)
            used += extra
        else:
            break
    if kept:
        return "\n".join(kept) + "\n…"
    return lines[0][:limit - 1] + "…"


def _fit_text(text, limit):
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[:max(0, limit - 1)] + "…" if limit >= 1 else ""


def enable_dpi_awareness():
    """Prefer Per-Monitor V2 DPI awareness with graceful fallbacks."""
    if os.name != "nt":
        return False
    try:
        user32 = c.WinDLL("user32", use_last_error=True)
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = (c.c_void_p,)
        fn.restype = w.BOOL
        if fn(c.c_void_p(-4)):  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            return True
    except (AttributeError, OSError):
        pass
    try:
        shcore = c.WinDLL("shcore", use_last_error=True)
        fn = shcore.SetProcessDpiAwareness
        fn.argtypes = (c.c_int,)
        fn.restype = c.c_long
        # S_OK (0) or E_ACCESSDENIED (already configured by host process).
        if fn(2) in (0, -2147024891):
            return True
    except (AttributeError, OSError):
        pass
    try:
        user32 = c.WinDLL("user32", use_last_error=True)
        fn = user32.SetProcessDPIAware
        fn.argtypes = ()
        fn.restype = w.BOOL
        return bool(fn())
    except (AttributeError, OSError):
        return False


def _enable_dark_menus():
    """Opt Win10/11 native context menus into dark mode via uxtheme ordinals."""
    try:
        uxtheme = c.WinDLL("uxtheme")
        set_mode = uxtheme[135]  # SetPreferredAppMode
        set_mode.argtypes = (c.c_int,)
        set_mode.restype = c.c_int
        set_mode(1)  # AllowDark
        flush = uxtheme[136]  # FlushMenuThemes
        flush.argtypes = ()
        flush.restype = None
        flush()
    except (AttributeError, OSError, KeyError, IndexError):
        pass


def _logo(create_icon):
    """Render the three shapes of the agentop mark directly into a 32-bit icon."""
    mask = (c.c_ubyte * 128)(*([255] * 128))
    pixels = (w.DWORD * 1024)()
    for y in range(32):
        for x in range(32):
            dx = x - (25 - y) * .54
            if (6 <= y <= 25 and (0 <= dx < 7 or 11 <= dx < 18)
                    or 18 <= y <= 25 and abs(x - 27) <= (y - 18) * .56):
                pixels[32 * y + x] = 0xff15c7a6
                mask[4 * y + x // 8] &= ~(128 >> (x % 8))
    return create_icon(None, 32, 32, 1, 32, mask, pixels)


class Notification:
    """A private hidden HWND shares Tk's message pump on the GUI thread."""

    def __init__(self):
        if os.name != "nt":
            raise OSError("Windows only")
        _enable_dark_menus()
        u = c.WinDLL("user32", use_last_error=True)
        shell = c.WinDLL("shell32", use_last_error=True)
        ptr = c.c_void_p
        msg_args = w.HWND, w.UINT, w.WPARAM, w.LPARAM
        self._shell = _api(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(_NotifyIcon))
        self._destroy = _api(u, "DestroyWindow", w.BOOL, w.HWND)
        self._destroy_icon = _api(u, "DestroyIcon", w.BOOL, w.HICON)
        self._rect = _api(u, "SystemParametersInfoW", w.BOOL, w.UINT, w.UINT, ptr, w.UINT)
        self._monitor_from_point = _api(u, "MonitorFromPoint", w.HMONITOR, w.POINT, w.DWORD)
        self._monitor_info = _api(u, "GetMonitorInfoW", w.BOOL, w.HMONITOR, c.POINTER(_MonitorInfo))
        self._metrics = _api(u, "GetSystemMetrics", c.c_int, c.c_int)
        self._parent = _api(u, "GetParent", w.HWND, w.HWND)
        self._position = _api(u, "SetWindowPos", w.BOOL, w.HWND, w.HWND,
                              c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
        self._show = _api(u, "ShowWindow", w.BOOL, w.HWND, c.c_int)
        self._menu = _api(u, "CreatePopupMenu", w.HMENU)
        self._append = _api(u, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR)
        self._track = _api(u, "TrackPopupMenu", c.c_int, w.HMENU, w.UINT, c.c_int,
                           c.c_int, c.c_int, w.HWND, ptr)
        self.foreground = _api(u, "GetForegroundWindow", w.HWND)
        self._focus = _api(u, "SetForegroundWindow", w.BOOL, w.HWND)
        self._free_menu = _api(u, "DestroyMenu", w.BOOL, w.HMENU)
        self._post = _api(u, "PostMessageW", w.BOOL, *msg_args)
        self._cursor = _api(u, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
        self._call = _api(u, "CallWindowProcW", c.c_ssize_t, ptr, *msg_args)
        suffix = "PtrW" if c.sizeof(ptr) == 8 else "W"
        self._set = _api(u, "SetWindowLong" + suffix, ptr, w.HWND, c.c_int, ptr)
        self._get = _api(u, "GetWindowLong" + suffix, ptr, w.HWND, c.c_int)
        self._restart = _api(u, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)("TaskbarCreated")
        self._dwm_set = None
        try:
            dwm = c.WinDLL("dwmapi")
            self._dwm_set = _api(dwm, "DwmSetWindowAttribute", c.c_long,
                                 w.HWND, w.DWORD, ptr, w.DWORD)
        except (AttributeError, OSError):
            pass
        self._callback = c.WINFUNCTYPE(c.c_ssize_t, *msg_args)(self._message)
        self.pending = []
        self.ready = False
        self._icon = None
        self._original = None
        self._menu_open = False
        self._last_click = 0.0
        create = _api(u, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                      c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, ptr)
        self.hwnd = create(0x80, "STATIC", "agentop-notify", 0x80000000,
                           0, 0, 0, 0, None, None, None, None)
        if not self.hwnd:
            raise OSError("Cannot create tray window")
        try:
            self._original = self._set(self.hwnd, -4, c.cast(self._callback, ptr))
            self._icon = _logo(_api(u, "CreateIcon", w.HICON, w.HINSTANCE, c.c_int,
                                    c.c_int, c.c_byte, c.c_byte, ptr, ptr))
            if not self._original or not self._icon:
                raise OSError("Cannot create tray icon")
            # NIF_MESSAGE | NIF_ICON | NIF_TIP, pre-v4 callback format.
            self.data = _NotifyIcon(c.sizeof(_NotifyIcon), self.hwnd, 1, _NIF_BASE,
                                    0x8001, self._icon, "agentop")
            self.ready = bool(self._shell(_NIM_ADD, c.byref(self.data)))
            if not self.ready:
                raise OSError("Notification area unavailable")
        except Exception:
            self.close()
            raise

    def _remove_icon(self):
        if self.ready:
            self._shell(_NIM_DELETE, c.byref(self.data))
            self.ready = False

    def _message(self, hwnd, msg, wp, lp):
        # Never call Tk from the window procedure. Hand off in the next Tk timer.
        if msg == 0x8001:
            if lp == _WM_LBUTTONDBLCLK:
                self._last_click = time.monotonic()
            elif lp == _WM_LBUTTONUP:
                now = time.monotonic()
                if now - self._last_click >= 0.35:
                    self._last_click = now
                    self.pending.append("toggle")
            elif lp == _WM_RBUTTONUP:
                if not self._menu_open and "menu" not in self.pending:
                    self.pending.append("menu")
            return 0
        if msg == _WM_CLOSE:
            self._remove_icon()
            if "quit" not in self.pending:
                self.pending.append("quit")
            return 0
        if msg == _WM_ENDSESSION:
            if wp:
                self._remove_icon()
                if "quit" not in self.pending:
                    self.pending.append("quit")
            return 0
        if msg == self._restart and self._restart and hasattr(self, "data"):
            self.data.uFlags = _NIF_BASE
            self.ready = bool(self._shell(_NIM_ADD, c.byref(self.data)))
            if not self.ready:
                self.pending.append("show")
        return self._call(self._original, hwnd, msg, wp, lp)

    def tooltip(self, text):
        text = _fit_tip(str(text or ""), 127)
        if self.ready and text != self.data.szTip:
            self.data.uFlags = _NIF_BASE
            self.data.szTip = text
            self._shell(_NIM_MODIFY, c.byref(self.data))

    def notify(self, title, body, *, level="warning"):
        """Emit a native Windows shell notification via NIF_INFO."""
        if not self.ready:
            return False
        self.data.uFlags = _NIF_BASE | _NIF_INFO
        self.data.szInfoTitle = _fit_text(title, 63)
        self.data.szInfo = _fit_text(body, 255)
        self.data.dwInfoFlags = _NIIF_ERROR if level == "error" else _NIIF_WARNING
        ok = bool(self._shell(_NIM_MODIFY, c.byref(self.data)))
        # Clear NIF_INFO immediately so subsequent tooltip updates never re-pop the toast.
        self.data.uFlags = _NIF_BASE
        self.data.szInfoTitle = ""
        self.data.szInfo = ""
        self.data.dwInfoFlags = 0
        return ok

    def area(self, point=None):
        """Return work area (left, top, right, bottom) for the target or primary monitor."""
        try:
            if point is not None:
                pt = w.POINT(int(point[0]), int(point[1]))
                flags = _MONITOR_DEFAULTTONEAREST
            else:
                pt = w.POINT(0, 0)
                flags = _MONITOR_DEFAULTTOPRIMARY
            monitor = self._monitor_from_point(pt, flags)
            if monitor:
                info = _MonitorInfo()
                info.cbSize = c.sizeof(_MonitorInfo)
                if self._monitor_info(monitor, c.byref(info)):
                    r = info.rcWork
                    return r.left, r.top, r.right, r.bottom
        except (AttributeError, OSError, TypeError, ValueError):
            pass
        rect = w.RECT()
        if self._rect(48, 0, c.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom

    def virtual_area(self):
        """Return virtual screen bounding box across all monitors."""
        try:
            vx = self._metrics(_SM_XVIRTUALSCREEN)
            vy = self._metrics(_SM_YVIRTUALSCREEN)
            vw = self._metrics(_SM_CXVIRTUALSCREEN)
            vh = self._metrics(_SM_CYVIRTUALSCREEN)
            if vw > 0 and vh > 0:
                return vx, vy, vx + vw, vy + vh
        except (AttributeError, OSError):
            pass
        return self.area()

    def position(self, root, x, y, width, height, border=None):
        hwnd = self._parent(root.winfo_id()) or root.winfo_id()
        style = self._get(hwnd, -20) or 0
        self._set(hwnd, -20, style | 0x08000000 | 0x80)  # WS_EX_NOACTIVATE | TOOLWINDOW
        self._position(hwnd, -1, x, y, width, height,
                       _SWP_NOACTIVATE | _SWP_FRAMECHANGED)
        if self._dwm_set:
            try:
                preference = c.c_int(2)
                self._dwm_set(w.HWND(hwnd), _DWMWA_WINDOW_CORNER_PREFERENCE,
                              c.byref(preference), 4)
                color = w.DWORD(_colorref(border or "#314353"))
                self._dwm_set(w.HWND(hwnd), _DWMWA_BORDER_COLOR,
                              c.byref(color), 4)
            except (AttributeError, OSError, ValueError):
                pass

    def show(self, root):
        # Tk's deiconify may activate the wrapper even with WS_EX_NOACTIVATE.
        # Let WM_SHOWWINDOW synchronize Tk after a native SW_SHOWNOACTIVATE.
        hwnd = root.winfo_id()
        self._show(self._parent(hwnd) or hwnd, 4)
        self._show(hwnd, 4)

    def preserve_focus(self, root, previous):
        # Some Tk versions activate their wrapper while creating the canvas.
        # Only undo that activation if the foreground still belongs to us.
        hwnd = root.winfo_id()
        if previous and self.foreground() in (hwnd, self._parent(hwnd)):
            self._focus(previous)

    def popup(self, items):
        """Return the chosen action ID. A separator is represented by None."""
        if self._menu_open:
            return None
        self._menu_open = True
        menu = self._menu()
        if not menu:
            self._menu_open = False
            return None
        try:
            for i, item in enumerate(items, 1):
                if item is None:
                    self._append(menu, 0x800, 0, None)
                else:
                    self._append(menu, 0, i, item[0])
            p = w.POINT()
            self._cursor(c.byref(p))
            self._focus(self.hwnd)
            command = self._track(menu, 0x102, p.x, p.y, 0, self.hwnd, None)
            self._post(self.hwnd, 0, 0, 0)
            if 1 <= command <= len(items):
                return items[command - 1][1]
        finally:
            self._free_menu(menu)
            self._menu_open = False

    def close(self):
        self._remove_icon()
        if self._original:
            self._set(self.hwnd, -4, self._original)
            self._original = None
        if self.hwnd:
            self._destroy(self.hwnd)
            self.hwnd = None
        if self._icon:
            self._destroy_icon(self._icon)
            self._icon = None
