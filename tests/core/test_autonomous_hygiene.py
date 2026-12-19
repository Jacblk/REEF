"""Autonomous wake framing, applicable tools, and private tool-syntax isolation."""

import json
import time
import unittest
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_autonomous_service as fixtures
from tests.core import test_runtime as runtime


class AutonomousHygieneTests(unittest.TestCase):
    setUp = fixtures.AutonomousServiceTests.setUp
    reopen = fixtures.AutonomousServiceTests.reopen
    member = fixtures.AutonomousServiceTests.member
    final = staticmethod(fixtures.AutonomousServiceTests.final)
    configure = fixtures.AutonomousServiceTests.configure
    wait_for = fixtures.AutonomousServiceTests.wait_for
    choose = staticmethod(runtime.CoreRuntimeTests.choose)

    def setUp(self):
        fixtures.AutonomousServiceTests.setUp(self)
        self.consume_startup_steps = True

    def payload_text(self, request):
        return json.dumps(request["input_items"])

    def test_startup_wake_uses_self_other_framing_without_an_assigned_command(self):
        member = self.member(start=False)
        self.steps.append(self.final("I will rest."))
        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            self.wait_for(lambda: self.core.startup_wake(member),
                          lambda wake: wake["state"] == "completed")
        request = self.model_requests[0]
        text = self.payload_text(request)
        self.assertTrue(all(item.get("role") in {None, "user", "assistant"}
                            or item.get("type") in {"function_call", "function_call_output", "reasoning"}
                            for item in request["input_items"]))
        self.assertIn("This is your one-time wake notice", text)
        self.assertIn("Self", text)
        self.assertIn("Other", text)
        self.assertIn("not an assistant", text)
        self.assertIn("no assigned", text.lower())
        self.assertIn("Resting remains valid", text)
        for banned in ("productivity", "survive", "you must", "your goal is"):
            self.assertNotIn(banned, text.lower())
        self.assertFalse(any(tool["description"].startswith("workspace.") for tool in request["tools"]))

    def test_autonomous_timer_wake_keeps_protocol_roles_and_member_first_stance(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        self.steps.extend((self.final("I will rest after the notice."),
                           self.final("I choose to remain silent.")))
        with CoreService(self.core) as service:
            self.wait_for(lambda: service.request("snapshot"), lambda value:
                sum(item["action"] == "run" and item["state"] == "settled"
                    for item in value["result"]["operations"]) >= 1
                and self.core.startup_wake(member)["state"] == "completed")
            service.poll_autonomy()
            self.wait_for(lambda: [request for request in self.model_requests
                                   if "autonomous opportunity" in self.payload_text(request)],
                          lambda found: len(found) == 1)
        autonomous = [request for request in self.model_requests
                      if "autonomous opportunity" in self.payload_text(request)]
        self.assertEqual(len(autonomous), 1)
        request = autonomous[0]
        text = self.payload_text(request)
        self.assertEqual(request["input_items"][-1]["role"], "user")
        self.assertIn("Self", text)
        self.assertIn("Other", text)
        self.assertIn("not an assistant", text)
        self.assertIn("Resting remains valid", text)
        self.assertNotIn("your goal is", text.lower())

    def habitat_commands(self, member):
        session = self.core.workspace(member)
        discovered = session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        self.assertEqual(discovered["status"], "known", discovered)
        names = {item["name"]: item for item in discovered["result"]["capabilities"]}
        session.execute("tools", {"version": 1, "action": "connect", "arguments": {"capability": "habitat"}})
        described = {item["name"]: item for item in session.describe()}
        return names, described, session

    def test_offline_habitat_hides_workspace_tools_from_describe_discover_and_harness(self):
        member = self.member(start=False)
        self.assertEqual(self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)["status"],
                         "known")
        names, described, session = self.habitat_commands(member)
        self.assertNotIn("workspace", names)
        self.assertNotIn("workspace", described)
        self.assertEqual(session.execute("tools", {"version": 1, "action": "connect",
            "arguments": {"capability": "workspace"}})["reason"], "capability_unavailable")
        self.steps.append(self.final("Guest tools are unavailable while QEMU is off."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Inspect available tools.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertFalse(any(tool["description"].startswith("workspace.")
                             for tool in self.model_requests[-1]["tools"]))

    def test_running_habitat_still_exposes_workspace_after_connect(self):
        member = self.member()
        names, described, session = self.habitat_commands(member)
        self.assertIn("workspace", names)
        connected = session.execute("tools", {"version": 1, "action": "connect",
                                              "arguments": {"capability": "workspace"}})
        self.assertEqual(connected["status"], "known", connected)
        self.assertIn("run", {item["name"]: item for item in session.describe()}["workspace"]["commands"])

    def test_inapplicable_habitat_actions_are_omitted_until_their_prerequisite_exists(self):
        member = self.member(start=False)
        names, described, session = self.habitat_commands(member)
        self.assertEqual(set(described["habitat"]["commands"]), {"read"})
        self.assertNotIn("start", names["habitat"]["commands"])
        self.assertNotIn("resume", names["habitat"]["commands"])
        refused = session.execute("habitat", {"version": 1, "action": "resume", "arguments": {},
                                              "operation_id": uuid4().hex})
        self.assertEqual(refused["status"], "rejected", refused)
        allocated = self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        self.assertEqual(allocated["status"], "known", allocated)
        names, described, session = self.habitat_commands(member)
        self.assertIn("start", described["habitat"]["commands"])
        self.assertNotIn("resume", described["habitat"]["commands"])
        started = session.execute("habitat", {"version": 1, "action": "start", "arguments": {},
                                              "operation_id": uuid4().hex})
        self.assertEqual(started["status"], "known", started)
        names, described, session = self.habitat_commands(member)
        self.assertNotIn("start", described["habitat"]["commands"])
        self.assertIn("stop", described["habitat"]["commands"])
        self.assertIn("workspace", names)

    def test_resume_appears_only_when_the_guest_is_paused_on_io_error(self):
        from tests.core.test_habitat_cgroup_and_resume import _ResumableRuntimeDriver
        on_launch = getattr(self.driver, "on_launch", lambda _allocation: None)
        self.driver = _ResumableRuntimeDriver()
        self.driver.on_launch = on_launch
        self.core = self.reopen()
        member = self.member()
        _, described, _ = self.habitat_commands(member)
        self.assertNotIn("resume", described["habitat"]["commands"])
        vm = self.driver.launches[0]
        self.driver.runtimes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)
        names, described, _ = self.habitat_commands(member)
        self.assertIn("resume", described["habitat"]["commands"])
        self.assertNotIn("workspace", names)

    def test_member_chat_refuses_unparsed_tool_syntax_and_keeps_ordinary_text(self):
        member = self.member(start=False)
        self.core.enable_conversations()
        opened = self.core.workspace(member, discover=False).execute("conversations", {
            "version": 1, "action": "open_private",
            "arguments": {"member_id": self.core.humans.admin_id},
            "operation_id": uuid4().hex})
        self.assertEqual(opened["status"], "known", opened)
        conversation = opened["result"]["conversation_id"]
        session = self.core.workspace(member, discover=False)
        leaked = session.execute("conversations", {"version": 1, "action": "send",
            "arguments": {"conversation_id": conversation,
                          "body": "<tool_call>{\"name\":\"conversations.send\"}</tool_call>"},
            "operation_id": uuid4().hex})
        self.assertEqual(leaked["status"], "rejected", leaked)
        self.assertEqual(leaked["reason"], "unparsed_tool_syntax")
        staged = session.execute("conversations", {"version": 1, "action": "stage",
            "arguments": {"conversation_id": conversation,
                          "body": "<function_call>{\"name\":\"workspace.run\"}</function_call>"},
            "operation_id": uuid4().hex})
        self.assertEqual(staged["status"], "rejected", staged)
        self.assertEqual(staged["reason"], "unparsed_tool_syntax")
        ordinary = session.execute("conversations", {"version": 1, "action": "send",
            "arguments": {"conversation_id": conversation,
                          "body": "I used workspace.write after starting QEMU."},
            "operation_id": uuid4().hex})
        self.assertEqual(ordinary["status"], "known", ordinary)
        history = session.execute("conversations", {"version": 1, "action": "history",
            "arguments": {"conversation_id": conversation}})
        bodies = [item["body"] for item in history["result"]["messages"]]
        self.assertEqual(bodies, ["I used workspace.write after starting QEMU."])
        self.assertFalse(any("<tool_call>" in body or "<function_call>" in body for body in bodies))
        prose = session.execute("conversations", {"version": 1, "action": "send",
            "arguments": {"conversation_id": conversation,
                          "body": 'The protocol uses "type": "function_call" items.'},
            "operation_id": uuid4().hex})
        self.assertEqual(prose["status"], "known", prose)

    def test_startup_wake_labels_self_authored_memory_in_the_real_payload(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        saved = session.execute("memories", {"version": 1, "action": "commit",
            "arguments": {"expected_head": 0, "record": {
                "record_id": uuid4().hex, "kind": "self_description",
                "body": "I keep a quiet studio."}, "adopt": True, "initial": "optional"},
            "operation_id": uuid4().hex})
        self.assertEqual(saved["status"], "known", saved)
        self.steps.append(self.final("I will rest."))
        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            self.wait_for(lambda: self.core.startup_wake(member),
                          lambda wake: wake["state"] == "completed")
        items = [json.loads(item["content"]) for item in self.model_requests[0]["input_items"]
                 if item.get("role") == "user" and str(item.get("content", "")).startswith("{")]
        selves = [item for item in items if item.get("continuity") == "Self"]
        self.assertTrue(selves)
        self.assertTrue(any(item.get("record", {}).get("kind") == "self_description"
                            or item.get("mode") == "current" for item in selves))
