"""Deleting terminal resource evidence must preserve outstanding recovery work."""

import json
import sqlite3
import unittest
from contextlib import closing
from uuid import uuid4

from reef.core import CoreService
from reef.core._impl.resource_recovery import recovery_pending
from tests.core import test_restricted_recovery as recovery
from tests.core import test_runtime as fixtures


class ResourceRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    export = recovery.RestrictedRecoveryTests.export
    restored = recovery.RestrictedRecoveryTests.restored

    def pending(self, *operations):
        with self.core.execution_owner():
            return recovery_pending(self.core, operations)

    def test_disabled_optional_stores_stay_absent(self):
        self.assertFalse(self.pending(uuid4().hex))
        self.assertFalse((self.root / "conversations").exists())
        self.assertFalse((self.root / "service").exists())
        self.assertEqual(self.model_requests, [])

    def test_compacted_receipt_remains_attributed_in_restricted_recovery(self):
        original, member = uuid4().hex, self.member(start=False)
        ledger = self.core._resources
        admitted = ledger.admit_api_key(member, original, connection_id="local")
        self.assertEqual(admitted["status"], "known", admitted)
        ledger.attach_turn(original, original)
        ledger.finish(original, "ended", "cancelled")
        self.assertEqual(ledger.compact()["result"]["compacted"], 1)
        view = self.restored(policy=lambda *args: True)
        observed = view.lookup(member, original)["result"]
        self.assertFalse(observed["dispatch_enabled"])
        proof, = [item["evidence"] for item in observed["checkpoint_evidence"] if item["section"] == "core"]
        self.assertEqual(proof["member_id"], member)
        self.assertEqual(proof["state"], "ended")
        self.assertEqual(proof["reason"], "cancelled")
        self.assertEqual(proof["turn_id"], original)
        self.assertNotIn("account_ref", proof)
        self.assertEqual(view.lookup(uuid4().hex, original)["status"], "unknown")

    def test_claimed_attempt_is_protected_until_terminal(self):
        member = self.member(start=False)
        store = self.core._autonomy
        store.configure(member, {"wake_on": [], "not_before_ns": 0, "wake_at_ns": 1}, 0, uuid4().hex)
        original = store.candidates()["result"]["candidates"][0]["operation_id"]
        self.assertTrue(store.claim(member, original)["result"]["claimed"])
        self.assertTrue(self.pending(uuid4().hex, original))
        self.assertFalse(self.pending(uuid4().hex))
        store.reconcile(member, original, "unknown")
        self.assertTrue(self.pending(original))
        store.reconcile(member, original, "ended")
        self.assertFalse(self.pending(original))

    def test_unknown_wake_protects_wake_id_without_recovering_it(self):
        member, send = self.member(start=False), uuid4().hex
        chat = self.core.open_private(member, uuid4().hex)["result"]["conversation_id"]
        store = self.core._conversations
        sent = store.send(store.human_id, chat, "Message", send)["result"]
        wake = sent["wake"]["operation_id"]
        before = store.path.read_bytes()
        self.assertTrue(self.pending(wake))
        self.assertFalse(self.pending(send))
        self.assertEqual(store.path.read_bytes(), before)
        store.recover_wakes()
        self.assertTrue(self.pending(wake))
        store.observe_activity(member, wake, "completed")
        self.assertFalse(self.pending(wake))

    def test_interrupted_service_actions_pin_only_their_original_activity(self):
        with CoreService(self.core):
            pass
        path = self.root / "service" / "receipts.sqlite3"
        member, original = uuid4().hex, uuid4().hex
        with closing(sqlite3.connect(path)) as db:
            for action, state in (("run", "accepted"), ("resume", "running"),
                                  ("interrupt", "unknown"), ("activity_stop", "unknown")):
                with self.subTest(action=action):
                    command = original if action == "run" else uuid4().hex
                    outcome = {} if action == "run" else {"target_operation_id": original}
                    with db:
                        db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                                   (command, "a" * 64, action, member, state, 1, 2, json.dumps(outcome)))
                    before = path.read_bytes()
                    self.assertTrue(self.pending(original))
                    self.assertFalse(self.pending(uuid4().hex))
                    self.assertEqual(path.read_bytes(), before)
                    with db:
                        db.execute("UPDATE receipts SET state='settled'")
                    # A phase label alone cannot convert a lost result to
                    # terminal evidence. Finish the exact original command.
                    self.assertTrue(self.pending(original))
                    self.assertFalse(self.pending(uuid4().hex))
                    with db:
                        terminal = dict(outcome, status="known", operation_state="ended")
                        db.execute("UPDATE receipts SET outcome=? WHERE operation_id=?",
                                   (json.dumps(terminal), command))
                    self.assertFalse(self.pending(original))

    def test_missing_busy_or_damaged_enabled_store_cannot_authorize_purge(self):
        original = uuid4().hex
        path = self.core._autonomy.path
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.assertTrue(self.pending(original))
        self.assertFalse(self.pending(original))
        path.parent.rename(self.root / "missing-autonomy")
        self.assertTrue(self.pending(original))
        self.assertFalse(path.parent.exists())
        (self.root / "missing-autonomy").rename(path.parent)
        path.write_bytes(b"malformed")
        self.assertTrue(self.pending(original))
        self.assertEqual(path.read_bytes(), b"malformed")

    def test_unreadable_service_target_cannot_authorize_purge(self):
        with CoreService(self.core):
            pass
        path = self.root / "service" / "receipts.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            with db:
                db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                           (uuid4().hex, "b" * 64, "resume", uuid4().hex, "unknown", 1, 2, "{}"))
            for value in ("{}", "[]", "{"):
                with db:
                    db.execute("UPDATE receipts SET outcome=?", (value,))
                self.assertTrue(self.pending(uuid4().hex))
