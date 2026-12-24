"""CoreService RPC, snapshot privacy, reminder hook, and CLI tests for v1 lifecycle."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core, CoreService, CoreServiceClient, DecisionModel
from reef.core._impl.birth_requests import BIRTH_REMINDER_WAIT_NS, BIRTH_TIMEOUT_WAIT_NS
from reef.core._impl.decision_execution import (
    TERMINATION_REMINDER_WAIT_NS,
    TERMINATION_TIMEOUT_WAIT_NS,
)
from tests.habitats._image import raw_image


def _frame_size(result):
    reply = {"request_id": "a" * 32, "status": "known", "result": result, "reason": None}
    return len((json.dumps(reply, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"))


class _ScriptedDecisionModel(DecisionModel):
    def __init__(self, choose=None):
        self.choose = choose or (lambda purpose, projection, candidates: candidates[0]["id"])
        self.calls = []

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        self.calls.append({
            "purpose": purpose,
            "projection": projection,
            "candidates": [item["id"] for item in candidates],
        })
        chosen = self.choose(purpose, projection, candidates)
        if chosen == "abstain":
            return {"status": "abstained", "candidate_id": None, "reason": "model_abstained"}
        return {"status": "selected", "candidate_id": chosen, "reason": "fixture_selection"}


class CoreServiceLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-svc-life-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.image = raw_image(self.folder)
        self.principal = "michael-named-human"
        self.host_boot = str(uuid4())
        self.now = 1_700_000_000_000_000_000

    def op(self):
        return uuid4().hex

    def make_core(self, name="core", *, max_members=6, decision_model=None, reminder_sender=None):
        root = self.folder / name
        if not root.exists():
            Core.provision(root, image=self.image, disk_mb=32, max_members=max_members,
                           principal=self.principal)
        return root, Core(
            root,
            principal=self.principal,
            host_boot=self.host_boot,
            model_access_factory=lambda *args, **kwargs: object(),
            decision_model=decision_model,
            decision_clock=lambda: self.now,
            birth_reminder_sender=reminder_sender,
        )

    def test_id_only_lookup_with_conflicting_or_locked_primary_evidence_never_guesses(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        ambiguous, control = self.op(), self.op()
        with CoreService(core) as service:
            with patch.object(service, "_domain_reply", side_effect=lambda _owner, _action, _args, reply: reply):
                created = service.request("human_add", display_name="External", linux_uid=2124, operation_id=ambiguous)
                self.assertEqual(created["status"], "known")
                for operation in (ambiguous, control):
                    result = service.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                             operation_id=operation)
                    self.assertEqual(result["status"], "known", result)
            self.assertEqual(service.request("lookup", operation_id=ambiguous)["status"], "unknown")
            with closing(sqlite3.connect(core._decisions.path, timeout=0)) as db:
                db.execute("BEGIN EXCLUSIVE")
                start = time.monotonic()
                with patch("reef.core._impl.service._CONTROL_WAIT_SECONDS", .2):
                    waiting = service.request("lookup", operation_id=control)
                self.assertEqual((waiting["status"], waiting["reason"]), ("unknown", "status_read_busy"))
                self.assertLess(time.monotonic() - start, 1)
            self.assertEqual(service.request("lookup", operation_id=control)["status"], "known")
            with core._decisions._database(write=True) as db:
                db.execute("UPDATE operations SET response=? WHERE operation_id=?", ("{", control))
            self.assertEqual(service.request("lookup", operation_id=control)["status"], "unknown")

    def test_concurrent_acknowledgements_do_not_split_login_and_receipt_reads(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with self.serving(core) as (_, client), ThreadPoolExecutor(6) as pool:
            cursor = client.request("snapshot")["result"]["cursor"]

            def record():
                op = self.op()
                ack = client.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                     operation_id=op)
                self.assertEqual(ack["status"], "known", ack)
                return op

            initial = record()

            def query(index):
                if index % 3 == 0:
                    events = client.request("events", cursor=cursor)
                    self.assertEqual(events["status"], "known", events)
                    return
                op = initial if index % 3 == 1 else record()
                reply = client.request("lookup", operation_id=op)
                self.assertEqual(reply["status"], "known", reply)
                self.assertEqual(reply["result"]["operation_id"], op)
                self.assertEqual(reply["result"]["state"], "settled")

            list(pool.map(query, range(48)))

    def test_busy_service_index_reports_contention_without_holding_the_control_lock(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        op = self.op()
        with self.serving(core) as (service, client), ThreadPoolExecutor(2) as pool:
            ack = client.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                 operation_id=op)
            self.assertEqual(ack["status"], "known")
            cursor = client.request("snapshot")["result"]["cursor"]
            reading = threading.Event()
            original = service._database

            def observe(**kwargs):
                reading.set()
                return original(**kwargs)

            with closing(sqlite3.connect(service._path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                # Hold this through an autonomy maintenance tick. The service
                # must answer before the default client's own control wait.
                if service is not client:
                    client = CoreServiceClient(core.root)
                with patch.object(service, "_database", side_effect=observe):
                    lookup = pool.submit(client.request, "lookup", operation_id=op)
                    self.assertTrue(reading.wait(2))
                    events = pool.submit(client.request, "events", cursor=cursor)
                    self.assertEqual(client.request("connections")["status"], "known")
                    self.assertFalse(lookup.done(), "The index wait held the control lock")
                    for future in (lookup, events):
                        reply = future.result(timeout=5)
                        self.assertEqual((reply["status"], reply["reason"]), ("unknown", "status_read_busy"))
            self.assertEqual(client.request("lookup", operation_id=op)["result"]["operation_id"], op)
            self.assertEqual(client.request("events", cursor=cursor)["status"], "known")

    def test_health_wait_includes_the_active_human_check(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        # Listing the default admin alone needs no database. Let Core
        # provision a private store before taking the competing writer.
        self.assertEqual(core.add_human("External", 2124, self.op())["status"], "known")
        with self.serving(core) as (_, client):
            self.assertEqual(client.request("humans")["status"], "known")
            with closing(sqlite3.connect(core.humans.path.as_uri() + "?mode=rw", uri=True, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                start = time.monotonic()
                reply = client.request("snapshot", health_only=True)
                self.assertEqual((reply["status"], reply["reason"]), ("unknown", "status_read_busy"))
                self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(client.request("snapshot", health_only=True)["status"], "known")

    def test_busy_service_snapshot_reports_contention_before_the_client_wait(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with self.serving(core) as (service, client):
            self.assertEqual(client.request("snapshot")["status"], "known")
            with closing(sqlite3.connect(service._path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                start = time.monotonic()
                reply = client.request("snapshot")
                self.assertEqual((reply["status"], reply["reason"]), ("unknown", "status_read_busy"))
                self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(client.request("snapshot")["status"], "known")
            self.assertEqual(client.request("connections")["status"], "known")

    def test_busy_lifecycle_status_reports_contention_before_the_client_wait(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with self.serving(core) as (_, client):
            created = client.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                     operation_id=self.op())
            self.assertEqual(created["status"], "known", created)
            self.assertTrue(core._decisions.path.exists())
            with closing(sqlite3.connect(core._decisions.path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                start = time.monotonic()
                reply = client.request("lifecycle_status")
                self.assertEqual((reply["status"], reply["reason"]), ("unknown", "status_read_busy"))
                self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(client.request("lifecycle_status")["status"], "known")

    def test_busy_worker_receipt_update_does_not_hold_the_control_lock(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        member = "a" * 32
        with self.serving(core) as (service, client), ThreadPoolExecutor(2) as pool:
            entered = threading.Event()
            original = service._database

            def observe(**kwargs):
                entered.set()
                return original(**kwargs)

            with closing(sqlite3.connect(service._path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                with patch.object(service, "_database", side_effect=observe):
                    def update_receipt():
                        try:
                            service._perform("activity_stop", {"member_id": member, "operation_id": self.op(),
                                                               "target_operation_id": self.op()})
                        except (ValueError, OSError, sqlite3.Error):
                            pass

                    worker = threading.Thread(target=update_receipt, daemon=True)
                    worker.start()
                    self.assertTrue(entered.wait(2))
                    started = time.monotonic()
                    connections = client.request("connections")
                    self.assertEqual(connections["status"], "known", connections)
                    self.assertLess(time.monotonic() - started, 2)
            worker.join(5)
            self.assertFalse(worker.is_alive())

    def test_busy_lifecycle_write_returns_before_the_client_wait_without_a_new_operation(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with self.serving(core) as (_, client):
            created = client.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                     operation_id=self.op())
            self.assertEqual(created["status"], "known", created)
            operation = self.op()
            with closing(sqlite3.connect(core._decisions.path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                start = time.monotonic()
                reply = client.request("governance_change", action="set_public_rule",
                                       value={"key": "busy"}, operation_id=operation)
                self.assertEqual(reply["status"], "unknown", reply)
                self.assertLess(time.monotonic() - start, 3)
            recovered = client.request("lookup", operation_id=operation)
            self.assertIn(recovered["status"], {"known", "unknown"})
            retry = client.request("governance_change", action="set_public_rule",
                                   value={"key": "busy"}, operation_id=operation)
            self.assertEqual(retry["status"], "known", retry)
            self.assertEqual(client.request("lookup", operation_id=operation)["result"]["operation_id"], operation)

    def test_busy_identity_receipt_does_not_hold_the_control_lock(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with self.serving(core) as (service, client), ThreadPoolExecutor(2) as pool:
            entered = threading.Event()
            original = service._database

            def observe(**kwargs):
                entered.set()
                return original(**kwargs)

            with closing(sqlite3.connect(service._path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                with patch.object(service, "_database", side_effect=observe):
                    creating = pool.submit(client.request, "member_rename", member_id="a" * 32,
                                           display_name="Busy", operation_id=self.op())
                    self.assertTrue(entered.wait(2))
                    started = time.monotonic()
                    connections = client.request("connections")
                    self.assertEqual(connections["status"], "known", connections)
                    self.assertLess(time.monotonic() - started, 2)
                    reply = creating.result(timeout=5)
                    self.assertEqual(reply["status"], "unknown", reply)
            self.assertEqual(client.request("connections")["status"], "known")

    def test_submit_cannot_renew_the_control_wait_after_authentication(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        op, member = self.op(), "a" * 32
        with CoreService(core) as service, closing(sqlite3.connect(service._path, isolation_level=None)) as db:
            db.execute("BEGIN EXCLUSIVE")
            active = core.humans.is_active

            def delayed(person):
                time.sleep(.24)
                return active(person)

            with patch("reef.core._impl.service._CONTROL_WAIT_SECONDS", .5), \
                    patch.object(core.humans, "is_active", delayed):
                started = time.monotonic()
                reply = service.request("activity_stop", member_id=member, operation_id=op,
                                        target_operation_id=self.op())
                self.assertEqual(reply["status"], "unknown", reply)
                self.assertLess(time.monotonic() - started, .55)
            db.rollback()
            self.assertIsNone(db.execute("SELECT 1 FROM receipts WHERE operation_id=?", (op,)).fetchone())

    def test_status_cannot_wait_for_a_lifecycle_slot_past_the_reply_reserve(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with CoreService(core) as service, ThreadPoolExecutor(1) as pool:
            with service._lock, patch("reef.core._impl.service._CONTROL_WAIT_SECONDS", .3):
                status = pool.submit(service.request, "birth_status")
                self.assertEqual(status.result(timeout=.75)["reason"], "status_read_busy")

    def test_busy_submit_does_not_hold_the_control_lock_for_the_sqlite_default_wait(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        member = "a" * 32
        with self.serving(core) as (service, client), ThreadPoolExecutor(2) as pool:
            entered = threading.Event()
            original = service._database

            def observe(**kwargs):
                entered.set()
                return original(**kwargs)

            with closing(sqlite3.connect(service._path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                with patch.object(service, "_database", side_effect=observe):
                    stopping = pool.submit(client.request, "activity_stop", member_id=member,
                                           operation_id=self.op(), target_operation_id=self.op())
                    self.assertTrue(entered.wait(2))
                    started = time.monotonic()
                    connections = client.request("connections")
                    self.assertEqual(connections["status"], "known", connections)
                    self.assertLess(time.monotonic() - started, 2)
                    reply = stopping.result(timeout=5)
                    self.assertEqual(reply["status"], "unknown", reply)
            self.assertIn(client.request("activity_stop", member_id=member, operation_id=self.op(),
                                         target_operation_id=self.op())["status"],
                          {"known", "rejected"})

    def test_brief_writer_does_not_lose_lookup_or_block_unrelated_control_requests(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        op = self.op()
        with self.serving(core) as (_, client):
            ack = client.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                 operation_id=op)
            self.assertEqual(ack["status"], "known")
            cursor = client.request("snapshot")["result"]["cursor"]
            reading = threading.Event()
            original = core._decisions._database

            def observe(**kwargs):
                reading.set()
                return original(**kwargs)

            observed = []
            with closing(sqlite3.connect(core._decisions.path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                with patch.object(core._decisions, "_database", side_effect=observe):
                    worker = threading.Thread(target=lambda: observed.append(client.request("lookup", operation_id=op)))
                    worker.start()
                    try:
                        self.assertTrue(reading.wait(2))
                        worker.join(.2)
                        self.assertTrue(worker.is_alive(), observed)
                        events = client.request("events", cursor=cursor)
                        self.assertEqual(events["status"], "known")
                        self.assertTrue(worker.is_alive(), "A primary read held the control lock")
                    finally:
                        db.rollback()
                        worker.join(5)
            self.assertEqual(observed[0]["status"], "known", observed)
            self.assertEqual(observed[0]["result"]["operation_id"], op)

    def test_ambiguous_domain_receipts_stay_unknown_with_any_index_write_order(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        operations = []
        with CoreService(core) as service:
            for offset, enabled in enumerate(((True, True), (False, True), (True, False))):
                op = self.op()
                operations.append(op)
                with patch.object(service, "_receipts_closed", return_value=not enabled[0]):
                    created = service.request("human_add", display_name="Example", linux_uid=2300 + offset,
                                              operation_id=op)
                self.assertEqual(created["status"], "known", created)
                with patch.object(service, "_receipts_closed", return_value=not enabled[1]):
                    result = service.request("governance_change", action="set_public_rule", value={"key": "rule"},
                                             operation_id=op)
                self.assertEqual(result["status"], "known", result)
        _, core = self.make_core()
        with CoreService(core) as service:
            for op in operations:
                with self.subTest(op=op):
                    self.assertEqual(service.request("lookup", operation_id=op)["status"], "unknown")

    def test_domain_confirmation_cannot_shadow_an_unrelated_service_receipt(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        op = self.op()
        with CoreService(core) as service:
            original = service.request("account_register", alias="Example", operation_id=op)
            self.assertEqual("known", original["status"], original)
            self.assertEqual("known", service.request("lookup", operation_id=op)["status"])
            other = service.request("governance_change", action="set_public_rule",
                                    value={"key": "rule"}, operation_id=op)
            self.assertEqual("known", other["status"], other)
            self.assertEqual("unknown", service.request("lookup", operation_id=op)["status"])

    def test_committed_refusal_survives_reply_loss_without_overwriting_an_original_id(self):
        def choose(purpose, projection, candidates):
            return "defer" if purpose == "birth_precheck" else candidates[0]["id"]

        _, core = self.make_core(decision_model=_ScriptedDecisionModel(choose))
        op, request = self.op(), self.op()
        with self.serving(core) as (_, client):
            submitted = client.request("birth_submit", request_id=request, intent="create_member",
                                       display_name="Private name")
            self.assertEqual(submitted["result"]["state"], "deferred")
            refused = client.request("birth_approve", request_id=request, operation_id=op)
            self.assertEqual(refused["reason"], "birth_not_queued", refused)
            changed = client.request("birth_approve", request_id=self.op(), operation_id=op)
            self.assertEqual(changed["reason"], "operation_conflict")
        _, core = self.make_core()
        with self.serving(core) as (_, client):
            found = client.request("lookup", operation_id=op)
            self.assertEqual(found["status"], "known", found)
            self.assertEqual(found["result"]["state"], "refused")
            self.assertEqual(found["result"]["action"], "birth_approve")
            self.assertEqual(found["result"]["reason"], "birth_not_queued")
            self.assertEqual(found["result"]["outcome"]["status"], "rejected")
            self.assertEqual(found["result"]["outcome"]["request_id"], request)
            self.assertNotIn("Private name", str(found))

    def test_slow_reviews_are_visible_before_the_reply_and_settle_once_after_admission(self):
        entered, release = threading.Event(), threading.Event()
        slow = []

        def choose(purpose, projection, candidates):
            if purpose in {"termination_recheck", "birth_queue_order"} or (
                    slow and purpose == "birth_recheck"):
                slow.append(purpose)
                entered.set()
                release.wait(5)
            return candidates[0]["id"]

        _, core = self.make_core(decision_model=_ScriptedDecisionModel(choose))
        operations = []
        with CoreService(core) as service, ThreadPoolExecutor(1) as pool:
            requests = [self.op() for _ in range(3)]
            for request in requests:
                self.assertEqual(service.request("birth_submit", request_id=request,
                                                 intent="create_member")["status"], "known")
            member = service.request("birth_approve", request_id=requests[0],
                                     operation_id=self.op())["result"]["member_id"]
            stage = self.op()
            fields = {"member_id": member, "intent": "terminate"}
            service.request("termination_stage_a", operation_id=stage, **fields)
            for action, args in (("termination_stage_b", {**fields, "stage_a_id": stage}),
                                 ("birth_reorder", {}), ("birth_approve", {"request_id": requests[1]})):
                with self.subTest(action=action), patch("reef.core._impl.service._CONTROL_WAIT_SECONDS", .35):
                    op = self.op()
                    entered.clear()
                    release.clear()
                    future = pool.submit(service.request, action, operation_id=op, **args)
                    try:
                        self.assertTrue(entered.wait(3))
                        pending = service.request("lookup", operation_id=op)
                        self.assertEqual(pending["reason"], "operation_pending", pending)
                        self.assertEqual(pending["result"]["operation_id"], op)
                        self.assertEqual(pending["result"]["action"], action)
                        if action == "birth_approve":
                            queue = service.request("birth_status")
                            self.assertEqual(queue["status"], "known", queue)
                            self.assertIn(requests[1], queue["result"]["queue"])
                            self.assertFalse(future.done())
                        time.sleep(.36)
                    finally:
                        release.set()
                    result = future.result(timeout=5)
                    self.assertEqual(result["status"], "known", result)
                    self.assertEqual(service.request(action, operation_id=op, **args), result)
                    operations.append(op)
        _, core = self.make_core(decision_model=_ScriptedDecisionModel(choose))
        with CoreService(core) as service:
            for op in operations:
                self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "settled")
        self.assertEqual(slow, ["termination_recheck", "birth_queue_order", "birth_recheck"])

    def test_disconnected_observer_recovers_the_original_deferral_without_a_second_review(self):
        waiting, release = threading.Event(), threading.Event()

        def choose(purpose, projection, candidates):
            if purpose == "termination_recheck":
                waiting.set()
                release.wait(4)
                return "defer"
            return candidates[0]["id"]

        model = _ScriptedDecisionModel(choose)
        root, core = self.make_core(decision_model=model)
        request, stage, op = self.op(), self.op(), self.op()
        with self.serving(core) as (_, client):
            if not isinstance(client, CoreServiceClient):
                self.skipTest("Requires the protected Unix socket")
            client.request("birth_submit", request_id=request, intent="create_member")
            member = client.request("birth_approve", request_id=request, operation_id=self.op())["result"]["member_id"]
            fields = {"member_id": member, "intent": "terminate"}
            client.request("termination_stage_a", operation_id=stage, **fields)
            short = CoreServiceClient(root, timeout_seconds=.4)
            try:
                lost = short.request("termination_stage_b", stage_a_id=stage, operation_id=op, **fields)
                self.assertTrue(waiting.is_set())
                self.assertEqual(lost["reason"], "service_reply_unknown")
                self.assertEqual(client.request("lookup", operation_id=op)["reason"], "operation_pending")
            finally:
                release.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                found = client.request("lookup", operation_id=op)
                if found["status"] == "known":
                    break
                time.sleep(.02)
            self.assertEqual(found["result"]["outcome"]["domain_state"], "deferred")
        _, core = self.make_core(decision_model=model)
        with CoreService(core) as service:
            result = service.request("termination_stage_b", stage_a_id=stage, operation_id=op, **fields)
            self.assertEqual(result["result"]["state"], "deferred")
        self.assertEqual(sum(c["purpose"] == "termination_recheck" for c in model.calls), 1)

    def test_lost_authority_during_consultation_denies_commit_and_settles_the_original(self):
        active = True

        def choose(purpose, projection, candidates):
            nonlocal active
            if purpose == "termination_recheck":
                active = False
                return "pass"
            return candidates[0]["id"]

        model = _ScriptedDecisionModel(choose)
        _, core = self.make_core(decision_model=model)
        request, stage, op = self.op(), self.op(), self.op()
        with CoreService(core) as service:
            service.request("birth_submit", request_id=request, intent="create_member")
            member = service.request("birth_approve", request_id=request, operation_id=self.op())["result"]["member_id"]
            fields = {"member_id": member, "intent": "terminate"}
            service.request("termination_stage_a", operation_id=stage, **fields)
            with patch.object(core.humans, "is_active", side_effect=lambda *_: active):
                denied = service.request("termination_stage_b", stage_a_id=stage, operation_id=op, **fields)
            self.assertEqual(denied["reason"], "human_not_authorized")
            self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "refused")
            replay = service.request("termination_stage_b", stage_a_id=stage, operation_id=op, **fields)
            self.assertEqual(replay["reason"], "human_not_authorized")
            self.assertEqual(sum(c["purpose"] == "termination_recheck" for c in model.calls), 1)

    def test_broker_phases_do_not_spend_the_acknowledgement_wait_or_publish_secrets(self):
        calls = []
        _, core = self.make_core()
        op = self.op()

        def host(action, **kwargs):
            calls.append(action)
            pending = service.request("lookup", operation_id=op)
            self.assertEqual(pending["reason"], "operation_pending", pending)
            self.assertNotIn("privateuser", str(pending))
            time.sleep(.32)
            return {"status": "known", "reason": None, "result": {"linux_uid": 40312,
                                                                   "initial_password": "one-time-secret"}}

        with CoreService(core, account_host=host) as service, patch(
                "reef.core._impl.service._CONTROL_WAIT_SECONDS", .35):
            issued = service.request("human_provision", display_name="Private", login_name="privateuser",
                                     operation_id=op)
            self.assertEqual(issued["status"], "known", issued)
            self.assertEqual(issued["result"]["initial_password"], "one-time-secret")
            replay = service.request("human_provision", display_name="Private", login_name="privateuser",
                                     operation_id=op)
            self.assertEqual(replay["status"], "known", replay)
            self.assertNotIn("initial_password", replay["result"])
            self.assertEqual(calls, ["prepare", "issue"])
        _, core = self.make_core()
        with CoreService(core) as service:
            receipt = service.request("lookup", operation_id=op)
            self.assertEqual(receipt["result"]["state"], "settled")
            self.assertNotIn("one-time-secret", str(receipt))

    def test_deferred_stage_b_identifies_the_request_and_retains_the_reason(self):
        def choose(purpose, projection, candidates):
            return "defer" if purpose == "termination_recheck" else candidates[0]["id"]

        _, core = self.make_core(decision_model=_ScriptedDecisionModel(choose))
        request, stage_a, stage_b = self.op(), self.op(), self.op()
        with self.serving(core) as (_, client):
            client.request("birth_submit", request_id=request, intent="create_member")
            approved = client.request("birth_approve", request_id=request, operation_id=self.op())
            member = approved["result"]["member_id"]
            client.request("termination_stage_a", member_id=member, operation_id=stage_a, intent="terminate")
            deferred = client.request("termination_stage_b", member_id=member, operation_id=stage_b,
                                      stage_a_id=stage_a, intent="terminate")
            self.assertEqual(deferred["status"], "known", deferred)
            self.assertEqual(deferred["result"]["state"], "deferred")
            self.assertEqual(deferred["result"].get("action"), "termination_stage_b")
            self.assertEqual(deferred["result"].get("member_id"), member)
            original = client.request("lookup", operation_id=stage_b)["result"]
            self.assertEqual(original["outcome"]["domain_state"], "deferred")
            self.assertEqual(original["outcome"]["reason"], deferred["reason"])

    def test_lost_service_index_still_finds_only_confirmed_original_decisions(self):
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        request = self.op()
        decisions = {}
        with self.serving(core) as (service, client):
            def dispatch(action, /, **args):
                operation = self.op()
                decisions[operation] = action
                reply = client.request(action, **args, operation_id=operation)
                self.assertEqual(reply["status"], "known", reply)
                return reply["result"]

            stranger = dispatch("human_add", display_name="External", linux_uid=2186)["human"]["human_id"]
            with patch.object(service, "_domain_reply", side_effect=lambda _owner, _action, _args, reply: reply):
                client.request("birth_submit", request_id=request, intent="create_member", display_name="Example")
                dispatch("birth_precheck", request_id=request)
                dispatch("birth_reorder", request_id=request)
                member = dispatch("birth_approve", request_id=request)["member_id"]
                dispatch("lifecycle_control", action="suspend", member_id=member, reason="Private intent",
                         scope="member_execution", expires_at_ns=self.now + 60_000_000_000)
                dispatch("governance_change", action="set_public_rule", value={"text": "Private intent"})
                dispatch("retained_storage_configure", capacity_bytes=1000000, alert_remaining_bytes=1000)
        _, core = self.make_core(decision_model=_ScriptedDecisionModel())
        with self.serving(core) as (service, client):
            for op, action in decisions.items():
                with self.subTest(action=action):
                    hidden = service.request_as(stranger, "lookup", operation_id=op)
                    self.assertEqual(hidden["reason"], "operation_not_found")
                    observed = client.request("lookup", operation_id=op)
                    self.assertEqual(observed["status"], "known", observed)
                    row = observed["result"]
                    self.assertEqual((row["operation_id"], row["action"], row["state"]), (op, action, "settled"))
                    self.assertNotIn("Private intent", str(row))
                    self.assertNotIn("Example", str(row))
                    if action == "governance_change":
                        self.assertFalse(row["outcome"]["policy_applied"])
            control = next(op for op, action in decisions.items() if action == "lifecycle_control")
            with core._decisions._database(write=True) as db:
                db.execute("UPDATE operations SET fingerprint=? WHERE operation_id=?", ("f" * 64, control))
            self.assertEqual(client.request("lookup", operation_id=control)["status"], "unknown")

    @contextmanager
    def serving(self, core):
        """Run a real AF_UNIX CoreService + CoreServiceClient on Linux, else direct service."""
        use_socket = (
            sys.platform.startswith("linux")
            and hasattr(socket, "SO_PEERCRED")
            and hasattr(os, "geteuid")
            and os.geteuid() != 0
        )
        with CoreService(core) as service:
            if not use_socket:
                yield service, service
                return
            stop, errors = threading.Event(), []

            def serve():
                try:
                    service.serve_forever(stop_event=stop)
                except BaseException as error:
                    errors.append(error)

            worker = threading.Thread(target=serve, name="test-lifecycle-socket")
            worker.start()
            try:
                client = CoreServiceClient(core.root, timeout_seconds=5)
                deadline = time.monotonic() + 5
                ready = False
                while time.monotonic() < deadline and not errors:
                    try:
                        ready = client.request("snapshot")["status"] == "known"
                    except (FileNotFoundError, PermissionError):
                        pass
                    if ready:
                        break
                    time.sleep(0.01)
                self.assertTrue(ready, "Service did not start: " + repr(errors))
                yield service, client
            finally:
                stop.set()
                worker.join(5)
                self.assertFalse(worker.is_alive(), "Service listener did not stop")
                self.assertEqual(errors, [], "Service listener failed")

    def _assert_no_note_leaks(self, root, service, client, secrets):
        """Assert neither note body appears in snapshot, events, birth_status, or SQLite stores."""
        snap = client.request("snapshot")
        self.assertEqual(snap["status"], "known", snap)
        cursor = snap["result"]["cursor"]
        events = client.request("events", cursor={"epoch": cursor["epoch"], "after": 0})
        self.assertEqual(events["status"], "known", events)
        status_all = client.request("birth_status")
        self.assertEqual(status_all["status"], "known", status_all)

        serialized = [
            json.dumps(snap, sort_keys=True),
            json.dumps(events, sort_keys=True),
            json.dumps(status_all, sort_keys=True),
        ]
        for req in status_all["result"]["requests"]:
            one = client.request("birth_status", request_id=req["request_id"])
            self.assertEqual(one["status"], "known", one)
            serialized.append(json.dumps(one, sort_keys=True))

        service_db = root / "service" / "receipts.sqlite3"
        if service_db.exists():
            with closing(sqlite3.connect(service_db)) as db:
                for table in ("receipts", "events"):
                    rows = db.execute(f"SELECT * FROM {table}").fetchall()
                    serialized.append(repr(rows))
            serialized.append(service_db.read_bytes().decode("latin1"))

        decision_db = root / "decisions" / "lifecycle.sqlite3"
        if decision_db.exists():
            with closing(sqlite3.connect(decision_db)) as db:
                for table in ("operations", "birth_operations", "birth_requests",
                              "birth_events", "lifecycle_events"):
                    if db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                    ).fetchone():
                        rows = db.execute(f"SELECT * FROM {table}").fetchall()
                        serialized.append(repr(rows))
            serialized.append(decision_db.read_bytes().decode("latin1"))

        combined = "\n".join(serialized)
        for secret in secrets:
            self.assertNotIn(secret, combined)

    def test_birth_two_step_workflow_exclusions_and_privacy_isolation(self):
        phase = {"defer_once": True}

        def choose(purpose, projection, candidates):
            if purpose == "birth_precheck" and phase["defer_once"]:
                phase["defer_once"] = False
                return "defer"
            return candidates[0]["id"]

        backend = _ScriptedDecisionModel(choose)
        root, core = self.make_core("birth-flow", decision_model=backend)
        initial_secret = "SUPER-PRIVATE-INITIAL-NOTE-BODY-98765"
        reviewer_secret = "HUMAN-ONLY-REVIEWER-NOTE-BODY-54321"
        withdraw_initial = "WITHDRAW-INITIAL-SECRET-11111"
        withdraw_reviewer = "WITHDRAW-REVIEWER-SECRET-22222"

        with self.serving(core) as (service, client):
            # Client cannot forge actor or pass bad request_id / missing intent.
            for bad_args in (
                {"request_id": self.op(), "intent": "create_member", "actor": {"kind": "member", "member_id": "a" * 32}},
                {"request_id": "not-hex", "intent": "create_member"},
                {"request_id": self.op()},
            ):
                bad = client.request("birth_submit", **bad_args)
                self.assertEqual(bad["status"], "rejected", bad)
                self.assertEqual(bad["reason"], "invalid_service_request", bad)

            # Excluded fields pass through and preserve exact BirthRequestStore exclusion reasons.
            for extra, expected in (
                ({"lifelong_goal": "rule world"}, "birth_goal_or_personality_excluded"),
                ({"model": "gpt-5", "api_key": "sk-never"}, "birth_model_or_credential_excluded"),
                ({"copy_from": "a" * 32}, "birth_copy_or_inheritance_excluded"),
                ({"storage_bytes": 9999999}, "birth_manual_quota_excluded"),
                ({"unexpected_field": "nope"}, "birth_field_not_permitted"),
            ):
                rej = client.request("birth_submit", request_id=self.op(), intent="create_member", **extra)
                self.assertEqual(rej["status"], "rejected", rej)
                self.assertEqual(rej["reason"], expected, rej)

            non_create = client.request("birth_submit", request_id=self.op(), intent="casual chat")
            self.assertEqual(non_create["status"], "rejected", non_create)
            self.assertEqual(non_create["reason"], "birth_intent_required", non_create)

            # Submit r1: first precheck deferred -> explicit birth_precheck queues it.
            r1 = self.op()
            sub1 = client.request(
                "birth_submit",
                request_id=r1,
                intent="create_member",
                display_name="Ada",
                initial_note=initial_secret,
                reviewer_note=reviewer_secret,
            )
            self.assertEqual(sub1["status"], "known", sub1)
            self.assertEqual(sub1["result"]["birth_state"], "submitted", sub1)

            pre1 = client.request("birth_precheck", request_id=r1, operation_id=self.op())
            self.assertEqual(pre1["status"], "known", pre1)
            self.assertEqual(pre1["result"]["birth_state"], "queued", pre1)

            # Submit r2 (to reorder & withdraw) and r3 (to reject).
            r2, r3 = self.op(), self.op()
            sub2 = client.request(
                "birth_submit", request_id=r2, intent="create_member", display_name="Second",
                initial_note=withdraw_initial, reviewer_note=withdraw_reviewer,
            )
            self.assertEqual(sub2["result"]["birth_state"], "queued", sub2)
            sub3 = client.request(
                "birth_submit", request_id=r3, intent="create_member", display_name="Third",
            )
            self.assertEqual(sub3["result"]["birth_state"], "queued", sub3)

            # Reorder queue: promote r2 to front.
            reordered = client.request("birth_reorder", operation_id=self.op(), request_id=r2)
            self.assertEqual(reordered["status"], "known", reordered)
            self.assertEqual(reordered["result"]["queue"][0], r2)

            # Clock stop: fixed in_reef channel; rejects client-supplied channel; never commits.
            bad_channel = client.request("birth_clock_stop", request_id=r1, operation_id=self.op(), channel="email_reply")
            self.assertEqual(bad_channel["reason"], "invalid_service_request", bad_channel)
            stopped = client.request("birth_clock_stop", request_id=r1, operation_id=self.op())
            self.assertEqual(stopped["status"], "known", stopped)
            self.assertFalse(stopped["result"]["committed"])
            self.assertEqual(stopped["result"]["channel"], "in_reef")

            # Withdraw r2 and reject r3 (rejecting non-normalized free-form reason).
            w2 = client.request("birth_withdraw", request_id=r2, operation_id=self.op())
            self.assertEqual(w2["status"], "known", w2)
            self.assertEqual(w2["result"]["birth_state"], "withdrawn")
            bad_reason = client.request("birth_reject", request_id=r3, operation_id=self.op(), reason="Private text!")
            self.assertEqual(bad_reason["reason"], "invalid_service_request", bad_reason)
            rej3 = client.request("birth_reject", request_id=r3, operation_id=self.op(), reason="not_needed_now")
            self.assertEqual(rej3["status"], "known", rej3)
            self.assertEqual(rej3["result"]["birth_state"], "rejected")

            # On-demand reviewer_note read succeeds, while snapshot / birth_status / SQLite stay clean.
            rev_read = client.request("birth_reviewer_note_read", request_id=r1)
            self.assertEqual(rev_read["status"], "known", rev_read)
            self.assertEqual(rev_read["result"]["reviewer_note"], reviewer_secret)
            self.assertEqual(rev_read["result"]["state"], "queued")

            # Snapshot reports non-private birth queue counts & paused mailbox state.
            # Rejected count includes the 6 rejected submissions above plus explicit birth_reject of r3.
            snap = client.request("snapshot")["result"]
            self.assertEqual(snap["births"]["queue"], [r1])
            self.assertEqual(snap["births"]["counts"]["queued"], 1)
            self.assertEqual(snap["births"]["counts"]["withdrawn"], 1)
            self.assertEqual(snap["births"]["counts"]["rejected"], 7)
            self.assertFalse(snap["births"]["mailbox_configured"])
            self.assertEqual(snap["lifecycle"]["reminders"]["state"], "paused_unconfigured")
            self.assertFalse(snap["lifecycle"]["reminders"]["timeout_clock_started"])

            # Check zero leakage before commit.
            self._assert_no_note_leaks(
                root, service, client,
                [initial_secret, reviewer_secret, withdraw_initial, withdraw_reviewer],
            )
            self.assertNotIn(initial_secret, json.dumps(backend.calls))
            self.assertNotIn(reviewer_secret, json.dumps(backend.calls))

            # Step 2: Explicit approval commits r1.
            approved = client.request("birth_approve", request_id=r1, operation_id=self.op())
            self.assertEqual(approved["status"], "known", approved)
            self.assertEqual(approved["result"]["birth_state"], "committed")
            self.assertTrue(approved["result"]["creator_rights_ended"])
            member_id = approved["result"]["member_id"]
            self.assertIsNotNone(member_id)

            # Reviewer note stays readable after commit until explicitly deleted.
            rev_after = client.request("birth_reviewer_note_read", request_id=r1)
            self.assertEqual(rev_after["result"]["reviewer_note"], reviewer_secret)
            deleted_note = client.request("birth_reviewer_note_delete", request_id=r1, operation_id=self.op())
            self.assertEqual(deleted_note["status"], "known", deleted_note)
            self.assertTrue(deleted_note["result"]["deleted"])
            rev_gone = client.request("birth_reviewer_note_read", request_id=r1)
            self.assertIsNone(rev_gone["result"]["reviewer_note"])
            self.assertTrue(rev_gone["result"]["reviewer_note_discarded"])

            # Check zero leakage after commit & reviewer_note deletion.
            self._assert_no_note_leaks(
                root, service, client,
                [initial_secret, reviewer_secret, withdraw_initial, withdraw_reviewer],
            )

            # Delete completed non-private birth record.
            deleted_rec = client.request("birth_record_delete", request_id=r1, operation_id=self.op())
            self.assertEqual(deleted_rec["status"], "known", deleted_rec)
            self.assertTrue(deleted_rec["result"]["deleted"])
            missing_rec = client.request("birth_status", request_id=r1)
            self.assertEqual(missing_rec["status"], "unknown")
            self.assertEqual(missing_rec["reason"], "birth_request_not_found")

    def test_termination_followups_require_the_same_stage_a(self):
        _, core = self.make_core()
        with self.serving(core) as (_, client):
            request_id = self.op()
            client.request("birth_submit", request_id=request_id, intent="create_member")
            approved = client.request("birth_approve", request_id=request_id, operation_id=self.op())
            member = approved["result"]["member_id"]

            def begin():
                operation = self.op()
                reply = client.request("termination_stage_a", member_id=member,
                                       operation_id=operation, intent="terminate")
                self.assertEqual(reply["result"]["stage_a_id"], operation)
                return operation

            original = begin()
            withdrawn = client.request("termination_withdraw", member_id=member,
                                       operation_id=self.op(), stage_a_id=original)
            self.assertEqual(withdrawn["status"], "known", withdrawn)
            current = begin()
            snapshot = client.request("snapshot")["result"]
            self.assertEqual(snapshot["members"][0]["lifecycle"]["stage_a_id"], current)
            for action in ("termination_stage_b", "termination_withdraw", "termination_clock_stop"):
                extra = {"intent": "terminate"} if action == "termination_stage_b" else {}
                for invalid in ({}, {"stage_a_id": "not-an-id"}, {"stage_a_id": "A" * 32}):
                    with self.subTest(action=action, invalid=invalid):
                        reply = client.request(action, member_id=member, operation_id=self.op(),
                                               **extra, **invalid)
                        self.assertEqual(reply["reason"], "invalid_service_request", reply)
                stale = client.request(action, member_id=member, operation_id=self.op(),
                                       stage_a_id=original, **extra)
                self.assertEqual(stale["status"], "rejected", stale)
                self.assertEqual(stale["reason"], "termination_intent_mismatch", stale)
                status = client.request("lifecycle_status", member_id=member)["result"]
                self.assertEqual(status["termination"]["stage"], "stage_a")
                self.assertEqual(status["termination"]["stage_a_id"], current)
                self.assertIsNone(status["termination"]["reminder"]["clock_stopped_at_ns"])

    def test_socket_accepts_emergency_stop_while_stage_b_waits_for_laya(self):
        reviewing, release = threading.Event(), threading.Event()

        def choose(purpose, projection, candidates):
            if purpose == "termination_recheck":
                reviewing.set()
                return "pass" if release.wait(10) else "defer"
            return candidates[0]["id"]

        root, core = self.make_core(decision_model=_ScriptedDecisionModel(choose))
        with self.serving(core) as (_, client):
            if not isinstance(client, CoreServiceClient):
                self.skipTest("Requires the non-root Linux service socket")
            request_id = self.op()
            client.request("birth_submit", request_id=request_id, intent="create_member")
            approved = client.request("birth_approve", request_id=request_id, operation_id=self.op())
            member = approved["result"]["member_id"]
            stage_a = self.op()
            started = client.request("termination_stage_a", member_id=member,
                                     operation_id=stage_a, intent="terminate")
            self.assertEqual(started["status"], "known", started)
            confirmation = dict(member_id=member, operation_id=self.op(), stage_a_id=stage_a,
                                intent="terminate")
            results = []

            def confirm():
                results.append(client.request("termination_stage_b", **confirmation))

            caller = threading.Thread(target=confirm)
            caller.start()
            try:
                self.assertTrue(reviewing.wait(3))
                other = CoreServiceClient(root, timeout_seconds=2)
                replay = other.request("termination_stage_a", member_id=member,
                                       operation_id=stage_a, intent="terminate")
                self.assertEqual(replay, started)
                with patch("reef.core._impl.service._MAX_STAGE_B_REVIEWS", 1):
                    retry = other.request("termination_stage_b", **confirmation)
                    self.assertEqual(retry["status"], "unknown", retry)
                    self.assertEqual(retry["reason"], "termination_review_busy", retry)
                stop = other.request(
                    "lifecycle_control", action="emergency_stop", member_id=member,
                    operation_id=self.op(), reason="urgent stop", scope="member_execution",
                    expires_at_ns=self.now + 60_000_000_000,
                )
                self.assertEqual(stop["status"], "known", stop)
                self.assertTrue(stop["result"]["effective"])
            finally:
                release.set()
                caller.join(5)
            self.assertFalse(caller.is_alive())
            self.assertEqual(results[0]["status"], "rejected", results)
            self.assertEqual(results[0]["reason"], "decision_snapshot_changed", results)
            self.assertEqual(client.request("termination_stage_b", **confirmation), results[0])
            status = client.request("lifecycle_status", member_id=member)["result"]
            self.assertEqual(status["termination"]["stage"], "stage_a")

    def test_lifecycle_control_termination_deletion_storage_and_governance(self):
        backend = _ScriptedDecisionModel()
        root, core = self.make_core("lifecycle-flow", decision_model=backend)

        with self.serving(core) as (service, client):
            # Create member through service birth flow.
            rid = self.op()
            self.assertEqual(
                client.request("birth_submit", request_id=rid, intent="create_member", display_name="Beacon")["status"],
                "known",
            )
            member_id = client.request("birth_approve", request_id=rid, operation_id=self.op())["result"]["member_id"]

            # Direct named-human containment (emergency_stop / suspend / isolate).
            bad_actor = client.request(
                "lifecycle_control", action="emergency_stop", member_id=member_id, operation_id=self.op(),
                reason="forged", scope="member_execution", expires_at_ns=self.now + 10_000,
                actor={"kind": "core", "situation": "unrecoverable_failure"},
            )
            self.assertEqual(bad_actor["reason"], "invalid_service_request", bad_actor)

            expiry = self.now + 60_000_000_000
            stop_op = self.op()
            stopped = client.request(
                "lifecycle_control", action="emergency_stop", member_id=member_id, operation_id=stop_op,
                reason="operator check", scope="member_execution", expires_at_ns=expiry,
            )
            self.assertEqual(stopped["status"], "known", stopped)
            self.assertEqual(stopped["result"]["state"], "executed")
            self.assertFalse(stopped["result"]["model_consulted"])

            # Snapshot & lifecycle_status reflect active control.
            status = client.request("lifecycle_status", member_id=member_id)["result"]
            self.assertTrue(status["admissions_closed"])
            self.assertEqual(len(status["controls"]), 1)
            snap = client.request("snapshot")["result"]
            self.assertEqual(len(snap["lifecycle"]["active_controls"]), 1)
            self.assertEqual(snap["lifecycle"]["active_controls"][0]["operation_id"], stop_op)
            self.assertEqual(snap["members"][0]["lifecycle"]["active_control_count"], 1)

            # Expire stop, test termination Stage A -> clock_stop -> withdraw -> Stage A -> Stage B.
            self.now = expiry + 1
            bad_intent = client.request(
                "termination_stage_a", member_id=member_id, operation_id=self.op(), intent="casual chat",
            )
            self.assertEqual(bad_intent["status"], "rejected")
            self.assertEqual(bad_intent["reason"], "termination_intent_required")

            sa1 = client.request(
                "termination_stage_a", member_id=member_id, operation_id=self.op(), intent="terminate",
            )
            self.assertEqual(sa1["status"], "known", sa1)
            self.assertEqual(sa1["result"]["stage"], "stage_a")
            snap_sa = client.request("snapshot")["result"]
            self.assertEqual(snap_sa["lifecycle"]["terminations"]["stage_a_member_ids"], [member_id])

            # Clock stop on Stage A uses fixed in_reef channel and never commits Stage B.
            clock_id = self.op()
            t_stop = client.request("termination_clock_stop", member_id=member_id, operation_id=clock_id,
                                    stage_a_id=sa1["result"]["stage_a_id"])
            self.assertEqual(t_stop["status"], "known", t_stop)
            self.assertFalse(t_stop["result"]["committed"])
            self.assertEqual(t_stop["result"]["channel"], "in_reef")
            self.now += 1000
            self.assertEqual(client.request(
                "termination_clock_stop", member_id=member_id, operation_id=clock_id,
                stage_a_id=sa1["result"]["stage_a_id"],
            ), t_stop)
            self.assertEqual(client.request(
                "termination_withdraw", member_id=member_id, operation_id=clock_id,
                stage_a_id=sa1["result"]["stage_a_id"],
            )["reason"], "operation_conflict")

            # Withdraw before Stage B reopens admission.
            withdrawn = client.request("termination_withdraw", member_id=member_id, operation_id=self.op(),
                                       stage_a_id=sa1["result"]["stage_a_id"])
            self.assertEqual(withdrawn["status"], "known", withdrawn)
            self.assertEqual(withdrawn["result"]["stage"], "withdrawn")
            self.assertFalse(client.request("lifecycle_status", member_id=member_id)["result"]["admissions_closed"])

            # Re-enter Stage A and commit Stage B.
            sa2 = client.request("termination_stage_a", member_id=member_id, operation_id=self.op(),
                                 intent="terminate")
            self.assertEqual(sa2["status"], "known", sa2)
            bad_b_intent = client.request(
                "termination_stage_b", member_id=member_id, operation_id=self.op(), intent="not terminate",
                stage_a_id=sa2["result"]["stage_a_id"],
            )
            self.assertEqual(bad_b_intent["reason"], "termination_intent_required")
            sb = client.request(
                "termination_stage_b", member_id=member_id, operation_id=self.op(), intent="terminate",
                stage_a_id=sa2["result"]["stage_a_id"],
            )
            self.assertEqual(sb["status"], "known", sb)
            self.assertTrue(sb["result"]["termination_decided"])
            self.assertFalse(sb["result"]["execution_confirmed_stopped"])
            self.assertEqual(sb["result"]["record"]["data_decision"], "sealed_indefinitely")

            snap_sealed = client.request("snapshot")["result"]
            self.assertEqual(snap_sealed["lifecycle"]["terminations"]["sealed_member_ids"], [member_id])
            self.assertEqual(snap_sealed["members"][0]["lifecycle"]["termination_stage"], "sealed")

            # Deletion scheduling blocked before authorization, then succeeds after authorization.
            unauth_sched = client.request(
                "deletion_schedule", member_id=member_id, scope="sealed_member", operation_id=self.op(),
            )
            self.assertEqual(unauth_sched["reason"], "deletion_not_authorized", unauth_sched)
            auth_del = client.request(
                "deletion_authorize", member_id=member_id, scope="sealed_member", operation_id=self.op(),
            )
            self.assertEqual(auth_del["status"], "known", auth_del)
            self.assertFalse(auth_del["result"]["deleted"])
            sched_del = client.request(
                "deletion_schedule", member_id=member_id, scope="sealed_member", operation_id=self.op(),
            )
            self.assertEqual(sched_del["status"], "known", sched_del)
            self.assertFalse(sched_del["result"]["deleted"])

            # Retained storage configure & observed release (B62).
            cfg = client.request(
                "retained_storage_configure", capacity_bytes=100_000,
                alert_remaining_bytes=99_999, operation_id=self.op(),
            )
            self.assertEqual(cfg["status"], "known", cfg)
            self.assertTrue(cfg["result"]["alert"])
            snap_ret = client.request("snapshot")["result"]
            self.assertTrue(snap_ret["lifecycle"]["retained_storage"]["alert"])
            self.assertEqual(snap_ret["lifecycle"]["retained_storage"]["capacity_bytes"], 100_000)

            released = client.request(
                "retained_storage_release", kind="sealed_member", reference=member_id,
                released_bytes=10_000_000, operation_id=self.op(),
            )
            self.assertEqual(released["status"], "known", released)

            # Host admission freeze + restore_resource_admissions (B64).
            core._freeze_host_admissions(self.op())
            self.assertTrue(client.request("snapshot")["result"]["lifecycle"]["retained_storage"]["admission_frozen"])
            not_safe = client.request(
                "resource_admissions_restore",
                measurement={"source": "operator_check", "observed_at_ns": self.now, "safe_headroom": False},
                operation_id=self.op(),
            )
            self.assertEqual(not_safe["reason"], "safe_headroom_not_observed", not_safe)
            restored = client.request(
                "resource_admissions_restore",
                measurement={"source": "operator_check", "observed_at_ns": self.now, "safe_headroom": True},
                operation_id=self.op(),
            )
            self.assertEqual(restored["status"], "known", restored)
            self.assertFalse(restored["result"]["admission_frozen"])

            # Owner-only governance (B67): owner rule succeeds, transfer/expand refused.
            gov_ok = client.request(
                "governance_change", action="set_public_rule", operation_id=self.op(),
                value={"rule": "v1_owner_only"},
            )
            self.assertEqual(gov_ok["status"], "known", gov_ok)
            self.assertEqual(gov_ok["result"]["maintainer"], self.principal)
            for forbidden in ("transfer_role", "expand_authority"):
                gov_no = client.request(
                    "governance_change", action=forbidden, operation_id=self.op(),
                    value={"target": "backup"},
                )
                self.assertEqual(gov_no["status"], "rejected", gov_no)
                self.assertEqual(gov_no["reason"], "governance_change_not_permitted")

    def test_b46_private_state_loss_and_b17_sealed_guard_via_service(self):
        root, core = self.make_core("b46-service", decision_model=None)

        with self.serving(core) as (service, client):
            def birth(name):
                rid = self.op()
                self.assertEqual(
                    client.request("birth_submit", request_id=rid, intent="create_member", display_name=name)["status"],
                    "known",
                )
                return client.request("birth_approve", request_id=rid, operation_id=self.op())["result"]["member_id"]

            active_id = birth("Survivor")
            sealed_id = birth("Sealed")

            # Seal sealed_id.
            sa = client.request("termination_stage_a", member_id=sealed_id, operation_id=self.op(),
                                intent="terminate")
            self.assertEqual(sa["status"], "known", sa)
            self.assertEqual(
                client.request("termination_stage_b", member_id=sealed_id, operation_id=self.op(),
                               stage_a_id=sa["result"]["stage_a_id"], intent="terminate")["status"],
                "known",
            )

            # Simulate total private-state loss on both members.
            shutil.rmtree(root / "members" / "private" / active_id)
            shutil.rmtree(root / "members" / "private" / sealed_id)

            inspected = client.request("private_state_inspect", member_id=active_id)
            self.assertEqual(inspected["status"], "known", inspected)
            self.assertTrue(inspected["result"]["loss_detected"])
            self.assertTrue(inspected["result"]["continuation_permitted"])

            inspected_sealed = client.request("private_state_inspect", member_id=sealed_id)
            self.assertEqual(inspected_sealed["status"], "known", inspected_sealed)
            self.assertTrue(inspected_sealed["result"]["b17_sealed"])
            self.assertFalse(inspected_sealed["result"]["continuation_permitted"])

            # Continue active member with explicit idempotent operation_id.
            self.now += 50_000
            cont_op = self.op()
            continued = client.request("state_loss_continue", member_id=active_id, operation_id=cont_op)
            self.assertEqual(continued["status"], "known", continued)
            self.assertEqual(continued["result"]["member_id"], active_id)
            self.assertTrue(continued["result"]["identity_preserved"])
            self.assertFalse(continued["result"]["is_fresh_birth"])
            self.assertFalse(continued["result"]["reconstructed_private_state"])
            self.assertEqual(continued["result"]["disclosure"]["detected_at_ns"], self.now)

            # Idempotent retry returns the exact same receipt.
            self.assertEqual(
                client.request("state_loss_continue", member_id=active_id, operation_id=cont_op),
                continued,
            )

            # Disclosures query and snapshot summary match.
            disclosures = client.request("state_loss_disclosures", member_id=active_id)
            self.assertEqual(disclosures["status"], "known", disclosures)
            self.assertEqual(len(disclosures["result"]["disclosures"]), 1)
            self.assertEqual(disclosures["result"]["continuation_state"], "post_total_state_loss")

            snap = client.request("snapshot")["result"]
            self.assertEqual(snap["lifecycle"]["state_loss"]["affected_member_count"], 1)
            self.assertEqual(snap["lifecycle"]["state_loss"]["total_disclosure_count"], 1)
            self.assertEqual(snap["lifecycle"]["state_loss"]["affected_member_ids"], [active_id])
            by_member = {row["member_id"]: row for row in snap["members"]}
            self.assertEqual(by_member[active_id]["lifecycle"]["state_loss"]["disclosure_count"], 1)
            self.assertEqual(by_member[active_id]["lifecycle"]["state_loss"]["continuation_state"], "post_total_state_loss")

            # B17: sealed member is strictly refused and never revived.
            denied = client.request("state_loss_continue", member_id=sealed_id, operation_id=self.op())
            self.assertEqual(denied["status"], "rejected", denied)
            self.assertEqual(denied["reason"], "termination_committed")
            self.assertFalse(denied["result"]["revived"])
            self.assertTrue(denied["result"]["b17_enforced"])
            self.assertFalse((root / "members" / "private" / sealed_id).exists())

    def test_repeated_delivery_failures_back_off_across_restart_without_starting_clocks(self):
        attempts = []

        def sender(message):
            attempts.append(message["template_id"])
            if len(attempts) <= 4:
                raise OSError("private transport failure")

        _, core = self.make_core(reminder_sender=sender)
        first, waiting = self.op(), self.op()
        minute = 60 * 10**9
        with CoreService(core) as service:
            service.request("birth_submit", request_id=first, intent="create_member", display_name="First")
            member = service.request("birth_approve", request_id=first, operation_id=self.op())["result"]["member_id"]
            service.request("termination_stage_a", member_id=member, operation_id=self.op(), intent="terminate")
            service.request("birth_submit", request_id=waiting, intent="create_member", display_name="Waiting")
            self.now += BIRTH_REMINDER_WAIT_NS
            service.poll_reminders()
            self.assertEqual(len(attempts), 2)
        _, reopened = self.make_core(reminder_sender=sender)
        with CoreService(reopened) as service:
            self.now += minute
            status = service.poll_reminders()["result"]["status"]
            self.assertEqual(len(attempts), 2)
            self.assertEqual(status["retry_pending_count"], 2)
            self.now += minute
            service.poll_reminders()
            self.assertEqual(len(attempts), 4)
            self.now += 3 * minute
            status = service.poll_reminders()["result"]["status"]
            self.assertEqual(len(attempts), 4)
            self.assertEqual(status["delivery_failure_count"], 4)
            birth = service.request("birth_status", request_id=waiting)["result"]
            self.assertFalse(birth["request"]["reminder"]["clock_active"])
            self.assertEqual(sum(event["stage"] == "reminder_failed" for event in birth["events"]), 1)
            self.assertNotIn("private transport failure", str(birth))
            self.now += minute
            status = service.poll_reminders()["result"]["status"]
            self.assertEqual(status["retry_pending_count"], 0)
            self.assertEqual((status["birth_sent_count"], status["termination_sent_count"]), (1, 1))
            self.assertTrue(service.request("lifecycle_status", member_id=member)["result"]
                            ["termination"]["reminder"]["clock_active"])

    def test_low_disk_keeps_human_containment_available_and_refuses_routine_growth(self):
        _, core = self.make_core()
        with CoreService(core) as service:
            rid = self.op()
            service.request("birth_submit", request_id=rid, intent="create_member", display_name="Existing")
            member = service.request("birth_approve", request_id=rid, operation_id=self.op())["result"]["member_id"]
            with patch("shutil.disk_usage", side_effect=OSError("unknown")):
                blocked = service.request("birth_submit", request_id=self.op(), intent="create_member",
                                          display_name="Blocked")
                self.assertEqual(blocked["reason"], "lifecycle_storage_pressure")
                for action in ("emergency_stop", "suspend", "isolate"):
                    args = dict(member_id=member, operation_id=self.op(), action=action, reason="Stop",
                                scope="member_execution", expires_at_ns=self.now + 60 * 10**9)
                    control = service.request("lifecycle_control", **args)
                    self.assertEqual(control["status"], "known", control)
                    self.assertTrue(control["result"]["effective"])
                    self.assertEqual(control, service.request("lifecycle_control", **args))
            self.assertTrue(service.request("lifecycle_status", member_id=member)["result"]["admissions_closed"])

    def test_background_reminder_hook_paused_mailbox_and_exception_resilience(self):
        root, core = self.make_core("reminders-paused", decision_model=None, reminder_sender=None)
        with CoreService(core) as service:
            # Create one queued birth and one Stage-A termination while mailbox is unconfigured (B54).
            rid_queued = self.op()
            self.assertEqual(
                service.request("birth_submit", request_id=rid_queued, intent="create_member",
                                display_name="WaitingBirth")["result"]["birth_state"],
                "queued",
            )
            rid_term = self.op()
            service.request("birth_submit", request_id=rid_term, intent="create_member", display_name="WaitingTerm")
            member_id = service.request("birth_approve", request_id=rid_term, operation_id=self.op())["result"]["member_id"]
            service.request("termination_stage_a", member_id=member_id, operation_id=self.op(), intent="terminate")

            # Advance clock well past both 24h reminder wait and 7-day timeout.
            self.now += max(BIRTH_REMINDER_WAIT_NS, TERMINATION_REMINDER_WAIT_NS) + max(
                BIRTH_TIMEOUT_WAIT_NS, TERMINATION_TIMEOUT_WAIT_NS,
            ) + 86400 * 1_000_000_000

            polled = service.poll_reminders()
            self.assertEqual(polled["status"], "known", polled)
            self.assertFalse(polled["result"]["birth"]["mailbox_configured"])
            self.assertEqual(polled["result"]["birth"]["ready_request_ids"], [rid_queued])
            self.assertEqual(polled["result"]["birth"]["sent_request_ids"], [])
            self.assertEqual(polled["result"]["birth"]["timed_out_request_ids"], [])
            self.assertFalse(polled["result"]["termination"]["mailbox_configured"])
            self.assertEqual(polled["result"]["termination"]["ready_member_ids"], [member_id])
            self.assertEqual(polled["result"]["termination"]["sent_member_ids"], [])
            self.assertEqual(polled["result"]["termination"]["timed_out_member_ids"], [])

            # Neither birth nor Stage A was silently withdrawn or started a 7-day clock.
            self.assertEqual(service.request("birth_status", request_id=rid_queued)["result"]["request"]["state"], "queued")
            self.assertFalse(service.request("birth_status", request_id=rid_queued)["result"]["request"]["reminder"]["clock_active"])
            self.assertEqual(service.request("lifecycle_status", member_id=member_id)["result"]["termination"]["stage"], "stage_a")
            self.assertFalse(service.request("lifecycle_status", member_id=member_id)["result"]["termination"]["reminder"]["clock_active"])

            snap = service.request("snapshot")["result"]
            self.assertFalse(snap["lifecycle"]["reminders"]["mailbox_configured"])
            self.assertEqual(snap["lifecycle"]["reminders"]["state"], "paused_unconfigured")
            self.assertFalse(snap["lifecycle"]["reminders"]["timeout_clock_started"])
            self.assertEqual(snap["lifecycle"]["reminders"]["last_evaluation"]["state"], "evaluated")

            # Exception inside reminder evaluation does not crash loop or release execution lock.
            with patch.object(core, "evaluate_birth_reminders", side_effect=RuntimeError("transient error")):
                failed = service.poll_reminders()
                self.assertEqual(failed["status"], "unknown", failed)
                self.assertEqual(failed["reason"], "reminder_evaluation_unavailable")
                self.assertTrue(core._execution.owned)
                self.assertTrue(service._autonomy_worker.is_alive())
                self.assertEqual(service.request("snapshot")["status"], "known")

            # Verify automatic background loop tick invokes poll_reminders safely.
            service._next_reminder_at = 0.0
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if service._reminder_status.get("state") == "evaluated":
                    break
                time.sleep(0.05)
            self.assertEqual(service._reminder_status.get("state"), "evaluated")
            self.assertTrue(core._execution.owned)
            self.assertTrue(service._autonomy_worker.is_alive())

    def test_large_birth_queue_returns_a_bounded_original_receipt_and_paged_order(self):
        from reef._foundation import digest

        _, core = self.make_core()
        first, selected, op = self.op(), self.op(), self.op()
        with self.serving(core) as (_, client):
            client.request("birth_submit", request_id=first, intent="create_member")
            # Replicate the real schema to isolate the receipt limit from
            # per-request model consultation and storage reservations.
            tail = [self.op() for _ in range(998)] + [selected]
            births = core._decisions.births
            with births._database(write=True) as db:
                template = dict(db.execute("SELECT * FROM birth_requests WHERE request_id=?", (first,)).fetchone())
                db.executemany("INSERT INTO birth_requests VALUES(" + ",".join("?" for _ in template) + ")",
                    [tuple({**template, "request_id": request, "queue_order": pos}.values())
                     for pos, request in enumerate(tail, 2)])
            ordered = [selected, first, *tail[:-1]]
            reply = client.request("birth_reorder", operation_id=op, request_id=selected)
            self.assertEqual(reply["status"], "known", reply)
            self.assertEqual(reply["result"]["request_id"], selected)
            self.assertEqual(reply["result"]["queue_count"], len(ordered))
            self.assertEqual(reply["result"]["queue_sha256"], digest(ordered))
            self.assertLess(_frame_size(reply["result"]), 1024)
            self.assertEqual(client.request("birth_reorder", operation_id=op, request_id=selected), reply)
            self.assertEqual(client.request("lookup", operation_id=op)["result"]["state"], "settled")
            with core._resources._database() as db:
                charged = db.execute("SELECT COUNT(*), SUM(occupied_bytes) FROM retained_obligations "
                                     "WHERE kind='birth_record' AND state='charged'").fetchone()
                self.assertEqual(charged[0], len(ordered))
                self.assertGreater(charged[1], 0)
            natural = client.request("birth_reorder", operation_id=self.op())
            self.assertEqual(natural["result"]["queue_sha256"], digest(ordered))
            listed, cursor = [], ""
            while True:
                status = client.request("birth_status", cursor=cursor)
                self.assertEqual(status["status"], "known", status.get("reason"))
                page = status["result"]
                self.assertLessEqual(len(page["queue"]), 32)
                listed.extend(page["queue"])
                cursor = page["next_cursor"]
                if not cursor:
                    break
            self.assertEqual(listed, ordered)
            event = client.request("birth_status", request_id=selected)["result"]["events"][-1]
            self.assertEqual(event["queue_count"], len(listed))
            self.assertNotIn("queue_order", event)

    def test_detail_pages_roundtrip_on_the_wire_and_reject_changed_or_wrong_views(self):
        from reef.core._impl.service import FRAME_BYTES, _receive, _send

        _, core = self.make_core()
        rid, other = self.op(), self.op()
        rows = [{"stage": "review", "sequence": n, "reason": "界" * 2017} for n in range(70)]
        view = {"request": {"request_id": rid}, "events": rows}
        with self.serving(core) as (_, client), patch.object(
                core, "birth_request_status", return_value={"status": "known", "reason": None, "result": view}):
            found, cursor = [], ""
            while True:
                reply = client.request("birth_status", request_id=rid, cursor=cursor)
                self.assertEqual(reply["status"], "known", reply.get("reason"))
                # Use the actual framing even on hosts without a service socket.
                self.assertLessEqual(_frame_size(reply["result"]), FRAME_BYTES)
                writer, reader = socket.socketpair()
                with writer, reader:
                    writer.settimeout(5)
                    reader.settimeout(5)
                    sender = threading.Thread(target=_send, args=(writer, {"request_id": self.op(), **reply}))
                    sender.start()
                    page = _receive(reader)["result"]
                    sender.join(5)
                self.assertFalse(sender.is_alive())
                self.assertEqual(page["offset"], len(found))
                self.assertEqual(page["available"], {"events": len(rows)})
                found.extend(page["events"])
                cursor = page["next_cursor"]
                if not cursor:
                    break
                first = cursor
            self.assertEqual(found, rows)
            self.assertEqual(client.request("birth_status", request_id=other, cursor=first)["reason"], "snapshot_changed")
            rows.pop()
            self.assertEqual(client.request("birth_status", request_id=rid, cursor=first)["reason"], "snapshot_changed")
            for bad in ({"limit": 0}, {"limit": True}, {"limit": 33}, {"cursor": "broken"}):
                reply = client.request("birth_status", request_id=rid, **bad)
                self.assertEqual(reply["reason"], "invalid_service_request", bad)

    def test_detail_reads_preserve_all_control_and_disclosure_rows_and_small_original_receipts(self):
        root, core = self.make_core()
        rid = self.op()
        with self.serving(core) as (_, client):
            client.request("birth_submit", request_id=rid, intent="create_member", display_name="Reed")
            member = client.request("birth_approve", request_id=rid, operation_id=self.op())["result"]["member_id"]
            original = {}
            for index in range(3):
                path = root / "members" / "private" / member / "private.sqlite"
                path.rename(self.folder / f"loss-{index}")
                operation = self.op()
                reply = client.request("state_loss_continue", member_id=member, operation_id=operation)
                self.assertEqual(reply["status"], "known", reply)
                self.assertEqual(reply["result"]["disclosure_count"], index + 1)
                self.assertLessEqual(len(reply["result"]["disclosures"]), 1)
                original[operation] = reply
                result = client.request("lifecycle_control", member_id=member, action="suspend", scope="member_execution",
                                        expires_at_ns=self.now + 1, reason="planned stop", operation_id=self.op())
                self.assertEqual(result["status"], "known", result)
                self.now += 2
            for op, prior in original.items():
                self.assertEqual(client.request("state_loss_continue", member_id=member, operation_id=op), prior)
            disclosed = core.state_loss_disclosures(member)["result"]["disclosures"]
            self.assertEqual(len(disclosed), 3)
            for action, field in (("lifecycle_status", "state_loss_disclosures"),
                                  ("state_loss_disclosures", "disclosures"),
                                  ("private_state_inspect", "state_loss_disclosures")):
                cursor = ""
                for index, item in enumerate(disclosed):
                    reply = client.request(action, member_id=member, limit=1, cursor=cursor)
                    self.assertEqual(reply["status"], "known", reply)
                    page = reply["result"]
                    self.assertEqual(page[field], [item])
                    self.assertEqual(page["available"][field], 3)
                    if action == "lifecycle_status":
                        self.assertEqual(len(page["controls"]), 1)
                    cursor = page["next_cursor"]
                    self.assertEqual(bool(cursor), index < 2)

    def test_snapshot_projection_bounds_large_birth_lists(self):
        from reef.core._impl.service import _summary

        summary = _summary({
            "status": "known",
            "result": {
                "state": "executed",
                "initial_note": "NEVER-ECHO-INITIAL",
                "reviewer_note": "NEVER-ECHO-REVIEWER",
            },
            "reason": None,
        })
        self.assertNotIn("NEVER-ECHO-INITIAL", json.dumps(summary))
        self.assertNotIn("NEVER-ECHO-REVIEWER", json.dumps(summary))

        births = {
            "mailbox_configured": False,
            "reminder_timer_active": False,
            "queue": [],
            "counts": {"total": 200, "queued": 1, "committed": 199},
            "requests": [
                {
                    "request_id": f"{idx:032x}",
                    "state": "queued" if idx == 0 else "committed",
                    "display_name": "\U0001f600" * 80,
                    "requester": self.principal,
                    "approver": None if idx == 0 else self.principal,
                }
                for idx in range(200)
            ],
        }
        original = {
            "service": {"state": "ready"},
            "members": [],
            "accounts": [],
            "account_bindings": [],
            "login_attempts": [],
            "operations": [],
            "conversations": [],
            "conversations_available": True,
            "births": births,
            "lifecycle": {"active_controls": []},
            "cursor": {"epoch": "b" * 32, "after": 0},
        }
        self.assertGreater(_frame_size(original), 131072)
        projected = CoreService._snapshot_projection(original)
        self.assertLessEqual(_frame_size(projected), 131072)
        self.assertIn("births", projected["snapshot_truncated"])
        self.assertEqual(projected["births"]["requests"][0]["request_id"], "0" * 32)
        self.assertLess(len(projected["births"]["requests"]), 200)

    def test_cli_parser_and_end_to_end_lifecycle_commands(self):
        # Verify argument parsing for all new service lifecycle commands & conflict rejections.
        cli_ns = runpy.run_module("reef.core.__main__")
        p = cli_ns["parser"]()
        rid, op, mid = self.op(), self.op(), self.op()
        parsed_cases = [
            ["--root", "/tmp/r", "service", "birth_submit", "--request-id", rid, "--intent", "create_member",
             "--display-name", "Ada", "--initial-note", "hi", "--reviewer-note", "rev"],
            ["--root", "/tmp/r", "service", "birth_precheck", "--request-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "birth_approve", "--request-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "birth_withdraw", "--request-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "birth_reject", "--request-id", rid, "--operation-id", op, "--reason", "human_rejected"],
            ["--root", "/tmp/r", "service", "birth_clock_stop", "--request-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "birth_reorder", "--operation-id", op, "--request-id", rid],
            ["--root", "/tmp/r", "service", "birth_status", "--request-id", rid],
            ["--root", "/tmp/r", "service", "birth_reviewer_note_read", "--request-id", rid],
            ["--root", "/tmp/r", "service", "birth_reviewer_note_delete", "--request-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "birth_record_delete", "--request-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "lifecycle_status", "--member", mid],
            ["--root", "/tmp/r", "service", "lifecycle_control", "--control-action", "emergency_stop",
             "--member", mid, "--operation-id", op, "--reason", "check", "--scope", "member_execution", "--expires-at-ns", "123"],
            ["--root", "/tmp/r", "service", "termination_stage_a", "--member", mid, "--operation-id", op, "--intent", "terminate"],
            ["--root", "/tmp/r", "service", "termination_stage_b", "--member", mid,
             "--stage-a-id", rid, "--operation-id", op, "--intent", "terminate"],
            ["--root", "/tmp/r", "service", "termination_withdraw", "--member", mid,
             "--stage-a-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "termination_clock_stop", "--member", mid,
             "--stage-a-id", rid, "--operation-id", op],
            ["--root", "/tmp/r", "service", "deletion_authorize", "--member", mid, "--scope", "sealed_member", "--operation-id", op],
            ["--root", "/tmp/r", "service", "deletion_schedule", "--member", mid, "--scope", "sealed_member", "--operation-id", op],
            ["--root", "/tmp/r", "service", "retained_storage_configure", "--capacity-bytes", "1000", "--alert-remaining-bytes", "100", "--operation-id", op],
            ["--root", "/tmp/r", "service", "retained_storage_release", "--kind", "sealed_member", "--reference", mid, "--released-bytes", "10", "--operation-id", op],
            ["--root", "/tmp/r", "service", "resource_admissions_restore", "--measurement", '{"source":"s","observed_at_ns":1,"safe_headroom":true}', "--operation-id", op],
            ["--root", "/tmp/r", "service", "governance_change", "--governance-action", "set_public_rule", "--value", '{"rule":"v1"}', "--operation-id", op],
            ["--root", "/tmp/r", "service", "private_state_inspect", "--member", mid],
            ["--root", "/tmp/r", "service", "state_loss_disclosures", "--member", mid],
            ["--root", "/tmp/r", "service", "state_loss_continue", "--member", mid, "--operation-id", op],
        ]
        for argv in parsed_cases:
            opts = p.parse_args(argv)
            self.assertEqual(opts.action, "service")

        # End-to-end pure CLI execution against a live local CoreService socket.
        if not (sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED") and os.geteuid() != 0):
            return

        root, core = self.make_core("cli-e2e", decision_model=_ScriptedDecisionModel())
        init_file = self.folder / "initial_note.txt"
        init_file.write_text("CLI-INITIAL-NOTE-SECRET", encoding="utf-8")
        rev_file = self.folder / "reviewer_note.txt"
        rev_file.write_text("CLI-REVIEWER-NOTE-SECRET", encoding="utf-8")

        def invoke(*args):
            stdout = io.StringIO()
            with patch.object(sys, "argv", ["reef.core", "--root", str(root), *args]), \
                 redirect_stdout(stdout):
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_module("reef.core", run_name="__main__")
            return stopped.exception.code, json.loads(stdout.getvalue())

        with self.serving(core) as (service, _client):
            # Submit -> read reviewer note (exit 0 while queued!) -> approve -> delete note -> delete record.
            req_id = self.op()
            code, submitted = invoke(
                "service", "birth_submit", "--request-id", req_id, "--intent", "create_member",
                "--display-name", "CliMember", "--initial-note-file", str(init_file),
                "--reviewer-note-file", str(rev_file),
            )
            self.assertEqual(code, 0, submitted)
            self.assertEqual(submitted["result"]["birth_state"], "queued")

            code, rev = invoke("service", "birth_reviewer_note_read", "--request-id", req_id)
            self.assertEqual(code, 0, rev)
            self.assertEqual(rev["result"]["reviewer_note"], "CLI-REVIEWER-NOTE-SECRET")

            code, approved = invoke("service", "birth_approve", "--request-id", req_id, "--operation-id", self.op())
            self.assertEqual(code, 0, approved)
            member_id = approved["result"]["member_id"]

            code, del_note = invoke("service", "birth_reviewer_note_delete", "--request-id", req_id, "--operation-id", self.op())
            self.assertEqual(code, 0, del_note)
            self.assertTrue(del_note["result"]["deleted"])

            code, del_rec = invoke("service", "birth_record_delete", "--request-id", req_id, "--operation-id", self.op())
            self.assertEqual(code, 0, del_rec)

            # Emergency stop -> expire -> Stage A -> clock_stop -> withdraw -> B46 loss & continue -> Stage A -> Stage B -> governance.
            expiry = self.now + 5_000_000_000
            code, ctrl = invoke(
                "service", "lifecycle_control", "--control-action", "emergency_stop",
                "--member", member_id, "--operation-id", self.op(),
                "--reason", "cli stop", "--scope", "member_execution", "--expires-at-ns", str(expiry),
            )
            self.assertEqual(code, 0, ctrl)
            self.now = expiry + 1

            code, sa = invoke("service", "termination_stage_a", "--member", member_id,
                              "--operation-id", self.op(), "--intent", "terminate")
            self.assertEqual(code, 0, sa)
            code, cstop = invoke("service", "termination_clock_stop", "--member", member_id,
                                 "--operation-id", self.op(), "--stage-a-id", sa["result"]["stage_a_id"])
            self.assertEqual(code, 0, cstop)
            code, wd = invoke("service", "termination_withdraw", "--member", member_id,
                              "--operation-id", self.op(), "--stage-a-id", sa["result"]["stage_a_id"])
            self.assertEqual(code, 0, wd)

            # Simulate B46 total private-state loss and continue via CLI.
            shutil.rmtree(root / "members" / "private" / member_id)
            code, insp = invoke("service", "private_state_inspect", "--member", member_id)
            self.assertEqual(code, 0, insp)
            self.assertTrue(insp["result"]["loss_detected"])
            code, cont = invoke("service", "state_loss_continue", "--member", member_id, "--operation-id", self.op())
            self.assertEqual(code, 0, cont)
            self.assertEqual(cont["result"]["continuation_state"], "post_total_state_loss")
            code, disc = invoke("service", "state_loss_disclosures", "--member", member_id)
            self.assertEqual(code, 0, disc)
            self.assertEqual(len(disc["result"]["disclosures"]), 1)

            # Complete Stage A -> Stage B -> authorize deletion -> governance change -> snapshot.
            code, current = invoke("service", "termination_stage_a", "--member", member_id,
                                   "--operation-id", self.op(), "--intent", "terminate")
            self.assertEqual(code, 0, current)
            code, stale = invoke("service", "termination_stage_b", "--member", member_id,
                                 "--operation-id", self.op(), "--intent", "terminate",
                                 "--stage-a-id", sa["result"]["stage_a_id"])
            self.assertEqual(code, 2, stale)
            self.assertEqual(stale["reason"], "termination_intent_mismatch")
            code, sb = invoke("service", "termination_stage_b", "--member", member_id,
                              "--operation-id", self.op(), "--intent", "terminate",
                              "--stage-a-id", current["result"]["stage_a_id"])
            self.assertEqual(code, 0, sb)
            self.assertTrue(sb["result"]["termination_decided"])

            code, auth_del = invoke("service", "deletion_authorize", "--member", member_id,
                                    "--scope", "sealed_member", "--operation-id", self.op())
            self.assertEqual(code, 0, auth_del)
            code, gov = invoke("service", "governance_change", "--governance-action", "set_public_rule",
                               "--value", '{"rule":"cli_owner"}', "--operation-id", self.op())
            self.assertEqual(code, 0, gov)

            code, snap = invoke("service", "snapshot")
            self.assertEqual(code, 0, snap)
            self.assertNotIn("CLI-INITIAL-NOTE-SECRET", json.dumps(snap))
            self.assertNotIn("CLI-REVIEWER-NOTE-SECRET", json.dumps(snap))


if __name__ == "__main__":
    unittest.main()
