"""Standalone Core output cleanup preserves event identities and recovery evidence."""

from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.core import test_runtime as fixtures
from reef.core._impl.ordinary_memory import OrdinaryMemoryContext


# Exercise pre-upgrade journal reclamation, including rollback after a
# failed cross-store update. Current activities use test_terminal_content.
@patch.object(OrdinaryMemoryContext, "clear_terminal_content", False)
class LegacyOutputCleanupTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def complete(self, member, objective, answer):
        self.steps.append(self.final(answer))
        request = {"operation_id": uuid4().hex, "objective": objective, "wait_seconds": 10}
        result = self.core.brain(member, "run", **request)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        return request, result["result"]

    def events(self, member, cursor=0):
        page = self.core.brain(member, "events", cursor=cursor)
        self.assertEqual(page["status"], "known", page)
        result = page["result"]
        self.assertFalse(result["has_more"])
        self.assertTrue(result["events"])
        self.assertEqual(result["next_cursor"], result["events"][-1]["cursor"])
        return result["events"]

    def test_later_completion_reclaims_only_older_output_for_the_same_member(self):
        first, second = self.member("Fern"), self.member("Moss")
        answer = "Earlier answer " + "x" * 1100
        request, receipt = self.complete(first, "Describe the garden.", answer)
        original = self.events(first)
        self.assertEqual("".join(item["text"] for item in original), answer)
        self.complete(second, "Describe the sky.", "Another member's answer.")
        other = self.events(second)
        self.assertEqual(self.events(first), original)

        self.complete(first, "Continue the description.", "Latest garden answer.")
        self.core = self.reopen()
        latest = self.events(first, original[-1]["cursor"])
        self.assertEqual("".join(item["text"] for item in latest), "Latest garden answer.")
        self.assertEqual(self.events(second), other)
        after = self.events(first)
        self.assertEqual(after[len(original):], latest)
        for before, reclaimed in zip(original, after):
            self.assertEqual(reclaimed["cursor"], before["cursor"])
            self.assertEqual(reclaimed["kind"], before["kind"])
            self.assertEqual(reclaimed["item_id"], before["item_id"])
            self.assertIs(reclaimed.get("output_reclaimed"), True)
            self.assertNotIn("text", reclaimed)

        lookup = self.core.brain(first, "lookup", operation_id=request["operation_id"])
        replay = self.core.brain(first, "run", **request)
        self.assertEqual(lookup["result"], receipt)
        self.assertEqual(replay["result"], receipt)
        self.assertEqual(len(self.model_requests), 3)
        self.assertEqual(self.events(first), after)
        self.complete(first, "Recall the previous replies.", "I remember both.")
        context = json.dumps(self.model_requests[-1]["input_items"])
        self.assertIn(answer, context)
        self.assertIn("Latest garden answer.", context)

    def test_completed_turn_with_unconfirmed_guest_write_keeps_its_output(self):
        member = self.member()
        guest = self.services[member]
        handle = guest.handle
        writes = []

        def lose_acknowledgement(request):
            reply = handle(request)
            if request.get("command", {}).get("action") == "write":
                writes.append(request["command"]["operation_id"])
                raise TimeoutError("Lost reply after guest write")
            return reply

        guest.handle = lose_acknowledgement
        self.steps.extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "proof.txt", "content": "once"}, "write")))
        self.complete(member, "Save the file.", "The write is unconfirmed.")
        self.assertEqual((guest.workspace / "proof.txt").read_text(), "once")
        self.assertIn("guest_operation_unconfirmed_do_not_retry", json.dumps(self.model_requests[-1]["input_items"]))
        original = self.events(member)
        self.assertEqual(original[0]["text"], "The write is unconfirmed.")
        self.core = self.reopen()
        self.complete(member, "Start a separate task.", "Separate answer.")
        self.assertEqual(self.events(member)[:len(original)], original)
        self.assertEqual(len(writes), 1)

    def select_context(self, member):
        # A member-chosen memory replaces the active empty-memory working
        # context. Merely opening a conversation no longer drops that context.
        result = self.core.workspace(member, discover=False).execute("memories", {
            "version": 1, "action": "commit", "operation_id": uuid4().hex, "arguments": {
                "expected_head": 0, "record": {"record_id": uuid4().hex, "kind": "experience",
                    "body": "Work from my chosen record."}, "adopt": True, "initial": "required"}})
        self.assertEqual(result["status"], "known", result)

    def test_independent_output_is_released_without_altering_guest_files_or_chat_custody(self):
        member = self.member()
        self.assertEqual(self.core.open_private(member, uuid4().hex)["status"], "known")
        self.steps.extend((self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "keep.txt", "content": "Guest product"}, "write")))
        original, receipt = self.complete(member, "Write a guest file.", "Transient independent result.")
        self.select_context(member)
        self.complete(member, "Start fresh.", "Independent successor.")
        inputs = str(self.model_requests[-1]["input_items"])
        self.assertNotIn("Transient independent result.", inputs)
        self.assertIn("Work from my chosen record.", inputs)
        self.assertTrue(self.events(member)[0]["output_reclaimed"])
        self.assertEqual((self.services[member].workspace / "keep.txt").read_text(), "Guest product")
        for name in ("harness/harness.sqlite", "brains/brains.sqlite"):
            self.assertNotIn(b"Transient independent result.", (self.root / name).read_bytes())
        self.assertEqual(self.core.maintain_conversations()["expired_turns"], 0)
        replay = self.core.brain(member, "run", **original)
        self.assertEqual(replay["result"], receipt)
        self.assertEqual(len(self.model_requests), 5)

    def test_cleanup_failure_rolls_back_both_stores_and_does_not_change_completion(self):
        member = self.member()
        self.core.open_private(member, uuid4().hex)
        self.complete(member, "First activity.", "Original temporary result.")
        self.select_context(member)
        with closing(sqlite3.connect(self.root / "brains" / "brains.sqlite")) as db:
            db.execute("""CREATE TRIGGER deny_output_reclamation BEFORE UPDATE ON events
                       BEGIN SELECT RAISE(ABORT, 'cleanup unavailable'); END""")
            with self.assertLogs("reef.core._impl.runtime", level="WARNING") as messages:
                self.complete(member, "Second activity.", "Still completed.")
            self.assertNotIn("Original temporary result.", str(messages.output))
            self.assertEqual(self.events(member)[0]["text"], "Original temporary result.")
            self.assertIn(b"Original temporary result.", (self.root / "harness" / "harness.sqlite").read_bytes())
            db.execute("DROP TRIGGER deny_output_reclamation")
        self.complete(member, "Third activity.", "Recovered.")
        self.assertTrue(self.events(member)[0]["output_reclaimed"])
        self.assertNotIn(b"Original temporary result.", (self.root / "harness" / "harness.sqlite").read_bytes())
        self.assertEqual(len(self.model_requests), 3)
