"""Human activity admission and original-operation recovery with offline transports."""

from contextlib import closing
from functools import partial
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures
from tests.core import test_service_recovery as recovery
from tests.core import test_service_transport as transport


class HumanActivityTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    wait_receipt = recovery.CoreServiceRecoveryTests.wait_receipt
    serving = transport.CoreServiceTransportTests.serving

    def test_objective_limit_before_reservation(self):
        with CoreService(self.core) as service:
            # Register after open so a startup notice cannot reserve an activity.
            member = self.member()
            refused = service.request("run", member_id=member, operation_id=uuid4().hex,
                                      objective="a" * 4097)
        self.assertEqual(refused["status"], "rejected", self.core.resource_snapshot()["activities"])
        self.assertEqual(self.core.resource_snapshot()["activities"], [])
        self.assertEqual(self.model_requests, [])

    def test_thread_start_failure_returns_permit(self):
        with CoreService(self.core) as service:
            # Register after open so the failed run is the only reserved activity.
            member = self.member()
            with patch.object(threading.Thread, "start", side_effect=RuntimeError("No thread")):
                service.request("run", member_id=member, operation_id=uuid4().hex, objective="Start")
        activity, = self.core.resource_snapshot()["activities"]
        self.assertEqual((activity["state"], activity["worker"]), ("ended", False))
        self.assertEqual(self.model_requests, [])

    def test_missing_and_stopped_habitat_do_not_block_setup_or_first_chat(self):
        member, other = self.member(start=False), self.member("Other", start=False)
        with CoreService(self.core) as service:
            for action in ("allocate", "start"):
                args = dict(member_id=member, operation_id=uuid4().hex, objective="Needs a Habitat")
                refused = service.request("run", **args)
                self.assertEqual(refused["reason"], "running_habitat_required", refused)
                self.assertEqual(self.core.resource_snapshot()["activities"], [])
                op = uuid4().hex
                self.assertEqual(service.request(action, member_id=member, operation_id=op)["status"], "known")
                self.wait_receipt(service, op, "settled")
            self.assertEqual(service.request("run", **args), refused)
            opened = service.request("conversation_open", member_id=other, operation_id=uuid4().hex)
            self.assertEqual(opened["status"], "known", opened)
            self.assertEqual(self.model_requests, [])

    @unittest.skipIf(getattr(transport.CoreServiceTransportTests, "__unittest_skip__", False),
                     "Requires the production same-UID socket")
    def test_real_socket_limits_use_the_encoded_submit_envelope(self):
        with self.serving() as client:
            # Register after the startup cohort was chosen. This socket test
            # counts explicit submissions independently of startup invitations.
            member = self.member()
            envelope = {"version": 1, "action": "submit", "operation_id": uuid4().hex,
                        "arguments": {"member_id": member, "generation": 1, "prompt": ""}}
            remaining = 16384 - len(json.dumps(envelope, separators=(",", ":")).encode("utf-8"))
            boundary = "😀" * (remaining // 4) + "x" * (remaining % 4)
            for prompt in ("a" * 4097, "😀" * 4096, "\x00" * 3000, boundary + "x"):
                op = uuid4().hex
                refused = client.request("run", member_id=member, operation_id=op, objective=prompt)
                self.assertEqual(refused["reason"], "invalid_service_request", refused)
                self.assertEqual(client.request("lookup", operation_id=op)["status"], "unknown")
            self.assertEqual(self.core.resource_snapshot()["activities"], [])
            for prompt in ("a" * 4096, "海" * 4096, boundary):
                op = uuid4().hex
                self.steps.append(self.final("Done"))
                accepted = client.request("run", member_id=member, operation_id=op, objective=prompt)
                self.assertEqual(accepted["result"]["state"], "accepted", accepted)
                receipt = self.wait_receipt(client, op, "settled")
                self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
        self.assertEqual(len(self.model_requests), 3)

    def test_start_failure_refuses_chat_wake_without_losing_message(self):
        member, op = self.member(), uuid4().hex
        with CoreService(self.core) as service:
            conversation = service.request("conversation_open", member_id=member,
                                           operation_id=uuid4().hex)["result"]["conversation_id"]
            with patch.object(threading.Thread, "start", side_effect=RuntimeError("No thread")):
                sent = service.request("conversation_send", conversation_id=conversation, operation_id=op,
                                       body="Keep this message")
            self.assertTrue(sent["result"]["saved"])
            wake = sent["result"]["wake"]
            self.assertEqual((wake["state"], wake["reason"]), ("refused", "worker_unavailable"))
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("conversation_lookup", operation_id=op)["result"]["wake"], wake)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
        self.assertEqual(self.model_requests, [])

    def test_failed_receipt_before_execution_never_starts_or_leaks(self):
        member = self.member()
        for phase in ("accepted", "running"):
            op = uuid4().hex
            with self.subTest(phase=phase), CoreService(self.reopen()) as service:
                write = service._update

                def fail(db, operation, owner, state, outcome, now=None):
                    if operation == op and state == phase:
                        raise OSError("Disk full")
                    write(db, operation, owner, state, outcome, now)

                with patch.object(service, "_update", side_effect=fail):
                    service.request("run", member_id=member, operation_id=op, objective="Never started")
                    if phase == "running":
                        self.wait_receipt(service, op, "settled")
                self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(self.model_requests, [])

    def lose_final_receipt(self, member, op):
        service = CoreService(self.core)
        write = service._update

        def fail(db, operation, owner, state, outcome, now=None):
            if operation == op and state == "settled":
                raise OSError("Final acknowledgement lost")
            write(db, operation, owner, state, outcome, now)

        self.steps.append(self.final("Private reply"))
        with patch.object(service, "_update", side_effect=fail), service:
            service.request("run", member_id=member, operation_id=op, objective="Private objective")

    def test_recovery_rebuilds_original_once_and_a_late_stop_cannot_release_new_work(self):
        member, op = self.member(), uuid4().hex
        self.lose_final_receipt(member, op)
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(receipt["outcome"]["turn_id"], op)
            self.assertNotIn("Private", json.dumps(receipt))
        with CoreService(self.reopen()) as service:
            duplicate = service.request("run", member_id=member, operation_id=op, objective="Private objective")
            self.assertEqual(receipt, duplicate["result"])
            conflict = service.request("run", member_id=member, operation_id=op, objective="Other objective")
            self.assertEqual(conflict["reason"], "operation_conflict")
            self.assertEqual(len(self.model_requests), 1)
            entered, release = threading.Event(), threading.Event()

            def blocked(request):
                entered.set()
                self.assertTrue(release.wait(5))
                return self.final("Second activity")

            self.steps.append(blocked)
            later = uuid4().hex
            try:
                service.request("run", member_id=member, operation_id=later, objective="Second")
                self.assertTrue(entered.wait(5))
                stop = uuid4().hex
                service.request("activity_stop", member_id=member, operation_id=stop, target_operation_id=op)
                self.wait_receipt(service, stop, "settled")
                owner = self.core._resources.owner(member)
                self.assertEqual((owner["operation_id"], owner["worker"]), (later, True))
            finally:
                release.set()
            self.wait_receipt(service, later, "settled")
        self.assertEqual(len(self.model_requests), 2)

    def test_claimed_without_turn_cannot_be_released_as_unused(self):
        member, op = self.member(), uuid4().hex
        with CoreService(self.core) as service:
            with patch.object(service, "_perform", return_value=None):
                service.request("run", member_id=member, operation_id=op, objective="Claim only")
                service._workers[op].join(5)
            self.core._resources.begin(op, self.core._activity_instance)
        for _ in range(2):
            with CoreService(self.reopen()) as service:
                receipt = service.request("lookup", operation_id=op)["result"]
                self.assertEqual(receipt["state"], "unknown")
                self.assertEqual(receipt["outcome"]["original_operation_id"], op)
                self.assertTrue(receipt["outcome"]["next_action"])
                self.assertEqual(self.core._resources.owner(member)["state"], "unknown")
                blocked = service.request("run", member_id=member, operation_id=uuid4().hex, objective="Blocked")
                self.assertEqual(blocked["result"]["outcome"]["original_operation_id"], op)
        self.assertEqual(self.model_requests, [])

    def test_legacy_unclaimed_worker_and_validation_failure(self):
        member = self.member()
        peer = self.member("Other", start=False)
        for phase, reason in (("unknown", "service_execution_interrupted"), ("settled", "worker_unavailable")):
            op = uuid4().hex
            with patch.object(CoreService, "_perform", return_value=None), CoreService(self.reopen()) as service:
                service.request("run", member_id=member, operation_id=op, objective="Unused")
                with service._database() as db:
                    outcome = {"status": "unknown" if phase == "unknown" else "rejected", "reason": reason}
                    service._update(db, op, member, phase, outcome)
            with CoreService(self.reopen()) as service:
                receipt = service.request("lookup", operation_id=op)["result"]
                self.assertEqual(receipt["state"], "settled")
                self.assertEqual(receipt["outcome"]["operation_state"], "not_started")
                self.assertIsNone(self.core._resources.owner(member))
        with CoreService(self.reopen()) as service:
            result = service.request("conversation_open", member_id=peer, operation_id=uuid4().hex)
            self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.model_requests, [])

    def test_legacy_missing_habitat_rechecks_only_the_original_session_on_explicit_work(self):
        op = uuid4().hex
        # Simulate the old worker reaching session open before allocation.
        with (patch("reef.core._impl.activity.habitat_ready", return_value=True),
              patch.object(self.core, "workspace", side_effect=ValueError("Legacy missing guest")),
              CoreService(self.core) as service):
            # Register after open so the first session does not owe a startup notice.
            member = self.member(start=False)
            service.request("run", member_id=member, operation_id=op, objective="Premature")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "not_started")
            for action in ("allocate", "start"):
                control = uuid4().hex
                service.request(action, member_id=member, operation_id=control)
                self.wait_receipt(service, control, "settled")
            # The restarted service may deliver the one-time startup notice.
            # Finish that notice on its own operation so it cannot consume the
            # later explicit run's fixture reply.
            self.assertEqual(fixtures.dispatched_work(self.model_requests), [])
            notice = self.core.startup_wake(member)
            if notice is not None and notice["state"] == "pending":
                self.steps.append(self.final("Rest after startup"))
                service.poll_startup_wakes()
                notice = self.core.startup_wake(member)
            if notice is not None and notice["state"] == "accepted":
                self.wait_receipt(service, notice["operation_id"], "settled")
            self.assertEqual(fixtures.dispatched_work(self.model_requests), [])
            self.steps.append(self.final("Fresh activity"))
            new = uuid4().hex
            service.request("run", member_id=member, operation_id=new, objective="Independent")
            self.wait_receipt(service, new, "settled")
        work = fixtures.dispatched_work(self.model_requests)
        self.assertEqual(len(work), 1)
        self.assertIn("Independent", str(work[0]["input_items"]))

    def test_finish_failure_recovers_from_saved_effects_only(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.final("Already stored"))
        with patch.object(self.core._resources, "finish", side_effect=OSError("Disk full")), CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=op, objective="Once")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertIsNone(self.core._resources.owner(member))
        self.assertEqual(len(self.model_requests), 1)

    def test_missing_wake_acknowledgement_is_rebuilt_without_a_second_send(self):
        from reef.core._impl.chat import store

        member, send = self.member(), uuid4().hex
        self.steps.append(self.final("No second wake"))
        with CoreService(self.core) as service:
            conversation = service.request("conversation_open", member_id=member,
                                           operation_id=uuid4().hex)["result"]["conversation_id"]
            with patch.object(store(self.core), "mark_wake", side_effect=OSError("Lost wake write")):
                service.request("conversation_send", operation_id=send, conversation_id=conversation, body="Once")
                wake = service.request("conversation_lookup", operation_id=send)["result"]["wake"]
                self.wait_receipt(service, wake["operation_id"], "settled")
        with CoreService(self.reopen()) as service:
            retry = service.request("conversation_send", operation_id=send, conversation_id=conversation, body="Once")
            self.assertEqual(retry["result"]["wake"]["state"], "ended", retry)
            self.assertEqual(retry["result"]["wake"]["operation_id"], wake["operation_id"])
        self.assertEqual(len(self.model_requests), 1)

    def test_stop_before_claim_fences_submit_without_consuming_a_later_grant(self):
        member, op, stop = self.member(), uuid4().hex, uuid4().hex
        entered, release = threading.Event(), threading.Event()
        begin = self.core._resources.begin

        def blocked(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return begin(*args, **kwargs)

        with patch.object(self.core._resources, "begin", side_effect=blocked), CoreService(self.core) as service:
            try:
                service.request("run", member_id=member, operation_id=op, objective="Stop first")
                self.assertTrue(entered.wait(5))
                service.request("activity_stop", member_id=member, operation_id=stop, target_operation_id=op)
                self.wait_receipt(service, stop, "settled")
            finally:
                release.set()
            self.wait_receipt(service, op, "settled")
        self.assertIsNone(self.core._resources.owner(member))
        self.assertEqual(self.model_requests, [])

    def test_unresolved_external_effect_still_protects_first_chat(self):
        from reef.brains import ModelStepError

        member, other = self.member(), self.member("Other", start=False)
        op = uuid4().hex

        def timeout(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(timeout)
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", operation_id=op, member_id=member, objective="No replay")
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            # Ordinary memory already exists on new profiles. Unrelated work
            # can proceed without consuming another member's uncertain grant.
            opened = service.request("conversation_open", member_id=other, operation_id=uuid4().hex)
            self.assertEqual(opened["status"], "known", opened)
            self.assertEqual(service.core._resources.owner(member)["operation_id"], op)
            self.assertEqual(service.core.resource_snapshot()["occupancy"]["account_owners"], 1)
            original = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(original["state"], "unknown")
            self.assertEqual(original["outcome"]["recovery_reason"], "effects_unresolved")
        self.assertEqual(len(self.model_requests), 1)

    def test_foreground_validation_precedes_claim_and_old_ids_are_not_permits(self):
        member = self.member()
        for options in ({"wait_seconds": 0}, {"generation": 2}, {"objective": "😀" * 4096}):
            with self.assertRaises(ValueError):
                self.core.brain(member, "run", operation_id=uuid4().hex, **{"objective": "Check", **options})
        self.assertEqual(self.core.resource_snapshot()["activities"], [])
        op = uuid4().hex
        self.steps.append(self.final("Once"))
        self.core.brain(member, "run", operation_id=op, objective="Original")
        with CoreService(self.core) as service:
            refused = service.request("run", member_id=member, operation_id=op, objective="Original")
            self.assertEqual(refused["reason"], "original_activity_unresolved", refused)
            self.assertEqual(refused["result"]["outcome"]["original_operation_id"], op)
        self.assertEqual(len(self.model_requests), 1)

    def test_ledger_refusal_survives_lost_service_refusal(self):
        member, op = self.member(), uuid4().hex
        args = dict(operation_id=op, member_id=member, objective="No worker")
        with CoreService(self.core) as service:
            write = service._update

            def fail(db, operation, owner, state, outcome, now=None):
                if state == "refused":
                    raise OSError("Lost refusal")
                write(db, operation, owner, state, outcome, now)

            with patch.object(service, "_update", side_effect=fail), patch.object(
                    self.core._resources, "_admission_reason", return_value="account_busy"):
                self.assertEqual(service.request("run", **args)["status"], "unknown")
        with CoreService(self.reopen()) as service:
            retry = service.request("run", **args)
            self.assertEqual((retry["status"], retry["reason"]), ("rejected", "account_busy"), retry)
        self.assertEqual(self.model_requests, [])

    def test_all_original_effects_and_execution_identity_are_required(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(fixtures.CoreRuntimeTests.choose("tools.discover", {}, "discover"))
        self.lose_final_receipt(member, op)
        effects = self.core._resources.dispatches(op)
        self.assertEqual([item["kind"] for item in effects], ["model", "tool", "model"])
        for partial in ([], effects[:1] + effects[2:], [*effects[:1], {**effects[1], "state": "unknown"}, effects[2]]):
            core = self.reopen()
            observed = core._resources.lookup(op)
            with (patch.object(core._resources, "recovery_evidence", return_value=(observed, partial)),
                  CoreService(core) as service):
                receipt = service.request("lookup", operation_id=op)["result"]
                self.assertEqual(receipt["state"], "unknown", receipt)
        for field, wrong in (("execution_id", uuid4().hex), ("execution_operation_id", uuid4().hex),
                             ("generation", 2), ("member_id", uuid4().hex), ("turn_id", uuid4().hex)):
            core = self.reopen()
            evidence = core._resources.recovery_evidence

            def mismatch(operation):
                observed, dispatches = evidence(operation)
                if operation == op:
                    observed["result"][field] = wrong
                return observed, dispatches

            with patch.object(core._resources, "recovery_evidence", side_effect=mismatch), CoreService(core) as service:
                receipt = service.request("lookup", operation_id=op)["result"]
                self.assertEqual(receipt["state"], "unknown", (field, receipt))
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
        self.assertEqual(len(self.model_requests), 2)

    def test_interrupted_reacquisition_keeps_original_account_and_needs_explicit_resume(self):
        from reef.brains import AuthRequired

        member, op, resume = self.member(), uuid4().hex, uuid4().hex

        def login(request):
            raise AuthRequired("credential_required")

        self.steps.append(login)
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=op, objective="Needs login")
            self.wait_receipt(service, op, "settled")
            with patch.object(self.core._resources, "begin", side_effect=OSError("Before claim")):
                service.request("resume", member_id=member, operation_id=resume)
                self.wait_receipt(service, resume, "unknown")
        with CoreService(self.reopen()) as service:
            grant = self.core._resources.owner(member)
            self.assertEqual((grant["operation_id"], grant["state"], grant["worker"]), (op, "unknown", False))
            self.assertEqual(len(self.model_requests), 1)
            self.steps.append(self.final("Finished after recovery"))
            confirmed = uuid4().hex
            service.request("resume", member_id=member, operation_id=confirmed)
            receipt = self.wait_receipt(service, confirmed, "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
        self.assertIsNone(self.core._resources.owner(member))
        self.assertEqual(len(self.model_requests), 2)

    def test_lost_resume_receipt_is_joined_to_the_same_turn(self):
        from reef.brains import AuthRequired

        member, send, resume = self.member(), uuid4().hex, uuid4().hex

        def login(request):
            raise AuthRequired("credential_required")

        self.steps.extend((login, self.final("After authentication")))
        with CoreService(self.core) as service:
            conversation = service.request("conversation_open", member_id=member,
                                           operation_id=uuid4().hex)["result"]["conversation_id"]
            sent = service.request("conversation_send", conversation_id=conversation,
                                   operation_id=send, body="Login")
            op = sent["result"]["wake"]["operation_id"]
            self.wait_receipt(service, op, "settled")
            wake = service.request("conversation_lookup", operation_id=send)["result"]["wake"]
            self.assertEqual(wake["state"], "held")
        service = CoreService(self.reopen())
        write = service._update

        def fail(db, operation, owner, state, outcome, now=None):
            if operation == resume and state == "settled":
                raise OSError("Resume result lost")
            write(db, operation, owner, state, outcome, now)

        with patch.object(service, "_update", side_effect=fail), service:
            service.request("resume", member_id=member, operation_id=resume)
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=resume)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(receipt["outcome"]["target_operation_id"], op)
            wake = service.request("conversation_lookup", operation_id=send)["result"]["wake"]
            self.assertEqual((wake["operation_id"], wake["state"]), (op, "ended"))
        self.assertEqual(len(self.model_requests), 2)

    def collide_with_grant(self, grant, *args, **options):
        with closing(sqlite3.connect(self.core._resources.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            return grant(*args, **options)

    def test_receipt_reader_cannot_turn_a_granted_run_into_a_refusal(self):
        receipts = self.root / "service" / "receipts.sqlite3"
        connect = sqlite3.connect
        caller = threading.current_thread()
        attempted = threading.Event()

        class ReceiptWriter(sqlite3.Connection):
            commits = 0

            def commit(self):
                self.commits += 1
                if self.commits != 2:
                    return super().commit()
                # The intent is durable. Try to keep a real snapshot open
                # across the commit that hands the grant to the worker.
                with closing(connect(receipts, timeout=0)) as reader:
                    reader.execute("BEGIN")
                    try:
                        reader.execute("SELECT count(*) FROM receipt_history").fetchone()
                    except sqlite3.OperationalError as error:
                        if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                            raise
                    attempted.set()
                    super().commit()

        def with_reader(database, *args, **kwargs):
            if database == receipts and threading.current_thread() is caller:
                kwargs["factory"] = ReceiptWriter
            return connect(database, *args, **kwargs)

        with CoreService(self.core) as service:
            member, op = self.member(), uuid4().hex
            args = dict(member_id=member, operation_id=op, objective="One run")
            self.steps.append(self.final("Done"))
            with patch.object(sqlite3, "connect", with_reader):
                accepted = service.request("run", **args)
            self.assertTrue(attempted.is_set())
            self.assertEqual(accepted["result"]["state"], "accepted", accepted)
            done = self.wait_receipt(service, op, "settled")
            self.assertEqual(done["outcome"]["operation_state"], "completed", done)
            self.assertEqual(service.request("run", **args)["result"], done)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=op)["result"], done)
        self.assertEqual(len(self.model_requests), 1)

    def test_one_busy_grant_before_handoff_keeps_the_original_run(self):
        with CoreService(self.core) as service:
            member, op = self.member(), uuid4().hex
            args = dict(member_id=member, operation_id=op, objective="One run")
            grant = self.core._resources.admit
            attempts = []

            def collide_once(*values, **options):
                attempts.append(values[2])
                if len(attempts) == 1:
                    return self.collide_with_grant(grant, *values, **options)
                return grant(*values, **options)

            self.steps.append(self.final("Done"))
            with patch.object(self.core._resources, "admit", side_effect=collide_once):
                accepted = service.request("run", **args)
            self.assertEqual(accepted["result"]["state"], "accepted", accepted)
            self.assertEqual(attempts, [op, op])
            done = self.wait_receipt(service, op, "settled")
            self.assertEqual(done["outcome"]["operation_state"], "completed", done)
            self.assertEqual(service.request("run", **args)["result"], done)
        self.assertEqual(len(self.model_requests), 1)
        self.assertIsNone(self.core._resources.owner(member))

    def test_persistent_busy_grant_keeps_the_intent_without_replaying_it(self):
        with CoreService(self.core) as service:
            op = uuid4().hex
            args = dict(member_id=self.member(), operation_id=op, objective="Stay unresolved")
            grant = self.core._resources.admit
            with patch.object(self.core._resources, "admit", side_effect=partial(
                    self.collide_with_grant, grant)) as attempts:
                interrupted = service.request("run", **args)
            self.assertEqual(interrupted["result"]["state"], "unknown", interrupted)
            self.assertEqual(attempts.call_count, 2)
            self.assertEqual(service.request("run", **args), interrupted)
            self.assertEqual(self.core.resource_snapshot()["activities"], [])
        with CoreService(self.reopen()) as service:
            recovered = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(recovered["outcome"]["operation_state"], "not_started", recovered)
        self.assertEqual(self.model_requests, [])

    def test_busy_with_unconfirmed_resource_history_never_retries_the_grant(self):
        with CoreService(self.core) as service:
            member, op = self.member(), uuid4().hex
            ledger = self.core._resources
            grant, lookup = ledger.admit, ledger.lookup
            collided = False

            def fail(*args, **options):
                nonlocal collided
                collided = True
                return self.collide_with_grant(grant, *args, **options)

            def read(original):
                if collided and original == op:
                    return {"status": "unknown", "reason": "resource_archive_invalid"}
                return lookup(original)

            with patch.object(ledger, "lookup", side_effect=read), patch.object(
                    ledger, "admit", side_effect=fail) as attempts:
                result = service.request("run", member_id=member, operation_id=op, objective="Unconfirmed")
            self.assertEqual(attempts.call_count, 1)
            self.assertEqual(result["result"]["state"], "unknown", result)
        self.assertEqual(self.model_requests, [])

    def test_busy_after_grant_commit_never_retries_the_reservation(self):
        with CoreService(self.core) as service:
            member, op = self.member(), uuid4().hex
            grant = self.core._resources.admit

            def lost_ack(*values, **options):
                grant(*values, **options)
                error = sqlite3.OperationalError("Lost grant acknowledgement")
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error

            with patch.object(self.core._resources, "admit", side_effect=lost_ack) as attempts:
                result = service.request("run", member_id=member, operation_id=op, objective="No send")
            self.assertEqual(attempts.call_count, 1)
            self.assertEqual(result["result"]["outcome"]["operation_state"], "not_started", result)
            self.assertIsNone(self.core._resources.owner(member))
        self.assertEqual(self.model_requests, [])

    def test_late_thread_after_start_error_cannot_execute(self):
        member = self.member()
        start = threading.Thread.start

        def launch_then_fail(worker):
            start(worker)
            raise RuntimeError("Lost launch return")

        with CoreService(self.core) as service:
            with patch.object(threading.Thread, "start", launch_then_fail):
                receipt = service.request("run", member_id=member, operation_id=uuid4().hex,
                                          objective="Revoked before claim")
            self.assertEqual(receipt["result"]["outcome"]["operation_state"], "not_started")
        self.assertEqual(self.model_requests, [])
        self.assertIsNone(self.core._resources.owner(member))

    def test_reserved_grant_survives_neither_a_lost_reserve_ack_nor_a_failed_handoff_write(self):
        member, op = self.member(), uuid4().hex
        reserve = self.core._resources.admit

        def reserve_then_fail(*args, **kwargs):
            reserve(*args, **kwargs)
            raise OSError("Grant committed without acknowledgement")

        with CoreService(self.core) as service:
            with patch.object(self.core._resources, "admit", side_effect=reserve_then_fail), \
                    patch.object(service, "_update", side_effect=OSError("No receipt write")):
                service.request("run", member_id=member, operation_id=op, objective="Do not send")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "not_started")
        self.assertIsNone(self.core._resources.owner(member))
        self.assertEqual(self.model_requests, [])
