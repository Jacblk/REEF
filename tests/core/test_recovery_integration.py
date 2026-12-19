"""Cross-store recovery under simulated process loss. All transports are fixtures."""

from contextlib import closing, redirect_stdout
import io
import json
import runpy
import sqlite3
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_human_activity as activities
from tests.core import test_runtime as fixtures


_ADMIN = {"kind": "human"}


class IntegratedRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    lose_final_receipt = activities.HumanActivityTests.lose_final_receipt
    wait_receipt = activities.HumanActivityTests.wait_receipt

    def test_archive_before_restart_preserves_exact_completion_evidence(self):
        member, original = self.member(), uuid4().hex
        self.lose_final_receipt(member, original)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["reason"],
                         "resource_history_recovery_pending")
        compacted = self.core.compact_resource_history()
        self.assertEqual(compacted["result"]["compacted"], 1)
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(receipt["outcome"]["turn_id"], original)
            self.assertEqual(receipt["outcome"]["account_binding"], self.core.member_account(member))
        self.assertEqual(len(self.model_requests), 1)

    def recover_both(self):
        for store in ("resources", "service"):
            reply = self.core.recover_ledger_capacity(store, actor=_ADMIN)
            self.assertEqual(reply["status"], "known", reply)
            self.assertTrue(reply["result"]["after"]["archive_valid"])
            self.assertFalse(reply["result"]["after"]["admission_closed"])

    def test_rebuilt_receipt_survives_both_archives_and_keeps_owner_and_request(self):
        member, op = self.member(), uuid4().hex
        viewer = self.core.add_human("Peer", 2591, uuid4().hex)["result"]["human"]["human_id"]
        self.lose_final_receipt(member, op)
        with CoreService(self.reopen()) as service:
            result = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(result["state"], "settled", result)
            self.assertEqual(result["outcome"]["turn_id"], op)
            self.assertEqual(result["outcome"]["operation_state"], "completed")
            self.assertEqual(result["outcome"]["generation"], 1)
        args = dict(member_id=member, operation_id=op, objective="Private objective")
        for _ in range(2):
            self.recover_both()
            with CoreService(self.reopen()) as service:
                self.assertEqual(service.request("lookup", operation_id=op)["result"], result)
                self.assertEqual(service.request("run", **args)["result"], result)
                self.assertEqual(service.request("run", **dict(args, objective="Changed"))["reason"],
                                 "operation_conflict")
                self.assertEqual(service.request_as(viewer, "lookup", operation_id=op)["reason"],
                                 "operation_not_found")
                with service._database() as db:
                    self.assertEqual(db.execute("SELECT archived FROM receipt_history WHERE operation_id=?",
                                               (op,)).fetchone()[0], 1)
            public = self.core._resources.lookup(op)
            self.assertEqual(public["result"]["state"], "ended")
            self.assertNotIn("recovery", public)
            self.assertNotIn("Private", json.dumps([result, public]))
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_replayed_setup_and_fresh_work_after_archived_habitat_refusal(self):
        member = self.member(start=False)
        args = dict(member_id=member, operation_id=uuid4().hex, objective="Prepare")
        with CoreService(self.core) as service:
            refused = service.request("run", **args)
            self.assertEqual(refused["reason"], "running_habitat_required")
            self.assertEqual(self.core.resource_snapshot()["activities"], [])
        self.recover_both()
        controls = [(action, uuid4().hex) for action in ("allocate", "start")]
        active = dict(args, operation_id=uuid4().hex)
        self.steps.append(self.final("Prepared"))
        for _ in range(2):
            with CoreService(self.reopen()) as service:
                for action, op in controls:
                    self.assertEqual(service.request(action, member_id=member, operation_id=op)["status"], "known")
                    self.wait_receipt(service, op, "settled")
                self.assertEqual(service.request("run", **args), refused)
                self.assertEqual(service.request("run", **active)["status"], "known")
                self.wait_receipt(service, active["operation_id"], "settled")
                receipt = service.request("lookup", operation_id=active["operation_id"])["result"]
                self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.recover_both()
        self.assertEqual(len(self.driver.launches), 1)
        self.assertEqual(len(self.model_requests), 1)

    def test_unresolved_model_and_account_survive_repeated_capacity_recovery(self):
        from reef.brains import ModelStepError

        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        member, op = self.member(), uuid4().hex
        args = dict(member_id=member, operation_id=op, objective="No retries")
        self.steps.append(uncertain)
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", **args)
        effects = self.core._resources.dispatches(op)
        self.assertEqual([e["state"] for e in effects], ["unknown"])
        for _ in range(2):
            self.recover_both()
            self.assertEqual(self.core.delete_resource_history([op], actor=_ADMIN)["reason"],
                             "resource_history_recovery_pending")
            with CoreService(self.reopen(), auto_isolate_models=False) as service:
                receipt = service.request("run", **args)["result"]
                self.assertEqual(receipt["state"], "unknown", receipt)
                self.assertEqual(receipt["outcome"]["recovery_reason"], "effects_unresolved")
                self.assertEqual(service.core._resources.dispatches(op), effects)
                self.assertEqual(service.core._resources.owner(member)["operation_id"], op)
                self.assertEqual(service.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def check_held_invitation(self, service, member):
        # Observe this startup cohort while the turn is held. A scheduler tick
        # after a successful resume would be an independent new invitation.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            service.poll_startup_wakes()
            wake = service.core.startup_wake(member)
            if wake["state"] != "pending":
                break
            time.sleep(.01)
        self.assertEqual(wake["state"], "blocked", wake)
        self.assertEqual(wake["reason"], "original_operation_unresolved")
        return wake

    def test_aged_archived_resume_repairs_a_lost_chat_completion_without_redelivery(self):
        from reef.brains import AuthRequired
        from reef.core._impl.chat import store

        def auth(request):
            raise AuthRequired("credential_required")

        member, send, resume, episode = self.member(), uuid4().hex, uuid4().hex, uuid4().hex
        self.steps.extend((auth, self.final("Done once")))
        with CoreService(self.core, startup_group=episode) as service:
            conversation = service.request("conversation_open", member_id=member,
                                           operation_id=uuid4().hex)["result"]["conversation_id"]
            args = dict(operation_id=send, conversation_id=conversation, body="Read once")
            wake = service.request("conversation_send", **args)["result"]["wake"]
            original = wake["operation_id"]
            self.wait_receipt(service, original, "settled")
            invitation = self.check_held_invitation(service, member)
            with patch.object(store(self.core), "observe_activity", side_effect=OSError("No chat write")):
                service.request("resume", member_id=member, operation_id=resume)
                self.wait_receipt(service, resume, "settled")
            with service._database() as db:
                db.execute("UPDATE receipts SET updated_ns=1 WHERE operation_id=?", (resume,))
        self.assertEqual(len(store(self.core).unresolved_wakes()), 1)
        self.recover_both()
        for _ in range(2):
            with CoreService(self.reopen(), startup_group=episode) as service:
                self.assertEqual(self.check_held_invitation(service, member), invitation)
                outcome = service.request("lookup", operation_id=resume)["result"]["outcome"]
                self.assertTrue(outcome["details_expired"])
                self.assertNotIn("execution_id", outcome)
                self.assertEqual(outcome["target_operation_id"], original)
                repeated = service.request("conversation_send", **args)["result"]["wake"]
                self.assertEqual((repeated["operation_id"], repeated["state"]), (original, "ended"))
                self.assertEqual(store(service.core).unresolved_wakes(), [])
        self.assertEqual(len(self.model_requests), 2)
        self.assertEqual(len(self.driver.launches), 1)

    def test_legacy_unclaimed_worker_is_never_archived_before_initial_reconciliation(self):
        member, op = self.member(), uuid4().hex
        with patch.object(CoreService, "_perform", return_value=None), CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=op, objective="No claim")
            with service._database() as db:
                service._update(db, op, member, "settled", {"status": "rejected", "reason": "worker_unavailable"}, 1)
        self.recover_both()
        self.assertEqual(self.core.delete_resource_history([op], actor=_ADMIN)["reason"],
                         "resource_history_recovery_pending")
        with CoreService(self.reopen()) as service:
            reply = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(reply["outcome"]["operation_state"], "not_started")
        self.recover_both()
        self.assertFalse(self.model_requests)
        self.assertIsNone(self.core._resources.owner(member))

    def test_untrusted_history_cannot_authorize_deletion(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.final("Done"))
        with CoreService(self.core) as service:
            service.request("run", operation_id=op, member_id=member, objective="At most once")
        self.recover_both()
        other = self.core.add_human("Other", 2791, uuid4().hex)["result"]["human"]["human_id"]
        actor = {"kind": "human", "human_id": other}
        self.assertEqual(self.core.delete_resource_history([op], actor=actor)["reason"],
                         "resource_history_owner_required")
        preview = self.core.delete_resource_history([op], actor=_ADMIN)["result"]
        with closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
            db.execute("DELETE FROM receipt_archive WHERE operation_id=?", (op,))
            db.commit()
        result = self.core.delete_resource_history([op], actor=_ADMIN, confirmation=preview["confirmation"])
        self.assertEqual(result["reason"], "resource_history_recovery_pending")
        self.assertEqual(self.core._resources.lookup(op)["result"]["state"], "ended")
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("run", member_id=member, operation_id=op,
                                             objective="At most once")["status"], "unknown")
        self.assertEqual(len(self.model_requests), 1)

    def test_event_rotation_cannot_erase_model_or_tool_evidence(self):
        member, original = self.member(), uuid4().hex
        self.steps.append(fixtures.CoreRuntimeTests.choose("tools.discover", {}, "discover"))
        self.lose_final_receipt(member, original)
        resources = self.core._resources
        effects = resources.dispatches(original)
        self.assertEqual([row["kind"] for row in effects], ["model", "tool", "model"])
        with patch("reef.core._impl.resources._EVENTS", 1):
            resources.configure({"worker_slots": 2, "reserve_slots": 0, "source": "fixture",
                                 "observed_at_ns": time.time_ns()}, uuid4().hex)
        self.assertEqual(resources.dispatches(original), [])
        self.assertEqual(resources.recovery_evidence(original)[1], effects)
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
        self.assertEqual(len(self.model_requests), 2)

    def test_partial_archived_evidence_does_not_convert_uncertainty_into_success(self):
        member, original = self.member(), uuid4().hex
        self.lose_final_receipt(member, original)
        ledger = self.core._resources
        with closing(sqlite3.connect(ledger.path)) as db:
            self.assertEqual(db.execute("DELETE FROM dispatches WHERE operation_id=?", (original,)).rowcount, 1)
            db.commit()
        self.recover_both()
        for _ in range(2):
            with CoreService(self.reopen()) as service:
                result = service.request("lookup", operation_id=original)["result"]
                self.assertEqual(result["state"], "unknown")
                self.assertEqual(result["outcome"]["recovery_reason"], "dispatch_evidence_incomplete")
            self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["reason"],
                             "resource_history_recovery_pending")
        self.assertEqual(len(self.model_requests), 1)

    def test_newer_control_cannot_sort_before_an_archived_control_on_clock_rollback(self):
        member, original, old, latest = self.member(start=False), uuid4().hex, uuid4().hex, uuid4().hex
        with CoreService(self.core) as service:
            with service._database() as db:
                values = [(original, "run", {"status": "known", "operation_state": "held"}),
                          (old, "resume", {"status": "known", "target_operation_id": original,
                                           "operation_state": "failed"})]
                for command, action, outcome in values:
                    db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                               (command, "fixture", action, member, "settled", 100, 100, json.dumps(outcome)))
                service._compact_history(db, recovery=True)
                db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                           (latest, "fixture", "resume", member, "unknown", 1, 1,
                            json.dumps({"status": "unknown", "target_operation_id": original})))
            self.assertEqual(service._activity_receipts([original])[original]["operation_id"], latest)

    def test_managed_startup_remains_single_after_recovery_and_rotation(self):
        member, episode = self.member(), uuid4().hex
        self.consume_startup_steps = True
        self.steps.append(self.final("Acknowledged"))
        with CoreService(self.core, startup_group=episode) as service:
            service.poll_startup_wakes()
            original = self.core.startup_wake(member)["operation_id"]
            receipt = self.wait_receipt(service, original, "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
        for _ in range(2):
            self.recover_both()
            with CoreService(self.reopen(), startup_group=episode) as service:
                service.poll_startup_wakes()
                service.poll_startup_wakes()
                wake = service.core.startup_wake(member)
                self.assertEqual((wake["operation_id"], wake["state"]), (original, "completed"))
                self.assertEqual(service.request("lookup", operation_id=original)["result"], receipt)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_archive_page_uses_saved_owner_before_legacy_creator_in_one_bounded_read(self):
        viewer = self.core.add_human("Reader", 2711, uuid4().hex)["result"]["human"]["human_id"]
        owner = self.core.humans.admin_id
        member, other = uuid4().hex, uuid4().hex
        self.core.humans.record_member_creator(member, viewer)
        expected, hidden = [], []
        with CoreService(self.core) as service:
            with service._database() as db:
                for n in range(256):
                    op = uuid4().hex
                    registered = member if n % 2 == 0 else other
                    explicit = {0: owner, 1: viewer}.get(n % 4)
                    db.execute("INSERT INTO receipts VALUES (?,?,'interrupt',?,'refused',1,?,?)",
                               (op, "b" * 64, registered, n, '{"status":"rejected","reason":"target_activity_not_active"}'))
                    if explicit:
                        db.execute("INSERT INTO receipt_owners VALUES (?,?)", (op, explicit))
                    (expected if n % 4 in (1, 2) else hidden).append(op)
        self.recover_both()
        with CoreService(self.reopen()) as service:
            items, cursor = [], ""
            with patch.object(service.core.humans, "member_creator", wraps=service.core.humans.member_creator) as single:
                while True:
                    page = service.request_as(viewer, "snapshot_page", section="operations", cursor=cursor,
                                              limit=25)["result"]
                    self.assertEqual(page["available"], len(expected))
                    items.extend(row["operation_id"] for row in page["items"])
                    cursor = page["next_cursor"]
                    if not cursor:
                        break
                self.assertEqual(items, list(reversed(expected)))
                self.assertLessEqual(single.call_count, len(expected))
            for op in (hidden[0], hidden[1]):
                self.assertEqual(service.request_as(viewer, "lookup", operation_id=op)["status"], "unknown")
                self.assertEqual(service.request_as(viewer, "snapshot_page", section="operations",
                                                    item_id=op)["reason"], "status_item_unavailable")
            for op in (expected[0], expected[1]):
                self.assertEqual(service.request_as(viewer, "lookup", operation_id=op)["status"], "known")

    def test_operator_run_checks_the_guest_without_hiding_an_existing_result(self):
        member = self.member(start=False)

        def run_task(op):
            args = ["reef.core", "--root", str(self.root), "run", "--member", member,
                    "--objective", "Needs a guest", "--operation-id", op]
            output = io.StringIO()
            with (patch("reef.core._impl.runtime.Core", return_value=self.core),
                  patch("sys.argv", args), redirect_stdout(output), self.assertRaises(SystemExit) as stopped):
                runpy.run_module("reef.core", run_name="__main__")
            result = json.loads(output.getvalue())
            self.assertEqual(stopped.exception.code, 0 if result["status"] == "known" else 2)
            return result

        self.assertEqual(run_task(uuid4().hex)["reason"], "running_habitat_required")
        self.assertFalse(self.model_requests)
        self.assertIsNone(self.core._resources.owner(member))
        for action in ("allocate", "start"):
            self.assertEqual(self.core.execute("habitats", action, {"member_id": member}, uuid4().hex)["status"],
                             "known")
        self.steps.append(self.final("Once"))
        op = uuid4().hex
        completed = run_task(op)
        self.assertEqual(completed["result"]["operation_state"], "completed", completed)
        self.assertEqual(self.core.execute("habitats", "stop", {"member_id": member}, uuid4().hex)["status"], "known")
        self.assertEqual(run_task(op)["result"], completed["result"])
        self.assertEqual(run_task(uuid4().hex)["reason"], "running_habitat_required")
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def prepare_start(self):
        member = self.member(start=False)
        answer = self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        self.assertEqual(answer["status"], "known")
        return member, uuid4().hex

    def test_restart_proves_a_lost_start_acknowledgement_without_launching_again(self):
        member, op = self.prepare_start()
        service = CoreService(self.core)
        write = service._update

        def fail(db, operation, owner, state, outcome, now=None):
            if operation == op and state == "settled":
                raise OSError("Final service write lost")
            write(db, operation, owner, state, outcome, now)

        args = dict(member_id=member, operation_id=op)
        with patch.object(service, "_update", side_effect=fail), service:
            self.assertEqual(service.request("start", **args)["status"], "known")
        self.assertEqual(len(self.driver.launches), 1)
        for _ in range(2):
            with CoreService(self.reopen()) as service:
                receipt = service.request("start", **args)["result"]
                self.assertEqual(receipt["state"], "settled", receipt)
                self.assertEqual(receipt["outcome"]["operation_state"], "completed")
                self.assertEqual(receipt["outcome"]["habitat_state"], "running")
            self.recover_both()
        self.assertEqual(len(self.driver.launches), 1)

    def test_start_recovery_requires_the_original_request_and_process(self):
        member, op = self.prepare_start()

        def lose_claim(checkpoint):
            if checkpoint == "qemu_dispatched":
                raise RuntimeError("No launch acknowledgement")

        with patch.object(self.core.habitats, "checkpoint", side_effect=lose_claim), CoreService(self.core) as service:
            service.request("start", member_id=member, operation_id=op)
            self.wait_receipt(service, op, "unknown")
        with patch.object(self.driver, "observe", return_value={"state": "unknown"}), CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "unknown")
            self.assertEqual(service.request("start", member_id=member, operation_id=uuid4().hex)["reason"],
                             "original_operation_unresolved")
            with service._database() as db:
                saved = db.execute("SELECT request_hash FROM receipts WHERE operation_id=?", (op,)).fetchone()[0]
                db.execute("UPDATE receipts SET request_hash=? WHERE operation_id=?", ("0" * 64, op))
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "unknown")
            with service._database() as db:
                db.execute("UPDATE receipts SET request_hash=? WHERE operation_id=?", (saved, op))
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
        self.assertEqual(len(self.driver.launches), 1)

    def test_start_refusal_is_reconciled_only_with_no_dispatch_evidence(self):
        member, op = self.prepare_start()
        with (patch.object(self.driver, "dispatch_on_authorize", True, create=True),
              patch.object(self.driver, "launch", side_effect=PermissionError("revoked")),
              CoreService(self.core) as service):
            service.request("start", member_id=member, operation_id=op)
            self.wait_receipt(service, op, "unknown")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "failed")
            self.assertEqual(receipt["outcome"]["reason"], "start_authority_revoked")
            self.assertEqual(len(self.driver.launches), 0)
            new = uuid4().hex
            self.assertEqual(service.request("start", member_id=member, operation_id=new)["status"], "known")
            self.assertEqual(self.wait_receipt(service, new, "settled")["outcome"]["operation_state"], "completed")
        self.assertEqual(len(self.driver.launches), 1)

    def test_late_stop_of_a_closed_archive_does_not_block_fresh_work(self):
        member, original = self.member(), uuid4().hex
        self.lose_final_receipt(member, original)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["state"], "settled")
        self.recover_both()
        stop = uuid4().hex
        self.assertEqual(self.core._resources.stop(uuid4().hex, original, uuid4().hex)["reason"],
                         "activity_owner_mismatch")
        with CoreService(self.reopen()) as service:
            service.request("activity_stop", member_id=member, operation_id=stop, target_operation_id=original)
        self.recover_both()
        self.steps.append(self.final("Fresh"))
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=stop)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "ended")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            later = uuid4().hex
            self.assertEqual(service.request("run", member_id=member, operation_id=later,
                                             objective="Next")["status"], "known")
            self.assertEqual(self.wait_receipt(service, later, "settled")["outcome"]["operation_state"], "completed")
        self.assertEqual(len(self.model_requests), 2)

    def test_missing_or_wrong_subscription_proof_cannot_confirm_an_archived_turn(self):
        member, original = self.member(), uuid4().hex
        self.lose_final_receipt(member, original)
        self.recover_both()
        path = self.root / "service" / "receipts.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            raw, = db.execute("SELECT outcome FROM receipts WHERE operation_id=?", (original,)).fetchone()
            prior = json.loads(raw)
            binding = prior.pop("account_binding")
            for replacement in (None, dict(binding, state="pending"), dict(binding, version=True),
                                dict(binding, account_ref="another")):
                with self.subTest(replacement=replacement):
                    changed = dict(prior, account_binding=replacement) if replacement else prior
                    with db:
                        db.execute("UPDATE receipts SET state='running',outcome=? WHERE operation_id=?",
                                   (json.dumps(changed), original))
                    with CoreService(self.reopen()) as service:
                        receipt = service.request("lookup", operation_id=original)["result"]
                        self.assertEqual(receipt["state"], "unknown", receipt)
            with db:
                db.execute("UPDATE receipts SET state='running',outcome=? WHERE operation_id=?", (raw, original))
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["state"], "settled")
        self.assertEqual(len(self.model_requests), 1)

    def test_confirmed_stop_repairs_a_held_wake_after_lost_chat_write(self):
        from reef.brains import AuthRequired
        from reef.core._impl.chat import store

        def auth(request):
            raise AuthRequired("credential_required")

        member, send, stop, episode = self.member(), uuid4().hex, uuid4().hex, uuid4().hex
        self.steps.append(auth)
        with CoreService(self.core, auto_isolate_models=False, startup_group=episode) as service:
            conversation = service.request("conversation_open", member_id=member,
                                           operation_id=uuid4().hex)["result"]["conversation_id"]
            wake = service.request("conversation_send", operation_id=send,
                                   conversation_id=conversation, body="Once")["result"]["wake"]
            original = wake["operation_id"]
            self.wait_receipt(service, original, "settled")
            invitation = self.check_held_invitation(service, member)
            with patch.object(store(self.core), "observe_activity", side_effect=OSError("Lost chat write")):
                service.request("activity_stop", member_id=member, operation_id=stop, target_operation_id=original)
                receipt = self.wait_receipt(service, stop, "settled")
                self.assertEqual(receipt["outcome"]["activity"]["state"], "ended")
        self.assertEqual(len(store(self.core).unresolved_wakes()), 1)
        self.recover_both()
        for _ in range(2):
            with CoreService(self.reopen(), auto_isolate_models=False, startup_group=episode) as service:
                self.assertEqual(self.check_held_invitation(service, member), invitation)
                self.assertEqual(store(service.core).unresolved_wakes(), [])
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_direct_turn_recovery_requires_its_archived_connection(self):
        from reef.brains import ChatToolsModel
        from tests.core.test_freehand_auth_connections import _chat_sse

        self.core.register_local("fixture", model="toy")
        member, op = self.member(), uuid4().hex
        self.core.bind_model(member, "fixture")
        create = ChatToolsModel.__init__
        transmitted = []

        def send(endpoint, body, headers, settings, guard, arguments, **kwargs):
            self.assertTrue(guard("model_request", arguments))
            transmitted.append(True)
            return 200, _chat_sse("Read once")

        def initialize(adapter, *args, **options):
            create(adapter, *args, **dict(options, transport=send))

        with patch.object(ChatToolsModel, "__init__", initialize):
            self.lose_final_receipt(member, op)
        self.assertEqual(transmitted, [True])
        self.recover_both()
        self.assertNotIn("connection_id", self.core._resources.lookup(op)["result"])
        observed, effects = self.core._resources.recovery_evidence(op)
        original = observed["result"]
        self.assertEqual(original.get("connection_id"), "fixture")
        self.assertEqual(original.get("admission"), "api_key")
        for route in ("other", None):
            core = self.reopen()
            changed = dict(observed, result=dict(original, connection_id=route))
            with (patch.object(core._resources, "recovery_evidence", return_value=(changed, effects)),
                  CoreService(core) as service):
                self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "unknown")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
        self.assertEqual(transmitted, [True])

    def test_interrupted_late_stop_needs_a_matching_control_receipt(self):
        member, original, stop = self.member(), uuid4().hex, uuid4().hex
        self.steps.append(self.final("Once"))
        with CoreService(self.core) as service:
            service.request("run", operation_id=original, member_id=member, objective="Original")
            self.wait_receipt(service, original, "settled")
        self.recover_both()
        service = CoreService(self.reopen())
        update = service._update

        def lose_control(db, operation, owner, state, outcome, now=None):
            if operation == stop and state == "settled":
                raise OSError("Control confirmation lost")
            update(db, operation, owner, state, outcome, now)

        args = dict(operation_id=stop, target_operation_id=original, member_id=member)
        with patch.object(service, "_update", side_effect=lose_control), service:
            self.assertEqual(service.request("activity_stop", **args)["status"], "known")
        with closing(sqlite3.connect(self.core._resources.path)) as db:
            fingerprint, = db.execute("SELECT fingerprint FROM receipts WHERE operation_id=?", (stop,)).fetchone()
            with db:
                db.execute("UPDATE receipts SET fingerprint=? WHERE operation_id=?", ("0" * 64, stop))
            with CoreService(self.reopen()) as service:
                self.assertEqual(service.request("lookup", operation_id=stop)["result"]["state"], "unknown")
            with db:
                db.execute("UPDATE receipts SET fingerprint=? WHERE operation_id=?", (fingerprint, stop))
        self.recover_both()
        for _ in range(2):
            with CoreService(self.reopen()) as service:
                receipt = service.request("activity_stop", **args)["result"]
                self.assertEqual(receipt["state"], "settled", receipt)
                self.assertEqual(receipt["outcome"]["operation_state"], "ended")
                self.assertEqual(receipt["outcome"]["target_operation_id"], original)
        self.assertEqual(len(self.model_requests), 1)

    def test_damaged_archive_version_or_ambiguous_summary_cannot_authorize_deletion(self):
        member, original = self.member(), uuid4().hex
        self.steps.append(self.final("Done"))
        with CoreService(self.core) as service:
            service.request("run", operation_id=original, member_id=member, objective="Once")
            self.wait_receipt(service, original, "settled")
        path = self.root / "service" / "receipts.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            raw, = db.execute("SELECT outcome FROM receipts WHERE operation_id=?", (original,)).fetchone()
            with db:
                db.execute("UPDATE receipts SET outcome=? WHERE operation_id=?",
                           (json.dumps(dict(json.loads(raw), operation_state="unknown")), original))
            with self.subTest("ambiguous service result"):
                self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["reason"],
                                 "resource_history_recovery_pending")
            with db:
                db.execute("UPDATE receipts SET outcome=? WHERE operation_id=?", (raw, original))
        self.recover_both()
        self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["status"], "known")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA user_version=0")
        self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["reason"],
                         "resource_history_recovery_pending")
        self.assertEqual(self.core._resources.lookup(original)["result"]["state"], "ended")

    def test_incomplete_activity_success_stays_live_and_protects_its_evidence(self):
        member, original = self.member(), uuid4().hex
        self.steps.append(self.final("Once"))
        with CoreService(self.core) as service:
            service.request("run", operation_id=original, member_id=member, objective="Once")
            self.wait_receipt(service, original, "settled")
        path = self.root / "service" / "receipts.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            raw, = db.execute("SELECT outcome FROM receipts WHERE operation_id=?", (original,)).fetchone()
            self.assertEqual(json.loads(raw)["operation_state"], "completed")
            with db:
                db.execute("UPDATE receipts SET outcome=? WHERE operation_id=?", ('{"status":"known"}', original))
            with self.subTest("before maintenance"):
                self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["reason"],
                                 "resource_history_recovery_pending")
            self.recover_both()
            with self.subTest("after maintenance"):
                self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["reason"],
                                 "resource_history_recovery_pending")
            row = db.execute("SELECT archived,outcome FROM receipt_history WHERE operation_id=?", (original,))
            self.assertEqual(row.fetchone(), (0, '{"status":"known"}'))
            with db:
                db.execute("UPDATE receipts SET outcome=? WHERE operation_id=?", (raw, original))
        self.recover_both()
        self.assertEqual(self.core.delete_resource_history([original], actor=_ADMIN)["status"], "known")
        self.assertEqual(len(self.model_requests), 1)
