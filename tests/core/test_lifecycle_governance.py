"""First-version lifecycle concurrency, retention, timeout, and governance rules."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import opt_in_member_stores
from reef.core import Core
from reef.core._impl.resources import CoreResources
from tests.habitats._image import raw_image


HUMAN = {"kind": "human"}
TERMINATION_REMINDER_WAIT_NS = 3600 * 1_000_000_000


class ConcurrentBackend:
    def __init__(self):
        self.order_entered = threading.Event()
        self.release_order = threading.Event()
        self.control_entered = threading.Event()
        self.release_control = threading.Event()
        self.control_barrier = None

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        if purpose == "order_work":
            self.order_entered.set()
            if not self.release_order.wait(5):
                raise TimeoutError("order fixture was not released")
            return {"status": "selected", "candidate_id": "order", "reason": "fixture"}
        if purpose == "member_control":
            if self.control_barrier is not None:
                self.control_barrier.wait(5)
            self.control_entered.set()
            if not self.release_control.wait(5):
                raise TimeoutError("control fixture was not released")
            return {"status": "selected", "candidate_id": "approve", "reason": "fixture"}
        return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "fixture"}


class LifecycleGovernanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-lifecycle-governance-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        image = raw_image(self.folder)
        self.principal = "named-human-operator"
        self.host_boot = str(uuid4())
        Core.provision(self.root, image=image, disk_mb=32, max_members=4, principal=self.principal)
        self.now = 1_700_000_000_000_000_000
        self.reminders = []

    def op(self):
        return uuid4().hex

    def core(self, *, root=None, decision_model=None, reminders=True):
        return Core(
            root or self.root,
            principal=self.principal,
            host_boot=self.host_boot,
            model_access_factory=lambda *args, **kwargs: object(),
            decision_model=decision_model,
            decision_clock=lambda: self.now,
            birth_reminder_sender=self.reminders.append if reminders else None,
        )

    def birth(self, core):
        request_id = self.op()
        queued = core.submit_birth_request(
            {"request_id": request_id, "intent": "create_member"}, actor=dict(HUMAN),
        )
        self.assertEqual(queued["status"], "known", queued)
        committed = core.approve_birth_request(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["status"], "known", committed)
        return committed["result"]["member_id"]

    def private_bytes(self, member_id):
        return (self.root / "members" / "private" / member_id / "private.sqlite").read_bytes()

    def _private_dir(self, path):
        path.mkdir(mode=0o700)

    def _private_file(self, path, data):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)

    def test_stage_a_reminder_clock_stop_timeout_and_indefinite_suspension(self):
        core = self.core()
        member_id = self.birth(core)
        preserved = self.private_bytes(member_id)
        stage_a = core.execute_decision(
            "termination_stage_a", self.op(), actor=dict(HUMAN),
            member_id=member_id, intent="terminate",
        )
        self.assertEqual(stage_a["result"]["stage"], "stage_a", stage_a)

        self.now += TERMINATION_REMINDER_WAIT_NS - 1
        early = core.evaluate_termination_reminders()
        self.assertEqual(early["result"]["ready_member_ids"], [])
        self.now += 1
        ready = core.evaluate_termination_reminders()
        self.assertEqual(ready["result"]["ready_member_ids"], [member_id])
        self.assertEqual(ready["result"]["sent_member_ids"], [member_id])
        self.assertEqual(len(self.reminders), 1)
        self.assertEqual(self.reminders[0]["template_id"], "reef-termination-reminder-v1")
        self.assertEqual(self.reminders[0]["member_id"], member_id)
        self.assertNotIn("initial_note", self.reminders[0])
        self.assertNotIn("reviewer_note", self.reminders[0])
        first_sent = self.reminders[0]["sent_at_ns"]

        self.now = first_sent + 3 * 86400 * 1_000_000_000
        stopped = core.stop_termination_clock(
            member_id, self.op(), actor=dict(HUMAN), channel="in_reef",
            stage_a_id=stage_a["result"]["stage_a_id"],
        )
        self.assertEqual(stopped["result"]["committed"], False, stopped)
        self.assertEqual(core.decision_status(member_id)["result"]["termination"]["stage"], "stage_a")
        # The 24-hour wait starts at the stop and survives reopening Core.
        core = self.core()
        self.now += 24 * 3600 * 1_000_000_000 - 1
        self.assertEqual(core.evaluate_termination_reminders()["result"]["ready_member_ids"], [])
        self.assertEqual(len(self.reminders), 1)
        self.now += 1
        retriggered = core.evaluate_termination_reminders()
        self.assertEqual(retriggered["result"]["sent_member_ids"], [member_id])
        second_sent = self.reminders[-1]["sent_at_ns"]
        self.assertEqual(second_sent, self.now)

        self.now = second_sent + 7 * 86400 * 1_000_000_000 - 1
        self.assertEqual(core.evaluate_termination_reminders()["result"]["timed_out_member_ids"], [])
        self.now += 1
        timed_out = core.evaluate_termination_reminders()
        self.assertEqual(timed_out["result"]["timed_out_member_ids"], [member_id])
        status = core.decision_status(member_id)["result"]
        self.assertEqual(status["termination"]["stage"], "withdrawn")
        self.assertEqual(status["termination"]["withdrawal_reason"], "timeout")
        self.assertEqual(status["suspension"], {
            "kind": "b55_indefinite", "expires_at_ns": None,
            "reminder_sent_at_ns": second_sent, "withdrawn_at_ns": self.now,
        })
        self.assertTrue(status["admissions_closed"])
        self.assertEqual(
            core.execute("members", "read", {"member_id": member_id})["result"]["member"]["identity_state"],
            "registered",
        )
        self.assertEqual(self.private_bytes(member_id), preserved)
        self.assertNotEqual(status["termination"]["record"], {"data_decision": "sealed_indefinitely"})

        self.now += 365 * 86400 * 1_000_000_000
        self.assertTrue(core.decision_status(member_id)["result"]["admissions_closed"])
        self.assertIsNone(core.decision_status(member_id)["result"]["suspension"]["expires_at_ns"])

    def test_expired_stage_a_cannot_be_restarted_or_sealed_before_the_next_sweep(self):
        core = self.core()
        for action in ("email_reply", "in_reef", "termination_stage_b"):
            with self.subTest(action=action):
                member, stage_a = self.birth(core), self.op()
                core.execute_decision("termination_stage_a", stage_a, actor=HUMAN,
                                      member_id=member, intent="terminate")
                self.now += TERMINATION_REMINDER_WAIT_NS
                core.evaluate_termination_reminders()
                self.now += 7 * 86400 * 10**9 + 1
                if action == "termination_stage_b":
                    result = core.execute_decision(action, self.op(), actor=HUMAN, member_id=member,
                                                   intent="terminate", stage_a_id=stage_a)
                else:
                    result = core.stop_termination_clock(member, self.op(), actor=HUMAN,
                                                         channel=action, stage_a_id=stage_a)
                self.assertEqual(result["status"], "rejected")
                state = core.decision_status(member)["result"]
                self.assertEqual(state["termination"]["withdrawal_reason"], "timeout")
                self.assertIsNone(state["termination"]["record"])
                self.assertEqual(state["suspension"]["kind"], "b55_indefinite")
                self.assertEqual(core.evaluate_termination_reminders()["result"]["timed_out_member_ids"], [])

    def test_clock_stop_binds_actor_target_channel_and_rejected_receipts(self):
        core = self.core()
        member_id, other = self.birth(core), self.birth(core)
        rejected_id, stage_id, stop_id = self.op(), self.op(), self.op()
        rejected = core.stop_termination_clock(member_id, rejected_id, actor=dict(HUMAN), stage_a_id=stage_id)
        self.assertEqual(rejected["reason"], "termination_stage_a_required")
        core.execute_decision("termination_stage_a", stage_id, actor=dict(HUMAN),
                              member_id=member_id, intent="terminate")
        self.assertEqual(core.stop_termination_clock(
            member_id, stage_id, actor=dict(HUMAN), stage_a_id=stage_id,
        )["reason"], "operation_conflict")
        first = core.stop_termination_clock(member_id, stop_id, actor=dict(HUMAN), stage_a_id=stage_id)
        self.assertEqual(first["status"], "known", first)
        before = core.decision_status(member_id)
        self.now += 1000
        reopened = self.core()
        self.assertEqual(reopened.stop_termination_clock(
            member_id, rejected_id, actor=dict(HUMAN), stage_a_id=stage_id,
        ), rejected)
        for target, actor, channel, reference in (
            (other, dict(HUMAN), "in_reef", stage_id),
            (member_id, {"kind": "member", "member_id": member_id}, "in_reef", stage_id),
            (member_id, dict(HUMAN), "email_reply", stage_id),
            (member_id, dict(HUMAN), "in_reef", self.op()),
        ):
            with self.subTest(target=target, actor=actor, channel=channel, reference=reference):
                conflict = reopened.stop_termination_clock(target, stop_id, actor=actor,
                                                           channel=channel, stage_a_id=reference)
                self.assertEqual(conflict["reason"], "operation_conflict", conflict)
        self.assertEqual(reopened.stop_termination_clock(
            member_id, stop_id, actor=dict(HUMAN), stage_a_id=stage_id,
        ), first)
        self.assertEqual(reopened.decision_status(member_id), before)

    def test_failed_receipt_write_cannot_leave_stage_a_committed(self):
        core = self.core()
        member_id = self.birth(core)
        operation_id = self.op()
        with closing(sqlite3.connect(self.root / "decisions" / "lifecycle.sqlite3")) as db:
            db.execute("""CREATE TRIGGER fail_receipt BEFORE UPDATE OF response ON operations
                          BEGIN SELECT RAISE(ABORT, 'receipt unavailable'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "receipt unavailable"):
            core.execute_decision("termination_stage_a", operation_id, actor=dict(HUMAN),
                                  member_id=member_id, intent="terminate")
        reopened = self.core()
        self.assertIsNone(reopened.decision_status(member_id)["result"]["termination"])
        self.assertEqual(reopened.execute_decision(
            "termination_stage_a", operation_id, actor=dict(HUMAN), member_id=member_id, intent="terminate",
        )["status"], "unknown")

    def test_concurrent_retry_across_core_instances_replays_one_order(self):
        backend = ConcurrentBackend()
        original = self.core(decision_model=backend)
        other_backend = ConcurrentBackend()
        other_backend.release_order.set()
        retry = self.core(decision_model=other_backend)
        member_id = self.birth(original)
        operation_id = self.op()
        started = threading.Event()

        def order(core):
            started.set()
            return core.execute_decision("order_work", operation_id, actor=dict(HUMAN),
                                         member_id=member_id, reason="original order")

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(order, original)
            try:
                self.assertTrue(backend.order_entered.wait(3))
                started.clear()
                second = pool.submit(order, retry)
                self.assertTrue(started.wait(3))
                self.assertFalse(other_backend.order_entered.wait(0.1))
            finally:
                backend.release_order.set()
            receipt = first.result(timeout=5)
            self.assertEqual(receipt["result"]["state"], "executed", receipt)
            self.assertEqual(second.result(timeout=5), receipt)
        self.assertFalse(other_backend.order_entered.is_set())
        self.assertEqual(self.core().decision_status(member_id)["result"]["work_orders"], [operation_id])

    def test_in_flight_operation_id_cannot_be_reused_by_a_priority_stop(self):
        backend = ConcurrentBackend()
        core = self.core(decision_model=backend)
        worker, other = self.birth(core), self.birth(core)
        operation_id = self.op()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(core.execute_decision, "order_work", operation_id,
                                  actor=dict(HUMAN), member_id=worker, reason="original order")
            try:
                self.assertTrue(backend.order_entered.wait(3))
                conflict = core.execute_decision(
                    "emergency_stop", operation_id, actor=dict(HUMAN), member_id=other,
                    reason="different intent", scope="member_execution", expires_at_ns=self.now + 1000,
                )
                self.assertEqual(conflict["reason"], "operation_conflict", conflict)
            finally:
                backend.release_order.set()
            ordered = pending.result(timeout=5)
        self.assertEqual(ordered["result"]["state"], "executed", ordered)
        self.assertEqual(core.decision_status(worker)["result"]["work_orders"], [operation_id])
        self.assertEqual(core.decision_status(other)["result"]["controls"], [])

    def test_priority_preempts_model_wait_and_preserves_independent_stop_audits(self):
        backend = ConcurrentBackend()
        core = self.core(decision_model=backend)
        member_id = self.birth(core)
        requester = self.birth(core)
        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(core.execute_decision(
            "order_work", self.op(), actor=dict(HUMAN), member_id=member_id, reason="routine work",
        )))
        worker.start()
        self.assertTrue(backend.order_entered.wait(2))

        human = core.execute_decision(
            "emergency_stop", self.op(), actor=dict(HUMAN), member_id=member_id,
            reason="named human containment", scope="member_execution",
            expires_at_ns=self.now + 1000,
        )
        self.assertEqual(human["result"]["state"], "executed", human)
        automatic = core.execute_decision(
            "isolate", self.op(), actor={"kind": "core", "situation": "host_collapse_resource_use"},
            member_id=member_id, reason="host protection", scope="host",
            expires_at_ns=self.now + 2000,
        )
        self.assertEqual(automatic["result"]["state"], "executed", automatic)
        controls = core.decision_status(member_id)["result"]["controls"]
        self.assertEqual(len(controls), 2)
        self.assertEqual({item["reason"] for item in controls},
                         {"named human containment", "host protection"})
        self.assertEqual(controls[-1]["effective_scope"], "isolate:host")
        self.assertTrue(worker.is_alive())
        backend.release_order.set()
        worker.join(6)
        self.assertFalse(worker.is_alive())
        backend.release_control.set()
        member_override = core.execute_decision(
            "isolate", self.op(), actor={"kind": "member", "member_id": requester},
            member_id=member_id, reason="member cannot override host containment",
            scope="member_execution", expires_at_ns=self.now + 9000,
        )
        self.assertEqual(member_override["result"]["state"], "already_satisfied", member_override)
        self.assertFalse(member_override["result"]["effective"])
        self.assertNotEqual(core.decision_status(member_id)["result"]["termination"], {"stage": "sealed"})

    def test_workspace_containment_binds_requester_and_reopens_only_its_own_receipt(self):
        backend = ConcurrentBackend()
        backend.release_control.set()
        core = self.core(decision_model=backend)
        requester, target = self.birth(core), self.birth(core)
        session = core.workspace(requester)
        tools = session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        self.assertIn("containment", [cap["name"] for cap in tools["result"]["capabilities"]])
        session.execute("tools", {"version": 1, "action": "connect", "arguments": {"capability": "containment"}})
        op = self.op()
        args = {"control": "isolate", "member_id": target, "reason": "peer requested isolation",
                "scope": "member_execution", "expires_at_ns": self.now + 1000}
        call = {"version": 1, "action": "request", "operation_id": op, "arguments": args}
        for extra in ({"actor": dict(HUMAN)}, {"requester_member_id": target}, {"control": "termination_stage_a"}):
            invalid = session.execute("containment", {**call, "arguments": {**args, **extra}})
            self.assertEqual(invalid["reason"], "invalid_command")
        self.assertFalse(backend.control_entered.is_set())
        result = session.execute("containment", call)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["operation_id"], op)
        self.assertTrue(result["result"]["effective"])
        self.assertNotIn("activity_interrupt", result["result"])
        self.assertTrue(session.operation_complete(result["operation"], result))
        control, = core.decision_status(target)["result"]["controls"]
        self.assertEqual(control["requester_member_id"], requester)
        self.assertEqual(control["actor_kind"], "member")
        self.assertNotEqual(control["operation_id"], op)
        backend.control_entered.clear()
        self.now += 1001
        fresh = self.core(decision_model=backend).workspace(requester)
        self.assertEqual(fresh.lookup(result["operation"]), result)
        self.assertEqual(fresh.execute("containment", call), result)
        self.assertEqual(fresh.execute("containment", {**call, "arguments": {**args, "member_id": requester}})["reason"],
                         "operation_conflict")
        read = {"version": 1, "action": "receipt", "arguments": {"operation_id": op}}
        self.assertEqual(fresh.execute("containment", read)["result"], result["result"])
        self.assertEqual(core.workspace(target).execute("containment", read)["reason"], "operation_not_found")
        self.assertFalse(backend.control_entered.is_set())

    def test_workspace_self_request_requires_approval_and_revocation_stops_new_effects(self):
        core = self.core()
        member = self.birth(core)
        args = {"control": "suspend", "reason": "pause me", "scope": "member_execution",
                "expires_at_ns": self.now + 1000}
        call = {"version": 1, "action": "request", "operation_id": self.op(), "arguments": args}
        denied = core.workspace(member).execute("containment", call)
        self.assertEqual(denied["reason"], "decision_model_not_configured", denied)
        self.assertFalse(core.decision_status(member)["result"]["admissions_closed"])
        backend = ConcurrentBackend()
        backend.release_control.set()
        core = self.core(decision_model=backend)
        session = core.workspace(member)
        self.assertEqual(session.lookup(denied["operation"]), denied)
        stopped = session.execute("containment", {**call, "operation_id": self.op()})
        self.assertEqual(stopped["status"], "known", stopped)
        self.assertTrue(stopped["result"]["effective"])
        self.assertEqual(session.lookup(stopped["operation"]), stopped)
        backend.control_entered.clear()
        blocked = session.execute("containment", {**call, "operation_id": self.op()})
        self.assertEqual(blocked["status"], "rejected", blocked)
        self.assertFalse(backend.control_entered.is_set())

    def test_mutual_stop_has_no_cross_lock_and_preserves_honest_invalidation(self):
        backend = ConcurrentBackend()
        backend.control_barrier = threading.Barrier(2)
        backend.release_control.set()
        core = self.core(decision_model=backend)
        first, second = self.birth(core), self.birth(core)
        results = {}

        def request(label, requester, target):
            results[label] = core.execute_decision(
                "suspend", self.op(), actor={"kind": "member", "member_id": requester},
                member_id=target, reason="mutual containment", scope="member_execution",
                expires_at_ns=self.now + 1000,
            )

        workers = [threading.Thread(target=request, args=("first", first, second)),
                   threading.Thread(target=request, args=("second", second, first))]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(6)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        states = {item["result"]["state"] for item in results.values()}
        self.assertLessEqual(states, {"executed", "blocked"})
        self.assertIn("executed", states)
        for result in results.values():
            if result["result"]["state"] == "blocked":
                self.assertEqual(result["reason"], "requester_invalidated")
        self.assertTrue(any(core.decision_status(member)["result"]["admissions_closed"]
                            for member in (first, second)))

    def test_approved_request_continues_after_requester_invalidation(self):
        backend = ConcurrentBackend()
        backend.release_control.set()
        core = self.core(decision_model=backend)
        requester, target = self.birth(core), self.birth(core)
        approved = threading.Event()

        def invalidate_after_approval():
            database = self.root / "decisions" / "lifecycle.sqlite3"
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    with closing(sqlite3.connect(database)) as db:
                        row = db.execute("SELECT 1 FROM control_approvals LIMIT 1").fetchone()
                except sqlite3.OperationalError:
                    row = None
                if row is not None:
                    approved.set()
                    core.execute_decision(
                        "suspend", self.op(), actor=dict(HUMAN), member_id=requester,
                        reason="invalidate approved requester", scope="member_execution",
                        expires_at_ns=self.now + 1000,
                    )
                    return
                time.sleep(0.001)
            self.fail("approval was not persisted")

        watcher = threading.Thread(target=invalidate_after_approval)
        watcher.start()
        result = core.execute_decision(
            "suspend", self.op(), actor={"kind": "member", "member_id": requester},
            member_id=target, reason="approved before invalidation", scope="member_execution",
            expires_at_ns=self.now + 1000,
        )
        watcher.join(6)
        self.assertFalse(watcher.is_alive())
        self.assertTrue(approved.is_set())
        self.assertEqual(result["result"]["state"], "executed", result)
        self.assertTrue(core.decision_status(target)["result"]["admissions_closed"])

    def test_unapproved_request_is_rejected_after_requester_invalidation(self):
        backend = ConcurrentBackend()
        core = self.core(decision_model=backend)
        requester, target = self.birth(core), self.birth(core)
        result = []
        worker = threading.Thread(target=lambda: result.append(core.execute_decision(
            "suspend", self.op(), actor={"kind": "member", "member_id": requester},
            member_id=target, reason="unapproved request", scope="member_execution",
            expires_at_ns=self.now + 1000,
        )))
        worker.start()
        self.assertTrue(backend.control_entered.wait(2))
        core.execute_decision(
            "suspend", self.op(), actor=dict(HUMAN), member_id=requester,
            reason="requester invalidated", scope="member_execution", expires_at_ns=self.now + 1000,
        )
        backend.release_control.set()
        worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result[0]["status"], "rejected", result[0])
        self.assertEqual(result[0]["reason"], "requester_invalidated")
        self.assertEqual(core.decision_status(target)["result"]["controls"], [])

    def test_repeated_member_stop_does_not_extend_original_expiry(self):
        backend = ConcurrentBackend()
        backend.release_control.set()
        core = self.core(decision_model=backend)
        first, second, target = self.birth(core), self.birth(core), self.birth(core)
        for requester, expiry in ((first, self.now + 100), (second, self.now + 10000)):
            result = core.execute_decision(
                "suspend", self.op(), actor={"kind": "member", "member_id": requester},
                member_id=target, reason="independent request", scope="member_execution",
                expires_at_ns=expiry,
            )
            self.assertEqual(result["status"], "known", result)
        controls = core.decision_status(target)["result"]["controls"]
        self.assertEqual(len(controls), 2)
        self.assertEqual(controls[1]["resolution"], "already_satisfied")
        self.assertFalse(controls[1]["effective"])
        self.now += 100
        self.assertFalse(core.decision_status(target)["result"]["admissions_closed"])

    def test_stricter_member_isolation_executes_over_existing_suspension(self):
        backend = ConcurrentBackend()
        backend.release_control.set()
        core = self.core(decision_model=backend)
        first, second, target = self.birth(core), self.birth(core), self.birth(core)
        for requester, action in ((first, "suspend"), (second, "isolate")):
            result = core.execute_decision(
                action, self.op(), actor={"kind": "member", "member_id": requester},
                member_id=target, reason="independent containment", scope="member_execution",
                expires_at_ns=self.now + 1000,
            )
            self.assertEqual(result["status"], "known", result)
        controls = core.decision_status(target)["result"]["controls"]
        self.assertEqual(controls[0]["resolution"], "executed")
        self.assertEqual(controls[1]["resolution"], "executed")
        self.assertEqual(controls[1]["effective_scope"], "isolate:member_execution")

    def test_stage_a_supersedes_routine_stop_and_stage_b_voids_waiting_work(self):
        backend = ConcurrentBackend()
        core = self.core(decision_model=backend)
        requester, target = self.birth(core), self.birth(core)
        first_stage_a_id = self.op()
        core.execute_decision(
            "termination_stage_a", first_stage_a_id, actor=dict(HUMAN), member_id=target, intent="terminate",
        )
        backend.release_control.set()
        covered = core.execute_decision(
            "suspend", self.op(), actor={"kind": "member", "member_id": requester},
            member_id=target, reason="covered by stage a", scope="member_execution",
            expires_at_ns=self.now + 10000,
        )
        self.assertEqual(covered["result"]["state"], "superseded", covered)
        self.assertFalse(core.decision_status(target)["result"]["controls"][-1]["effective"])
        core.execute_decision("withdraw_termination", self.op(), actor=dict(HUMAN),
                              member_id=target, stage_a_id=first_stage_a_id)

        outcome = []
        worker = threading.Thread(target=lambda: outcome.append(core.execute_decision(
            "order_work", self.op(), actor=dict(HUMAN), member_id=target, reason="waiting work",
        )))
        worker.start()
        self.assertTrue(backend.order_entered.wait(2))
        second_stage_a_id = self.op()
        core.execute_decision(
            "termination_stage_a", second_stage_a_id, actor=dict(HUMAN), member_id=target, intent="terminate",
        )
        sealed = core.execute_decision(
            "termination_stage_b", self.op(), actor=dict(HUMAN), member_id=target, intent="terminate",
            stage_a_id=second_stage_a_id,
        )
        self.assertEqual(sealed["result"]["state"], "executed", sealed)
        backend.release_order.set()
        worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcome[0]["status"], "rejected", outcome[0])
        self.assertEqual(outcome[0]["reason"], "termination_committed")
        self.assertEqual(core.decision_status(target)["result"]["work_orders"], [])

    def test_priority_stop_preempts_stage_b_and_retry_keeps_the_stale_receipt(self):
        entered, release = threading.Event(), threading.Event()

        class WaitingBackend:
            def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
                if purpose == "termination_recheck":
                    entered.set()
                    release.wait(5)
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "fixture"}

        core = self.core(decision_model=WaitingBackend())
        other = self.core()
        member_id = self.birth(core)
        args = dict(actor=dict(HUMAN), member_id=member_id, intent="terminate")
        stage_a_id = self.op()
        core.execute_decision("termination_stage_a", stage_a_id, **args)
        args["stage_a_id"] = stage_a_id
        stage_b_id = self.op()
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(core.execute_decision, "termination_stage_b", stage_b_id, **args)
            try:
                self.assertTrue(entered.wait(3))
                stop = pool.submit(other.execute_decision, "emergency_stop", self.op(),
                                   actor=dict(HUMAN), member_id=member_id, reason="priority stop",
                                   scope="member_execution", expires_at_ns=self.now + 100)
                self.assertEqual(stop.result(timeout=2)["status"], "known")
            finally:
                release.set()
            stale = pending.result(timeout=5)
        self.assertEqual(stale["reason"], "decision_snapshot_changed", stale)
        self.now += 101
        self.assertEqual(other.execute_decision("termination_stage_b", stage_b_id, **args), stale)
        self.assertEqual(core.decision_status(member_id)["result"]["termination"]["stage"], "stage_a")

    def test_stage_b_deterministic_fallback_rechecks_and_logs_fallback(self):
        core = self.core(decision_model=None)
        member_id = self.birth(core)
        stage_a_id = self.op()
        core.execute_decision(
            "termination_stage_a", stage_a_id, actor=dict(HUMAN), member_id=member_id, intent="terminate",
        )
        result = core.execute_decision(
            "termination_stage_b", self.op(), actor=dict(HUMAN), member_id=member_id, intent="terminate",
            stage_a_id=stage_a_id,
        )
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["state"], "executed")
        self.assertIs(result["result"]["fallback_used"], True)
        self.assertEqual(result["result"]["record"]["request"]["stage_a_id"], stage_a_id)
        self.assertEqual(result["result"]["recheck"], {
            "named_human": True, "stage_a_complete": True, "stage_a_match": True, "target_match": True,
            "not_withdrawn": True, "not_timed_out": True, "state_consistent": True,
        })

    def test_member_control_uses_real_snapshot_and_rejects_revision_drift(self):
        owner = self

        class DriftingBackend:
            def __init__(self):
                self.core = None
                self.target = None
                self.bindings = []

            def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
                self.bindings.append(snapshot_revision)
                if purpose == "member_control":
                    self.core.execute_decision(
                        "emergency_stop", owner.op(), actor=dict(HUMAN), member_id=self.target,
                        reason="newer containment", scope="member_execution",
                        expires_at_ns=owner.now + 5000,
                    )
                    return {"status": "selected", "candidate_id": "approve", "reason": "stale_approval"}
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "fixture"}

        backend = DriftingBackend()
        core = self.core(decision_model=backend)
        requester, target = self.birth(core), self.birth(core)
        backend.core, backend.target = core, target
        result = core.execute_decision(
            "suspend", self.op(), actor={"kind": "member", "member_id": requester},
            member_id=target, reason="stale member request", scope="member_execution",
            expires_at_ns=self.now + 1000,
        )
        self.assertEqual(result["status"], "rejected", result)
        self.assertEqual(result["reason"], "decision_snapshot_changed")
        self.assertNotIn("lifecycle", backend.bindings)
        self.assertEqual(len(core.decision_status(target)["result"]["controls"]), 1)

    def test_deferred_birth_preserves_approval_without_blocking_workers_after_reopen(self):
        class DeferBirth:
            def evaluate(self, projection, candidates, *, purpose, **binding):
                choice = "defer" if purpose == "birth_recheck" else candidates[0]["id"]
                return {"status": "selected", "candidate_id": choice, "reason": "fixture"}

        core = self.core(decision_model=DeferBirth())
        core.configure_resources({"worker_slots": 3, "reserve_slots": 1,
                                  "source": "fixture", "observed_at_ns": self.now}, self.op())
        ledger = CoreResources(self.root, clock=lambda: self.now)
        held, active = self.op(), self.op()
        for operation in (held, active):
            self.assertEqual(ledger.admit_api_key(self.op(), operation, connection_id="local")["status"], "known")
        ledger.finish(held, "held", worker_quiescent=True)
        request_id = self.op()
        core.submit_birth_request({"request_id": request_id, "intent": "create_member"}, actor=dict(HUMAN))
        reply = core.approve_birth_request(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(reply["result"]["state"], "deferred")
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 1)
        ledger = CoreResources(self.root, clock=lambda: self.now)
        self.assertEqual(ledger.resume(held, self.op())["status"], "known")
        self.assertEqual(ledger.admit_api_key(self.op(), self.op(), connection_id="local")["reason"],
                         "local_capacity_busy")
        ledger.finish(held, "ended")
        self.assertEqual(ledger.admit_api_key(self.op(), self.op(), connection_id="local")["status"], "known")
        self.assertEqual(ledger.dispatch(active, self.op(), kind="tool")["status"], "known")
        reopened = self.core()
        status = reopened.birth_request_status(request_id)["result"]
        self.assertEqual(status["request"]["state"], "queued")
        self.assertIn("approved", [event["stage"] for event in status["events"]])
        result = reopened.approve_birth_request(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(result["result"]["birth_state"], "committed")
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 2)

    def test_birth_recheck_allows_unrelated_workers_and_rejects_ledger_drift(self):
        owner = self

        class BirthDriftBackend:
            def __init__(self):
                self.core = None
                self.eligible = None

            def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
                if purpose == "birth_recheck":
                    other = CoreResources(owner.root, clock=lambda: owner.now)
                    preview = other.preview([{"member_id": "a" * 32, "operation_id": "b" * 32,
                        "admission": "api_key", "connection_id": "fixture"}])
                    self.eligible = preview["eligible_count"]
                    self.core.configure_resources({"worker_slots": 1, "reserve_slots": 0,
                        "source": "fixture", "observed_at_ns": owner.now}, owner.op())
                    return {"status": "selected", "candidate_id": "pass", "reason": "stale"}
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "fixture"}

        backend = BirthDriftBackend()
        core = self.core(decision_model=backend)
        backend.core = core
        core.configure_resources({"worker_slots": 2, "reserve_slots": 0,
                                  "source": "fixture", "observed_at_ns": self.now}, self.op())
        request_id = self.op()
        core.submit_birth_request({"request_id": request_id, "intent": "create_member"}, actor=dict(HUMAN))
        result = core.approve_birth_request(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(result["reason"], "decision_snapshot_changed", result)
        self.assertEqual(backend.eligible, 1)
        listed = core.execute("members", "list", {"cursor": "", "limit": 32})
        self.assertEqual(listed["result"]["members"], [])

    def test_approved_birth_only_precedes_registration_competing_for_last_capacity(self):
        core = self.core()
        args = {"name": "Direct", "initial_note": "", "storage_bytes": 1048576}
        request_id = self.op()
        core.submit_birth_request({"request_id": request_id, "intent": "create_member"}, actor=dict(HUMAN))
        other = CoreResources(self.root, clock=lambda: self.now)
        other.request_birth_admission(request_id)

        def direct(op, size):
            return core.execute("members", "create", dict(args, storage_bytes=size), op)

        # Storage contention requires an actual operator envelope. A four-seat
        # enrollment policy by itself does not imply four MiB of storage.
        retained = other.snapshot()["retained_storage"]["occupied_bytes"]
        core.configure_retained_storage(retained + 4 * 1048576, 0, self.op())
        self.assertEqual(direct(request_id, 1048576)["reason"], "birth_admission_priority")
        self.assertEqual(direct(self.op(), 4 * 1048576)["reason"], "birth_admission_priority")
        original = self.op()
        self.assertEqual(direct(original, 1048576)["status"], "known")
        self.assertEqual(direct(self.op(), 1048576)["status"], "known")
        self.assertEqual(direct(self.op(), 1048576)["status"], "known")
        self.assertEqual(direct(self.op(), 1048576)["reason"], "birth_admission_priority")
        self.assertEqual(direct(original, 1048576)["status"], "known")
        result = core.approve_birth_request(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(result["result"]["birth_state"], "committed")

    def test_direct_registration_checks_growth_without_hiding_original_receipts(self):
        core = self.core()
        core.register_deepseek()
        core.set_default_connection("deepseek-flash")
        original = self.op()
        member = core.create_member("Original", "", original)["result"]["member"]
        core.configure_retained_storage(1024, 512, self.op())
        denied = self.op()
        self.assertEqual(core.create_member("Next", "", denied)["reason"], "retained_storage_pressure")
        self.assertNotIn(denied, core.profile.get("creation_intents", {}))
        self.assertEqual(core.create_member("Original", "", original)["result"]["member"], member)
        args = {"name": "Direct", "initial_note": "", "storage_bytes": 1048576}
        self.assertEqual(core.execute("members", "create", args, self.op())["reason"],
                         "retained_storage_pressure")
        core.configure_retained_storage(2097152, 0, self.op())
        with patch("shutil.disk_usage", side_effect=OSError):
            self.assertEqual(core.execute("members", "create", args, self.op())["reason"],
                             "resource_ledger_capacity")
            self.assertEqual(core.create_member("Original", "", original)["result"]["member"], member)
        self.assertEqual(core.create_member("Next", "", self.op())["status"], "known")
        CoreResources(self.root).freeze_admissions("host_collapse_resource_use", self.op())
        self.assertEqual(core.execute("members", "create", args, self.op())["reason"],
                         "host_exhaustion_admission_frozen")

    def test_registration_recovery_obeys_host_freeze_without_a_second_storage_charge(self):
        core = self.core()
        original, interrupted = self.op(), self.op()
        args = {"name": "Direct", "initial_note": "", "storage_bytes": 1048576}
        existing = core.execute("members", "create", args, original)

        def interrupt(event):
            if event == "create_reserved":
                raise RuntimeError("Lost reply after reserving the member")

        core.members.checkpoint = interrupt
        self.assertEqual(core.execute("members", "create", args, interrupted)["status"], "unknown")
        reopened = self.core()
        reserved = reopened.members.lookup(reopened.context, interrupted).result["member"]
        self.assertEqual(reserved["identity_state"], "preparing")

        def changes():
            return [item["kind"] for item in reopened.resource_events(0)["result"]["events"]
                    if item["operation_id"] == interrupted]

        self.assertEqual(changes(), ["member_registration_reserved"])
        ledger = CoreResources(self.root, clock=lambda: self.now)
        ledger.freeze_admissions("host_collapse_resource_use", self.op())
        self.assertEqual(reopened.execute("members", "create", args, original), existing)
        self.assertEqual(reopened.execute("members", "create", args, interrupted)["reason"],
                         "host_exhaustion_admission_frozen")
        reopened.configure_retained_storage(1024, 0, self.op())
        reopened.restore_resource_admissions({"source": "fixture", "observed_at_ns": self.now,
                                              "safe_headroom": True}, self.op())
        result = reopened.execute("members", "create", args, interrupted)["result"]["member"]
        self.assertEqual(result["identity_state"], "registered")
        self.assertEqual(result["member_id"], reserved["member_id"])
        self.assertEqual(changes(), ["member_registration_reserved", "member_registered"])

    def test_birth_priority_shares_allocation_gate_and_stale_allocation_cannot_commit(self):
        root = self.folder / "shared-gate"
        root.mkdir(mode=0o700)
        now = [1_000_000_000_000]
        entered, release = threading.Event(), threading.Event()

        class WaitingDecision:
            def evaluate(self, projection, candidates, **binding):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("allocation fixture was not released")
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "fixture"}

        ledger = CoreResources(root, decision_model=WaitingDecision(), clock=lambda: now[0])
        supply = {"worker_slots": 1, "reserve_slots": 0,
                  "source": "fixture", "observed_at_ns": now[0]}
        self.assertEqual(ledger.configure(supply, "0" * 31 + "1")["status"], "known")
        observation = {"source": "fixture", "observed_at_ns": now[0], "valid_for_seconds": 60,
            "authorization": "authorized", "availability": "available", "included_only": "verified"}
        accounts = []
        for index in range(2):
            account = "openai:" + str(index) * 64
            accounts.append(account)
            self.assertEqual(ledger.observe(account, observation, f"{index + 2:032x}")["status"], "known")
        requests = [{"member_id": f"{index + 1:032x}", "account_ref": account,
                     "operation_id": f"{index + 10:032x}", "binding_version": 0}
                    for index, account in enumerate(accounts)]
        allocated = []
        worker = threading.Thread(target=lambda: allocated.append(ledger.allocate(requests, "0" * 31 + "c")))
        worker.start()
        self.assertTrue(entered.wait(2))
        birth_ledger = CoreResources(root, clock=lambda: now[0])
        birth = birth_ledger.commit_birth(
            "0" * 31 + "b",
            inspect_capacity=lambda: {"admissible": True, "reason": None},
            commit=lambda: {"status": "known", "result": {"member": {"member_id": "f" * 32,
                                                                     "identity_state": "registered"}}},
        )
        self.assertEqual(birth["status"], "known", birth)
        self.assertTrue(worker.is_alive())
        release.set()
        worker.join(6)
        self.assertFalse(worker.is_alive())
        self.assertEqual(allocated[0]["reason"], "allocation_snapshot_changed")
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 0)
        self.assertEqual(ledger.snapshot()["birth_commits"], 1)

    def test_host_exhaustion_freezes_admission_and_unknown_release_stays_charged(self):
        root = self.folder / "host-freeze"
        root.mkdir(mode=0o700)
        ledger = CoreResources(root, clock=lambda: self.now)
        supply = {"worker_slots": 1, "reserve_slots": 0,
                  "source": "fixture", "observed_at_ns": self.now}
        ledger.configure(supply, "0" * 31 + "1")
        account = "openai:" + "a" * 64
        observation = {"source": "fixture", "observed_at_ns": self.now, "valid_for_seconds": 60,
            "authorization": "authorized", "availability": "available", "included_only": "verified"}
        ledger.observe(account, observation, "0" * 31 + "2")
        first = ledger.admit("0" * 31 + "3", account, "0" * 31 + "4", binding_version=0)
        self.assertEqual(first["status"], "known")
        ledger.freeze_admissions("host_collapse_resource_use", "0" * 31 + "5")
        ledger.finish("0" * 31 + "4", "held", "fixture_hold", worker_quiescent=True)
        self.assertEqual(ledger.resume("0" * 31 + "4", "0" * 31 + "9")["reason"],
                         "host_exhaustion_admission_frozen")
        self.assertEqual(ledger.admit("0" * 31 + "6", account, "0" * 31 + "7",
                                      binding_version=0)["reason"], "host_exhaustion_admission_frozen")
        ledger.finish("0" * 31 + "4", "unknown", "release_unconfirmed")
        measurement = {"source": "fixture", "observed_at_ns": self.now, "safe_headroom": True}
        ledger.restore_admissions(measurement, "0" * 31 + "8")
        self.assertEqual(ledger.admit("0" * 31 + "6", account, "0" * 31 + "7",
                                      binding_version=0)["reason"], "host_exhaustion_admission_frozen")
        self.assertEqual(ledger.admit("0" * 31 + "6", account, "0" * 31 + "a",
                                      binding_version=0)["reason"], "account_busy")
        self.assertEqual(ledger.snapshot()["occupancy"]["account_owners"], 1)
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 0)

    def test_interrupted_seal_and_release_resume_the_original_decision(self):
        backend = ConcurrentBackend()
        core = self.core(decision_model=backend)
        member = self.birth(core)
        start, seal, authorize = self.op(), self.op(), self.op()
        fields = dict(actor=dict(HUMAN), member_id=member)
        core.execute_decision("termination_stage_a", start, **fields, intent="terminate")
        with patch.object(core._decisions, "_lifecycle_event", side_effect=OSError("Commit interrupted")):
            with self.assertRaises(OSError):
                core.execute_decision("termination_stage_b", seal, **fields, intent="terminate", stage_a_id=start)
        core = self.core(decision_model=backend)
        self.assertFalse(any(item["kind"] == "sealed_member" for item in
                             core.resource_snapshot()["retained_storage"]["obligations"]))
        with patch.object(backend, "evaluate", side_effect=AssertionError("Duplicate review")):
            result = core.execute_decision("termination_stage_b", seal, **fields, intent="terminate", stage_a_id=start)
            self.assertEqual(result["status"], "known", result)
        with patch.object(core._decisions, "_release_sealed", side_effect=OSError("Release interrupted")):
            with self.assertRaises(OSError):
                core.execute_decision("authorize_deletion", authorize, **fields, scope="sealed_member")
        core = self.core()
        allowed = core.execute_decision("authorize_deletion", authorize, **fields, scope="sealed_member")
        self.assertEqual(allowed["status"], "known", allowed)
        observed = core.observe_retained_release("sealed_member", member, 1, self.op())
        self.assertEqual(observed["status"], "known", observed)

    def test_final_commit_rechecks_resource_revision_after_preparation(self):
        backend = ConcurrentBackend()
        backend.release_order.set()
        core = self.core(decision_model=backend)
        member = self.birth(core)

        def decide(action, **fields):
            return core.execute_decision(action, self.op(), actor=dict(HUMAN), member_id=member, **fields)

        prepare = core._decisions._prepare

        def change_supply(*args, **kwargs):
            prepared = prepare(*args, **kwargs)
            supply = {"worker_slots": 3, "reserve_slots": 1, "source": "fixture", "observed_at_ns": self.now}
            core.configure_resources(supply, self.op())
            return prepared

        decide("authorize_deletion", scope="optional")
        for action, fields in (("order_work", {"reason": "Sort the queue"}),
                               ("schedule_deletion", {"scope": "optional"}),
                               ("termination_stage_b", {"intent": "terminate"})):
            if action == "termination_stage_b":
                fields["stage_a_id"] = decide("termination_stage_a", intent="terminate")["result"]["stage_a_id"]
            with self.subTest(action=action), patch.object(core._decisions, "_prepare", side_effect=change_supply):
                reply = decide(action, **fields)
                self.assertEqual(reply["reason"], "decision_snapshot_changed", reply)
        self.assertEqual(core.decision_status(member)["result"]["termination"]["stage"], "stage_a")

    def test_retained_storage_pressure_blocks_growth_until_observed_release(self):
        core = self.core()
        member_id = self.birth(core)
        preserved = self.private_bytes(member_id)
        retained = core.resource_snapshot()["retained_storage"]
        self.assertGreater(retained["occupied_bytes"], 0)
        self.assertIn("birth_record", {item["kind"] for item in retained["obligations"]})
        stage_a_id = self.op()
        core.execute_decision(
            "termination_stage_a", stage_a_id, actor=dict(HUMAN), member_id=member_id, intent="terminate",
        )
        sealed = core.execute_decision(
            "termination_stage_b", self.op(), actor=dict(HUMAN), member_id=member_id, intent="terminate",
            stage_a_id=stage_a_id,
        )
        self.assertEqual(sealed["status"], "known", sealed)
        retained = core.resource_snapshot()["retained_storage"]
        self.assertIn("sealed_member", {item["kind"] for item in retained["obligations"]})
        occupied = retained["occupied_bytes"]
        configured = core.configure_retained_storage(occupied + 512, 512, self.op())
        self.assertEqual(configured["status"], "known", configured)
        pressure = core.resource_snapshot()["retained_storage"]
        self.assertFalse(pressure["pressure"])
        self.assertTrue(pressure["alert"])
        self.assertEqual(pressure["occupied_bytes"], occupied)
        request_id = self.op()
        blocked = core.submit_birth_request(
            {"request_id": request_id, "intent": "create_member"}, actor=dict(HUMAN),
        )
        self.assertEqual(blocked["reason"], "retained_storage_pressure", blocked)
        self.assertEqual(self.private_bytes(member_id), preserved)
        before_authorized = core.resource_snapshot()["retained_storage"]["occupied_bytes"]
        authorized = core.execute_decision(
            "authorize_deletion", self.op(), actor=dict(HUMAN),
            member_id=member_id, scope="sealed_member",
        )
        self.assertEqual(authorized["status"], "known", authorized)
        sealed_obligation = next(item for item in core.resource_snapshot()["retained_storage"]["obligations"]
                                 if item["kind"] == "sealed_member")
        self.assertEqual(sealed_obligation["state"], "releasing")
        self.assertEqual(core.resource_snapshot()["retained_storage"]["occupied_bytes"], before_authorized)
        self.assertEqual(self.private_bytes(member_id), preserved)
        birth_status = core.birth_request_status(request_id)["result"]["request"]
        self.assertEqual(birth_status["state"], "rejected")
        unauthorized = core.observe_retained_release("birth_record", request_id, 1, self.op())
        self.assertEqual(unauthorized["reason"], "retained_release_not_authorized")
        release = core.delete_birth_record(request_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(release["status"], "known", release)
        occupied_before_release = core.resource_snapshot()["retained_storage"]["occupied_bytes"]
        releasing = core.resource_snapshot()["retained_storage"]
        self.assertEqual(releasing["occupied_bytes"], occupied_before_release)
        obligation = next(item for item in releasing["obligations"]
                          if item["kind"] == "birth_record" and item["reference"] == request_id)
        self.assertEqual(obligation["state"], "releasing")
        observed = core.observe_retained_release("birth_record", request_id,
                                                 obligation["occupied_bytes"], self.op())
        self.assertEqual(observed["status"], "known", observed)
        self.assertLess(core.resource_snapshot()["retained_storage"]["occupied_bytes"], occupied_before_release)
        self.assertEqual(self.private_bytes(member_id), preserved)

    def test_stage_b_seals_existing_call_trace_and_workspace_snapshots_without_deleting_them(self):
        core = self.core()
        present = self.birth(core)
        absent = self.birth(core)
        stores = opt_in_member_stores(self.root, present)
        trace = stores["call_trace"]
        git_dir, index = stores["workspace_snapshots"]
        self._private_dir(trace.parent)
        self._private_dir(trace)
        trace_request = b'{"kind":"request","n":1}\n'
        trace_blob = b'{"h":"abc","v":1}\n'
        self._private_file(trace / "requests.jsonl", trace_request)
        self._private_file(trace / "blobs.jsonl", trace_blob)
        session = git_dir.parent
        self._private_dir(session.parent)
        self._private_dir(session)
        self._private_dir(git_dir)
        head = b"ref: refs/heads/main\n"
        index_body = b"[]\n"
        self._private_file(git_dir / "HEAD", head)
        self._private_file(index, index_body)
        absent_stores = opt_in_member_stores(self.root, absent)
        self.assertFalse(absent_stores["call_trace"].exists())
        self.assertFalse(any(path.exists() for path in absent_stores["workspace_snapshots"]))

        for member_id in (present, absent):
            stage_a = core.execute_decision(
                "termination_stage_a", self.op(), actor=dict(HUMAN),
                member_id=member_id, intent="terminate",
            )
            self.assertEqual(stage_a["status"], "known", stage_a)
            sealed = core.execute_decision(
                "termination_stage_b", self.op(), actor=dict(HUMAN),
                member_id=member_id, intent="terminate", stage_a_id=stage_a["result"]["stage_a_id"],
            )
            self.assertEqual(sealed["status"], "known", sealed)
            self.assertEqual(sealed["result"]["record"]["data_decision"], "sealed_indefinitely")

        present_private = sum(
            path.stat().st_size for path in (self.root / "members" / "private" / present).rglob("*")
            if path.is_file())
        extra = len(trace_request) + len(trace_blob) + len(head) + len(index_body)
        present_obligation = next(
            item for item in core.resource_snapshot()["retained_storage"]["obligations"]
            if item["kind"] == "sealed_member" and item["reference"] == present)
        self.assertEqual(present_obligation["occupied_bytes"], present_private + extra)
        absent_private = sum(
            path.stat().st_size for path in (self.root / "members" / "private" / absent).rglob("*")
            if path.is_file())
        absent_obligation = next(
            item for item in core.resource_snapshot()["retained_storage"]["obligations"]
            if item["kind"] == "sealed_member" and item["reference"] == absent)
        self.assertEqual(absent_obligation["occupied_bytes"], absent_private)
        self.assertEqual((trace / "requests.jsonl").read_bytes(), trace_request)
        self.assertEqual((trace / "blobs.jsonl").read_bytes(), trace_blob)
        self.assertEqual((git_dir / "HEAD").read_bytes(), head)
        self.assertEqual(index.read_bytes(), index_body)
        self.assertFalse(absent_stores["call_trace"].exists())
        self.assertFalse(any(path.exists() for path in absent_stores["workspace_snapshots"]))

        authorized = core.execute_decision(
            "authorize_deletion", self.op(), actor=dict(HUMAN),
            member_id=present, scope="sealed_member",
        )
        self.assertEqual(authorized["status"], "known", authorized)
        self.assertFalse(authorized["result"]["deleted"])
        self.assertEqual((trace / "requests.jsonl").read_bytes(), trace_request)
        self.assertEqual((git_dir / "HEAD").read_bytes(), head)
        self.assertEqual(index.read_bytes(), index_body)

    def test_stage_b_ignores_a_missing_opt_in_store_and_a_symlinked_trace(self):
        core = self.core()
        member_id = self.birth(core)
        stores = opt_in_member_stores(self.root, member_id)
        outside = self.folder / "outside-trace"
        self._private_dir(outside)
        secret = b"do-not-follow\n"
        self._private_file(outside / "requests.jsonl", secret)
        self._private_dir(stores["call_trace"].parent)
        stores["call_trace"].symlink_to(outside, target_is_directory=True)
        private = sum(
            path.stat().st_size for path in (self.root / "members" / "private" / member_id).rglob("*")
            if path.is_file())
        stage_a_id = self.op()
        core.execute_decision(
            "termination_stage_a", stage_a_id, actor=dict(HUMAN),
            member_id=member_id, intent="terminate",
        )
        sealed = core.execute_decision(
            "termination_stage_b", self.op(), actor=dict(HUMAN),
            member_id=member_id, intent="terminate", stage_a_id=stage_a_id,
        )
        self.assertEqual(sealed["status"], "known", sealed)
        obligation = next(
            item for item in core.resource_snapshot()["retained_storage"]["obligations"]
            if item["kind"] == "sealed_member" and item["reference"] == member_id)
        self.assertEqual(obligation["occupied_bytes"], private)
        self.assertTrue(stores["call_trace"].is_symlink())
        self.assertEqual((outside / "requests.jsonl").read_bytes(), secret)
        self.assertFalse(any(path.exists() for path in stores["workspace_snapshots"]))

    def test_joint_dispatch_unknown_does_not_roll_back_success_or_release_charge(self):
        root = self.folder / "joint-dispatch"
        root.mkdir(mode=0o700)
        ledger = CoreResources(root, clock=lambda: self.now)
        supply = {"worker_slots": 2, "reserve_slots": 0,
                  "source": "fixture", "observed_at_ns": self.now}
        ledger.configure(supply, "0" * 31 + "1")
        observation = {"source": "fixture", "observed_at_ns": self.now, "valid_for_seconds": 60,
            "authorization": "authorized", "availability": "available", "included_only": "verified"}
        requests = []
        for index in range(2):
            account = "openai:" + str(index + 1) * 64
            ledger.observe(account, observation, f"{index + 2:032x}")
            requests.append({"member_id": f"{index + 1:032x}", "account_ref": account,
                             "operation_id": f"{index + 10:032x}", "binding_version": 0})
        calls = []

        def dispatch(grant):
            calls.append(grant["member_id"])
            return "unknown" if grant["member_id"] == f"{2:032x}" else "known"

        joint_id = "0" * 31 + "c"
        result = ledger.allocate_joint(requests, joint_id, dispatch=dispatch)
        self.assertEqual(result["status"], "known", result)
        outcomes = {item["member_id"]: item for item in result["result"]["outcomes"]}
        self.assertEqual(outcomes[f"{1:032x}"]["state"], "active")
        self.assertEqual(outcomes[f"{2:032x}"]["state"], "unknown")
        snapshot = ledger.snapshot()
        self.assertEqual(snapshot["occupancy"]["workers"], 2)
        self.assertEqual(snapshot["occupancy"]["unresolved"], 1)
        self.assertEqual(ledger.lookup(f"{10:032x}")["result"]["state"], "active")
        replay = ledger.allocate_joint(requests, joint_id, dispatch=dispatch)
        self.assertEqual(replay, result)
        self.assertEqual(len(calls), 2)
        ledger.finish(f"{10:032x}", "ended")
        self.assertEqual(ledger.lookup(f"{11:032x}")["result"]["state"], "unknown")
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 1)

    def test_only_named_human_changes_public_governance_without_blocking_stops(self):
        core = self.core()
        member_id = self.birth(core)
        for actor in (
            {"kind": "member", "member_id": member_id},
            {"kind": "core", "situation": "unrecoverable_failure"},
        ):
            denied = core.change_governance(
                "set_public_rule", self.op(), actor=actor,
                value={"name": "admission", "rule": "deny_all"},
            )
            self.assertEqual(denied["status"], "rejected", denied)
            self.assertEqual(denied["reason"], "governance_owner_required")
        changed = core.change_governance(
            "set_public_rule", self.op(), actor=dict(HUMAN),
            value={"name": "admission", "rule": "existing_rules_remain"},
        )
        self.assertEqual(changed["result"]["effect"], "governance_recorded")
        self.assertFalse(changed["result"]["policy_applied"])
        granted = core.change_governance("grant_authority", self.op(), actor=dict(HUMAN),
                                         value={"member": member_id, "role": "owner"})
        self.assertFalse(granted["result"]["authority_changed"])
        self.assertEqual(core.change_governance("set_public_rule", self.op(),
            actor={"kind": "member", "member_id": member_id}, value={})["reason"], "governance_owner_required")
        self.assertEqual(changed["status"], "known", changed)
        ledger = CoreResources(self.root, clock=lambda: self.now)
        supply = {"worker_slots": 1, "reserve_slots": 0,
                  "source": "fixture", "observed_at_ns": self.now}
        self.assertEqual(ledger.configure(supply, self.op())["status"], "known")
        allocated = ledger.admit_api_key(member_id, self.op(), connection_id="existing-authorization")
        self.assertEqual(allocated["status"], "known", allocated)
        stop = core.execute_decision(
            "emergency_stop", self.op(), actor=dict(HUMAN), member_id=member_id,
            reason="existing emergency authority", scope="member_execution",
            expires_at_ns=self.now + 1000,
        )
        self.assertEqual(stop["result"]["state"], "executed", stop)

    def test_original_restore_cannot_clear_a_later_freeze(self):
        core = self.core()
        member = self.birth(core)

        def freeze():
            reply = core.execute_decision(
                "isolate", self.op(), actor={"kind": "core", "situation": "host_collapse_resource_use"},
                member_id=member, reason="host exhaustion", scope="host", expires_at_ns=self.now + 1000)
            self.assertEqual(reply["status"], "known", reply)

        freeze()
        self.now += 10**9
        observation = {"source": "fixture", "observed_at_ns": self.now, "safe_headroom": True}
        original = self.op()
        restored = core.restore_resource_admissions(observation, original)
        self.assertEqual(restored["status"], "known", restored)
        self.assertEqual(core.restore_resource_admissions(observation, original), restored)
        self.now += 60 * 10**9
        freeze()
        core = self.core()
        for measurement, operation in ((observation, original), (observation, self.op()),
                                       ({**observation, "observed_at_ns": self.now}, original)):
            reply = core.restore_resource_admissions(measurement, operation)
            self.assertEqual(reply["status"], "rejected", reply)
            self.assertTrue(core.resource_snapshot()["admission_frozen"])
        fresh = core.restore_resource_admissions({**observation, "observed_at_ns": self.now}, self.op())
        self.assertFalse(fresh["result"]["admission_frozen"])

    def test_core_host_stop_freezes_real_birth_commit_until_safe_observation(self):
        core = self.core()
        member_id = self.birth(core)
        stopped = core.execute_decision(
            "isolate", self.op(), actor={"kind": "core", "situation": "host_collapse_resource_use"},
            member_id=member_id, reason="host exhaustion", scope="host",
            expires_at_ns=self.now + 1000,
        )
        self.assertEqual(stopped["result"]["state"], "executed", stopped)
        self.assertTrue(core.resource_snapshot()["admission_frozen"])
        request_id = self.op()
        blocked = core.submit_birth_request(
            {"request_id": request_id, "intent": "create_member"}, actor=dict(HUMAN),
        )
        self.assertEqual(blocked["reason"], "host_exhaustion_admission_frozen", blocked)
        unsafe = core.restore_resource_admissions(
            {"source": "fixture", "observed_at_ns": self.now, "safe_headroom": False}, self.op(),
        )
        self.assertEqual(unsafe["status"], "rejected")
        restored = core.restore_resource_admissions(
            {"source": "fixture", "observed_at_ns": self.now, "safe_headroom": True}, self.op(),
        )
        self.assertEqual(restored["status"], "known", restored)
        self.assertFalse(core.resource_snapshot()["admission_frozen"])

    def test_stage_a_paused_mailbox_never_starts_timeout(self):
        core = self.core(reminders=False)
        member_id = self.birth(core)
        core.execute_decision(
            "termination_stage_a", self.op(), actor=dict(HUMAN),
            member_id=member_id, intent="terminate",
        )
        self.now += TERMINATION_REMINDER_WAIT_NS + 40 * 86400 * 1_000_000_000
        result = core.evaluate_termination_reminders()
        self.assertEqual(result["result"]["ready_member_ids"], [member_id])
        self.assertEqual(result["result"]["sent_member_ids"], [])
        self.assertEqual(result["result"]["timed_out_member_ids"], [])
        self.assertEqual(core.decision_status(member_id)["result"]["termination"]["stage"], "stage_a")


if __name__ == "__main__":
    unittest.main()
