"""Read metering data without retaining prompts, completions or tool output."""

import json
import math
import re


def _object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _tokens(value):
    return value if type(value) is int and 0 <= value < 2**53 else 0


class _Usage:
    """Some providers send input counts at start and cumulative output later."""

    def __init__(self, model):
        self.model = model
        self.event_id = None
        self.usage = {}

    def consume(self, event):
        if isinstance(event.get("response"), dict):
            event = event["response"]
        elif event.get("type") == "message_start" and isinstance(event.get("message"), dict):
            event = event["message"]
        if isinstance(event.get("id"), str) and event["id"]:
            self.event_id = event["id"][:256]
        if isinstance(event.get("model"), str) and event["model"]:
            self.model = event["model"][:128]
        usage = event.get("usage")
        if not isinstance(usage, dict):
            return
        for key in ("input_tokens", "output_tokens", "prompt_tokens", "completion_tokens",
                    "cache_read_input_tokens", "cache_creation_input_tokens"):
            if type(usage.get(key)) is int:
                self.usage[key] = max(self.usage.get(key, 0), _tokens(usage[key]))
        cc = usage.get("cache_creation")
        if isinstance(cc, dict):
            for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"):
                if type(cc.get(key)) is int:
                    self.usage[key] = max(self.usage.get(key, 0), _tokens(cc[key]))
        for key in ("prompt_tokens_details", "input_tokens_details"):
            details = usage.get(key)
            if isinstance(details, dict) and "cached_tokens" in details:
                self.usage["cached_tokens"] = max(
                    self.usage.get("cached_tokens", 0), _tokens(details["cached_tokens"])
                )
        if type(usage.get("prompt_cache_hit_tokens")) is int:
            self.usage["cached_tokens"] = max(
                self.usage.get("cached_tokens", 0), _tokens(usage["prompt_cache_hit_tokens"])
            )

    def result(self):
        u = self.usage
        if not u:
            return None
        inputs = u.get("input_tokens", u.get("prompt_tokens", 0))
        outputs = u.get("output_tokens", u.get("completion_tokens", 0))
        writes_total = u.get("cache_creation_input_tokens", 0)
        writes_5m = u.get("ephemeral_5m_input_tokens", 0)
        writes_1h = u.get("ephemeral_1h_input_tokens", 0)
        if writes_5m or writes_1h:
            if writes_total > writes_5m + writes_1h:
                writes_5m = writes_total - writes_1h
            writes = writes_5m
            total_writes = writes + writes_1h
        else:
            writes = writes_total
            total_writes = writes_total
        has_anthropic_cache = any(
            k in u for k in (
                "cache_read_input_tokens",
                "cache_creation_input_tokens",
                "ephemeral_5m_input_tokens",
                "ephemeral_1h_input_tokens",
            )
        )
        if has_anthropic_cache:
            # Anthropic lists uncached, read and write counts separately.
            reads = u.get("cache_read_input_tokens", 0)
            inputs += reads + total_writes
        else:
            # OpenAI / DeepSeek include cache hits in the prompt/input total.
            reads = min(inputs, u.get("cached_tokens", 0))
        res = dict(model=self.model, input_tokens=inputs, cached_tokens=reads,
                   output_tokens=outputs, write_tokens=writes, event_id=self.event_id)
        if writes_1h > 0:
            res["write_1h_tokens"] = writes_1h
        return res


def parse_json(body_bytes, model):
    usage = _Usage(model)
    usage.consume(_object(body_bytes))
    return usage.result()


class UsageParser:
    """Incrementally consume SSE at any byte boundaries. Bound per-event memory."""

    MAX_EVENT = 4 * 1024 * 1024

    def __init__(self, model):
        self._usage = _Usage(model)
        self._line = bytearray()
        self._data = bytearray()
        self._skip = False
        self._last_cr = False

    def _append(self, fragment):
        if len(self._line) + len(self._data) + len(fragment) > self.MAX_EVENT:
            self._skip = True
        if not self._skip:
            self._line.extend(fragment)
        elif fragment:
            self._line[:] = b"!"  # an oversized line is not a blank delimiter

    def _end_line(self):
        if not self._line:
            if self._data and not self._skip:
                self._usage.consume(_object(self._data))
            self._data.clear()
            self._skip = False
        elif not self._skip and self._line.startswith(b"data:"):
            self._data.extend(self._line[5:])
            self._data.extend(b"\n")
        self._line.clear()

    def feed(self, chunk):
        if not chunk:
            return
        start = int(self._last_cr and chunk.startswith(b"\n"))
        self._last_cr = chunk.endswith(b"\r")
        for sep in re.compile(rb"\r\n?|\n").finditer(chunk, start):
            self._append(chunk[start:sep.start()])
            self._end_line()
            start = sep.end()
        self._append(chunk[start:])

    def finish(self):
        if self._line:
            self._end_line()
        self._end_line()
        return self._usage.result()


def parse_quotas(headers):
    """Expose a countdown only when both utilization and an absolute reset exist."""
    hdr = {key.lower(): value for key, value in headers.items()}
    quotas = []
    for window in ("primary", "secondary"):
        prefix = f"x-codex-{window}-"
        try:
            used = float(hdr[prefix + "used-percent"])
            reset = float(hdr[prefix + "reset-at"])
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        if not 0 <= used <= 100 or not math.isfinite(reset) or reset <= 0:
            continue
        label = window
        minutes = str(hdr.get(prefix + "window-minutes", ""))
        if re.fullmatch(r"[1-9][0-9]{0,5}", minutes):
            for unit, size in (("d", 1440), ("h", 60), ("m", 1)):
                if int(minutes) % size == 0:
                    label = f"{int(minutes) // size}{unit}"
                    break
        quotas.append((f"Codex {label}", 100 - used, reset))
    return quotas


_ANSI = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_READ_ONLY_TOOLS = frozenset({
    "read", "read_file", "grep", "glob", "ls", "list_dir",
    "webfetch", "web_fetch", "view_file", "find_by_name",
})
_SHELL_TOOLS = frozenset({
    "bash", "shell", "sh", "zsh", "cmd", "powershell", "pwsh", "terminal",
    "exec", "exec_command", "run_command", "run_shell_command",
    "execute_command", "shell_command",
})
_COMPILER_STRICT = re.compile(r"\berror(?:\[|[ \t]+|:[ \t]*)((?:TS|CS|E)\d{3,5})\b")
_COMPILER_LOOSE = re.compile(r"\b((?:TS|CS|E)\d{3,5})\b")
_EXIT = re.compile(
    r"""\b(?:exit(?:ed)?(?:\s+with)?(?:[ _-]?(?:code|status))?|"""
    r"""failed\s+with\s+status|return[_ ]?code)["']?\s*(?:[:=]\s*)?["']?(-?\d{1,10})\b""",
    re.I,
)
_EXC_NAMES = (
    r"TypeError|SyntaxError|ReferenceError|RangeError|ModuleNotFoundError|"
    r"NameError|FileNotFoundError|ValueError|AssertionError|ImportError|"
    r"KeyError|PermissionError|TimeoutError|AttributeError|IndexError|"
    r"RuntimeError|IndentationError|ZeroDivisionError|OSError|"
    r"JSONDecodeError|UnicodeDecodeError|CalledProcessError|"
    r"RecursionError|UnboundLocalError"
)
_ERRNO_NAMES = r"ENOENT|EACCES|ECONNREFUSED|ETIMEDOUT|ERR_MODULE_NOT_FOUND|EADDRINUSE"
_EXCEPTION = re.compile(
    rf"^(?P<pytest>E[ \t]{{2,}})?(?:(?:Uncaught[ \t]+)?(?:[A-Za-z_][\w.]*\.)?)"
    rf"(?P<exc>{_EXC_NAMES})(?P<colon>:|[ \t]*$)"
    rf"|"
    rf"^(?:E[ \t]{{2,}}|Error(?:\s*\[|\s*:[^\n]*?)\s*)?(?P<errno>{_ERRNO_NAMES})\b",
    re.M,
)
_LANG_DIAGNOSTICS = (
    ("compile:fatal", re.compile(r"(?m)^[^\s:][^:\n]*:\d+(?::\d+)?:\s*fatal error:")),
    ("compile:error", re.compile(r"(?m)^[^\s:][^:\n]*:\d+(?::\d+)?:\s*error:")),
    ("link:error", re.compile(
        r"(?m)(?:^|:\s*)(?:undefined reference to\b|ld returned [1-9]\d* exit status\b|"
        r"ld:\s*(?:error:|symbol\(s\) not found|cannot find -l)|collect2:\s*error:)"
    )),
    ("make:error", re.compile(r"(?m)^(?:g?make|ninja)(?:\[\d+\])?:\s*\*\*\*")),
    ("go:panic", re.compile(r"(?m)^panic:\s+")),
    ("go:test", re.compile(r"(?m)^(?:---\s+FAIL:\s+\S+|FAIL\t\S+)")),
    ("go:compile", re.compile(
        r"(?m)^(?:(?:\./)?[^\s:]+\.go:\d+(?::\d+)?:\s+"
        r"(?:undefined:|cannot |syntax error:|imported and not used|"
        r"not enough arguments|too many arguments|expected )|#\s+\S+\n[^\s:]+\.go:\d+:)"
    )),
    ("rust:panic", re.compile(r"(?m)^thread '[^']+' panicked at\b")),
    ("cargo:test", re.compile(r"(?m)^test result:\s*FAILED\.\s+\d+ passed;\s*[1-9]\d* failed")),
    ("pytest:failed", re.compile(
        r"(?m)^(?:FAILED[ \t]+\S+::\S+|={2,}\s*(?:FAILURES|ERRORS)\s*={2,}|={2,}\s*[1-9]\d*\s+failed\b)"
    )),
    ("js:test", re.compile(
        r"(?m)^(?:[ \t]?FAIL[ \t]+\S+\.(?:[cm]?[jt]sx?)\b|"
        r"[ \t]*(?:Test Files|Tests):?[ \t]+[1-9]\d*[ \t]+failed\b)"
    )),
    ("shell:error", re.compile(
        r"(?m)^(?:(?:(?:/[^\s:]+/)?(?:ba|z|da|a)?sh):[^\n]*?"
        r"(?:command not found|:\s*not found\b|syntax error|Permission denied)|"
        r"[^\s:]+:\s*command not found\b|"
        r"'[^']+' is not recognized as an internal or external command)"
    )),
    ("signal:crash", re.compile(
        r"(?m)^(?:(?:(?:/[^\s:]+/)?(?:ba|z|da|a)?sh):[^\n]*?\d+[ \t]+)?"
        r"(?:Segmentation fault(?:\s*\(core dumped\))?|"
        r"Aborted(?:\s*\(core dumped\))?|"
        r"Bus error(?:\s*\(core dumped\))?|"
        r"Floating point exception(?:\s*\(core dumped\))?|"
        r"Killed(?=[ \t]*$)|"
        r"Terminated by signal (?:SIG(?:SEGV|ABRT|BUS|KILL|FPE)|9|11|6)|"
        r"signal:\s*(?:segmentation fault|aborted|killed|bus error))"
    )),
)
_FAILURE = re.compile(r"(?m)^(?:(?i:fatal error|error|failure|failed):|FAILED(?=:|[ \t]|$))")


def _is_shell_tool(tool_name):
    if not tool_name:
        return False
    return tool_name in _SHELL_TOOLS or any(
        k in tool_name for k in ("bash", "shell", "exec", "terminal", "command")
    )


def _clip_ansi(text):
    if len(text) > 65536:
        text = text[:32768] + "\n" + text[-32768:]
    return _ANSI.sub("", text)


def _extract_json_text(value, depth=0, budget=65536):
    if depth > 6 or budget <= 0:
        return []
    if isinstance(value, str):
        return [value[:budget]]
    if isinstance(value, list):
        parts = []
        used = 0
        for item in value:
            for s in _extract_json_text(item, depth + 1, budget - used):
                parts.append(s)
                used += len(s) + 1
                if used >= budget:
                    return parts
        return parts
    if isinstance(value, dict):
        parts = []
        used = 0
        for item in value.values():
            for s in _extract_json_text(item, depth + 1, budget - used):
                parts.append(s)
                used += len(s) + 1
                if used >= budget:
                    return parts
        return parts
    return []


def _parse_json_meta(obj):
    flagged = (
        bool(obj.get("error"))
        or obj.get("success") is False
        or obj.get("ok") is False
        or obj.get("isError") is True
        or obj.get("is_error") is True
    )
    exit_code = None
    if type(obj.get("exit_code")) is int:
        exit_code = obj["exit_code"]
    else:
        meta = obj.get("metadata")
        if isinstance(meta, dict) and type(meta.get("exit_code")) is int:
            exit_code = meta["exit_code"]
    return flagged, exit_code


def _collect_tool_names(messages):
    names = {}
    for item in messages:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in ("function_call", "custom_tool_call"):
            cid, name = item.get("call_id"), item.get("name")
            if isinstance(cid, str) and isinstance(name, str) and name:
                names[cid] = name.lower()
            continue
        if item.get("role") != "assistant":
            continue
        content = item.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    cid, name = block.get("id"), block.get("name")
                    if isinstance(cid, str) and isinstance(name, str) and name:
                        names[cid] = name.lower()
        tool_calls = item.get("tool_calls")
        if isinstance(tool_calls, list):
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                cid = call.get("id")
                fn = call.get("function")
                name = fn.get("name") if isinstance(fn, dict) else call.get("name")
                if isinstance(cid, str) and isinstance(name, str) and name:
                    names[cid] = name.lower()
    return names


def _label(content, flagged, tool_name=None, explicit_ok=False):
    if tool_name in _READ_ONLY_TOOLS and not flagged:
        return None
    if isinstance(content, list):
        content = "\n".join(b["text"] for b in content
                            if isinstance(b, dict) and isinstance(b.get("text"), str))
    obj = None
    if isinstance(content, dict):
        obj = content
        scan_text = _clip_ansi("\n".join(_extract_json_text(obj)))
    elif isinstance(content, str):
        cleaned = _clip_ansi(content)
        if cleaned.lstrip().startswith("{"):
            parsed = _object(cleaned)
            if parsed:
                obj = parsed
                scan_text = _clip_ansi("\n".join(_extract_json_text(obj)))
            else:
                scan_text = cleaned
        else:
            scan_text = cleaned
    else:
        scan_text = ""

    json_exit = None
    if obj is not None:
        obj_flagged, json_exit = _parse_json_meta(obj)
        flagged = flagged or obj_flagged

    if json_exit is not None:
        status_code = json_exit
    else:
        last_exit = None
        for match in _EXIT.finditer(scan_text):
            last_exit = match
        status_code = int(last_exit[1]) if last_exit else None

    if status_code == 0 and not flagged:
        return None
    if explicit_ok and not (_is_shell_tool(tool_name) and status_code):
        return None

    diagnostic = _COMPILER_STRICT.search(scan_text)
    if diagnostic:
        return diagnostic[1]
    for label, pattern in _LANG_DIAGNOSTICS:
        if pattern.search(scan_text):
            return label
    exception = _EXCEPTION.search(scan_text)
    if exception:
        if exception.group("errno"):
            return exception.group("errno")
        if (exception.group("colon") == ":" or exception.group("pytest")
                or flagged or status_code or "Traceback" in scan_text):
            return exception.group("exc")
    if flagged or status_code:
        loose = _COMPILER_LOOSE.search(scan_text)
        if loose:
            return loose[1]
    if status_code:
        return f"exit {status_code}"
    if flagged or _FAILURE.search(scan_text):
        return "tool error"
    return None


def extract_errors(body_dict):
    """Check the latest tool turn only. Never count failures quoted in a prompt."""
    messages = body_dict.get("messages", body_dict.get("input"))
    if not isinstance(messages, list):
        return []
    tool_names = _collect_tool_names(messages)
    errors = {}
    for item in reversed(messages):
        if not isinstance(item, dict):
            break
        if item.get("type") in ("function_call_output", "custom_tool_call_output"):
            blocks = [(item.get("call_id"), item.get("output"), item.get("status") == "failed", False)]
        elif item.get("role") == "tool":
            blocks = [(item.get("tool_call_id"), item.get("content"), item.get("is_error") is True, False)]
        elif item.get("role") == "user" and isinstance(item.get("content"), list):
            blocks = [
                (b.get("tool_use_id"), b.get("content"), b.get("is_error") is True, b.get("is_error") is False)
                for b in item["content"] if isinstance(b, dict) and b.get("type") == "tool_result"
            ]
            if not blocks:
                break
        else:
            break
        for call_id, content, flagged, explicit_ok in blocks:
            if isinstance(call_id, str) and 0 < len(call_id) <= 256:
                label = _label(content, flagged, tool_names.get(call_id), explicit_ok)
                if label:
                    errors[call_id] = label
    return list(errors.items())
