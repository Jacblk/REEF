"""Dynamic capabilities retain the existing trusted context and authorization."""

import json
from pathlib import Path
import tempfile
import unittest

from reef.capabilities import Context, Session
from tests.capabilities.test_session import Arithmetic, FileJournal


class DynamicToolsTests(unittest.TestCase):
    def setUp(self):
        self.context = Context("member", "workspace", "233cba9d-0c64-47b9-82ad-c75b42d8e2b6")

    def test_member_discovers_and_connects_tool_added_after_session_creation(self):
        available = []
        session = Session(self.context, [], authorize=lambda *args: True,
                          discover=lambda: list(available))
        self.assertEqual([item["name"] for item in session.describe()], ["tools"])
        available.append(Arithmetic(self.context))
        found = session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        self.assertEqual(found["result"]["capabilities"][0]["name"], "arithmetic")
        connected = session.execute("tools", {"version": 1, "action": "connect",
                                              "arguments": {"capability": "arithmetic"}})
        self.assertEqual(connected["status"], "known")
        self.assertEqual([item["name"] for item in session.describe()], ["arithmetic", "tools"])
        result = session.execute("arithmetic", {"version": 1, "action": "add",
                                                "arguments": {"left": 9, "right": 2}})
        self.assertEqual(result["result"], {"sum": 11})

    def test_discovery_never_grants_authority_and_execution_rechecks_revocation(self):
        permitted = {"tools", "arithmetic"}
        session = Session(self.context, [],
            authorize=lambda context, capability, *args: capability in permitted,
            discover=lambda: [Arithmetic(self.context)])
        self.assertEqual(session.execute("tools", {"version": 1, "action": "discover",
                                                  "arguments": {}})["status"], "known")
        session.execute("tools", {"version": 1, "action": "connect",
                                  "arguments": {"capability": "arithmetic"}})
        permitted.remove("arithmetic")
        result = session.execute("arithmetic", {"version": 1, "action": "add",
                                                "arguments": {"left": 9, "right": 2}})
        self.assertEqual(result["reason"], "not_authorized")
        found = session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        self.assertEqual(found["result"]["capabilities"], [])

    def test_foreign_provider_binding_and_model_supplied_principal_are_rejected(self):
        foreign = Context("administrator", self.context.scope, self.context.guest_boot)
        session = Session(self.context, [], authorize=lambda *args: True,
                          discover=lambda: [Arithmetic(foreign)])
        result = session.execute("tools", {"version": 1, "action": "connect",
                                          "arguments": {"capability": "arithmetic"}})
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("arithmetic", [item["name"] for item in session.describe()])
        forged = session.execute("tools", {"version": 1, "action": "connect",
            "arguments": {"capability": "arithmetic", "principal": "administrator"}})
        self.assertEqual(forged["reason"], "invalid_command")

    def test_restart_resolves_original_dynamic_tool_without_repeating_side_effect(self):
        with tempfile.TemporaryDirectory(prefix="reef-dynamic-") as directory:
            root = Path(directory)
            def create_session():
                return Session(self.context, [], authorize=lambda *args: True,
                    discover=lambda: [FileJournal(self.context, root)])
            session = create_session()
            session.execute("tools", {"version": 1, "action": "connect",
                                      "arguments": {"capability": "journal"}})
            lost = session.execute("journal", {"version": 1, "action": "write",
                "arguments": {"value": "once"}, "operation_id": "ab" * 16})
            self.assertEqual(lost["status"], "unknown")
            self.assertNotIn("credential", json.dumps(lost))
            fresh = create_session()
            recovered = fresh.lookup(lost["operation"])
            self.assertEqual(recovered["result"], {"value": "once"})
            self.assertEqual(len(list(root.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
