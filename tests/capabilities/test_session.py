"""Contract checks through the public capability Session."""

import json
from pathlib import Path
import tempfile
import unittest

from reef.capabilities import Context, Session
from reef.capabilities.contracts import CommandSpec, Field, Outcome


class Arithmetic:
    """A third, in-process capability requiring no changes to the router."""

    name, version = "arithmetic", 1
    commands = {"add": CommandSpec("Add two bounded integers.", {
        "left": Field(int, minimum=-100, maximum=100),
        "right": Field(int, minimum=-100, maximum=100),
    }, result_fields={"sum": Field(int)})}

    def __init__(self, context):
        self.context = context

    def execute(self, action, arguments, operation_id):
        return Outcome("known", {"sum": arguments["left"] + arguments["right"]})

    def lookup(self, operation_id):
        return Outcome("unknown", reason="no_durable_operations")


class FileJournal:
    """A persistent test capability with a deliberately lost first reply."""

    name, version = "journal", 1
    commands = {"write": CommandSpec("Save one value.", {"value": Field(str, max_length=64)},
                                     mutating=True, effects=("private_write",))}

    def __init__(self, context, directory):
        self.context, self.directory = context, directory

    def execute(self, action, arguments, operation_id):
        with (self.directory / (operation_id + ".json")).open("x", encoding="utf-8") as stream:
            json.dump(arguments, stream)
        raise TimeoutError("Private transport credential must never appear in a response")

    def lookup(self, operation_id):
        path = self.directory / (operation_id + ".json")
        return Outcome("known", json.loads(path.read_text(encoding="utf-8"))) if path.exists() else Outcome("unknown")


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.context = Context("B", "test-scope", "233cba9d-0c64-47b9-82ad-c75b42d8e2b6")

    def test_empty_session_exposes_no_ambient_capabilities(self):
        context = Context("B", "test-scope", "233cba9d-0c64-47b9-82ad-c75b42d8e2b6")
        session = Session(context, [], authorize=lambda *args: False)
        self.assertEqual(session.describe(), [])
        self.assertEqual(session.execute("shell", {"version": 1, "action": "run", "arguments": {}})
                         ["status"], "rejected")

    def test_new_capability_is_discovered_and_invoked_without_router_changes(self):
        session = Session(self.context, [Arithmetic(self.context)], authorize=lambda *args: True)
        descriptors = session.describe()
        self.assertEqual(descriptors[0]["name"], "arithmetic")
        self.assertEqual(descriptors[0]["commands"]["add"]["input_schema"]["properties"]["left"]["type"], "integer")
        self.assertEqual(descriptors[0]["commands"]["add"]["output_schema"]["properties"]["sum"]["type"], "integer")
        result = session.execute("arithmetic", {"version": 1, "action": "add",
                                                "arguments": {"left": 8, "right": -3}})
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"], {"sum": 5})
        self.assertIsNone(result["operation"])

    def test_untyped_unknown_and_identity_fields_are_rejected(self):
        session = Session(self.context, [Arithmetic(self.context)], authorize=lambda *args: True)
        command = {"version": 1, "action": "add", "arguments": {"left": 8, "right": 2}}
        for change in ({"principal": "A"}, {"version": True}, {"version": 2},
                       {"operation_id": "aa" * 16}, {"arguments": {"left": True, "right": 2}},
                       {"arguments": {"left": 8, "right": 2, "path": "private"}}):
            with self.subTest(change=change):
                self.assertEqual(session.execute("arithmetic", {**command, **change})["status"], "rejected")

    def test_describe_omits_inapplicable_commands_without_changing_execute(self):
        class Gated(Arithmetic):
            def applicable(self, action):
                return action != "add"

        session = Session(self.context, [Gated(self.context)], authorize=lambda *args: True)
        self.assertEqual(session.describe()[0]["commands"], {})
        result = session.execute("arithmetic", {"version": 1, "action": "add",
                                                "arguments": {"left": 1, "right": 2}})
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"], {"sum": 3})

    def test_current_authority_is_rechecked_after_discovery(self):
        allowed = True
        def authorize(context, capability, action, arguments, operation_id):
            return allowed
        session = Session(self.context, [Arithmetic(self.context)], authorize=authorize)
        self.assertEqual(len(session.describe()), 1)
        allowed = False
        self.assertEqual(session.describe(), [])
        reply = session.execute("arithmetic", {"version": 1, "action": "add",
                                               "arguments": {"left": 1, "right": 2}})
        self.assertEqual(reply["reason"], "not_authorized")
        self.assertIsNone(reply["result"])

    def test_authorizer_cannot_rewrite_the_validated_request(self):
        def authorize(context, capability, action, arguments, operation_id):
            arguments["left"] = 99
            return True
        session = Session(self.context, [Arithmetic(self.context)], authorize=authorize)
        reply = session.execute("arithmetic", {"version": 1, "action": "add",
                                               "arguments": {"left": 1, "right": 2}})
        self.assertEqual(reply["result"], {"sum": 3})

    def test_lost_reply_is_unknown_and_fresh_session_queries_without_execution(self):
        with tempfile.TemporaryDirectory(prefix="reef-capability-") as directory:
            root = Path(directory)
            session = Session(self.context, [FileJournal(self.context, root)], authorize=lambda *args: True)
            reply = session.execute("journal", {"version": 1, "action": "write",
                "arguments": {"value": "original"}, "operation_id": "ab" * 16})
            self.assertEqual(reply["status"], "unknown")
            self.assertEqual(reply["reason"], "outcome_unavailable")
            self.assertNotIn("credential", json.dumps(reply))
            fresh = Session(self.context, [FileJournal(self.context, root)], authorize=lambda *args: True)
            recovered = fresh.lookup(reply["operation"])
            self.assertEqual(recovered["result"], {"value": "original"})
            self.assertEqual(len(list(root.iterdir())), 1)
            for change in ({"principal": "A"}, {"scope": "other"}, {"version": True},
                           {"version": 2}, {"capability": "arithmetic"}, {"operation_id": "../private"}):
                with self.subTest(change=change):
                    self.assertEqual(fresh.lookup({**reply["operation"], **change})["status"], "rejected")

    def test_large_valid_operation_references_survive_wire_roundtrip_and_session_reconstruction(self):
        context = Context(chr(0x1F331) * 128, chr(0x1F680) * 128, self.context.guest_boot)
        for version in (1, 10 ** 1200):
            with self.subTest(large_version=version != 1), tempfile.TemporaryDirectory(
                    prefix="reef-capability-reference-") as directory:
                root = Path(directory)
                adapter = FileJournal(context, root)
                adapter.version = version
                session = Session(context, [adapter], authorize=lambda *args: True)
                reply = session.execute("journal", {"version": version, "action": "write",
                    "arguments": {"value": "original"}, "operation_id": "ab" * 16})
                self.assertEqual(reply["status"], "unknown")
                wire = json.dumps(reply["operation"], ensure_ascii=False, separators=(",", ":"))
                self.assertGreater(len(wire.encode("utf-8")), 1024 if version == 1 else 2048)
                reopened = FileJournal(context, root)
                reopened.version = version
                fresh = Session(context, [reopened], authorize=lambda *args: True)
                recovered = fresh.lookup(json.loads(wire))
                self.assertEqual(recovered["status"], "known")
                self.assertEqual(recovered["result"], {"value": "original"})

    def test_malformed_and_oversized_frames_never_reach_the_capability(self):
        session = Session(self.context, [Arithmetic(self.context)], authorize=lambda *args: True)
        recursive = {}; recursive["self"] = recursive
        for arguments in ({"left": float("nan"), "right": 2}, {1: 1}, recursive,
                          {"left": "x" * 20000, "right": 2}, {"left": [1], "right": 2}):
            with self.subTest(kind=type(arguments)):
                reply = session.execute("arithmetic", {"version": 1, "action": "add", "arguments": arguments})
                self.assertEqual(reply["status"], "rejected")

    def test_duplicate_or_differently_bound_adapters_are_rejected(self):
        with self.assertRaises(ValueError):
            Session(self.context, [Arithmetic(self.context), Arithmetic(self.context)], authorize=lambda *args: True)
        foreign = Context("A", self.context.scope, self.context.guest_boot)
        with self.assertRaises(ValueError):
            Session(self.context, [Arithmetic(foreign)], authorize=lambda *args: True)

    def test_lookup_only_authority_keeps_the_capability_discoverable(self):
        session = Session(self.context, [Arithmetic(self.context)],
                          authorize=lambda context, capability, action, *args: action == "lookup")
        described = session.describe()
        self.assertEqual(len(described), 1)
        self.assertEqual(described[0]["commands"], {})
        self.assertTrue(described[0]["lookup_allowed"])

    def test_grants_can_bind_the_exact_operation_id(self):
        operation = "ab" * 16
        def authorize(context, capability, action, arguments, operation_id):
            return operation_id == operation
        with tempfile.TemporaryDirectory(prefix="reef-capability-grant-") as directory:
            root = Path(directory)
            session = Session(self.context, [FileJournal(self.context, root)], authorize=authorize)
            command = {"version": 1, "action": "write", "operation_id": operation,
                       "arguments": {"value": "only this operation"}}
            approved = session.execute("journal", command)
            self.assertEqual(approved["status"], "unknown")
            self.assertEqual(session.lookup(approved["operation"])["status"], "known")
            denied = session.execute("journal", {**command, "operation_id": "cd" * 16})
            self.assertEqual(denied["reason"], "not_authorized")
            self.assertEqual(len(list(root.iterdir())), 1)

    def test_invalid_adapter_results_are_unknown_instead_of_normal_results(self):
        class InvalidResult(Arithmetic):
            def execute(self, action, arguments, operation_id):
                return Outcome("known", {"sum": "not an integer"})

        session = Session(self.context, [InvalidResult(self.context)], authorize=lambda *args: True)
        observed = session.execute("arithmetic", {"version": 1, "action": "add",
                                                 "arguments": {"left": 1, "right": 2}})
        self.assertEqual(observed["status"], "unknown")
        self.assertIsNone(observed["result"])

    def test_known_observation_requires_explicit_original_operation_completion_evidence(self):
        class Activity:
            name, version = "activity", 1
            commands = {"start": CommandSpec("Start one activity.", {}, mutating=True)}

            def __init__(self, context):
                self.context = context
                self.state = "running"

            def execute(self, action, arguments, operation_id):
                return Outcome("known", {"state": self.state})

            def lookup(self, operation_id):
                return Outcome("known", {"state": self.state})

        adapter = Activity(self.context)
        session = Session(self.context, [adapter], authorize=lambda *args: True)
        result = session.execute("activity", {"version": 1, "action": "start",
            "arguments": {}, "operation_id": "ab" * 16})
        self.assertEqual(result["status"], "known")
        self.assertFalse(session.operation_complete(result["operation"], result))
        adapter.operation_complete = lambda operation_id, observation: observation["result"]["state"] == "finished"
        self.assertFalse(session.operation_complete(result["operation"], result))
        adapter.state = "finished"
        completed = session.lookup(result["operation"])
        self.assertTrue(session.operation_complete(completed["operation"], completed))
        self.assertFalse(session.operation_complete({**completed["operation"], "principal": "foreign"}, completed))
        self.assertFalse(session.operation_complete(completed["operation"], {**completed, "status": "unknown"}))
        adapter.operation_complete = lambda *args: 1
        self.assertFalse(session.operation_complete(completed["operation"], completed))


if __name__ == "__main__":
    unittest.main()
