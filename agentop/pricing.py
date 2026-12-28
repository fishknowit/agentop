"""Built-in USD per million token pricing table and model rate resolution."""

import re

PRICING_UPDATED = "2026-12"

# Illustrative fallback rates: (input, cache_read, output, cache_write) USD / 1M tokens.
DEFAULT_RATES = (2.5, 0.25, 10.0, 3.125)
_FREE_RATES = (0.0, 0.0, 0.0, 0.0)

# Standard text estimates in USD per million tokens. See docs/PRICING.md
# for source links, unverified entries, context tiers and write assumptions.
# (input, cache_read, output, cache_write)
BUILTIN_RATES = {
    # Anthropic
    "claude-fable-5-2": (8.0, 0.2, 40.0, 10.0),
    "claude-opus-5-6": (4.0, 0.2, 20.0, 5.0),
    "claude-sonnet-5-6": (2.0, 0.1, 10.0, 2.5),
    "claude-haiku-5-5": (0.1, 0.01, 0.5, 0.125),
    "claude-opus-4-6": (5.0, 0.5, 25.0, 6.25),
    "claude-opus-4-5": (5.0, 0.5, 25.0, 6.25),
    "claude-opus-4-1": (15.0, 1.5, 75.0, 18.75),
    "claude-opus-4": (15.0, 1.5, 75.0, 18.75),
    "claude-sonnet-4-6": (3.0, 0.3, 15.0, 3.75),
    "claude-sonnet-4-5": (3.0, 0.3, 15.0, 3.75),
    "claude-sonnet-4": (3.0, 0.3, 15.0, 3.75),
    "claude-3-7-sonnet": (3.0, 0.3, 15.0, 3.75),
    "claude-3-5-sonnet": (3.0, 0.3, 15.0, 3.75),
    "claude-haiku-4-5": (1.0, 0.1, 5.0, 1.25),
    "claude-3-5-haiku": (0.8, 0.08, 4.0, 1.0),
    "claude-haiku": (0.8, 0.08, 4.0, 1.0),
    # OpenAI
    "gpt-6.3-astra": (8.0, 0.4, 40.0, 10.0),
    "gpt-6.2-astra": (8.0, 0.4, 40.0, 10.0),
    "gpt-6-astra": (10.0, 1.0, 50.0, 12.5),
    "gpt-6.2-sol": (2.0, 0.1, 10.0, 2.5),
    "gpt-6.1-terra": (1.0, 0.05, 5.0, 1.25),
    "gpt-6-luna": (0.1, 0.01, 0.5, 0.125),
    "gpt-5.4-mini": (0.75, 0.075, 4.5, 0.75),
    "gpt-5.4-nano": (0.2, 0.02, 1.25, 0.2),
    "gpt-5.4": (2.5, 0.25, 15.0, 2.5),
    "gpt-5.3-codex": (1.75, 0.175, 14.0, 1.75),
    "gpt-5.2-codex": (1.75, 0.175, 14.0, 1.75),
    "gpt-5-codex": (1.25, 0.125, 10.0, 1.25),
    "gpt-5-pro": (15.0, 1.5, 120.0, 15.0),
    "gpt-5-mini": (0.25, 0.025, 2.0, 0.25),
    "gpt-5-nano": (0.05, 0.005, 0.4, 0.05),
    "gpt-5": (1.25, 0.125, 10.0, 1.25),
    "gpt-4.1": (2.0, 0.5, 8.0, 2.0),
    "gpt-4.1-mini": (0.4, 0.1, 1.6, 0.4),
    "gpt-4.1-nano": (0.1, 0.025, 0.4, 0.1),
    "gpt-4o": (2.5, 1.25, 10.0, 2.5),
    "gpt-4o-mini": (0.15, 0.075, 0.6, 0.15),
    "o3-pro": (20.0, 2.0, 80.0, 20.0),
    "o3-mini": (1.1, 0.55, 4.4, 1.1),
    "o3": (2.0, 0.5, 8.0, 2.0),
    "o4-mini": (1.1, 0.275, 4.4, 1.1),
    "codex-auto-review": (2.0, 0.1, 10.0, 2.0),
    "codex-mini": (1.5, 0.375, 6.0, 1.5),
    # Google Gemini
    "gemini-4-carbon": (4.0, 0.2, 20.0, 4.0),
    "gemini-4-neon": (3.0, 0.15, 15.0, 3.0),
    "gemini-4-hydrogen": (1.5, 0.075, 7.5, 1.5),
    "gemini-3.8-flash": (0.75, 0.075, 3.75, 0.75),
    "gemini-3-flash-preview": (0.5, 0.05, 3.0, 0.5),
    "gemini-2.5-pro": (1.25, 0.125, 10.0, 1.25),
    "gemini-2.5-flash-lite": (0.1, 0.01, 0.4, 0.1),
    "gemini-2.5-flash": (0.3, 0.03, 2.5, 0.3),
    # DeepSeek
    "deepseek-chat": (0.28, 0.028, 0.42, 0.28),
    "deepseek-reasoner": (0.55, 0.14, 2.19, 0.55),
    # Qwen
    "qwen3-coder": (1.0, 0.1, 5.0, 1.0),
}

# These aliases and legacy rows lack a single currently confirmed standard rate.
# Flag them in the same way as DEFAULT_RATES, including matching snapshots.
SAMPLE_MODELS = frozenset({
    "claude-3-7-sonnet", "claude-3-5-sonnet", "claude-3-5-haiku", "claude-haiku",
    "codex-auto-review", "gemini-2.5-pro", "gemini-2.5-flash",
    "deepseek-chat", "deepseek-reasoner", "qwen3-coder",
})
_SORTED_PREFIXES = tuple(sorted(BUILTIN_RATES, key=len, reverse=True))
_SEPARATORS = frozenset("-._:@")
_BEDROCK_PREFIX_RE = re.compile(r"^(?:(?:us|eu|apac|global)\.)?anthropic\.")
_CLAUDE_DOT_RE = re.compile(r"(?<=\d)\.(?=\d)")
_OPENAI_MODEL_RE = re.compile(r"^(?:gpt-|o[134](?:$|[-\.])|codex|chatgpt-)")


def _normalize(model):
    if not isinstance(model, str):
        return ""
    name = model.strip().lower()
    if "/" in name:
        name = name.rsplit("/", 1)[-1]
    name = _BEDROCK_PREFIX_RE.sub("", name)
    if name.startswith("claude-"):
        name = _CLAUDE_DOT_RE.sub("-", name)
    return name


def _boundary_ok(prefix, rest):
    if not rest:
        return True
    sep = rest[0]
    if sep not in _SEPARATORS:
        return False
    # Avoid matching a bare major version (e.g. gpt-5) against a minor version (gpt-5.x).
    if sep == "." and prefix[-1].isdigit() and len(rest) > 1 and rest[1].isdigit():
        return False
    if sep == ":" and rest.lower() == ":free":
        return False
    return True


def _builtin_key(name):
    if name in BUILTIN_RATES:
        return name
    for prefix in _SORTED_PREFIXES:
        if name.startswith(prefix) and _boundary_ok(prefix, name[len(prefix):]):
            return prefix
    return None


def resolve_provider(model) -> str:
    """Return canonical provider family for a model identifier."""
    if not isinstance(model, str):
        return "other"
    raw = model.strip().lower()
    if not raw:
        return "other"
    name = _normalize(raw)
    if name.startswith("claude"):
        return "anthropic"
    if _OPENAI_MODEL_RE.match(name):
        return "openai"
    if name.startswith(("gemini", "gemma")):
        return "google"
    if name.startswith("deepseek"):
        return "deepseek"
    if name.startswith(("qwen", "qwq")):
        return "qwen"
    prefix = raw.rsplit("/", 1)[0] if "/" in raw else ""
    for vendor in ("anthropic", "openai", "google", "deepseek", "qwen"):
        if vendor in prefix or raw.startswith((f"{vendor}.", f"us.{vendor}.", f"eu.{vendor}.", f"apac.{vendor}.")):
            return vendor
    return "other"


def context_window(model) -> int:
    """Return nominal context window in tokens for a model identifier."""
    name = _normalize(model)
    if not name:
        return 200_000
    if name.startswith(("gemini", "gpt-6", "gpt-5.4", "gpt-4.1")):
        return 1_000_000
    if name.startswith(("gpt-5", "codex")):
        return 400_000
    if name.startswith("gpt-4o"):
        return 128_000
    return 200_000


def resolve_rates(model, custom_rates=None, fallback=DEFAULT_RATES, *, demo=False):
    """Resolve (rates, is_sample) for a model name.

    Priority:
    1. Exact match in custom_rates (excluding wildcard "*").
    2. OpenRouter ":free" suffix -> zero rates (unless exact-matched in custom_rates).
    3. Longest explicit custom wildcard, e.g. "openai/gpt-5-*", on the raw ID.
    4. Exact match in BUILTIN_RATES (case-insensitive, vendor/Bedrock/dot normalized).
    5. Longest separator-bounded prefix match in BUILTIN_RATES.
    6. custom_rates["*"] if present (is_sample=False), else fallback
       (is_sample=True unless demo=True).
    """
    custom = custom_rates or {}
    if isinstance(model, str) and "*" not in model and model in custom:
        return tuple(custom[model]), False
    name = _normalize(model)
    if name:
        if name.endswith(":free"):
            return _FREE_RATES, False
        # Never normalize user keys. That could copy a vendor-specific rate
        # across providers or apply one model's price to an entire family.
        wildcard = max(
            (key for key in custom if isinstance(key, str) and len(key) > 1
             and key.endswith("*") and key.count("*") == 1 and model.startswith(key[:-1])),
            key=len, default=None,
        )
        if wildcard is not None:
            return tuple(custom[wildcard]), False
        matched = _builtin_key(name)
        if matched is not None:
            return BUILTIN_RATES[matched], matched in SAMPLE_MODELS and not demo
    if "*" in custom:
        return tuple(custom["*"]), False
    return tuple(fallback), not demo
