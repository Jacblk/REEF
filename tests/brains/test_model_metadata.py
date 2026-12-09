import json
from pathlib import Path
import tempfile
import unittest

from reef.brains._impl.model_metadata import (
    base_model,
    build_capabilities,
    build_efforts,
    effort_levels,
    estimate_cost_usd,
    load_metadata_file,
    lookup_efforts,
    lookup_pricing,
)


class TestModelMetadata(unittest.TestCase):
    def test_base_model_normalization_and_pricing_estimates(self) -> None:
        self.assertEqual(base_model("gw-gpt-6-astra"), "gpt-6-astra")
        self.assertEqual(base_model("deepseek/deepseek-reasoner:latest"), "deepseek-reasoner")
        self.assertEqual(base_model("claude-opus-5-5-20261101@default"), "claude-opus-5-5")

        self.assertIsNotNone(lookup_pricing("claude-opus-5-5"))
        self.assertIsNone(lookup_pricing("nonexistent-model-xyz"))
        self.assertIsNone(estimate_cost_usd("nonexistent-model-xyz", input_tokens=1000, output_tokens=500))

        # Standard vs long-context tier switching for gpt-6-astra (long_above=272_000).
        short_cost = estimate_cost_usd("gpt-6-astra", input_tokens=100_000, output_tokens=10_000)
        self.assertAlmostEqual(short_cost or 0.0, 100_000 * 10 / 1e6 + 10_000 * 50 / 1e6, places=6)

        long_cost = estimate_cost_usd(
            "gpt-6-astra",
            input_tokens=300_000,
            output_tokens=10_000,
            context_tokens=300_000,
        )
        self.assertAlmostEqual(long_cost or 0.0, 300_000 * 20 / 1e6 + 10_000 * 75 / 1e6, places=6)

        # Custom override takes precedence.
        override_cost = estimate_cost_usd(
            "custom-m",
            input_tokens=1_000_000,
            output_tokens=0,
            overrides={"custom-m": {"input": 1.5 / 1e6, "output": 0.0}},
        )
        self.assertAlmostEqual(override_cost or 0.0, 1.5, places=6)

    def test_conservative_capability_and_effort_merging(self) -> None:
        catalog = {
            "provider_a": {
                "api": "https://api.openai.com/v1",
                "models": {
                    "openai/gpt-6-astra": {
                        "limit": {"context": 400_000, "output": 128_000},
                        "modalities": {"input": ["text", "image"]},
                        "reasoning": True,
                        "reasoning_options": [{"type": "effort", "values": ["low", "medium", "high", "max"]}],
                    }
                },
            },
            "provider_b": {
                "api": "https://api.openai.com/v1",
                "models": {
                    "openai/gpt-6-astra": {
                        "limit": {"context": 200_000, "output": 64_000},
                        "modalities": {"input": ["text"]},
                        "reasoning": True,
                        "reasoning_options": [{"type": "effort", "values": ["low", "high"]}],
                    }
                },
            },
        }
        caps = build_capabilities(catalog)
        self.assertEqual(caps["openai/gpt-6-astra"]["context_window"], 200_000)
        self.assertEqual(caps["openai/gpt-6-astra"]["max_output_tokens"], 64_000)
        self.assertEqual(caps["openai/gpt-6-astra"]["input_modalities"], ["text"])
        self.assertEqual(caps["gpt-6-astra"], caps["openai/gpt-6-astra"])

        efforts = build_efforts(catalog)
        self.assertEqual(efforts["api.openai.com"]["openai/gpt-6-astra"], "low high")
        self.assertEqual(lookup_efforts([efforts], "https://api.openai.com/v1", "openai/gpt-6-astra"), ["low", "high"])
        self.assertEqual(effort_levels([{"type": "toggle"}]), "none high")
        self.assertEqual(effort_levels([]), "")

    def test_load_metadata_file_enforces_strict_json_and_symlink_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            good = root / "meta.json"
            good.write_text(
                json.dumps({
                    "models": {"m1": {"context_window": 128000, "max_output_tokens": 8192, "reasoning": True}},
                    "efforts": {"openai": {"m1": "low high"}},
                }),
                encoding="utf-8",
            )
            models, efforts = load_metadata_file(good)
            self.assertEqual(models["m1"]["context_window"], 128000)
            self.assertEqual(efforts["openai"]["m1"], "low high")

            dup = root / "dup.json"
            dup.write_text('{"models":{"m1":{"context_window":1,"context_window":2}}}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_metadata_file(dup)

            link = root / "link.json"
            link.symlink_to(good)
            with self.assertRaises(PermissionError):
                load_metadata_file(link)


if __name__ == "__main__":
    unittest.main()
