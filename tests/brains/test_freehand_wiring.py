"""End-to-end tests for FreeHand utilities wired into ReefAgentBackend and ACPBackend."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

from reef.brains import ACPBackend, ReefAgentBackend
from reef.brains._impl.calltrace import Reader
from reef.brains._impl.progress import PROGRESS_REMINDER, ProgressReminder
from reef.brains.contracts import BackendCall, BrainConnection
from reef.capabilities import Context, Session
from reef.capabilities.contracts import CommandSpec, Outcome


class _LargeToolAdapter:
    name, version = "big", 1
    commands = {"read": CommandSpec("Return a large payload.", {}, mutating=False)}

    def __init__(self, context):
        self.context = context

    def execute(self, action, arguments, operation_id):
        return Outcome("known", {"blob": "A" * 600 + "Z" * 600})


class _TwoStepModel:
    def __init__(self) -> None:
        self.seen_inputs: list[list[dict]] = []

    def step(self, *, model, input_items, tools, credential_ref, guard, **kwargs):
        self.seen_inputs.append(list(input_items))
        if len(self.seen_inputs) == 1:
            return {
                "response_id": "resp-step-1",
                "output": [{"type": "function_call", "call_id": "call-1", "name": tools[0]["name"], "arguments": "{}"}],
                "usage": {"input_tokens": 100, "output_tokens": 20},
            }
        return {
            "response_id": "resp-step-2",
            "output": [{
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "completed cleanly"}],
            }],
            "usage": {"input_tokens": 150, "output_tokens": 15},
        }


class TestHarnessAndACPWiring(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="reef-wire-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()

    def test_harness_trace_truncation_meter_and_progress_reminder(self) -> None:
        harness_root = self.base / "harness"
        trace_root = self.base / "trace"
        ReefAgentBackend.provision(harness_root)

        def make_session(call):
            return Session(call.context, [_LargeToolAdapter(call.context)], authorize=lambda *args: True)

        model = _TwoStepModel()
        # Reject trace_dir inside harness_root.
        with self.assertRaises(ValueError):
            ReefAgentBackend(harness_root, model=model, sessions=make_session, trace_dir=harness_root / "inside")

        now = [1000.0]
        reminder = ProgressReminder(clock=lambda: now[0], silent_responses=1, silent_seconds=60.0)
        backend = ReefAgentBackend(
            harness_root,
            model=model,
            sessions=make_session,
            clock=lambda: now[0],
            trace_dir=trace_root,
            tool_output_max_chars=120,
            turn_meter=True,
            progress_reminder=reminder,
        )
        conn = BrainConnection(
            "conn-1", 1, "Mock", "none", None, "reef_agent", "1", "reef_loop", "local",
            model="claude-opus-5-5",
            options={"max_model_steps": 4, "max_tool_calls": 4},
            capabilities=tuple(backend.capabilities),
        )
        caller_ctx = Context("1" * 32, "test", str(uuid4()))
        call = BackendCall(conn, "1" * 32, 1, None, None, "2" * 32, context=caller_ctx)
        events = []
        opened = backend.open(call, events.append, lambda action, args: True)
        self.assertEqual(opened.state, "ready", opened)

        now[0] = 1060.0
        result = backend.submit(
            replace(call, session_id=opened.session_id, turn_id="4" * 32, operation_id="3" * 32),
            "go",
            events.append,
            lambda a, b: True,
        )
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(len(model.seen_inputs), 2)

        # Second step input contains truncated tool output + developer note with meter and progress reminder.
        step2_items = model.seen_inputs[1]
        tool_out = next(it for it in step2_items if it.get("type") == "function_call_output")
        self.assertIn("chars truncated", tool_out["output"])
        dev_notes = [it for it in step2_items if it.get("role") == "developer"]
        self.assertTrue(dev_notes)
        note_text = dev_notes[-1]["content"][0]["text"]
        self.assertIn("[harness] turn 1 | context", note_text)
        self.assertIn("$", note_text)
        self.assertIn(PROGRESS_REMINDER, note_text)

        # Sibling trace recorded both requests and passes SHA-256 verification.
        reader = Reader(trace_root)
        self.assertEqual(sorted(reader.requests), [1, 2])
        self.assertTrue(reader.check(1))
        self.assertTrue(reader.check(2))
        self.assertIsNotNone(reader.output(2))

    def test_acp_env_policy_blocks_loader_vars_and_runs_cleanly(self) -> None:
        backend = ACPBackend()
        self.addCleanup(backend.close)
        base_opts = {
            "command": [sys.executable, "-u", str(Path(__file__).with_name("_freehand_acp_fixture.py"))],
            "cwd": str(self.base),
            "timeout_seconds": 5,
        }
        bad_conn = BrainConnection(
            "acp-bad", 1, "FreeHand", "none", None, "acp", "1", "external_runtime", "local",
            options={**base_opts, "env_policy": {"inherit": "core", "set": {"PYTHONPATH": "/tmp/evil"}}},
            capabilities=tuple(backend.capabilities),
        )
        with self.assertRaises(ValueError):
            backend.validate(bad_conn)

        good_conn = BrainConnection(
            "acp-good", 1, "FreeHand", "none", None, "acp", "1", "external_runtime", "local",
            options={**base_opts, "env_policy": {"inherit": "core", "set": {"REEF_SAFE": "1"}}},
            capabilities=tuple(backend.capabilities),
        )
        call = BackendCall(good_conn, "a" * 32, 1, None, None, "b" * 32)
        opened = backend.open(call, lambda ev: None, lambda a, b: True)
        self.assertEqual(opened.state, "ready", opened)


if __name__ == "__main__":
    unittest.main()
