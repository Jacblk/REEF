"""Operator integration with a real member, Session and durable BrainManager."""

import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import agent


class SelectedSteps:
    def __init__(self):
        self.requests = []

    def step(self, **request):
        index = len(self.requests)
        self.requests.append(request)
        if index == 3:
            return {"output": [{"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": "Saved the verified result."}]}]}
        action, arguments = [
            ("tools.discover", {}),
            ("tools.connect", {"capability": "workspace"}),
            ("workspace.write", {"path": "result.txt", "content": "42\n"}),
        ][index]
        tool = next(item for item in request["tools"] if item["description"].startswith(action + ":"))
        return {"output": [{"type": "function_call", "name": tool["name"],
            "call_id": "chosen-" + str(index), "arguments": json.dumps(arguments)}]}


class AgentOperatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-agent-cli-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.workspace = self.folder / "workspace"
        self.workspace.mkdir()
        self.root = self.folder / "profile"
        self.principal = "operator"
        self.options = agent.parser().parse_args(["--root", str(self.root), "init",
            "--workspace", str(self.workspace), "--model", "fixture-model"])
        self.created = agent.initialize(self.options, self.principal)
        self.assertEqual(self.created["status"], "known", self.created)
        self.profile = agent.profile_at(self.root, self.principal)

    def options_for(self, action, *arguments):
        return agent.parser().parse_args(["--root", str(self.root), action, *arguments])

    def test_member_discovers_connects_and_writes_without_launching_external_runtime(self):
        model = SelectedSteps()
        options = self.options_for("run", "--operation-id", uuid4().hex,
                                   "--objective", "Save the result of six times seven.")
        with patch("subprocess.Popen", side_effect=AssertionError("No external runtime allowed")):
            result = agent.execute(options, self.principal, self.profile, model=model)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual((self.workspace / "result.txt").read_text(), "42\n")
        self.assertEqual(len(model.requests), 4)
        first_tools = [tool["description"] for tool in model.requests[0]["tools"]]
        third_tools = [tool["description"] for tool in model.requests[2]["tools"]]
        self.assertFalse(any(value.startswith("workspace.") for value in first_tools))
        self.assertTrue(any(value.startswith("workspace.write:") for value in third_tools))
        self.assertFalse(any(value.startswith("workspace.run:") for value in third_tools))
        events = agent.execute(self.options_for("events"), self.principal, self.profile, model=model)
        self.assertEqual([event["text"] for event in events["result"]["events"]],
                         ["Saved the verified result."])
        replay = agent.execute(options, self.principal, self.profile, model=model)
        self.assertEqual(replay["result"]["operation_state"], "completed", replay)
        self.assertEqual(len(model.requests), 4)

    def test_read_requires_no_login_or_model_call(self):
        result = agent.execute(self.options_for("read"), self.principal, self.profile, model=SelectedSteps())
        self.assertEqual(result["result"]["brain"]["state"], "unbound")
        self.assertFalse((self.workspace / "result.txt").exists())

    def test_operator_profile_cannot_be_used_by_another_principal(self):
        with self.assertRaises(PermissionError):
            agent.profile_at(self.root, "another-operator")

    def test_private_profile_cannot_be_nested_in_delegated_workspace(self):
        options = agent.parser().parse_args(["--root", str(self.workspace / "private"), "init",
            "--workspace", str(self.workspace), "--model", "fixture-model"])
        with self.assertRaises(ValueError):
            agent.initialize(options, self.principal)
        self.assertFalse((self.workspace / "private").exists())

    def test_operator_interrupt_stops_new_model_and_tool_steps(self):
        class SlowModel(SelectedSteps):
            def step(self, **request):
                threading.Event().wait(.2)
                return super().step(**request)
        model = SlowModel()
        options = self.options_for("run", "--operation-id", uuid4().hex,
                                   "--objective", "Save the result of six times seven.")
        # A real CLI interrupt can land while waiting for open or submit. Raise
        # during the model request, after initialization has settled.
        original_sleep = agent.time.sleep
        def interrupt_while_waiting(seconds):
            if model.requests or started.is_set():
                raise KeyboardInterrupt()
            original_sleep(seconds)
        started = threading.Event()
        original_step = model.step
        def step(**request):
            started.set()
            return original_step(**request)
        model.step = step
        with patch("reef.brains.agent.time.sleep", side_effect=interrupt_while_waiting):
            with self.assertRaises(KeyboardInterrupt):
                agent.execute(options, self.principal, self.profile, model=model)
        self.assertEqual(len(model.requests), 1)
        self.assertFalse((self.workspace / "result.txt").exists())

    def test_wait_deadline_reports_settled_interruption_without_new_tools(self):
        class SlowModel(SelectedSteps):
            def step(self, **request):
                threading.Event().wait(.3)
                return super().step(**request)
        model = SlowModel()
        options = self.options_for("run", "--operation-id", uuid4().hex,
            "--objective", "Save the result of six times seven.", "--wait-seconds", ".1")
        result = agent.execute(options, self.principal, self.profile, model=model)
        self.assertEqual(result["result"]["operation_state"], "cancelled", result)
        self.assertEqual(len(model.requests), 1)
        self.assertFalse((self.workspace / "result.txt").exists())


if __name__ == "__main__":
    unittest.main()
