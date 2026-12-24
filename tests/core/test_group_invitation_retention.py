"""Invitation work expires without granting lasting memory or repeating effects."""

from contextlib import closing
import json
import sqlite3
import time
import unittest
from uuid import uuid4

from reef.core._impl.chat import store
from tests.core import test_runtime as fixtures


class GroupInvitationRetentionTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def invite(self, member):
        group = self.core.create_group("Transient invitation payload", uuid4().hex)
        self.assertEqual(group["status"], "known", group)
        conversations = store(self.core)
        invited = conversations.manage_group(conversations.human_id, group["result"]["conversation_id"],
            "invite", uuid4().hex, member_id=member)
        self.assertEqual(invited["status"], "known", invited)
        return invited["result"]

    def document(self):
        path = self.root / "harness" / "harness.sqlite"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT turn_key,document FROM turns").fetchall()
            self.assertEqual(len(rows), 1)
            key, raw = rows[0]
            document = json.loads(raw)
            document["stored_receipts"] = [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM turn_audit WHERE turn_key=? AND section='receipts'", (key,))]
            return document

    def last_active(self):
        # Observe the original deadline before output settlement clears the
        # transient journal. No later cleanup pass should still have work.
        self.after_model = lambda request: setattr(self, "working", self.document())

    def run_invitations(self, member, final_step, *later_steps):
        self.last_active()
        self.steps.extend((self.choose("tools.connect", {"capability": "conversations"}, "connect-groups"),
            self.choose("conversations.invitations", {}, "read-invitations"), final_step, *later_steps))
        operation = uuid4().hex
        outcome = self.core.brain(member, "run", operation_id=operation,
            objective="Consider your current group invitations.", wait_seconds=10)
        self.after_model = lambda request: None
        return operation, outcome

    def test_formal_offer_expires_from_sending_turn_without_a_status_read(self):
        self.last_active()
        first, second = self.member(), self.member("Second")
        self.core.enable_conversations()
        receiver = self.core.workspace(second, discover=False)
        published = receiver.execute("collaboration", {"version": 1, "action": "publish",
            "arguments": {"decision": "publish"}, "operation_id": uuid4().hex})
        self.assertEqual(published["status"], "known", published)
        expiry = time.time_ns() + 3600 * 10**9
        args = {"member_id": second, "terms": "Confidential original task",
                "expires_at_ns": expiry, "evidence_until_ns": expiry, "withdrawal_seconds": 1800}
        self.steps.extend((self.choose("tools.connect", {"capability": "collaboration"}, "connect-offers"),
                           self.choose("collaboration.invite", args, "offer"), self.final("Offer sent")))
        result = self.core.brain(first, "run", operation_id=uuid4().hex, objective="Send an offer", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(self.working["transcript_expires"], expiry / 10**9)
        self.assertTrue(self.document()["content_cleared"])
        self.assertNotIn(args["terms"], json.dumps(self.document()))
        store(self.core).clock = lambda: expiry
        self.assertEqual(self.core.maintain_conversations()["expired_turns"], 0)
        self.assertNotIn(args["terms"], json.dumps(self.document()))

    def test_completed_invitation_work_expires_but_original_operation_does_not_repeat(self):
        member = self.member()
        invitation = self.invite(member)
        operation, outcome = self.run_invitations(member,
            self.final("Derived invitation judgment that is not lasting memory."))
        self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
        before = self.working
        self.assertIn("Transient invitation payload", json.dumps(before["stored_receipts"]))
        self.assertIn("Transient invitation payload", json.dumps(self.model_requests[-1]["input_items"]))
        self.assertEqual(before.get("transcript_expires"), invitation["expires_ns"] / 1_000_000_000)
        self.assertTrue(any(token.startswith("invitation:") for token in before["transcript_sources"]))

        store(self.core).clock = lambda: invitation["expires_ns"]
        maintained = self.core.maintain_conversations()
        self.assertEqual(maintained["expired_turns"], 0, maintained)
        cleared = self.document()
        self.assertTrue(cleared["content_cleared"])
        self.assertEqual(cleared["stored_receipts"], [])
        for name in ("harness/harness.sqlite", "brains/brains.sqlite"):
            raw = (self.root / name).read_bytes()
            self.assertNotIn(b"Transient invitation payload", raw)
            self.assertNotIn(b"Derived invitation judgment", raw)
        repeated = self.core.brain(member, "run", operation_id=operation,
            objective="Consider your current group invitations.", wait_seconds=10)
        self.assertEqual(repeated["result"]["operation_state"], "completed", repeated)
        self.assertEqual(len(self.model_requests), 3)
        catalog = self.core.workspace(member, discover=False).execute("memories",
            {"version": 1, "action": "catalog", "arguments": {}})
        self.assertEqual(catalog["result"]["records"], [])

    def assert_decision_keeps_original_expiry(self, decision):
        member = self.member()
        invitation = self.invite(member)
        conversations = store(self.core)

        def decide(request):
            self.assertIn("Transient invitation payload", json.dumps(request["input_items"]))
            conversations.clock = lambda: invitation["created_ns"] + 3600 * 1_000_000_000
            return self.choose("conversations.invitation_respond", {
                "invitation_id": invitation["invitation_id"], "decision": decision}, "decide-invitation")(request)

        operation, outcome = self.run_invitations(member, decide,
            self.final("I processed the invitation without retaining its payload."))
        self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
        document = self.working
        self.assertTrue(self.document()["content_cleared"])
        self.assertFalse(document.get("transcript_expired", False))
        self.assertEqual(document["transcript_expires"], invitation["expires_ns"] / 1_000_000_000)
        observed = json.loads(next(item["output"] for item in self.model_requests[-1]["input_items"]
                                  if item.get("call_id") == "decide-invitation" and "output" in item))
        self.assertEqual(observed["result"]["state"], "accepted" if decision == "accept" else "declined")
        self.assertEqual(conversations.invitations(member)["result"]["invitations"], [])
        self.assertEqual(self.core.maintain_conversations()["expired_turns"], 0)

        conversations.clock = lambda: invitation["expires_ns"]
        self.assertEqual(self.core.maintain_conversations()["expired_turns"], 0)
        self.assertTrue(self.document()["content_cleared"])
        receipt = conversations.lookup(member, observed["operation"]["operation_id"])
        self.assertEqual(receipt["status"], "known", receipt)
        self.assertEqual(receipt["result"]["state"], observed["result"]["state"])
        replay = self.core.brain(member, "run", operation_id=operation,
            objective="Consider your current group invitations.", wait_seconds=10)
        self.assertEqual(replay["result"]["operation_state"], "completed", replay)
        self.assertEqual(len(self.model_requests), 4)

    def test_accepting_does_not_invalidate_the_turn_or_extend_its_invitation_deadline(self):
        self.assert_decision_keeps_original_expiry("accept")

    def test_independent_successor_cannot_recover_a_finished_invitation_transcript(self):
        member = self.member()
        invitation = self.invite(member)
        _, outcome = self.run_invitations(member, self.final("Retain until invitation expiry."))
        self.assertEqual(outcome["result"]["operation_state"], "completed")
        self.steps.append(self.final("New independent activity."))
        self.core.brain(member, "run", operation_id=uuid4().hex, objective="Consider something else.")
        events = self.core.brain(member, "events")["result"]["events"]
        self.assertEqual(len(events), 2)
        self.assertTrue(all(event["content_cleared"] and "text" not in event for event in events))
        self.assertNotIn("Retain until invitation expiry.", str(self.model_requests[-1]["input_items"]))
        store(self.core).clock = lambda: invitation["expires_ns"]
        self.assertEqual(self.core.maintain_conversations()["expired_turns"], 0)
        self.assertEqual(self.core.brain(member, "events")["result"]["events"], events)

    def test_declining_does_not_invalidate_the_turn_or_extend_its_invitation_deadline(self):
        self.assert_decision_keeps_original_expiry("decline")

    def test_expiry_at_final_model_guard_prevents_disclosing_the_invitation_again(self):
        member = self.member()
        invitation = self.invite(member)

        def expire_before_next_request(request):
            if len(self.model_requests) == 2:
                store(self.core).clock = lambda: invitation["expires_ns"]

        self.before_model = expire_before_next_request
        _, outcome = self.run_invitations(member, self.final("This request must not be sent."))
        self.assertEqual(outcome["result"]["operation_state"], "held", outcome)
        self.assertEqual(len(self.model_requests), 2)
        self.core.maintain_conversations()
        self.assertTrue(self.document()["transcript_expired"])
        self.assertNotIn(b"Transient invitation payload", (self.root / "harness" / "harness.sqlite").read_bytes())


if __name__ == "__main__":
    unittest.main()
