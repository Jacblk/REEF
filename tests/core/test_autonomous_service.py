"""Autonomous service activity uses member rules and original execution receipts."""

from contextlib import closing, contextmanager
from functools import partial
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from reef.brains import AuthRequired, ModelStepError
from tests.core import test_runtime as fixtures


class AutonomousServiceTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def configure(self, member, *, wake_at_ns=None, wake_on=(), version=0):
        session = self.core.workspace(member, discover=False)
        result = session.execute("autonomy", {"version": 1, "action": "configure",
            "arguments": {"expected_version": version, "policy": {
                "wake_on": list(wake_on), "not_before_ns": 0, "wake_at_ns": wake_at_ns}},
            "operation_id": uuid4().hex})
        self.assertEqual(result["status"], "known", result)
        return result

    def wait_for(self, observe, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            value = observe()
            if predicate(value):
                return value
            time.sleep(.01)
        self.fail("Expected original activity evidence was not observed")

    def test_default_rest_and_status_reads_never_create_model_activity(self):
        member = self.member()
        self.consume_startup_steps = True
        self.steps.append(self.final("Keep resting"))
        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            self.wait_for(lambda: self.core.startup_wake(member), lambda wake: wake["state"] == "completed")
            self.assertEqual(len(self.model_requests), 1)
            for _ in range(2):
                service.poll_autonomy()
                snapshot = service.request("snapshot")
                self.assertEqual(snapshot["status"], "known", snapshot)
                status = next(item for item in snapshot["result"]["members"]
                              if item["member_id"] == member)["autonomy"]
                self.assertEqual(status["state"], "resting")
                self.assertIsNone(status["next_at_ns"])
                self.assertIsNone(status["operation_id"])
        self.assertEqual(len(self.model_requests), 1)

    def test_member_timer_runs_once_without_a_desktop_and_does_not_replay_after_restart(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("I choose to remain silent"))
        with CoreService(self.core) as service:
            self.wait_for(lambda: service.request("snapshot"), lambda value:
                any(item["action"] == "run" and item["state"] == "settled"
                    for item in value["result"]["operations"]))
            receipt = service.request("snapshot")["result"]["operations"][0]
            original = receipt["operation_id"]
            service.poll_autonomy()
            self.assertEqual(len(self.model_requests), 1,
                             service.request("lookup", operation_id=original))
            self.assertEqual(self.core.resource_snapshot()["activities"][0]["request_kind"], "autonomous")
        with CoreService(self.reopen()) as service:
            service.poll_autonomy()
            observed = service.request("lookup", operation_id=original)
            self.assertEqual(observed["result"]["state"], "settled")
        self.assertEqual(len(self.model_requests), 1)

    @contextmanager
    def hold_receipt_reader(self, service, member):
        with closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM receipt_history").fetchone()
            # Selection reserves this ID before the managed invitation
            # or the run intent can commit to the service database.
            grant, = self.wait_for(lambda: self.core.resource_snapshot(member)["activities"], bool)
            snapshot = service.request("snapshot")
            self.assertEqual(snapshot["status"], "known", snapshot)
            self.assertEqual(self.model_requests, [])
            yield grant["operation_id"]

    def test_timer_waiting_for_a_receipt_reader_keeps_snapshots_available(self):
        self.check_timer_with_reader(startup_group=None)

    def test_managed_timer_waiting_to_record_its_invitation_keeps_snapshots_available(self):
        self.check_timer_with_reader(startup_group=uuid4().hex)

    def check_timer_with_reader(self, *, startup_group):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("Done"))
        with CoreService(self.core, startup_group=startup_group) as service:
            with self.hold_receipt_reader(service, member) as original:
                self.assertEqual(service.request("lookup", operation_id=original)["status"], "unknown")
            observed = self.wait_for(lambda: service.request("lookup", operation_id=original),
                                     lambda value: (value.get("result") or {}).get("state") == "settled")
            self.assertEqual(observed["result"]["outcome"]["operation_state"], "completed", observed)
            self.assertEqual(self.core.startup_wake(member)["operation_id"], original)
        self.assertEqual(len(self.model_requests), 1)

    def test_receipt_reader_outlasting_timer_admission_never_replays_the_grant(self):
        self.check_expired_timer(startup_group=None)

    def test_managed_timer_expiry_keeps_status_available_and_blocks_a_second_invitation(self):
        self.check_expired_timer(startup_group=uuid4().hex)

    def expire_timer(self, startup_group):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        with CoreService(self.core, startup_group=startup_group) as service:
            with self.hold_receipt_reader(service, member) as original:
                expired = self.wait_for(lambda: self.core.autonomous_snapshot(member),
                                        lambda value: value["state"] == "recovery_needed")
                self.assertEqual(expired["operation_id"], original)
                self.assertEqual(expired["startup_wake"]["state"], "unknown")
                self.assertEqual(service.request("snapshot")["status"], "known")
            self.assertEqual(service.request("lookup", operation_id=original)["status"], "unknown")
            service.poll_autonomy()
        return member, original, expired["startup_wake"]["operation_id"]

    def check_expired_timer(self, *, startup_group):
        member, original, notice = self.expire_timer(startup_group)
        self.core = self.reopen()
        with CoreService(self.core, startup_group=startup_group) as service:
            service.poll_autonomy()
            if startup_group is not None:
                service.poll_startup_wakes()
                wake = self.core.startup_wake(member)
                self.assertEqual((wake["operation_id"], wake["state"], wake["reason"]),
                                 (notice, "blocked", "original_operation_unresolved"))
            grant, = self.core.resource_snapshot(member)["activities"]
            self.assertEqual((grant["operation_id"], grant["state"]), (original, "ended"))
        self.assertEqual(self.model_requests, [])
        if startup_group is not None:
            self.assertEqual(self.startup_requests, [])

    def test_interrupted_new_startup_group_keeps_its_own_invitation_after_an_old_timer_expires(self):
        member, original, notice = self.expire_timer(uuid4().hex)
        group = uuid4().hex

        class LostNoticeAcknowledgement(sqlite3.Connection):
            inserted = False

            def execute(self, sql, *args):
                if sql.startswith("INSERT INTO startup_notices"):
                    self.inserted = True
                return super().execute(sql, *args)

            def __exit__(self, *args):
                result = super().__exit__(*args)
                if self.inserted:
                    raise OSError("Lost notice acknowledgement")
                return result

        # The new group saved its notice but has not yet reconciled the old grant.
        connect = partial(sqlite3.connect, factory=LostNoticeAcknowledgement)
        with patch.object(sqlite3, "connect", connect), self.assertRaisesRegex(OSError, "Lost notice"):
            with CoreService(self.reopen(), startup_group=group):
                self.fail("Expected interrupted startup")
        self.core = self.reopen()
        with CoreService(self.core, startup_group=group) as service:
            wake = self.core.startup_wake(member)
            self.assertEqual(wake["state"], "pending", wake)
            self.assertNotIn(wake["operation_id"], (original, notice))
            service.poll_startup_wakes()
        self.assertEqual(self.model_requests, [])
        self.assertEqual(len(self.startup_requests), 1)

    def test_scheduler_start_failure_closes_service_and_releases_execution_ownership(self):
        service = CoreService(self.core)
        start = threading.Thread.start

        def fail_scheduler(thread):
            if thread.name == "reef-autonomy":
                raise RuntimeError("Fixture thread could not start")
            return start(thread)

        with patch.object(threading.Thread, "start", fail_scheduler):
            with self.assertRaises(RuntimeError):
                service.__enter__()
        with self.assertRaises(RuntimeError):
            service.request("snapshot")
        with CoreService(self.reopen()) as replacement:
            self.assertEqual(replacement.request("snapshot")["status"], "known")

    def test_stopping_a_held_original_allows_a_new_independent_timer(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())

        def require_auth(request):
            raise AuthRequired("credential_required")

        self.steps.append(require_auth)
        with CoreService(self.core) as service:
            def scheduled_run(previous=None):
                # The background worker may already have admitted this timer.
                # A subsequent poll can legitimately have no selection.
                service.poll_autonomy()

                def new_runs():
                    operations = service.request("snapshot")["result"]["operations"]
                    return [row for row in operations
                            if row["action"] == "run" and row["operation_id"] != previous]

                receipt, = self.wait_for(new_runs, bool)
                operation = receipt["operation_id"]
                self.wait_for(lambda: service.request("lookup", operation_id=operation),
                              lambda value: value["result"]["state"] == "settled")
                return operation

            original = scheduled_run()
            self.configure(member, wake_at_ns=time.time_ns(), version=1)
            service.poll_autonomy()
            self.assertEqual(len(self.model_requests), 1)
            self.steps.append(self.final("A newly scheduled activity"))
            stop = uuid4().hex
            service.request("activity_stop", member_id=member, operation_id=stop,
                            target_operation_id=original)
            self.wait_for(lambda: service.request("lookup", operation_id=stop),
                          lambda value: value["result"]["state"] == "settled")
            later = scheduled_run(original)
            self.assertNotEqual(later, original)
        self.assertEqual(len(self.model_requests), 2)

    def test_failed_final_authority_check_does_not_keep_selecting_the_same_member(self):
        driver = self.driver

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                driver.runtimes.clear()
                return {"status": "selected", "candidate_id": "admit_0"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        members = [self.member(), self.member("Moss")]
        for member in members:
            self.configure(member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("The other member is eligible"))
        with CoreService(self.core) as service:
            running = dict(driver.runtimes)
            denied = service.poll_autonomy()
            driver.runtimes.update(running)
            self.assertEqual(denied["reason"], "allocation_authority_changed", denied)
            blocked = [member for member in members if
                       self.core.autonomous_snapshot(member)["reason"] == "allocation_authority_changed"]
            self.assertEqual(len(blocked), 1)
            self.assertGreater(self.core.autonomous_snapshot(blocked[0])["next_check_ns"], time.time_ns())
            result = service.poll_autonomy()
            self.assertEqual(result["result"]["member_id"], next(m for m in members if m not in blocked))
        self.assertEqual(len(self.model_requests), 1)

    def test_deferred_selection_cools_only_the_offered_opportunities(self):
        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                return {"status": "selected", "candidate_id": "wait"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        first, second = self.member(), self.member("Moss")
        for member in (first, second):
            self.configure(member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("A newly eligible timer runs."))
        with CoreService(self.core) as service:
            wait = service.poll_autonomy()
            self.assertEqual(wait["result"]["allocation"]["state"], "deferred")
            view = self.core.autonomous_snapshot(first)
            self.assertEqual(view["reason"], "selection_deferred")
            self.assertGreater(view["next_check_ns"], time.time_ns())
            self.assertIsNone(service.poll_autonomy()["result"]["selected"])
            self.configure(second, version=1, wake_at_ns=time.time_ns())
            selected = service.poll_autonomy()
            self.assertEqual(selected["result"]["member_id"], second, selected)
        self.assertEqual(len(self.model_requests), 1)

    def test_laya_selection_does_not_block_status_or_override_a_new_human_activity(self):
        entered, release, model_entered, model_release = (threading.Event() for _ in range(4))

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Decision fixture was not released")
                return {"status": "selected", "candidate_id": candidates[0]["id"]}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        first, second = self.member(), self.member("Moss")
        for member in (first, second):
            self.configure(member, wake_at_ns=time.time_ns())

        def human_work(request):
            model_entered.set()
            if not model_release.wait(5):
                raise AssertionError("Human fixture was not released")
            return self.final("Only the independently admitted human activity ran")

        self.steps.append(human_work)
        result = []
        with CoreService(self.core) as service:
            selector = threading.Thread(target=lambda: result.append(service.poll_autonomy()))
            selector.start()
            try:
                self.assertTrue(entered.wait(3))
                snapshot = []
                reader = threading.Thread(target=lambda: snapshot.append(service.request("snapshot")))
                reader.start()
                reader.join(1)
                self.assertFalse(reader.is_alive(), "Status must remain available while Laya is pending")
                self.assertEqual(snapshot[0]["status"], "known")
                accepted = service.request("run", member_id=first, operation_id=uuid4().hex,
                                           objective="An independent human activity")
                self.assertEqual(accepted["status"], "known", accepted)
                self.assertTrue(model_entered.wait(2))
                release.set()
                selector.join(3)
                self.assertFalse(selector.is_alive())
                self.assertIsNone((result[0].get("result") or {}).get("selected"))
                self.assertEqual(len(self.model_requests), 1)
            finally:
                release.set()
                model_release.set()
                selector.join(5)

    def test_isolation_spends_only_the_interrupted_timer_and_releases_the_account(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())

        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        def settled_timer(service, previous=None):
            # The background scheduler can win either selection. Observe the
            # one actual run, regardless of which poll returned the grant.
            poll = service.poll_autonomy()
            self.assertEqual(poll["status"], "known", poll)

            def runs():
                page = service.request("snapshot_page", section="operations")
                self.assertEqual(page["status"], "known", page)
                return [row for row in page["result"]["items"] if row["action"] == "run"
                        and row["member_id"] == member and row["operation_id"] != previous]

            row, = self.wait_for(runs, lambda rows: rows and rows[0]["state"] == "settled")
            operation = row["operation_id"]
            if "operation_id" in poll["result"]:
                self.assertEqual(poll["result"]["operation_id"], operation)
            receipt = service.request("lookup", operation_id=operation)["result"]
            self.assertEqual(receipt["state"], "settled")
            return operation, receipt

        self.steps.extend((uncertain, self.final("A later scheduled activity")))
        with CoreService(self.core) as service:
            original, receipt = settled_timer(service)
            self.assertTrue(receipt["outcome"]["automatic"])
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            service.poll_autonomy()
            service.poll_startup_wakes()
            self.assertEqual(len(self.model_requests), 1)
            self.configure(member, wake_at_ns=time.time_ns(), version=1)
            next_activity, later = settled_timer(service, original)
            self.assertNotEqual(next_activity, original)
            self.assertEqual(later["outcome"]["operation_state"], "completed")
            self.assertEqual(service.request("lookup", operation_id=original)["result"], receipt)
        self.assertEqual(len(self.model_requests), 2)

    def test_manual_mode_blocks_new_opportunities_across_restart(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())

        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(uncertain)
        with CoreService(self.core, auto_isolate_models=False) as service:
            original = service.poll_autonomy()["result"]["operation_id"]
            self.wait_for(lambda: service.request("lookup", operation_id=original),
                          lambda value: value["result"]["state"] == "unknown")
            self.configure(member, wake_at_ns=time.time_ns(), version=1)
            service.poll_autonomy()
            self.assertEqual(len(self.model_requests), 1)
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            service.poll_autonomy()
            snapshot = service.request("snapshot")
            state = snapshot["result"]["members"][0]["autonomy"]
            self.assertEqual(state["state"], "recovery_needed", state)
            self.assertEqual(state["operation_id"], original)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        self.assertEqual(len(self.model_requests), 1)

    def test_activity_worker_start_failure_releases_only_the_unused_grant(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        start = threading.Thread.start

        def fail_activity(thread):
            if thread.name.startswith("reef-operation-"):
                raise RuntimeError("Fixture worker could not start")
            return start(thread)

        with CoreService(self.core) as service:
            with patch.object(threading.Thread, "start", fail_activity):
                outcome = service.poll_autonomy()
            self.assertEqual(outcome["result"]["state"], "settled", outcome)
            self.assertEqual(outcome["result"]["outcome"]["reason"], "worker_unavailable")
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            service.poll_autonomy()
        self.assertEqual(self.model_requests, [])

    def test_startup_reconciles_a_proven_unused_grant_without_replaying_its_timer(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        with CoreService(self.core) as service:
            # Fault at the worker-entry seam: the original accepted receipt and
            # resource grant survive, but execution never begins or acknowledges.
            with patch.object(service, "_perform", return_value=None):
                original = service.poll_autonomy()["result"]["operation_id"]
        self.core = self.reopen()
        with CoreService(self.core) as service:
            service.poll_autonomy()
            self.assertEqual(self.model_requests, [])
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(self.core._autonomy.lookup(member, original)["result"]["state"], "ended")
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["state"], "settled")
            self.configure(member, wake_at_ns=time.time_ns(), version=1)
            self.steps.append(self.final("A new independently scheduled activity"))
            result = service.poll_autonomy()
            later = result["result"]["operation_id"]
            self.assertNotEqual(later, original)
            self.wait_for(lambda: service.request("lookup", operation_id=later),
                          lambda value: value["result"]["state"] == "settled")
        self.assertEqual(len(self.model_requests), 1)

    def test_interrupted_original_resume_requires_explicit_recovery_and_then_allows_new_work(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())

        def require_auth(request):
            raise AuthRequired("credential_required")

        self.steps.append(require_auth)
        with CoreService(self.core) as service:
            original = service.poll_autonomy()["result"]["operation_id"]
            self.wait_for(lambda: service.request("lookup", operation_id=original),
                          lambda value: value["result"]["state"] == "settled")
        # A restart after the original resource reacquisition, before a worker
        # resumes the held brain. This is a real durable grant, not a new turn.
        acquired = self.core._resources.resume(original, uuid4().hex)
        self.assertEqual(acquired["status"], "known", acquired)
        self.core = self.reopen()
        with CoreService(self.core) as service:
            service.poll_autonomy()
            grant = self.core._resources.lookup(original)["result"]
            self.assertEqual(grant["state"], "unknown")
            self.assertFalse(grant["worker"])
            self.assertEqual(len(self.model_requests), 1)
            self.steps.append(self.final("Finish the original activity"))
            resume = uuid4().hex
            service.request("resume", member_id=member, operation_id=resume)
            self.wait_for(lambda: service.request("lookup", operation_id=resume),
                          lambda value: value["result"]["state"] == "settled")
            self.assertEqual(self.core._resources.lookup(original)["result"]["state"], "ended")
            self.configure(member, wake_at_ns=time.time_ns(), version=1)
            self.steps.append(self.final("A later independent activity"))
            later = service.poll_autonomy()["result"]["operation_id"]
            self.wait_for(lambda: service.request("lookup", operation_id=later),
                          lambda value: value["result"]["state"] == "settled")
        self.assertEqual(len(self.model_requests), 3)

    def lost_control_acknowledgement(self, action):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())

        def require_auth(request):
            raise AuthRequired("credential_required")

        self.steps.append(require_auth)
        lost = uuid4().hex
        with CoreService(self.core) as service:
            original = service.poll_autonomy()["result"]["operation_id"]
            self.wait_for(lambda: service.request("lookup", operation_id=original),
                          lambda value: value["result"]["state"] == "settled")
            target = {"target_operation_id": original} if action == "activity_stop" else {}
            with patch.object(service, "_perform", return_value=None):
                accepted = service.request(action, member_id=member, operation_id=lost, **target)
                self.assertEqual(accepted["status"], "known", accepted)
        self.core = self.reopen()
        with CoreService(self.core) as service:
            if action == "resume":
                self.steps.append(self.final("Finish the original activity"))
            recovery = uuid4().hex
            service.request(action, member_id=member, operation_id=recovery, **target)
            self.wait_for(lambda: service.request("lookup", operation_id=recovery),
                          lambda value: value["result"]["state"] == "settled")
            self.assertEqual(self.core._resources.lookup(original)["result"]["state"], "ended")
            self.assertEqual(service.request("lookup", operation_id=lost)["result"]["state"], "settled")
            self.configure(member, wake_at_ns=time.time_ns(), version=1)
            self.steps.append(self.final("A new independently authorized activity"))
            later = service.poll_autonomy()["result"]["operation_id"]
            self.wait_for(lambda: service.request("lookup", operation_id=later),
                          lambda value: value["result"]["state"] == "settled")

    def test_lost_resume_ack_is_settled_by_the_exact_original_turn(self):
        self.lost_control_acknowledgement("resume")

    def test_lost_stop_ack_does_not_become_a_permanent_autonomy_pause(self):
        self.lost_control_acknowledgement("activity_stop")

    def test_refused_resume_preserves_the_held_original_for_later_explicit_recovery(self):
        from tests.core._resource_fixture import observe

        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())

        def require_auth(request):
            raise AuthRequired("credential_required")

        self.steps.append(require_auth)
        with CoreService(self.core) as service:
            original = service.poll_autonomy()["result"]["operation_id"]
            self.wait_for(lambda: service.request("lookup", operation_id=original),
                          lambda value: value["result"]["state"] == "settled")
            from tests.core._resource_fixture import default_account_id
            self.core.observe_resources(default_account_id(self.core), {
                "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns(),
                "valid_for_seconds": 3600, "authorization": "authorized", "availability": "restricted",
                "included_only": "verified"}, uuid4().hex)
            denied = uuid4().hex
            service.request("resume", member_id=member, operation_id=denied)
            self.wait_for(lambda: service.request("lookup", operation_id=denied),
                          lambda value: value["result"]["state"] == "settled")
            self.assertEqual(self.core._autonomy.lookup(member, original)["result"]["state"], "held")
            self.assertEqual(observe(self.core)["status"], "known")
            self.steps.append(self.final("Resume the same held turn after evidence is restored"))
            resume = uuid4().hex
            service.request("resume", member_id=member, operation_id=resume)
            self.wait_for(lambda: service.request("lookup", operation_id=resume),
                          lambda value: value["result"]["state"] == "settled")
            self.assertEqual(self.core._resources.lookup(original)["result"]["state"], "ended")
        self.assertEqual(len(self.model_requests), 2)


if __name__ == "__main__":
    unittest.main()
