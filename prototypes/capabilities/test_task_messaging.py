"""Bounded request/result/acknowledgement behavior through the public Session."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from prototypes.capabilities import Context, Session
from prototypes.capabilities.task_messaging import MessageStore, MessagingAdapter


SCOPE = "1" * 32 + ":11111111-1111-4111-8111-111111111111"
BOOT = "22222222-2222-4222-8222-222222222222"
TASK = "2" * 32
FIXTURE = "3" * 64
REQUEST = "a" * 32
RESULT = "b" * 32
ACK = "c" * 32


class MessagingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reef-task-messaging-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "messages.sqlite"
        self.now = 1_000_000_000
        self.store = MessageStore.provision(
            self.path, scope=SCOPE, task_id=TASK, identities={"A": 1001, "B": 1002},
            fixture_sha256=FIXTURE, expires_at_ns=101_000_000_000,
            retention_until_ns=201_000_000_000, clock_ns=lambda: self.now)

    def session(self, principal, *, store=None, uid=None, authorize=None, **endpoint_options):
        context = Context(principal, SCOPE, BOOT)
        endpoint = (store or self.store).endpoint(
            authenticated_uid=lambda: uid if uid is not None else {"A": 1001, "B": 1002}[principal],
            authorize=authorize or (lambda *args: True), **endpoint_options)
        return Session(context, [MessagingAdapter(context, endpoint)], authorize=lambda *args: True)

    def send(self, session, action, operation, arguments):
        return session.execute("messaging", {"version": 1, "action": action,
            "operation_id": operation, "arguments": arguments})

    def request(self, session=None, operation=REQUEST, **changes):
        arguments = {"task_id": TASK, "fixture_sha256": FIXTURE, "non_binding": True}
        arguments.update(changes)
        return self.send(session or self.session("A"), "send_request", operation, arguments)

    def inbox(self, principal, kind, **options):
        return self.session(principal, **options).execute("messaging", {
            "version": 1, "action": "inbox", "arguments": {"kind": kind}})

    def result(self, session=None, operation=RESULT, **changes):
        result = {"operation": "sum", "value": 46}
        result_digest = hashlib.sha256(json.dumps(result, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        arguments = {"task_id": TASK, "fixture_sha256": FIXTURE,
                     "result_digest": result_digest, "result": result}
        arguments.update(changes)
        return self.send(session or self.session("B"), "send_result", operation, arguments)

    def acknowledge(self, session=None, operation=ACK, **changes):
        arguments = {"task_id": TASK, "result_operation": RESULT,
                     "result_digest": self.result()["result"]["receipt"]["payload"]["result_digest"],
                     "acknowledged": True}
        arguments.update(changes)
        return self.send(session or self.session("A"), "send_acknowledgement", operation, arguments)

    def test_request_is_received_once_and_recovered_with_original_sender_reference(self):
        delivered = self.request()
        self.assertEqual(delivered["status"], "known")
        receipt = delivered["result"]["receipt"]
        self.assertEqual(receipt["sender"], "A")
        self.assertEqual(receipt["recipient"], "B")
        self.assertEqual(receipt["payload"]["non_binding"], True)
        self.assertEqual(self.request()["result"], delivered["result"])
        reopened = MessageStore(self.path, SCOPE, clock_ns=lambda: self.now)
        self.assertEqual(self.session("A", store=reopened).lookup(delivered["operation"])["result"],
                         delivered["result"])
        items = self.inbox("B", "request", store=reopened)["result"]["items"]
        self.assertEqual(items, [receipt])
        self.assertEqual(self.inbox("B", "acknowledgement")["result"]["items"], [])

    def test_result_delivery_is_not_acknowledgement_and_exact_ack_survives_restart(self):
        self.request()
        delivered = self.result()
        self.assertEqual(delivered["status"], "known")
        self.assertEqual(self.inbox("A", "result")["result"]["items"],
                         [delivered["result"]["receipt"]])
        self.assertEqual(self.inbox("B", "acknowledgement")["result"]["items"], [])
        acknowledgement = self.acknowledge()
        self.assertEqual(acknowledgement["status"], "known")
        reopened = MessageStore(self.path, SCOPE, clock_ns=lambda: self.now)
        items = self.inbox("B", "acknowledgement", store=reopened)["result"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["sender"], "A")
        self.assertEqual(items[0]["payload"]["result_operation"], RESULT)
        self.assertEqual(items[0]["payload"]["result_digest"],
                         delivered["result"]["receipt"]["payload"]["result_digest"])

    def test_missing_result_or_conflicting_reference_cannot_manufacture_acknowledgement(self):
        missing = self.send(self.session("A"), "send_acknowledgement", ACK, {
            "task_id": TASK, "result_operation": RESULT, "result_digest": "4" * 64,
            "acknowledged": True})
        self.assertEqual(missing["status"], "rejected")
        self.assertEqual(missing["reason"], "result_unavailable")
        self.request()
        self.result()
        for changes in ({"result_operation": "d" * 32}, {"result_digest": "4" * 64}):
            with self.subTest(changes=changes):
                conflict = self.acknowledge(**changes)
                self.assertEqual(conflict["status"], "rejected")
                self.assertEqual(conflict["reason"], "result_reference_conflict")
                self.assertEqual(self.inbox("B", "acknowledgement")["result"]["items"], [])
        self.assertEqual(self.acknowledge()["status"], "known")

    def test_recipient_cannot_reuse_sender_operation_reference_or_read_sender_inbox(self):
        original = self.request()
        b_session = self.session("B")
        self.assertEqual(b_session.lookup(original["operation"])["reason"], "invalid_operation_reference")
        forged = {**original["operation"], "principal": "B"}
        self.assertEqual(b_session.lookup(forged)["reason"], "operation_not_found")
        self.assertEqual(self.inbox("A", "request")["reason"], "recipient_denied")
        self.assertEqual(self.request(b_session)["reason"], "sender_denied")

    def test_actual_endpoint_identity_defeats_a_forged_context(self):
        for uid in (1001, 1003, 0):
            with self.subTest(uid=uid):
                session = self.session("B", uid=uid)
                result = session.execute("messaging", {"version": 1, "action": "inbox",
                    "arguments": {"kind": "request"}})
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["reason"], "identity_denied")
        self.assertEqual(self.inbox("B", "request")["result"]["items"], [])

    def test_current_permission_is_rechecked_at_commit_and_lookup(self):
        permissions = iter((True, False))
        denied = self.request(self.session("A", authorize=lambda *args: next(permissions)))
        self.assertEqual(denied["reason"], "not_authorized")
        self.assertEqual(self.inbox("B", "request")["result"]["items"], [])
        original = self.request()
        revoked = self.session("A", authorize=lambda *args: False)
        self.assertEqual(revoked.lookup(original["operation"])["reason"], "not_authorized")
        self.assertEqual(self.session("A").lookup(original["operation"])["result"], original["result"])

    def test_changed_payload_under_original_operation_preserves_original_receipt(self):
        original = self.request()
        conflict = self.request(task_id="4" * 32)
        self.assertEqual(conflict["status"], "rejected")
        self.assertEqual(self.session("A").lookup(original["operation"])["result"], original["result"])
        result = self.result()
        changed = {"operation": "compare", "value": -1}
        changed_digest = hashlib.sha256(json.dumps(changed, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(self.result(result=changed, result_digest=changed_digest)["reason"], "operation_conflict")
        self.assertEqual(self.session("B").lookup(result["operation"])["result"], result["result"])

    def test_full_or_unavailable_inbox_preserves_the_queued_original(self):
        original = self.request()
        self.assertEqual(self.request(operation="d" * 32)["reason"], "inbox_full")
        self.assertEqual(self.request()["result"], original["result"])
        unavailable = self.inbox("B", "request", available=lambda: False)
        self.assertEqual(unavailable["status"], "unknown")
        self.assertEqual(unavailable["reason"], "inbox_unavailable")
        self.assertEqual(self.inbox("B", "request")["result"]["items"], [original["result"]["receipt"]])

    def test_lost_postcommit_reply_is_recovered_without_a_replacement_message(self):
        def lose_reply(receipt):
            raise TimeoutError("Reply withheld after durable queueing")

        uncertain = self.request(self.session("A", after_commit=lose_reply))
        self.assertEqual(uncertain["status"], "unknown")
        self.assertEqual(uncertain["operation"]["operation_id"], REQUEST)
        reopened = MessageStore(self.path, SCOPE, clock_ns=lambda: self.now)
        recovered = self.session("A", store=reopened).lookup(uncertain["operation"])
        self.assertEqual(recovered["status"], "known")
        self.assertEqual(self.inbox("B", "request", store=reopened)["result"]["items"],
                         [recovered["result"]["receipt"]])

    def test_closed_new_admission_preserves_original_retry_and_receipt_query(self):
        admission_open, admissions, deliveries = [True], [], []
        def admit(principal, action, arguments, operation):
            admissions.append((principal, action, arguments, operation))
            return admission_open[0]
        session = self.session("A", admit_new=admit, after_commit=deliveries.append)
        original = self.request(session)
        self.assertEqual(original["status"], "known")
        self.assertEqual(len(admissions), 1)
        admission_open[0] = False
        before = self.path.read_bytes()
        self.assertEqual(self.request(session), original)
        self.assertEqual(session.lookup(original["operation"]), original)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(admissions), 1)
        self.assertEqual(deliveries, [original["result"]["receipt"]])
        different = self.request(session, operation="d" * 32)
        self.assertEqual((different["status"], different["reason"]), ("rejected", "admission_denied"))
        self.assertEqual(len(admissions), 2)
        self.assertEqual(self.inbox("B", "request")["result"]["items"], [original["result"]["receipt"]])

    def test_read_authority_revocation_hides_existing_and_absent_receipts_equally(self):
        original = self.request()
        admissions = []
        revoked = self.session("A", authorize=lambda *args: False,
                               admit_new=lambda *args: admissions.append(args))
        absent = {**original["operation"], "operation_id": "d" * 32}
        before = self.path.read_bytes()
        for reference in (original["operation"], absent):
            result = revoked.lookup(reference)
            self.assertEqual((result["status"], result["reason"], result["result"]),
                             ("rejected", "not_authorized", None))
        self.assertEqual(self.request(revoked)["reason"], "not_authorized")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(admissions, [])

    def test_zero_admission_capacity_can_refuse_the_first_entry_without_delivery(self):
        deliveries = []
        session = self.session("A", admit_new=lambda *args: False, after_commit=deliveries.append)
        refused = self.request(session)
        self.assertEqual((refused["status"], refused["reason"]), ("rejected", "admission_denied"))
        self.assertEqual(self.inbox("B", "request")["result"]["items"], [])
        self.assertEqual(session.lookup(refused["operation"])["reason"], "operation_not_found")
        self.assertEqual(deliveries, [])

    def test_uncertain_new_admission_never_queues_or_reports_a_definite_refusal(self):
        def unavailable(*args):
            raise TimeoutError("Substituted admission service is unavailable")
        for callback in (unavailable, lambda *args: None, lambda *args: 1):
            with self.subTest(callback=callback):
                deliveries = []
                session = self.session("A", admit_new=callback, after_commit=deliveries.append)
                result = self.request(session)
                self.assertEqual((result["status"], result["reason"]), ("unknown", "admission_unconfirmed"))
                self.assertEqual(self.inbox("B", "request")["result"]["items"], [])
                self.assertEqual(deliveries, [])

    def test_original_conflict_is_checked_before_closed_admission(self):
        original = self.result()
        admissions = []
        sender = self.session("B", admit_new=lambda *args: admissions.append(args))
        changed = {"operation": "compare", "value": -1}
        changed_digest = hashlib.sha256(json.dumps(changed, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        refused = self.result(sender, result=changed, result_digest=changed_digest)
        self.assertEqual(refused["reason"], "operation_conflict")
        self.assertEqual(admissions, [])
        self.assertEqual(sender.lookup(original["operation"])["result"], original["result"])

    def test_expiry_does_not_delete_receipts_or_replenish_routes(self):
        original = self.request()
        self.now = 101_000_000_000
        self.assertEqual(self.result()["reason"], "route_expired")
        self.assertEqual(self.session("A").lookup(original["operation"])["status"], "known")
        self.now = 201_000_000_000
        self.assertEqual(self.session("A").lookup(original["operation"])["reason"], "retention_expired")
        self.assertTrue(self.path.exists())

    def test_extra_fields_unbounded_results_and_binding_changes_are_rejected(self):
        for changes in ({"principal": "A"}, {"non_binding": False}, {"non_binding": 1},
                        {"fixture_sha256": "4" * 64}, {"task_id": "arbitrary"}):
            with self.subTest(changes=changes):
                self.assertEqual(self.request(**changes)["status"], "rejected")
        for result in ({"operation": "shell", "value": 46},
                       {"operation": "sum", "value": True},
                       {"operation": "sum", "value": 2_000_001},
                       {"operation": "compare", "value": 46},
                       {"operation": "sum", "value": 46, "path": "private"}):
            with self.subTest(result=result):
                self.assertEqual(self.result(result=result)["reason"], "invalid_command")
        self.assertEqual(self.inbox("B", "request")["result"]["items"], [])
        self.assertEqual(self.inbox("A", "result")["result"]["items"], [])

    def test_missing_store_is_never_initialized_by_recovery(self):
        missing = self.path.with_name("missing.sqlite")
        with self.assertRaises(Exception):
            MessageStore(missing, SCOPE)
        self.assertFalse(missing.exists())
        with self.assertRaises(ValueError):
            MessageStore(self.path, "foreign-scope")

    def test_missing_or_corrupted_receipt_evidence_is_never_reported_as_known(self):
        original = self.request()
        # Fault injection represents evidence loss outside the capability interface.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER forbid_messages_update")
            db.execute("UPDATE messages SET receipt='{}'")
        self.assertEqual(self.session("A").lookup(original["operation"])["status"], "unknown")
        self.assertEqual(self.inbox("B", "request")["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
