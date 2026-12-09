import copy
import math
import unittest

from reef.brains._impl.harness_helpers import (
    TurnMeter,
    format_status_line,
    open_tool_calls,
    repair_tool_pairs,
    truncate_middle,
)
from reef.brains._impl.protocol_convert import ANTHROPIC, CHAT, RESPONSES


class TestHarnessHelpers(unittest.TestCase):
    def test_turn_meter_formatting_and_validation(self) -> None:
        meter = TurnMeter(
            turn=4,
            context_tokens=12345,
            context_window=128000,
            input_tokens=50000,
            cached_tokens=30000,
            output_tokens=2500,
            cost_usd=0.42,
            elapsed_seconds=90.0,
        )
        line = format_status_line(meter)
        self.assertEqual(
            line,
            "[harness] turn 4 | context 12,345 / 128,000 tokens | "
            "total in 50,000 (cached 30,000) out 2,500 | $0.42 | 1.5 min elapsed",
        )

        minimal = TurnMeter(
            turn=1,
            context_tokens=500,
            input_tokens=500,
            cached_tokens=0,
            output_tokens=100,
            elapsed_seconds=12.0,
        )
        self.assertNotIn("$", format_status_line(minimal))
        self.assertNotIn(" / ", format_status_line(minimal))

        with self.assertRaises(ValueError):
            TurnMeter(turn=-1, context_tokens=0, input_tokens=0, cached_tokens=0, output_tokens=0, elapsed_seconds=0)
        with self.assertRaises(ValueError):
            TurnMeter(turn=True, context_tokens=0, input_tokens=0, cached_tokens=0, output_tokens=0, elapsed_seconds=0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            TurnMeter(turn=0, context_tokens=0, input_tokens=0, cached_tokens=0, output_tokens=0, elapsed_seconds=math.nan)
        with self.assertRaises(ValueError):
            TurnMeter(turn=0, context_tokens=0, input_tokens=0, cached_tokens=0, output_tokens=0, elapsed_seconds=0, cost_usd=math.inf)
        with self.assertRaises(ValueError):
            TurnMeter(turn=0, context_tokens=0, input_tokens=0, cached_tokens=0, output_tokens=0, elapsed_seconds=0, context_window=0)

    def test_truncate_middle(self) -> None:
        self.assertEqual(truncate_middle("short", 10), "short")
        self.assertEqual(truncate_middle("short", 0), "short")
        out = truncate_middle("0123456789abcdef", 6, full_path="/tmp/out.log")
        self.assertTrue(out.startswith("012\n"))
        self.assertIn("10 chars truncated; full output: /tmp/out.log", out)
        self.assertTrue(out.endswith("\ndef"))

        odd = truncate_middle("abcdefghij", 5)
        self.assertTrue(odd.startswith("ab\n"))
        self.assertIn("5 chars truncated", odd)
        self.assertTrue(odd.endswith("\nhij"))

        with self.assertRaises(ValueError):
            truncate_middle("abc", True)  # type: ignore[arg-type]

    def test_repair_tool_pairs_responses(self) -> None:
        items = [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]},
            {"type": "function_call", "call_id": "c1", "name": "bash", "arguments": "{}"},
            {"type": "function_call", "call_id": "c2", "name": "bash", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c1", "output": "done"},
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "next"}]},
            {"type": "function_call", "call_id": "c3", "name": "bash", "arguments": "{}"},
        ]
        snapshot = copy.deepcopy(items)
        self.assertEqual(open_tool_calls(items, fmt=RESPONSES), ["c2", "c3"])

        repaired, added = repair_tool_pairs(items, fmt=RESPONSES, error_text="interrupted")
        self.assertEqual(items, snapshot)
        self.assertEqual(added, 2)
        self.assertEqual(open_tool_calls(repaired, fmt=RESPONSES), [])
        # c2 output must be inserted right before the "next" user message, c3 at the end.
        self.assertEqual(repaired[4], {"type": "function_call_output", "call_id": "c2", "output": "interrupted"})
        self.assertEqual(repaired[5]["role"], "user")
        self.assertEqual(repaired[-1], {"type": "function_call_output", "call_id": "c3", "output": "interrupted"})

    def test_repair_tool_pairs_chat(self) -> None:
        items = [
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
                    {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "ok"},
            {"role": "user", "content": "continue"},
        ]
        self.assertEqual(open_tool_calls(items, fmt=CHAT), ["c2"])
        repaired, added = repair_tool_pairs(items, fmt=CHAT, error_text="lost")
        self.assertEqual(added, 1)
        self.assertEqual(open_tool_calls(repaired, fmt=CHAT), [])
        self.assertEqual(repaired[2], {"role": "tool", "tool_call_id": "c2", "content": "lost"})

    def test_repair_tool_pairs_anthropic(self) -> None:
        items = [
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "tu_1", "name": "bash", "input": {}},
                    {"type": "tool_use", "id": "tu_2", "name": "bash", "input": {}},
                ],
            },
            {"role": "user", "content": [{"type": "text", "text": "status?"}]},
        ]
        self.assertEqual(open_tool_calls(items, fmt=ANTHROPIC), ["tu_1", "tu_2"])
        repaired, added = repair_tool_pairs(items, fmt=ANTHROPIC, error_text="aborted")
        self.assertEqual(added, 2)
        self.assertEqual(open_tool_calls(repaired, fmt=ANTHROPIC), [])
        self.assertEqual(repaired[1]["role"], "user")
        self.assertEqual(
            [b["tool_use_id"] for b in repaired[1]["content"]],
            ["tu_1", "tu_2"],
        )
        self.assertTrue(all(b["is_error"] is True for b in repaired[1]["content"]))

    def test_repair_clean_transcript_and_invalid_format(self) -> None:
        clean = [{"role": "user", "content": "hi"}]
        repaired, added = repair_tool_pairs(clean, fmt=CHAT)
        self.assertEqual(added, 0)
        self.assertEqual(repaired, clean)
        with self.assertRaises(ValueError):
            repair_tool_pairs(clean, fmt="bogus")
        with self.assertRaises(ValueError):
            open_tool_calls(clean, fmt="bogus")


if __name__ == "__main__":
    unittest.main()
