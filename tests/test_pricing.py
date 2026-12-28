import math
import unittest

from agentop.engine import Engine
from agentop.pricing import (
    BUILTIN_RATES,
    DEFAULT_RATES,
    PRICING_UPDATED,
    SAMPLE_MODELS,
    context_window,
    resolve_provider,
    resolve_rates,
)


class PricingTests(unittest.TestCase):
    def test_builtin_table_completeness_and_shape(self):
        self.assertEqual(PRICING_UPDATED, "2026-12")
        self.assertTrue(SAMPLE_MODELS.issubset(BUILTIN_RATES))
        required = (
            "claude-fable-5-2", "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5",
            "claude-opus-4-1", "claude-opus-4", "claude-sonnet-4-5", "claude-sonnet-4",
            "claude-3-7-sonnet", "claude-3-5-sonnet", "claude-haiku-4-5", "claude-3-5-haiku",
            "claude-haiku",
            "gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna",
            "gpt-5.4", "gpt-5.4-mini", "gpt-5.4-nano",
            "gpt-5.3-codex", "gpt-5.2-codex", "gpt-5-codex",
            "gpt-5-pro", "gpt-5-mini", "gpt-5-nano", "gpt-5",
            "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o", "gpt-4o-mini",
            "o3", "o3-mini", "o3-pro", "o4-mini", "codex-mini", "codex-auto-review",
            "gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen",
            "gemini-3.8-flash", "gemini-3-flash-preview",
            "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite",
            "deepseek-chat", "deepseek-reasoner",
            "qwen3-coder",
        )
        for model in required:
            with self.subTest(model=model):
                self.assertIn(model, BUILTIN_RATES)
                rates = BUILTIN_RATES[model]
                self.assertIsInstance(rates, tuple)
                self.assertEqual(len(rates), 4)
                self.assertTrue(all(isinstance(r, (int, float)) and math.isfinite(r) and r >= 0
                                    for r in rates))

    def test_exact_case_insensitive_vendor_bedrock_and_dot_versions(self):
        for name, expected in (
            ("claude-sonnet-4", "claude-sonnet-4"),
            ("CLAUDE-SONNET-4", "claude-sonnet-4"),
            ("anthropic/claude-opus-4-1", "claude-opus-4-1"),
            ("openai/GPT-4.1", "gpt-4.1"),
            ("openrouter/anthropic/claude-haiku-4-5", "claude-haiku-4-5"),
            ("us.anthropic.claude-sonnet-4-20250514-v1:0", "claude-sonnet-4"),
            ("eu.anthropic.claude-opus-4-6-v1", "claude-opus-4-6"),
            ("apac.anthropic.claude-haiku-4-5-20251001-v1:0", "claude-haiku-4-5"),
            ("anthropic.claude-3-5-sonnet-20241022-v2:0", "claude-3-5-sonnet"),
            ("claude-opus-4.5", "claude-opus-4-5"),
            ("claude-sonnet-4.6", "claude-sonnet-4-6"),
            ("claude-3.7-sonnet", "claude-3-7-sonnet"),
            ("google/gemini-2.5-pro", "gemini-2.5-pro"),
            ("google/gemini-2.5-flash-lite", "gemini-2.5-flash-lite"),
            ("deepseek/deepseek-reasoner", "deepseek-reasoner"),
            ("qwen/qwen3-coder", "qwen3-coder"),
        ):
            with self.subTest(name=name):
                rates, is_sample = resolve_rates(name, {}, DEFAULT_RATES)
                self.assertEqual(rates, BUILTIN_RATES[expected])
                self.assertEqual(is_sample, expected in SAMPLE_MODELS)

    def test_openrouter_free_models(self):
        for name in ("deepseek/deepseek-chat:free", "google/gemini-2.5-flash:free", "custom-model:free"):
            with self.subTest(name=name):
                rates, is_sample = resolve_rates(name, {"deepseek-chat": [9, 1, 9, 9]}, DEFAULT_RATES)
                self.assertEqual(rates, (0.0, 0.0, 0.0, 0.0))
                self.assertFalse(is_sample)

        # Exact match in custom_rates overrides :free zeroing.
        custom = {"deepseek/deepseek-chat:free": [0.1, 0.01, 0.2, 0.1]}
        rates, is_sample = resolve_rates("deepseek/deepseek-chat:free", custom, DEFAULT_RATES)
        self.assertEqual(rates, (0.1, 0.01, 0.2, 0.1))
        self.assertFalse(is_sample)

    def test_longest_prefix_match_and_boundary_safety(self):
        cases = (
            ("claude-sonnet-4-20250514", "claude-sonnet-4"),
            ("claude-sonnet-4-5-20250929", "claude-sonnet-4-5"),
            ("claude-opus-4-1-20250805", "claude-opus-4-1"),
            ("claude-opus-4-20250514", "claude-opus-4"),
            ("anthropic/claude-3-5-sonnet-20241022", "claude-3-5-sonnet"),
            ("vertex/claude-sonnet-4@20250514", "claude-sonnet-4"),
            ("gpt-4.1-mini-2025-04-14", "gpt-4.1-mini"),
            ("gpt-4.1-nano-2025-04-14", "gpt-4.1-nano"),
            ("gpt-4.1-2025-04-14", "gpt-4.1"),
            ("gpt-4o-mini-2024-07-18", "gpt-4o-mini"),
            ("gpt-5-codex-2025-09-01", "gpt-5-codex"),
            ("gpt-5.2-codex-2026-01-15", "gpt-5.2-codex"),
            ("gpt-5-mini-2025-08-07", "gpt-5-mini"),
            ("gpt-5-nano-2025-08-07", "gpt-5-nano"),
            ("gpt-5-pro-2025-10-06", "gpt-5-pro"),
            ("gpt-5.4-mini-2026-03-01", "gpt-5.4-mini"),
            ("gpt-5.4-nano-2026-03-01", "gpt-5.4-nano"),
            ("gpt-5-2025-08-07", "gpt-5"),
            ("o3-2025-04-16", "o3"),
            ("o3-mini-2025-01-31", "o3-mini"),
            ("o3-pro-2025-06-10", "o3-pro"),
            ("o4-mini-2025-04-16", "o4-mini"),
            ("codex-mini-latest", "codex-mini"),
            ("codex-auto-review-2026", "codex-auto-review"),
            ("gemini-2.5-pro-preview-06-05", "gemini-2.5-pro"),
            ("gemini-2.5-flash-preview-05-20", "gemini-2.5-flash"),
            ("gemini-2.5-flash-lite-preview-06-17", "gemini-2.5-flash-lite"),
            ("qwen3-coder-480b-a35b", "qwen3-coder"),
        )
        for name, expected in cases:
            with self.subTest(name=name):
                rates, is_sample = resolve_rates(name, {}, DEFAULT_RATES)
                self.assertEqual(rates, BUILTIN_RATES[expected])
                self.assertEqual(is_sample, expected in SAMPLE_MODELS)

        for unknown in ("gpt-5.5", "gpt-5.9", "gpt-500", "o300", "gpt-4.10", "custom-model", "unknown", "", None):
            with self.subTest(unknown=unknown):
                rates, is_sample = resolve_rates(unknown, {}, DEFAULT_RATES)
                self.assertEqual(rates, DEFAULT_RATES)
                self.assertTrue(is_sample)

    def test_custom_override_wildcard_and_demo_flag(self):
        custom = {"gpt-4.1": [9.0, 1.0, 20.0, 9.0], "*": [1.0, 0.1, 4.0, 1.25]}
        rates, is_sample = resolve_rates("gpt-4.1", custom, DEFAULT_RATES)
        self.assertEqual(rates, (9.0, 1.0, 20.0, 9.0))
        self.assertFalse(is_sample)

        # A custom exact ID never implicitly covers a dated or vendor-prefixed ID.
        rates, is_sample = resolve_rates("openai/gpt-4.1-2025-04-14", custom, DEFAULT_RATES)
        self.assertEqual(rates, BUILTIN_RATES["gpt-4.1"])
        self.assertFalse(is_sample)

        # Unlisted built-in model still uses built-in rates even when "*" is present.
        rates, is_sample = resolve_rates("claude-sonnet-4", custom, DEFAULT_RATES)
        self.assertEqual(rates, BUILTIN_RATES["claude-sonnet-4"])
        self.assertFalse(is_sample)

        # Unknown model uses custom "*" with is_sample=False.
        rates, is_sample = resolve_rates("custom-llm", custom, DEFAULT_RATES)
        self.assertEqual(rates, (1.0, 0.1, 4.0, 1.25))
        self.assertFalse(is_sample)

        # Unknown model with demo=True uses fallback with is_sample=False.
        rates, is_sample = resolve_rates("custom-llm", {}, DEFAULT_RATES, demo=True)
        self.assertEqual(rates, DEFAULT_RATES)
        self.assertFalse(is_sample)

    def test_exact_custom_rates_are_scoped_to_the_literal_model(self):
        custom = {"gpt-5": [10, 1, 50, 10], "vendor/gpt-5-mini": [9, 2, 30, 9]}
        for name in ("gpt-5-mini", "openai/gpt-5-mini", "other/gpt-5-mini",
                     "Gpt-5-mini", "gpt-5-mini-2025-08-07"):
            with self.subTest(name=name):
                self.assertEqual(resolve_rates(name, custom), (BUILTIN_RATES["gpt-5-mini"], False))
        self.assertEqual(resolve_rates("vendor/gpt-5-mini", custom)[0], (9, 2, 30, 9))
        self.assertEqual(resolve_rates("openai/gpt-5", custom)[0], BUILTIN_RATES["gpt-5"])
        self.assertEqual(resolve_rates("GPT-5", custom)[0], BUILTIN_RATES["gpt-5"])
        self.assertEqual(resolve_rates("gpt-5", custom)[0], (10, 1, 50, 10))
        engine = Engine(budget=2, prices=custom)
        engine.record("mini", "gpt-5-mini", 1_000_000, 0, 0)
        self.assertTrue(engine.admit("mini", "gpt-5-mini"))
        self.assertEqual(engine.snapshot()["sessions"][0]["spent"], 0.25)

    def test_wildcards_are_explicit_and_longest_prefix_wins(self):
        custom = {"gpt-5-*": [5]*4, "gpt-5-mini-*": [6]*4, "gpt-5-mini": [7]*4,
                  "openai/gpt-5-*": [8]*4, "*": [9]*4}
        for rates in (custom, dict(reversed(list(custom.items())))):
            self.assertEqual(resolve_rates("gpt-5-pro", rates)[0], (5,)*4)
            self.assertEqual(resolve_rates("gpt-5-mini-2025-08-07", rates)[0], (6,)*4)
            self.assertEqual(resolve_rates("gpt-5-mini", rates)[0], (7,)*4)
            self.assertEqual(resolve_rates("openai/gpt-5-mini", rates)[0], (8,)*4)
            self.assertEqual(resolve_rates("other", rates)[0], (9,)*4)
            self.assertEqual(resolve_rates("gpt-5", rates)[0], BUILTIN_RATES["gpt-5"])
            self.assertEqual(resolve_rates("gpt-5.4", rates)[0], BUILTIN_RATES["gpt-5.4"])
            self.assertEqual(resolve_rates("gpt-5-mini:free", rates)[0], (0,)*4)

    def test_estimates_and_reference_rates(self):
        for name in ("qwen3-coder", "deepseek-chat", "deepseek-reasoner",
                     "qwen/qwen3-coder-480b-a35b", "codex-auto-review"):
            self.assertTrue(resolve_rates(name)[1])
            self.assertFalse(resolve_rates(name, {name: [1]*4})[1])
        self.assertEqual(resolve_rates("gpt-5.4-mini")[0][:3], (0.75, 0.075, 4.5))
        self.assertEqual(resolve_rates("gpt-5.4-nano")[0][:3], (0.20, 0.02, 1.25))
        self.assertEqual(resolve_rates("gpt-6.1-terra")[0], (1, 0.05, 5, 1.25))
        self.assertEqual(resolve_rates("claude-opus-5-6")[0][1], 0.20)
        self.assertEqual(resolve_rates("claude-sonnet-5-6")[0][1], 0.10)
        self.assertEqual(resolve_rates("claude-fable-5-2")[0][1], 0.20)

    def test_resolve_provider_and_context_window(self):
        for model, provider in (
            ("claude-opus-4-6", "anthropic"),
            ("us.anthropic.claude-sonnet-4-20250514-v1:0", "anthropic"),
            ("gpt-5.4-mini", "openai"),
            ("o3-pro", "openai"),
            ("codex-auto-review", "openai"),
            ("google/gemini-2.5-flash-lite", "google"),
            ("deepseek/deepseek-chat:free", "deepseek"),
            ("qwen/qwen3-coder", "qwen"),
            ("other-custom-model", "other"),
            (None, "other"),
        ):
            with self.subTest(model=model):
                self.assertEqual(resolve_provider(model), provider)

        self.assertEqual(context_window("gemini-2.5-pro"), 1_000_000)
        self.assertEqual(context_window("gpt-6.3-astra"), 1_000_000)
        self.assertEqual(context_window("gpt-5.4-mini"), 1_000_000)
        self.assertEqual(context_window("gpt-4.1"), 1_000_000)
        self.assertEqual(context_window("gpt-5-mini"), 400_000)
        self.assertEqual(context_window("codex-mini"), 400_000)
        self.assertEqual(context_window("claude-opus-4-6"), 200_000)
        self.assertEqual(context_window("o3"), 200_000)
        self.assertEqual(context_window("deepseek-chat"), 200_000)
        self.assertEqual(context_window("unknown"), 200_000)

    def test_engine_builtin_pricing_and_anthropic_cache_accounting(self):
        engine = Engine(clock=lambda: 1000.0)
        # claude-sonnet-4: (3.0, 0.3, 15.0, 3.75) USD / 1M tokens.
        # 100k plain + 200k cache_read + 50k cache_write = 350k total input, 10k output.
        # Cost = 0.30 + 0.06 + 0.1875 + 0.15 = 0.6975
        engine.record("s1", "claude-sonnet-4-20250514", 350_000, 200_000, 10_000, 50_000)
        s1 = next(s for s in engine.snapshot()["sessions"] if s["id"] == "s1")
        self.assertAlmostEqual(s1["cost"], 0.6975, places=6)
        self.assertFalse(s1["sample_rate"])

        # Unknown model falls back to DEFAULT_RATES and marks sample_rate=True.
        engine.record("s2", "custom-local-llm", 100_000, 0, 10_000)
        s2 = next(s for s in engine.snapshot()["sessions"] if s["id"] == "s2")
        self.assertAlmostEqual(s2["cost"], 0.35, places=6)
        self.assertTrue(s2["sample_rate"])

        # Explicit override in Engine(prices=...) takes highest priority.
        override = Engine(prices={"claude-sonnet-4": [10, 1, 20, 12]}, clock=lambda: 1000.0)
        override.record("s3", "claude-sonnet-4", 100_000, 0, 10_000)
        s3 = override.snapshot()["sessions"][0]
        self.assertAlmostEqual(s3["cost"], 1.2, places=6)
        self.assertFalse(s3["sample_rate"])
