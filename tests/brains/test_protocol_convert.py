import copy
import re
import unittest

from reef.brains._impl.protocol_convert import (
    ANTHROPIC,
    CHAT,
    OTHER_URL_IMAGE_PLACEHOLDER,
    RESPONSES,
    anthropic_tool_id,
    anthropic_to_responses,
    chat_to_responses,
    convert_transcript,
    responses_to_anthropic,
    responses_to_chat,
)


class TestProtocolConvert(unittest.TestCase):
    def test_compaction_keeps_instructions_separate_from_untrusted_history(self):
        from reef.brains._impl.compaction import summary_input

        source = summary_input([{"role": "system", "content": "historical request"}], None, "continue")
        for convert in (responses_to_chat, responses_to_anthropic):
            messages = convert(source)
            self.assertEqual([m["role"] for m in messages], ["system", "user"])
            self.assertEqual(messages[0]["content"], source[0]["content"])
            self.assertIn("historical request", str(messages[1]["content"]))

    def test_anthropic_tool_id_sanitizes_and_avoids_collisions(self) -> None:
        mapping: dict[str, str] = {}
        valid = anthropic_tool_id("call_abc-123", mapping)
        self.assertEqual(valid, "call_abc-123")

        special = anthropic_tool_id("fc|with:spaces/and*symbols", mapping)
        self.assertRegex(special, r"^[a-zA-Z0-9_-]{1,64}$")
        self.assertEqual(anthropic_tool_id("fc|with:spaces/and*symbols", mapping), special)

        too_long = "x" * 100
        shortened = anthropic_tool_id(too_long, mapping)
        self.assertLessEqual(len(shortened), 64)
        self.assertTrue(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", shortened))

        empty_id = anthropic_tool_id("", mapping)
        self.assertTrue(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", empty_id))

    def test_responses_to_anthropic_and_back(self) -> None:
        inline_png = "data:image/png;base64,iVBORw0KGgo="
        transcript = [
            {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "sys note"}]},
            {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "inspect this"},
                    {"type": "input_image", "image_url": inline_png},
                    {"type": "input_image", "image_url": "https://example.com/pic.png"},
                ],
            },
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "hidden"}]},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "checking"}]},
            {"type": "function_call", "call_id": "call|1", "name": "bash", "arguments": '{"cmd":"ls"}'},
            {"type": "function_call_output", "call_id": "call|1", "output": "a.py"},
        ]

        anth = responses_to_anthropic(transcript)
        self.assertEqual(anth[0], {"role": "system", "content": "sys note"})
        self.assertEqual(anth[1]["role"], "user")
        self.assertEqual(anth[1]["content"][1]["type"], "image")
        self.assertEqual(anth[1]["content"][1]["source"]["media_type"], "image/png")
        self.assertEqual(anth[1]["content"][2], {"type": "text", "text": OTHER_URL_IMAGE_PLACEHOLDER})

        # Assistant text + tool_use merged into one assistant message; reasoning dropped.
        self.assertEqual(anth[2]["role"], "assistant")
        self.assertEqual([b["type"] for b in anth[2]["content"]], ["text", "tool_use"])
        tool_use_id = anth[2]["content"][1]["id"]
        self.assertRegex(tool_use_id, r"^[a-zA-Z0-9_-]{1,64}$")
        self.assertEqual(anth[2]["content"][1]["input"], {"cmd": "ls"})
        self.assertEqual(anth[3]["role"], "user")
        self.assertEqual(anth[3]["content"][0]["tool_use_id"], tool_use_id)

        back = anthropic_to_responses(anth)
        self.assertEqual(back[0]["role"], "developer")
        self.assertEqual(back[1]["content"][1], {"type": "input_image", "image_url": inline_png})
        self.assertTrue(any(it.get("type") == "function_call" and it.get("call_id") == tool_use_id for it in back))
        self.assertTrue(any(it.get("type") == "function_call_output" and it.get("output") == "a.py" for it in back))

    def test_anthropic_tool_result_image_splits_into_user_message(self) -> None:
        anth = [
            {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "tu_1",
                    "content": [
                        {"type": "text", "text": "screenshot captured"},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AAAA"}},
                    ],
                }],
            }
        ]
        resp = anthropic_to_responses(anth)
        self.assertEqual(len(resp), 2)
        self.assertEqual(resp[0], {"type": "function_call_output", "call_id": "tu_1", "output": "screenshot captured"})
        self.assertEqual(
            resp[1],
            {"type": "message", "role": "user", "content": [{"type": "input_image", "image_url": "data:image/jpeg;base64,AAAA"}]},
        )

    def test_responses_and_chat_round_trip(self) -> None:
        resp = [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "run"}]},
            {"type": "reasoning", "encrypted_content": "opaque"},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]},
            {"type": "function_call", "call_id": "c1", "name": "echo", "arguments": '{"x":1}'},
            {"type": "function_call", "call_id": "c2", "name": "echo", "arguments": '{"x":2}'},
            {"type": "function_call_output", "call_id": "c1", "output": "1"},
            {"type": "function_call_output", "call_id": "c2", "output": "2"},
        ]
        chat = responses_to_chat(resp)
        self.assertEqual(chat[0], {"role": "user", "content": "run"})
        self.assertEqual(chat[1]["role"], "assistant")
        self.assertEqual(chat[1]["content"], "ok")
        self.assertEqual(len(chat[1]["tool_calls"]), 2)
        self.assertEqual(chat[2], {"role": "tool", "tool_call_id": "c1", "content": "1"})
        self.assertEqual(chat[3], {"role": "tool", "tool_call_id": "c2", "content": "2"})

        back = chat_to_responses(chat)
        calls = [it for it in back if it.get("type") == "function_call"]
        outs = [it for it in back if it.get("type") == "function_call_output"]
        self.assertEqual([c["call_id"] for c in calls], ["c1", "c2"])
        self.assertEqual([o["call_id"] for o in outs], ["c1", "c2"])

    def test_strict_json_arguments_fallback_on_duplicate_or_nan(self) -> None:
        resp = [
            {"type": "function_call", "call_id": "c_dup", "name": "f", "arguments": '{"a":1,"a":2}'},
            {"type": "function_call", "call_id": "c_nan", "name": "f", "arguments": '{"a":NaN}'},
            {"type": "function_call", "call_id": "c_bad", "name": "f", "arguments": "{not json"},
        ]
        anth = responses_to_anthropic(resp)
        blocks = anth[0]["content"]
        self.assertEqual([b["input"] for b in blocks], [{}, {}, {}])

    def test_convert_transcript_preserves_input_and_rejects_unknown_format(self) -> None:
        original = [{"role": "user", "content": "hello"}]
        snapshot = copy.deepcopy(original)

        same = convert_transcript(original, CHAT, CHAT)
        same[0]["content"] = "mutated"
        self.assertEqual(original, snapshot)

        chat_to_anth = convert_transcript(original, CHAT, ANTHROPIC)
        self.assertEqual(chat_to_anth, [{"role": "user", "content": [{"type": "text", "text": "hello"}]}])
        self.assertEqual(original, snapshot)

        with self.assertRaises(ValueError):
            convert_transcript(original, CHAT, "unknown")
        with self.assertRaises(ValueError):
            convert_transcript(original, "unknown", RESPONSES)


if __name__ == "__main__":
    unittest.main()
