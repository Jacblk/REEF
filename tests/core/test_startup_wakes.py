"""A Core startup invites a choice even when the member's guest is off."""

import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_autonomous_service as fixtures
from tests.core import test_runtime as runtime


class StartupWakeTests(unittest.TestCase):
    reopen = fixtures.AutonomousServiceTests.reopen
    member = fixtures.AutonomousServiceTests.member
    final = staticmethod(fixtures.AutonomousServiceTests.final)
    configure = fixtures.AutonomousServiceTests.configure
    wait_for = fixtures.AutonomousServiceTests.wait_for

    def setUp(self):
        fixtures.AutonomousServiceTests.setUp(self)
        self.consume_startup_steps = True

    def read(self, member):
        return self.core.workspace(member, discover=False).execute("autonomy", {
            "version": 1, "action": "read", "arguments": {}})["result"]

    def test_only_a_clean_stop_or_stable_listener_ends_a_managed_fault(self):
        from reef.core._impl.managed_start import ManagedStart
        directory = self.folder / "private-runtime"
        directory.mkdir(mode=0o700)
        first = ManagedStart(directory)
        retry = ManagedStart(directory)
        self.assertEqual(first.group, retry.group)
        retry.finish()
        self.assertNotEqual(first.group, ManagedStart(directory).group)

    def test_automatic_restarts_share_one_invitation_and_normal_starts_remain_independent(self):
        member = self.member(start=False)
        group = uuid4().hex
        self.steps.extend([self.final("Keep resting."), self.final("Another normal start.")])
        with CoreService(self.core, startup_group=group) as service:
            service.poll_startup_wakes()
            first = self.wait_for(lambda: self.read(member)["startup_wake"], lambda w: w["state"] == "completed")
        for _ in range(2):
            self.core = self.reopen()
            with CoreService(self.core, startup_group=group) as service:
                service.poll_startup_wakes()
                self.assertEqual(self.read(member)["startup_wake"]["operation_id"], first["operation_id"])
                self.assertEqual(len(self.model_requests), 1)
        with CoreService(self.core, startup_group=uuid4().hex) as service:
            service.poll_startup_wakes()
            second = self.wait_for(lambda: self.read(member)["startup_wake"], lambda w: w["state"] == "completed")
            self.assertNotEqual(first["operation_id"], second["operation_id"])
        self.assertEqual(len(self.model_requests), 2)
        self.assertEqual(self.driver.launches, [])

    def test_background_wake_can_power_on_only_by_member_choice(self):
        member = self.member(start=False)
        self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        self.configure(member, wake_at_ns=time.time_ns() + 10**12)
        policy = self.read(member)["policy"]
        self.steps.extend((runtime.CoreRuntimeTests.choose("tools.connect", {"capability": "habitat"}, "connect"),
                           runtime.CoreRuntimeTests.choose("habitat.start", {}, "power-on"),
                           self.final("I choose to start my QEMU.")))
        with CoreService(self.core) as service:
            self.assertEqual(self.driver.launches, [])
            # Observe the service invitation without rebuilding an authorized
            # workspace and connecting to the guest on every 10 ms poll.
            wake = self.wait_for(lambda: self.core.startup_wake(member),
                                 lambda value: value["state"] == "completed")
            self.assertEqual(self.read(member)["startup_wake"], wake)
            self.assertIn("one-time wake notice", str(self.model_requests[0]["input_items"]))
            self.assertEqual(self.read(member)["policy"], policy)
            service.poll_startup_wakes()
            self.assertEqual(len(self.driver.launches), 1)
            self.assertEqual(self.driver.launches[0].member_id, member)
            self.assertEqual(service.request("lookup", operation_id=wake["operation_id"])["result"]["state"],
                             "settled")
        self.assertEqual(len(self.model_requests), 3)

    def test_combined_startup_honors_timer_requirement(self):
        self.check_combined_requirement("timer")

    def test_combined_timer_honors_startup_requirement(self):
        self.check_combined_requirement("startup")

    def check_combined_requirement(self, source):
        member = self.member(source)
        session = self.core.workspace(member, discover=False)
        selected = session.execute("memories", {"version": 1, "action": "commit",
            "arguments": {"expected_head": 0, "selection": [
                {"mode": "current", "requirement": "optional", "require_on": [source]}]},
            "operation_id": uuid4().hex})
        self.assertEqual(selected["status"], "known", selected)
        self.configure(member, wake_at_ns=time.time_ns())
        with CoreService(self.core) as service:
            chosen = service.poll_autonomy()["result"]
            self.assertEqual(chosen["member_id"], member)
            wake = self.wait_for(lambda: self.read(member)["startup_wake"],
                                 lambda result: result["state"] not in {"accepted", "pending"})
            self.assertEqual(wake["operation_id"], chosen["operation_id"])
            self.assertEqual(wake["reason"], "required_memory_unavailable", wake)
            service.poll_startup_wakes()
        self.assertFalse(self.model_requests)
    def test_due_timer_offline_retains_original_id_while_member_chooses_rest(self):
        member = self.member()
        self.driver.runtimes[self.driver.launches[0].start_id] = {"state": "stopped"}
        self.configure(member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("Leave the guest off."))
        with CoreService(self.core) as service:
            service.poll_autonomy()
            blocked = self.core.autonomous_snapshot(member)
            self.assertEqual(blocked["reason"], "habitat_stopped")
            service.poll_startup_wakes()
            self.wait_for(lambda: self.read(member)["startup_wake"], lambda value: value["state"] == "completed")
            service.poll_autonomy()
            current = self.core.autonomous_snapshot(member)
            self.assertEqual(current["operation_id"], blocked["operation_id"])
            self.assertEqual(current["reason"], "habitat_stopped")
            self.assertNotEqual(current["operation_id"], current["startup_wake"]["operation_id"])
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_unverified_allocation_blocks_its_timer_without_losing_another_candidate(self):
        member, other = self.member(), self.member("Moss")
        for candidate in (member, other):
            self.configure(candidate, wake_at_ns=time.time_ns())
        allocation = self.core.habitats.allocation

        def observe(context, identity, **options):
            if identity == member:
                raise ValueError("Original allocation is not prepared")
            return allocation(context, identity, **options)

        with patch.object(self.core.habitats, "allocation", side_effect=observe):
            candidates = self.core.autonomous_candidates()["result"]["candidates"]
        self.assertEqual([item["member_id"] for item in candidates], [other])
        self.assertEqual(self.core.autonomous_snapshot(member)["reason"], "habitat_runtime_unverified")
        self.assertEqual(self.model_requests, [])

    def test_no_provider_fallback_or_retry_when_model_missing(self):
        member = self.member()
        self.core.set_default_connection(clear=True)
        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            wake = self.read(member)["startup_wake"]
            self.assertEqual(wake["state"], "blocked")
            self.assertEqual(wake["reason"], "model_not_configured")
            self.core.set_default_connection("reef-core")
            service.poll_startup_wakes()
            self.assertEqual(wake, self.read(member)["startup_wake"])
        self.assertEqual(self.model_requests, [])

    def test_unsubmitted_wake_waits_for_live_cpu_and_memory_without_changing_id(self):
        member = self.member(start=False)
        group = uuid4().hex
        self.steps.append(self.final("Keep resting."))
        with CoreService(self.core, startup_group=group) as service:
            original = self.core.startup_wake(member)["operation_id"]
            for reason in ("host_cpu_capacity", "host_memory_capacity"):
                with patch.object(self.core._resources, "_worker_reason", return_value=reason):
                    service.poll_startup_wakes()
                    wake = self.core.startup_wake(member)
                    self.assertEqual((wake["state"], wake["reason"]), ("pending", reason))
                    self.assertEqual(wake["operation_id"], original)
            self.assertEqual(self.model_requests, [])
        self.core = self.reopen()
        with CoreService(self.core, startup_group=group) as service:
            service.poll_startup_wakes()
            wake = self.wait_for(lambda: self.core.startup_wake(member), lambda w: w["state"] == "completed")
            self.assertEqual(wake["operation_id"], original)
            service.poll_startup_wakes()
            self.assertEqual(len(self.model_requests), 1)
            self.assertEqual(self.driver.launches, [])

    def test_managed_restart_preserves_a_final_capacity_refusal_without_resubmission(self):
        member = self.member(start=False)
        group = uuid4().hex
        with CoreService(self.core, startup_group=group) as service:
            original = self.core.startup_wake(member)["operation_id"]
            # Preview has room, but the actual grant observes a drop in memory.
            samples = [(4, "fixture", {"total_bytes": 16 * 1024**3, "available_bytes": available})
                       for available in (8 * 1024**3, 128 * 1024**2)]
            with patch("reef.core._impl.measurements._cpu_memory", side_effect=samples):
                service.poll_startup_wakes()
            refused = service.request("lookup", operation_id=original)["result"]
            self.assertEqual((refused["state"], refused["outcome"]["reason"]), ("refused", "host_memory_capacity"))
            notice = self.read(member)["startup_wake"]
            self.assertEqual((notice["state"], notice["reason"]), ("blocked", "host_memory_capacity"))

        for archived in (False, True):
            if archived:
                result = self.core.recover_ledger_capacity("service", actor={"kind": "human"})
                self.assertEqual(result["status"], "known", result)
                self.assertEqual(result["result"]["archived"], 1)
            self.core = self.reopen()
            with CoreService(self.core, startup_group=group) as service:
                service.poll_startup_wakes()
                self.assertEqual(service.request("lookup", operation_id=original)["result"], refused)
                self.assertEqual(self.read(member)["startup_wake"], notice)
        self.assertEqual(self.model_requests, [])

    def test_managed_restart_keeps_a_missing_handoff_unknown_without_resubmission(self):
        member = self.member(start=False)
        group = uuid4().hex
        with CoreService(self.core, startup_group=group) as service:
            original = self.core.startup_wake(member)["operation_id"]
            with patch.object(service, "_update", side_effect=OSError("Lost service insert")):
                service.poll_startup_wakes()
            self.assertEqual(service.request("lookup", operation_id=original)["reason"], "operation_not_found")
        self.core = self.reopen()
        with CoreService(self.core, startup_group=group) as service:
            service.poll_startup_wakes()
            notice = self.read(member)["startup_wake"]
            self.assertEqual(notice["operation_id"], original)
            self.assertEqual((notice["state"], notice["reason"]), ("unknown", "startup_handoff_unconfirmed"))
            self.assertEqual(service.request("lookup", operation_id=original)["reason"], "operation_not_found")
        self.assertEqual(self.model_requests, [])

    def test_lost_service_insert_reconciles_a_provably_unused_wake_on_restart(self):
        member = self.member()
        with CoreService(self.core) as service:
            # The admission ledger committed before the service transaction
            # failed. Neither a worker nor a durable service receipt exists.
            with patch.object(service, "_update", side_effect=OSError("lost service insert")):
                service.poll_startup_wakes()
            wake = self.read(member)["startup_wake"]
            self.assertEqual(wake["state"], "unknown")
            op = wake["operation_id"]
            self.assertEqual(service.request("lookup", operation_id=op)["reason"], "operation_not_found")
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        self.core = self.reopen()
        self.steps.append(self.final("Rest"))
        with CoreService(self.core):
            activity = self.core.resource_snapshot(member)["activities"][0]
            self.assertEqual(activity["operation_id"], op)
            self.assertEqual(activity["state"], "ended")
            self.assertEqual(activity["reason"], "unused_grant_reconciled")
            self.assertNotEqual(self.read(member)["startup_wake"]["operation_id"], op)
        # The unused original wake is not replayed. A later service start may
        # deliver its own one-time notice.
        self.assertTrue(all("one-time wake notice" in str(request["input_items"])
                            for request in self.model_requests))

    def test_lost_timer_submission_marks_the_combined_notice_unknown_without_retry(self):
        member = self.member()
        self.configure(member, wake_at_ns=time.time_ns())
        with CoreService(self.core) as service:
            with patch.object(service, "_update", side_effect=OSError("lost service insert")):
                with self.assertRaises(OSError):
                    service.poll_autonomy()
            status = self.core.autonomous_snapshot(member)
            wake = status["startup_wake"]
            self.assertEqual(wake["operation_id"], status["operation_id"])
            self.assertEqual(status["state"], "recovery_needed")
            self.assertEqual(wake["state"], "unknown")
            service.poll_startup_wakes()
            service.poll_autonomy()
            self.assertEqual(self.read(member)["startup_wake"], wake)
        self.assertEqual(self.model_requests, [])

    def test_one_invitation_per_service_start_including_member_chosen_rest(self):
        resting, default = self.member(), self.member("Moss", start=False)
        self.configure(resting)
        self.driver.runtimes[self.driver.launches[0].start_id] = {"state": "stopped"}
        service = CoreService(self.core)
        previous = set()
        for _ in range(2):
            self.steps.extend([self.final("I will rest."), self.final("I choose to remain silent.")])
            with service:
                for member in (resting, default):
                    self.assertEqual(self.read(member)["startup_wake"]["state"], "pending")
                for _ in range(2):
                    service.poll_startup_wakes()
                    self.wait_for(lambda: service.request("snapshot")["result"]["members"],
                        lambda rows: all(row["autonomy"]["startup_wake"]["state"] != "accepted" for row in rows))
                rows = service.request("snapshot")["result"]["members"]
                for row in rows:
                    member = row["member_id"]
                    autonomy = row["autonomy"]
                    wake = autonomy["startup_wake"]
                    self.assertEqual(wake["state"], "completed", wake)
                    self.assertNotIn(wake["operation_id"], previous)
                    previous.add(wake["operation_id"])
                    self.assertEqual(self.read(member)["startup_wake"], wake)
                    self.assertEqual(autonomy["state"], "resting")
                    self.assertEqual(autonomy["rest_reason"], "member_rest" if member == resting else "default_rest")
                    self.assertEqual(autonomy["habitat_reason"],
                                     "habitat_stopped" if member == resting else "habitat_unavailable")
                    self.assertIsNone(autonomy["next_at_ns"])
                service.poll_startup_wakes()
                service.poll_autonomy()
            self.assertEqual(len(self.model_requests), len(previous))
            self.assertEqual(len(self.driver.launches), 1)
            self.assertEqual(self.read(resting)["version"], 1)
            self.assertEqual(self.read(default)["version"], 0)
