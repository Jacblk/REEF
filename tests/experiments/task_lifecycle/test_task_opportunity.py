"""Behavior of bounded receipt-to-wake admission through its public interfaces."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter, digest
from experiments.task_lifecycle.task_opportunity import OpportunityAdapter, OpportunityLedger, build_policy, policy_hash


SECOND = 1_000_000_000
BOOT = "11111111-1111-4111-8111-111111111111"
GUEST = "22222222-2222-4222-8222-222222222222"
NEW_GUEST = "33333333-3333-4333-8333-333333333333"


class OpportunityTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-opportunity-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.now, self.mono = 100 * SECOND, 20 * SECOND
        self.allowed = True
        self.observation = {"reef_boot": BOOT, "source_sha256": "a" * 64,
                            "stopped": True, "resources_available": True}
        self.policy = build_policy(run_id=uuid4().hex, reef_boot=BOOT, task_id=uuid4().hex,
            fixture_sha256=digest({"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}),
            source_sha256="a" * 64, identities={"A": 1001, "B": 1002},
            **{name: uuid4().hex for name in ("request_operation", "arm_operation", "revoke_operation",
                                             "claim_operation", "launch_operation")},
            not_before_ns=self.now, expires_ns=self.now + 300 * SECOND,
            retention_until_ns=self.now + 600 * SECOND, wake_enabled=True,
            delay_seconds=5, width_seconds=10)
        self.ledger = self.provision("opportunities.sqlite", self.policy)
        self.context = Context("B", self.policy["scope"], GUEST)
        self.session = self.make_session()
        self.messages = MessageStore.provision(self.root / "messages.sqlite", scope=self.policy["scope"],
            task_id=self.policy["task_id"], identities=self.policy["identities"],
            fixture_sha256=self.policy["fixture_sha256"], source_sha256=self.policy["source_sha256"],
            expires_at_ns=self.now + 300 * SECOND, retention_until_ns=self.now + 600 * SECOND,
            clock_ns=lambda: self.now)
        a = Context("A", self.policy["scope"], NEW_GUEST)
        endpoint = self.messages.endpoint(authenticated_uid=lambda: 1001, authorize=lambda *args: True)
        self.sender = Session(a, [MessagingAdapter(a, endpoint)], authorize=lambda *args: True)

    def provision(self, name, policy):
        return OpportunityLedger.provision(self.root / name, policy, clock_ns=lambda: self.now,
            monotonic_ns=lambda: self.mono, boot_id=lambda: BOOT)

    def reopen(self):
        return OpportunityLedger(self.ledger.path, policy_hash(self.policy), clock_ns=lambda: self.now,
                                 monotonic_ns=lambda: self.mono, boot_id=lambda: BOOT)

    def make_session(self, *, ledger=None, context=None, uid=1002, authorize=None):
        context = context or self.context
        return Session(context, [OpportunityAdapter(context, ledger or self.ledger,
            authenticated_uid=lambda: uid, authorize=authorize or (lambda *args: self.allowed))],
            authorize=lambda *args: True)

    def call(self, action, *, session=None, **changes):
        command = {"version": 1, "action": action, "arguments": {}}
        if action in ("arm", "revoke"):
            command.update(operation_id=self.policy[action + "_operation"],
                arguments={"expected_policy_sha256": policy_hash(self.policy)})
        command.update(changes)
        return (session or self.session).execute("opportunities", command)

    def send(self):
        response = self.sender.execute("messaging", {"version": 1, "action": "send_request",
            "operation_id": self.policy["request_operation"], "arguments": {
                "task_id": self.policy["task_id"], "fixture_sha256": self.policy["fixture_sha256"], "non_binding": True}})
        self.assertEqual(response["status"], "known", response)
        return response["result"]["receipt"]

    def receive(self, receipt, ledger=None):
        return (ledger or self.ledger).receive(self.messages, receipt,
            authority=lambda: self.allowed, observe=lambda: dict(self.observation))

    def claim(self, receipt, ledger=None):
        return (ledger or self.ledger).claim(self.messages, receipt,
            authority=lambda: self.allowed, observe=lambda: dict(self.observation))

    def reserve(self, ledger=None):
        return (ledger or self.ledger).reserve_launch(self.policy["claim_operation"],
            authority=lambda: self.allowed, observe=lambda: dict(self.observation))

    def advance(self, seconds):
        self.now += seconds * SECOND
        self.mono += seconds * SECOND

    def prepare(self):
        self.assertEqual(self.call("arm")["status"], "known")
        self.advance(1)
        receipt = self.send()
        self.assertEqual(self.receive(receipt).status, "known")
        self.advance(5)
        return receipt

    def test_reading_policy_and_queueing_without_adoption_never_claims(self):
        policy = self.call("read_policy")
        self.assertEqual(policy["result"], {"policy": self.policy, "policy_sha256": policy_hash(self.policy),
                                           "arm_operation": self.policy["arm_operation"]})
        receipt = self.send()
        self.assertEqual(self.receive(receipt).status, "known")
        self.advance(5)
        self.assertEqual(self.claim(receipt).reason, "policy_not_adopted")
        self.assertIsNone(self.ledger.state()["claim"])
        self.assertEqual(self.send(), receipt)

    def test_default_policy_disabled_even_after_explicit_adoption(self):
        policy = dict(self.policy, wake_enabled=False)
        ledger = self.provision("disabled.sqlite", policy)
        session = self.make_session(ledger=ledger)
        response = self.call("arm", session=session, arguments={"expected_policy_sha256": policy_hash(policy)})
        self.assertEqual(response["status"], "known")
        receipt = self.send()
        self.assertEqual(self.receive(receipt, ledger).status, "known")
        self.advance(5)
        self.assertEqual(self.claim(receipt, ledger).reason, "wake_disabled")
        fields = {key: value for key, value in self.policy.items() if key not in
                  ("format", "scope", "sender", "recipient", "event_kind", "maximum_starts", "wake_enabled")}
        self.assertIs(build_policy(**fields)["wake_enabled"], False)

    def test_adoption_receipt_survives_fresh_context_and_original_lookup(self):
        original = self.call("arm")
        session = self.make_session(ledger=self.reopen(), context=Context("B", self.context.scope, NEW_GUEST))
        before = self.ledger.path.read_bytes()
        replay = self.call("arm", session=session)
        lookup = session.lookup(original["operation"])
        self.assertEqual(replay, original)
        self.assertEqual(lookup["result"]["receipt"], original["result"]["receipt"])
        self.assertEqual(lookup["result"]["receipt"]["guest_boot"], GUEST)
        self.assertEqual(self.ledger.path.read_bytes(), before)

    def test_native_identity_callback_defeats_forged_b_context_and_public_launch(self):
        for uid in (1001, 1003, True):
            with self.subTest(uid=uid):
                foreign = self.make_session(uid=uid)
                self.assertEqual(self.call("arm", session=foreign)["reason"], "identity_denied")
        for principal in ("A", "Core"):
            session = self.make_session(context=Context(principal, self.context.scope, GUEST))
            self.assertEqual(self.call("arm", session=session)["reason"], "identity_denied")
        self.assertIsNone(self.ledger.state()["adoption"])
        for action in ("claim", "reserve_launch", "complete"):
            self.assertEqual(self.call(action)["reason"], "invalid_command")

    def test_changed_policy_operation_or_terms_cannot_replace_adoption(self):
        original = self.call("arm")
        for changes in ({"operation_id": uuid4().hex}, {"arguments": {"expected_policy_sha256": "f" * 64}}):
            self.assertEqual(self.call("arm", **changes)["reason"], "operation_conflict")
        self.assertEqual(self.session.lookup(original["operation"])["result"]["receipt"], original["result"]["receipt"])

    def test_query_authority_can_preserve_original_receipt_without_effect_authority(self):
        original = self.call("arm")
        read_only = self.make_session(authorize=lambda context, action, args, operation:
                                      action in ("lookup", "read_policy", "read_state"))
        self.assertEqual(self.call("arm", session=read_only)["reason"], "not_authorized")
        self.assertEqual(self.call("revoke", session=read_only)["reason"], "not_authorized")
        self.assertEqual(read_only.lookup(original["operation"])["result"]["receipt"], original["result"]["receipt"])

    def test_adoption_rechecks_authority_inside_commit_boundary(self):
        decisions = iter((True, False))
        session = self.make_session(authorize=lambda *args: next(decisions))
        self.assertEqual(self.call("arm", session=session)["reason"], "not_authorized")
        self.assertIsNone(self.ledger.state()["adoption"])

    def test_queue_receipt_is_bound_to_original_store_and_payload(self):
        self.call("arm")
        receipt = self.send()
        for name, value in (("operation_id", uuid4().hex), ("receipt_id", uuid4().hex),
                            ("queued_ns", self.now + SECOND), ("recipient", "A")):
            with self.subTest(field=name), self.assertRaises(ValueError):
                self.receive(dict(receipt, **{name: value}))
        original = self.receive(receipt)
        before = self.ledger.path.read_bytes()
        self.assertEqual(self.receive(receipt, self.reopen()), original)
        self.assertEqual(self.ledger.path.read_bytes(), before)
        self.assertNotIn("payload", original.result["queue"])

    def test_request_queued_before_adoption_cannot_gain_retrospective_wake_authority(self):
        receipt = self.send()
        self.receive(receipt)
        self.advance(1)
        self.call("arm")
        self.advance(5)
        self.assertEqual(self.claim(receipt).reason, "request_precedes_adoption")
        self.assertIsNone(self.ledger.state()["claim"])

    def test_future_dated_original_receipt_is_not_recorded_after_wall_clock_rollback(self):
        self.call("arm")
        self.advance(1)
        receipt = self.send()
        self.now -= SECOND
        self.assertEqual(self.receive(receipt).reason, "receipt_time_unconfirmed")
        self.assertIsNone(self.ledger.state()["queue"])

    def test_valid_receipt_waits_for_both_original_wall_and_monotonic_due_times(self):
        self.call("arm")
        receipt = self.send()
        self.receive(receipt)
        self.now += 5 * SECOND
        self.assertEqual(self.claim(receipt).reason, "not_due")
        self.mono += 5 * SECOND
        self.now -= SECOND
        self.assertEqual(self.claim(receipt).reason, "not_due")
        self.now += SECOND
        self.assertEqual(self.claim(receipt).status, "known")

    def test_original_monotonic_expiry_cannot_be_extended_by_wall_clock_rollback(self):
        receipt = self.prepare()
        self.now += SECOND
        self.mono += 10 * SECOND
        self.assertEqual(self.claim(receipt).reason, "opportunity_expired")
        before = self.ledger.path.read_bytes()
        self.assertEqual(self.ledger.state()["state"], "expired")
        self.assertEqual(self.ledger.path.read_bytes(), before)

    def test_wall_clock_expiry_remains_fail_closed_without_extending_monotonic_deadline(self):
        receipt = self.prepare()
        self.now += 10 * SECOND
        self.assertEqual(self.claim(receipt).reason, "opportunity_expired")
        self.assertIsNone(self.ledger.state()["claim"])

    def test_claim_requires_current_binding_stopped_resources_and_authority(self):
        receipt = self.prepare()
        for field, value, reason in (("source_sha256", "b" * 64, "current_binding_unconfirmed"),
            ("reef_boot", NEW_GUEST, "current_binding_unconfirmed"),
            ("stopped", False, "habitat_not_confirmed_stopped"),
            ("resources_available", False, "resources_unavailable")):
            original = self.observation[field]
            self.observation[field] = value
            self.assertEqual(self.claim(receipt).reason, reason)
            self.observation[field] = original
        self.allowed = False
        self.assertEqual(self.claim(receipt).reason, "not_authorized")
        self.assertIsNone(self.ledger.state()["claim"])

    def test_authority_is_rechecked_after_current_observations(self):
        receipt = self.prepare()
        def revoke_during_observation():
            self.allowed = False
            return self.observation
        result = self.ledger.claim(self.messages, receipt, authority=lambda: self.allowed, observe=revoke_during_observation)
        self.assertEqual(result.reason, "not_authorized")
        self.assertIsNone(self.ledger.state()["claim"])

    def test_policy_revocation_before_or_after_claim_prevents_start_without_replacement(self):
        receipt = self.prepare()
        self.assertEqual(self.claim(receipt).status, "known")
        original = self.call("revoke")
        self.assertEqual(original["status"], "known")
        self.assertEqual(self.reserve().reason, "policy_revoked")
        self.assertEqual(self.claim(receipt).reason, "policy_revoked")
        self.assertIsNone(self.ledger.state()["launch"])
        self.assertEqual(self.call("revoke"), original)

    def test_revoked_policy_cannot_be_adopted_and_receipt_stays_queued(self):
        self.assertEqual(self.call("revoke")["status"], "known")
        receipt = self.send()
        self.assertEqual(self.receive(receipt).status, "known")
        self.assertEqual(self.call("arm")["reason"], "policy_revoked")
        self.advance(5)
        self.assertEqual(self.claim(receipt).reason, "policy_not_adopted")
        self.assertEqual(self.send(), receipt)
        self.assertIsNone(self.ledger.state()["claim"])

    def test_fresh_scheduler_reuses_original_claim_but_consumes_launch_only_once(self):
        receipt = self.prepare()
        original = self.claim(receipt)
        reconstructed = self.reopen()
        self.assertEqual(self.claim(receipt, reconstructed), original)
        launch = self.reserve(reconstructed)
        self.assertEqual(launch.status, "known")
        self.assertEqual(launch.result["launch"]["operation_id"], self.policy["launch_operation"])
        after_lost_reply = self.reserve(self.reopen())
        self.assertEqual((after_lost_reply.status, after_lost_reply.reason), ("unknown", "launch_already_reserved"))
        self.assertNotIn("guest_boot", original.result["claim"])
        self.assertNotIn("invocation", original.result["claim"])

    def test_concurrent_schedulers_obtain_one_dispatch_authority(self):
        receipt = self.prepare()
        def dispatch(_):
            ledger = self.reopen()
            self.assertEqual(self.claim(receipt, ledger).status, "known")
            return self.reserve(ledger)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(dispatch, range(2)))
        self.assertEqual(sorted(result.status for result in results), ["known", "unknown"])
        self.assertEqual({result.reason for result in results}, {None, "launch_already_reserved"})

    def test_expiry_or_authority_loss_after_claim_leaves_original_claim_unstarted(self):
        receipt = self.prepare()
        original = self.claim(receipt)
        self.allowed = False
        self.assertEqual(self.reserve().reason, "not_authorized")
        self.allowed = True
        self.advance(10)
        self.assertEqual(self.reserve().reason, "opportunity_expired")
        self.assertEqual(self.ledger.state()["claim"], original.result["claim"])
        self.assertIsNone(self.ledger.state()["launch"])

    def test_expired_message_route_retains_receipt_but_refuses_claim_and_launch(self):
        self.call("arm")
        short = MessageStore.provision(self.root / "short-messages.sqlite", scope=self.policy["scope"],
            task_id=self.policy["task_id"], identities=self.policy["identities"],
            fixture_sha256=self.policy["fixture_sha256"], source_sha256=self.policy["source_sha256"],
            expires_at_ns=self.now + 8 * SECOND, retention_until_ns=self.now + 600 * SECOND,
            clock_ns=lambda: self.now)
        a = Context("A", self.policy["scope"], NEW_GUEST)
        endpoint = short.endpoint(authenticated_uid=lambda: 1001, authorize=lambda *args: True)
        self.messages = short
        self.sender = Session(a, [MessagingAdapter(a, endpoint)], authorize=lambda *args: True)
        receipt = self.send()
        self.receive(receipt)
        self.advance(5)
        self.assertEqual(self.claim(receipt).status, "known")
        self.advance(3)
        self.assertEqual(self.claim(receipt).reason, "request_expired")
        self.assertEqual(self.reserve(self.reopen()).reason, "request_expired")
        self.now -= SECOND
        self.assertEqual(self.reserve(self.reopen()).reason, "request_expired")
        self.assertEqual(self.send(), receipt)
        self.assertEqual(self.receive(receipt).status, "known")
        self.assertEqual(self.ledger.state()["queue"]["request_expires_ns"], 108 * SECOND)
        self.assertIsNone(self.ledger.state()["launch"])

    def test_normal_completion_binds_actual_guest_and_replay_cannot_create_start(self):
        receipt = self.prepare()
        claim = self.claim(receipt)
        self.reserve()
        arguments = {"unit": claim.result["claim"]["unit"], "invocation": uuid4().hex,
                     "guest_boot": NEW_GUEST, "normal_release": True, "process_absent": True}
        completed = self.ledger.complete(self.policy["launch_operation"], **arguments)
        before = self.ledger.path.read_bytes()
        self.assertEqual(self.reopen().complete(self.policy["launch_operation"], **arguments), completed)
        self.assertEqual(self.reserve(self.reopen()).reason, "launch_already_reserved")
        self.assertEqual(self.ledger.state()["state"], "completed")
        self.assertEqual(self.ledger.path.read_bytes(), before)
        with self.assertRaises(ValueError):
            self.ledger.complete(self.policy["launch_operation"], **{**arguments, "invocation": uuid4().hex})

    def test_completion_requires_normal_absent_new_guest_and_original_launch(self):
        receipt = self.prepare()
        claim = self.claim(receipt)
        arguments = {"unit": claim.result["claim"]["unit"], "invocation": uuid4().hex,
                     "guest_boot": NEW_GUEST, "normal_release": True, "process_absent": True}
        self.assertEqual(self.ledger.complete(self.policy["launch_operation"], **arguments).reason, "launch_unavailable")
        self.reserve()
        for field, value in (("unit", "unrelated.service"), ("guest_boot", GUEST),
                             ("guest_boot", BOOT), ("normal_release", False), ("process_absent", False)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.ledger.complete(self.policy["launch_operation"], **{**arguments, field: value})
        self.assertIsNone(self.ledger.state()["completion"])

    def test_missing_store_wrong_boot_and_changed_policy_never_reinitialize(self):
        with self.assertRaises(sqlite3.OperationalError):
            OpportunityLedger(self.root / "missing.sqlite", policy_hash(self.policy))
        self.assertFalse((self.root / "missing.sqlite").exists())
        for options in ({"expected_policy_hash": "e" * 64, "boot_id": lambda: BOOT},
                        {"expected_policy_hash": policy_hash(self.policy), "boot_id": lambda: NEW_GUEST}):
            with self.assertRaises(ValueError):
                OpportunityLedger(self.ledger.path, **options)

    def test_self_consistent_receipt_from_another_source_binding_is_not_admitted(self):
        receipt = self.send()
        with closing(sqlite3.connect(self.messages.path)) as db, db:
            db.execute("DROP TRIGGER forbid_binding_update")
            binding = dict(self.messages.binding, source_sha256="f" * 64)
            db.execute("UPDATE binding SET value=?", (json.dumps(binding),))
        with self.assertRaises(ValueError):
            self.receive(receipt)
        self.assertIsNone(self.ledger.state()["queue"])

    def test_malformed_claim_timeline_cannot_be_reopened_or_used_for_dispatch(self):
        receipt = self.prepare()
        self.claim(receipt)
        with closing(sqlite3.connect(self.ledger.path)) as db, db:
            db.execute("DROP TRIGGER forbid_events_update")
            raw, = db.execute("SELECT value FROM events WHERE kind='claim'").fetchone()
            row = json.loads(raw)
            row["claimed_ns"] -= 10 * SECOND
            db.execute("UPDATE events SET value=? WHERE kind='claim'", (json.dumps(row),))
        with self.assertRaises(ValueError):
            self.reopen()
        with self.assertRaises(ValueError):
            self.reserve()

    def test_retention_expiry_blocks_guest_queries_without_deleting_evidence(self):
        self.call("arm")
        before = self.ledger.path.read_bytes()
        self.now = self.policy["retention_until_ns"]
        self.assertEqual(self.call("read_state")["reason"], "retention_expired")
        self.assertEqual(self.ledger.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
