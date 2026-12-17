"""Exercise shared account custody through public Core and desktop commands."""

from concurrent.futures import ThreadPoolExecutor
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures


class ActivityAdmissionTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_busy_human_wake_is_durably_refused_before_service_acceptance(self):
        first, second = self.member("First"), self.member("Second")
        entered, release = threading.Event(), threading.Event()
        first_id, refused_id = uuid4().hex, uuid4().hex

        def blocked(request):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.final("Original turn finished")

        self.steps.append(blocked)
        with CoreService(self.core) as service:
            try:
                accepted = service.request("run", member_id=first, operation_id=first_id, objective="First")
                self.assertEqual(accepted["status"], "known", accepted)
                self.assertTrue(entered.wait(5))
                refused = service.request("run", member_id=second, operation_id=refused_id, objective="Second")
                self.assertEqual(refused["status"], "rejected", refused)
                self.assertEqual(refused["reason"], "account_busy")
            finally:
                release.set()
        with CoreService(self.reopen()) as service:
            same = service.request("run", member_id=second, operation_id=refused_id, objective="Second")
            self.assertEqual(same["status"], "rejected", same)
            self.assertEqual(same["reason"], "account_busy")
        self.assertEqual(len(self.model_requests), 1)

    def test_resource_view_exposes_only_the_members_own_next_turn_request_policy(self):
        self.core.register_local("loop", model="lab/private")
        member = self.member(start=False, bind_account=False)
        self.core.bind_model(member, "loop")
        self.core.configure_request("reef-core", first_response_seconds=600)
        expected = self.core.configure_request("loop", first_response_seconds=210, max_retries=0)
        session = self.core.workspace(member, discover=False)
        value = session.execute("resources", {"version": 1, "action": "read", "arguments": {}})
        policy = value["result"]["turn_policy"]
        self.assertEqual(policy["request_timeout_seconds"], 210)
        self.assertEqual(policy["next_turn_request"], expected)
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.driver.launches, [])

    def test_scoped_resource_capability_reads_without_inference(self):
        member = self.member()
        session = self.core.workspace(member, discover=False)
        result = session.execute("resources", {"version": 1, "action": "read", "arguments": {}})
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["turn_policy"]["max_elapsed_seconds"], None)
        storage = result["result"]["journal_storage"]
        self.assertEqual(storage["planning"], "member")
        self.assertGreater(storage["available_bytes"], 0)
        self.assertNotIn(str(self.root), str(storage))
        with patch("shutil.disk_usage", side_effect=OSError):
            unavailable = session.execute("resources", {"version": 1, "action": "read", "arguments": {}})
        self.assertEqual(unavailable["status"], "known", unavailable)
        self.assertIsNone(unavailable["result"]["journal_storage"]["available_bytes"])
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.oauth_constructions, [])
        forbidden = session.execute("resources", {"version": 1, "action": "read",
                                                    "arguments": {"member_id": "f" * 32}})
        self.assertEqual(forbidden["status"], "rejected")

    def test_allocation_executes_only_selected_authorized_work_and_retry_is_read_only(self):
        first, second = self.member("First"), self.member("Second")
        for member in (first, second):
            self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["state"], "unbound")
        seen = []

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                seen.append((projection, candidates))
                return {"status": "selected", "candidate_id": "admit_1", "reason": "fixture_choice"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        requests = [{"member_id": member, "operation_id": uuid4().hex,
                     "objective": "Private objective " + member} for member in (first, second)]
        self.steps.append(self.final("Selected work finished"))
        command = uuid4().hex
        result = self.core.allocate_activities(requests, command)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["activity"]["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("Private objective", str(seen))
        again = self.core.allocate_activities(requests, command)
        self.assertEqual(again["result"]["activity"], result["result"]["activity"])
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(seen), 1)

    def test_original_retry_from_another_core_preserves_the_running_worker(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()
        operation = uuid4().hex

        def blocked(request):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.final("The original worker completed")

        self.steps.append(blocked)
        with ThreadPoolExecutor(max_workers=1) as workers:
            running = workers.submit(self.core.brain, member, "run", operation_id=operation,
                                     objective="Keep original custody", wait_seconds=None)
            try:
                self.assertTrue(entered.wait(5))
                observer = self.reopen()
                retry = observer.brain(member, "run", operation_id=operation,
                                       objective="Keep original custody", wait_seconds=None)
                self.assertEqual(retry["result"]["operation_state"], "unknown", retry)
                activity = next(item for item in observer.resource_snapshot(member)["activities"]
                                if item["operation_id"] == operation)
                self.assertEqual((activity["state"], activity["worker"]), ("active", True))
                self.assertIsNotNone(activity["execution_id"])
                self.assertEqual(len(self.model_requests), 1)
            finally:
                release.set()
            result = running.result(timeout=5)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        activity = self.core.resource_snapshot(member)["activities"][0]
        self.assertEqual((activity["state"], activity["worker"]), ("ended", False))
        self.assertEqual(len(self.model_requests), 1)

    def test_allocation_rechecks_account_binding_after_decision_before_grant(self):
        members = (self.member("First"), self.member("Second"))
        changes = []
        core = self.core

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                from tests.core._resource_fixture import default_account_id
                account_id = default_account_id(core)
                for member in members:
                    changes.append(core.bind_account(
                        member, account_id, core.member_account(member)["version"], uuid4().hex
                    ))
                return {"status": "selected", "candidate_id": "admit_0"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        requests = [{"member_id": member, "operation_id": uuid4().hex,
                     "objective": "Authorized work"} for member in members]
        result = self.core.allocate_activities(requests, uuid4().hex)
        self.assertEqual([item["status"] for item in changes], ["known", "known"])
        self.assertEqual((result["status"], result["reason"]),
                         ("rejected", "allocation_authority_changed"), result)
        self.assertEqual(self.core.resource_snapshot()["activities"], [])
        self.assertEqual(self.model_requests, [])

    def test_allocation_rechecks_generation_after_decision_before_grant(self):
        members = (self.member("First"), self.member("Second"))
        changes = []
        core = self.core

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                for member in members:
                    changes.append(core.rebind_model(member, "reef-core", 0, uuid4().hex))
                return {"status": "selected", "candidate_id": "admit_0"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        requests = [{"member_id": member, "operation_id": uuid4().hex,
                     "objective": "Authorized work"} for member in members]
        result = self.core.allocate_activities(requests, uuid4().hex)
        self.assertEqual([item["status"] for item in changes], ["known", "known"])
        self.assertEqual((result["status"], result["reason"]),
                         ("rejected", "allocation_authority_changed"), result)
        self.assertEqual(self.core.resource_snapshot()["activities"], [])
        self.assertEqual(self.model_requests, [])

    def test_allocation_rechecks_original_habitat_after_decision_before_grant(self):
        members = (self.member("First"), self.member("Second"))
        changes = []
        core = self.core

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                for member in members:
                    changes.append(core.execute("habitats", "stop", {"member_id": member}, uuid4().hex))
                return {"status": "selected", "candidate_id": "admit_0"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        requests = [{"member_id": member, "operation_id": uuid4().hex,
                     "objective": "Authorized work"} for member in members]
        result = self.core.allocate_activities(requests, uuid4().hex)
        self.assertEqual([item["status"] for item in changes], ["known", "known"])
        self.assertEqual((result["status"], result["reason"]),
                         ("rejected", "allocation_authority_changed"), result)
        self.assertEqual(self.core.resource_snapshot()["activities"], [])
        self.assertEqual(self.model_requests, [])

    def test_member_receives_current_provider_changes_before_its_first_activity(self):
        from tests.core._resource_fixture import observe

        member = self.member()
        before = self.core.resource_snapshot(member)
        self.assertEqual(before["activities"], [])
        observed = observe(self.core)
        self.assertEqual(observed["status"], "known", observed)
        events = self.core.resource_events(before["revision"], member)
        self.assertEqual(events["status"], "known", events)
        self.assertEqual([item["kind"] for item in events["result"]["events"]],
                         ["provider_observation_changed"])
        self.assertEqual(events["result"]["events"][0]["account_ref"],
                         self.core.member_account(member)["account_ref"])
        self.assertEqual(self.model_requests, [])

    def test_api_key_allocation_ignores_the_subscription_ledger(self):
        paid = self.member("Paid")
        oauth = self.member("OAuth")
        self.core.register_deepseek("paid-route")
        self.core.bind_model(paid, "paid-route")
        self.core.model_access("paid-route").set_key("reef-test-api-key-value")
        observation = self.core.resource_snapshot()["observations"][0]
        fields = {key: observation[key] for key in (
            "source", "observed_at_ns", "valid_for_seconds", "authorization",
            "availability", "included_only")}
        fields["observed_at_ns"] = time.time_ns()
        fields["included_only"] = "unverified"
        fields["availability"] = "restricted"
        from tests.core._resource_fixture import default_account_id
        self.assertEqual(self.core.observe_resources(default_account_id(self.core), fields, uuid4().hex)["status"], "known")

        def step(_model, **request):
            if request["guard"]("model_request", {"model": request["model"]}) is not True:
                raise AssertionError("API-key model guard rejected the fixture")
            return self.final("Allocated API-key work")

        request = {"member_id": paid, "operation_id": uuid4().hex, "objective": "API-key allocation"}
        with patch("reef.brains._impl.deepseek_responses.DeepSeekResponsesModel.step", step):
            admitted = self.core.allocate_activities([request], uuid4().hex)
        self.assertEqual(admitted["status"], "known", admitted)
        self.assertEqual(admitted["result"]["activity"]["result"]["operation_state"], "completed", admitted)
        self.assertNotIn("reef-test-api-key-value", str(admitted))
        blocked = self.core.allocate_activities(
            [{"member_id": oauth, "operation_id": uuid4().hex, "objective": "OAuth allocation"}], uuid4().hex)
        self.assertEqual(blocked["reason"], "no_feasible_candidate", blocked)
        self.assertEqual(blocked["result"]["excluded"][0]["reason"], "provider_restricted")
        self.assertEqual(self.model_requests, [])
        self.assertEqual("unverified", self.core.resource_snapshot()["observations"][0]["included_only"])
