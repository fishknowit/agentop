"""System locale auto-detection for agentop (zero external dependencies)."""

import ctypes
import locale
import os
import re

_ENV_KEYS = ("AGENTOP_LANG", "LC_ALL", "LC_MESSAGES", "LANG")
_VALID_LOCALE = re.compile(r"[a-z][a-z0-9_.@-]*")


def _classify_locale(value):
    """Map a locale string to 'zh', 'en', or None if empty/unrecognized."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text.startswith(("zh", "chinese")):
        return "zh"
    if _VALID_LOCALE.fullmatch(text):
        return "en"
    return None


def _windows_ui_lang():
    """Return 'zh' or 'en' from Windows user UI language, or None on error."""
    try:
        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except Exception:
        return None
    if isinstance(lang_id, int):
        return "zh" if (lang_id & 0x3FF) == 0x04 else "en"
    return None


def default_lang(environ=None) -> str:
    """Detect default UI language ('zh' or 'en') from env vars, Windows API, or locale."""
    env = os.environ if environ is None else environ
    for key in _ENV_KEYS:
        detected = _classify_locale(env.get(key))
        if detected is not None:
            return detected

    if os.name == "nt":
        win_lang = _windows_ui_lang()
        if win_lang is not None:
            return win_lang

    try:
        loc = locale.getlocale()[0]
    except Exception:
        loc = None
    if isinstance(loc, str) and loc.strip().lower().startswith(("zh", "chinese")):
        return "zh"
    return "en"
