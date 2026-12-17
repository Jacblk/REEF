"""Durable resource admission through the Core-owned ledger interface."""

import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from reef.core._impl.resources import CoreResources


def identity(number):
    return f"{number:032x}"


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.now = 1_000_000_000_000
        self.ledger = CoreResources(self.root, clock=lambda: self.now)
        self.account = "openai:" + "a" * 64

    def tearDown(self):
        self.folder.cleanup()

    def provision(self, slots=2):
        self.ledger.configure({"worker_slots": slots, "reserve_slots": 0,
            "source": "fixture_measurement", "observed_at_ns": self.now}, identity(900))
        self.ledger.observe(self.account, self.observation(), identity(901))

    def observation(self, **changes):
        value = {"source": "fixture_route", "observed_at_ns": self.now,
            "valid_for_seconds": 60, "authorization": "authorized",
            "availability": "available", "included_only": "verified"}
        value.update(changes)
        return value

    def admit(self, member=1, operation=10, account=None):
        return self.ledger.admit(identity(member), account or self.account,
            identity(operation), binding_version=0)

    def test_one_member_owns_account_until_confirmed_end(self):
        self.provision()
        first = self.admit()
        self.assertEqual("known", first["status"])
        self.assertEqual("active", first["result"]["state"])
        second = self.admit(member=2, operation=20)
        self.assertEqual("account_busy", second["reason"])
        self.assertEqual("known", self.ledger.finish(identity(10), "ended")["status"])
        self.assertEqual(second, self.admit(member=2, operation=20))
        self.assertEqual("known", self.admit(member=2, operation=21)["status"])

    def test_birth_and_retained_pressure_preserve_both_routes_and_real_constraints(self):
        self.provision(slots=2)
        self.ledger.request_birth_admission(identity(40))
        self.ledger.configure_retained(100, 10, identity(41))
        self.ledger.track_retained("sealed_member", identity(42), 100)
        self.assertEqual(self.ledger.observe(self.account, self.observation(), identity(43))["status"], "known")
        self.assertEqual(self.ledger.configure({"worker_slots": 3, "reserve_slots": 1,
            "source": "fixture", "observed_at_ns": self.now}, identity(44))["status"], "known")
        candidates = [{"member_id": identity(1), "operation_id": identity(10),
                       "account_ref": self.account, "binding_version": 0},
                      {"member_id": identity(2), "operation_id": identity(20),
                       "admission": "api_key", "connection_id": "local"}]
        self.assertEqual(self.ledger.preview(candidates)["eligible_count"], 2)
        self.assertEqual(self.admit()["status"], "known")
        self.assertEqual(self.admit(member=3, operation=11)["reason"], "account_busy")
        self.assertEqual(self.ledger.admit_api_key(identity(2), identity(20), connection_id="local")["status"],
                         "known")
        self.assertEqual(self.ledger.admit_api_key(identity(4), identity(21), connection_id="local")["reason"],
                         "local_capacity_busy")
        self.assertEqual(self.ledger.dispatch(identity(10), identity(50), kind="model")["status"], "known")
        self.ledger.observe(self.account, self.observation(availability="restricted"), identity(45))
        self.assertEqual(self.ledger.dispatch(identity(10), identity(51), kind="model")["reason"], "provider_restricted")
        self.assertEqual(self.ledger.dispatch(identity(20), identity(52), kind="tool")["status"], "known")

    def test_stop_fences_new_and_rechecked_dispatch_and_preserves_effects(self):
        self.provision()
        self.admit()
        dispatch = self.ledger.dispatch(identity(10), identity(30), kind="model")
        self.assertTrue(dispatch["result"]["admitted"])
        self.assertTrue(self.ledger.dispatch(identity(10), identity(30), kind="model")["result"]["admitted"])
        stopped = self.ledger.stop(identity(40), identity(10), identity(1))
        self.assertEqual("requested", stopped["result"]["stop_state"])
        self.assertEqual("activity_stopped", self.ledger.dispatch(identity(10), identity(30), kind="model")["reason"])
        self.assertEqual("activity_stopped", self.ledger.dispatch(identity(10), identity(31), kind="tool")["reason"])
        self.assertEqual("unknown", self.ledger.finish(identity(10), "ended")["result"]["state"])
        self.assertEqual("account_busy", self.admit(member=2, operation=20)["reason"])
        self.ledger.settle_dispatch(identity(10), identity(30), "settled")
        self.assertEqual("ended", self.ledger.finish(identity(10), "ended")["result"]["state"])
        self.assertEqual("known", self.admit(member=2, operation=21)["status"])
        self.assertEqual("known", self.ledger.stop(identity(40), identity(10), identity(1))["status"])
        self.assertEqual("active", self.ledger.owner(identity(2))["state"])

    def test_held_turn_retains_account_and_stopped_turn_cannot_resume(self):
        self.provision()
        self.admit()
        self.ledger.attach_turn(identity(10), identity(11))
        self.ledger.finish(identity(10), "held", "input_preparation_required", worker_quiescent=True)
        reopened = CoreResources(self.root, clock=lambda: self.now)
        self.assertEqual(identity(11), reopened.owner(identity(1))["turn_id"])
        self.assertEqual("account_busy", self.admit(member=2, operation=20)["reason"])
        self.assertEqual("known", reopened.resume(identity(10), identity(31))["status"])
        reopened.finish(identity(10), "held", "input_preparation_required", worker_quiescent=True)
        reopened.stop(identity(40), identity(10), identity(1))
        self.assertEqual("activity_stopped", reopened.resume(identity(10), identity(32))["reason"])

    def test_each_subscription_uses_its_own_deadline_and_strictly_newer_denial_recovery(self):
        self.provision()
        for route in range(128):
            self.assertEqual(self.ledger.observe(self.account, self.observation(),
                identity(3000 + route), route_id=identity(1000 + route))["status"], "known")
        route = identity(2000)
        self.assertEqual(self.ledger.provider_feedback(self.account, {"code": "subscription_expired"},
                                                      route_id=route)["status"], "known")
        proof = self.observation(valid_for_seconds=7200)
        self.assertEqual(self.ledger.observe(self.account, proof, identity(11), route_id=route)["reason"],
                         "observation_stale")
        self.now += 1
        proof["observed_at_ns"] = self.now
        self.assertEqual(self.ledger.observe(self.account, proof, identity(12), route_id=route)["status"], "known")
        self.now += 7199 * 10**9
        view = next(o for o in self.ledger.snapshot()["observations"] if o["route_id"] == route)
        self.assertTrue(view["renewal_due"])
        self.assertIsNone(self.ledger.provider_reason(view))
        self.now += 10**9
        self.assertEqual(self.ledger.provider_reason(view), "provider_observation_expired")
        for invalid in (0, -1, 10**200, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                self.ledger.observe(self.account, self.observation(valid_for_seconds=invalid), identity(90))

    def test_unknown_or_expired_provider_observation_never_means_zero_allowance(self):
        self.provision()
        self.ledger.observe(self.account, self.observation(availability="unknown"), identity(902))
        self.assertEqual("provider_availability_unknown", self.admit()["reason"])
        self.ledger.observe(self.account, self.observation(), identity(903))
        self.now += 61_000_000_000
        self.assertEqual("provider_observation_expired", self.admit(operation=11)["reason"])
        self.assertEqual("provider_availability_unknown", self.admit()["reason"])

    def test_scoped_events_and_reads_do_not_evaluate_model(self):
        self.provision()
        self.admit()
        result = self.ledger.events(0, member_id=identity(2))
        self.assertEqual(["supply_changed"], [item["kind"] for item in result["result"]["events"]])
        self.assertEqual([], self.ledger.snapshot(identity(2))["activities"])

    def test_concurrent_ledgers_grant_exactly_one_account_owner(self):
        self.provision()
        barrier = threading.Barrier(2)
        results = []

        def request(member):
            ledger = CoreResources(self.root, clock=lambda: self.now)
            barrier.wait()
            results.append(ledger.admit(identity(member), self.account,
                identity(member + 10), binding_version=0))

        workers = [threading.Thread(target=request, args=(member,)) for member in (1, 2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertCountEqual(["known", "rejected"], [result["status"] for result in results])
        self.assertEqual(1, self.ledger.snapshot()["occupancy"]["account_owners"])

    def test_allocation_rechecks_snapshot_after_model_selection(self):
        self.provision()
        second_account = "openai:" + "b" * 64
        self.ledger.observe(second_account, self.observation(), identity(902))
        ledger = self.ledger

        class ChangingDecision:
            def evaluate(self, projection, candidates, **binding):
                ledger.observe(self_account, observation, identity(905))
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "selected"}

        self_account, observation = self.account, self.observation(availability="limited")
        choosing = CoreResources(self.root, decision_model=ChangingDecision(), clock=lambda: self.now)
        candidates = [{"member_id": identity(1), "account_ref": self.account,
                       "operation_id": identity(10), "binding_version": 0},
                      {"member_id": identity(2), "account_ref": second_account,
                       "operation_id": identity(20), "binding_version": 0}]
        result = choosing.allocate(candidates, identity(50))
        self.assertEqual("allocation_snapshot_changed", result["reason"])
        self.assertEqual(0, ledger.snapshot()["occupancy"]["account_owners"])

    def test_deterministic_fair_selection_uses_original_request_ids(self):
        self.provision(slots=1)
        second = "openai:" + "b" * 64
        self.ledger.observe(second, self.observation(), identity(902))
        requests = [{"member_id": identity(1), "account_ref": self.account,
                     "operation_id": identity(10), "binding_version": 0},
                    {"member_id": identity(2), "account_ref": second,
                     "operation_id": identity(20), "binding_version": 0}]
        first = self.ledger.allocate(requests, identity(50))
        self.assertEqual(identity(1), first["result"]["grant"]["member_id"])
        self.ledger.finish(identity(10), "ended")
        requests[0]["operation_id"] = identity(11)
        second = self.ledger.allocate(requests, identity(51))
        self.assertEqual(identity(2), second["result"]["grant"]["member_id"])
        self.assertEqual("deterministic_fallback", self.ledger.snapshot()["decision"]["state"])

    def test_throttling_tightens_legacy_limited_like_available(self):
        self.provision()
        for index, previous in enumerate(("limited", "available")):
            self.now += 1_000_000_000
            self.ledger.observe(self.account, self.observation(availability=previous), identity(950 + index))
            self.ledger.provider_feedback(self.account, {"code": "model_rate_limited", "phase": "model"})
            self.assertEqual(self.admit(operation=20 + index)["reason"], "provider_availability_unknown")

    def test_provider_feedback_tightens_without_extending_route_assurance(self):
        self.provision()
        self.now += 1_000_000_000
        self.ledger.provider_feedback(self.account, {"code": "rate_limit_exceeded", "phase": "model"})
        self.assertEqual("provider_availability_unknown", self.admit()["reason"])
        observed = self.ledger.snapshot()["observations"][0]
        self.assertEqual(1_000_000_000_000, observed["observed_at_ns"])
        self.assertNotIn("experiment", observed)
        self.assertNotIn("experiment_configuration", self.ledger.snapshot())
        self.ledger.provider_feedback(self.account, {"code": "usage_limit_reached", "phase": "model"})
        self.assertEqual("provider_availability_unknown", self.admit(operation=11)["reason"])
        self.assertNotEqual("limited", self.ledger.snapshot()["observations"][0]["availability"])

    def test_new_process_cannot_reexecute_original_claimed_turn(self):
        self.provision()
        self.admit()
        self.assertEqual("known", self.ledger.begin(identity(10), identity(70))["status"])
        reopened = CoreResources(self.root, clock=lambda: self.now)
        self.assertEqual("unknown", reopened.begin(identity(10), identity(71))["status"])
        snapshot = reopened.snapshot()
        self.assertEqual(1, snapshot["occupancy"]["workers"])
        self.assertEqual(1, snapshot["occupancy"]["unresolved"])
        self.assertEqual("activity_not_active", reopened.dispatch(identity(10), identity(30), kind="model")["reason"])

    def test_next_transport_batch_reaches_later_eligible_members_and_forgets_expired_priority(self):
        self.provision(slots=1)
        pool = [{"member_id": identity(i), "operation_id": identity(2000 + i),
                 "created_at_ns": i, "policy_version": 1} for i in range(1, 130)]
        for turn in range(3):
            batch = self.ledger.autonomy_batch(pool)
            if not turn:
                self.assertNotIn(pool[-1], batch)
            else:
                self.assertIn(pool[-1], batch)
            requests = [{"member_id": c["member_id"], "operation_id": c["operation_id"],
                         "admission": "api_key", "connection_id": "local"} for c in batch]
            versions = {c["member_id"]: 1 for c in batch}
            grant = self.ledger.allocate(requests, identity(600 + turn), policy_versions=versions)["result"]["grant"]
            self.ledger.finish(grant["operation_id"], "ended")
            pool = [c for c in pool if c["member_id"] != grant["member_id"]]
        oldest = self.ledger.autonomy_batch(pool)[0]
        self.ledger.autonomy_batch([c for c in pool if c != oldest])
        self.assertNotEqual(oldest, self.ledger.autonomy_batch(pool)[0])

    def test_protection_uses_continuous_ready_order_even_when_identifiers_sort_backwards(self):
        self.provision(slots=1)

        class Wait:
            def evaluate(self, projection, candidates, **binding):
                return {"status": "selected", "candidate_id": "wait"}

        ledger = CoreResources(self.root, decision_model=Wait(), clock=lambda: self.now)
        pool = [{"member_id": identity(i), "operation_id": identity(1000 + i),
                 "created_at_ns": 10 - i, "policy_version": 1} for i in (2, 9)]
        for turn in range(4):
            batch = ledger.autonomy_batch(pool)
            requests = [{"member_id": c["member_id"], "operation_id": c["operation_id"],
                         "admission": "api_key", "connection_id": "local"} for c in batch]
            result = ledger.allocate(requests, identity(500 + turn),
                                     policy_versions={c["member_id"]: 1 for c in batch})
            self.now += 31 * 10**9
        self.assertEqual(result["result"]["grant"]["member_id"], identity(9))

    def test_consecutive_valid_waits_protect_the_oldest_on_the_next_round(self):
        self.provision(slots=1)

        class Wait:
            def evaluate(self, projection, candidates, **binding):
                return {"status": "selected", "candidate_id": "wait", "reason": "prefer_wait"}

        requests = [{"member_id": identity(i), "connection_id": "local", "admission": "api_key",
                     "operation_id": identity(10 + i)} for i in (2, 3)]
        for turn in range(3):
            ledger = CoreResources(self.root, decision_model=Wait(), clock=lambda: self.now)
            if turn == 1:
                requests.append({**requests[0], "member_id": identity(1), "operation_id": identity(11)})
            result = ledger.allocate(requests, identity(50 + turn))
            self.assertEqual(result["result"]["state"], "deferred")
            self.assertEqual(result, ledger.allocate(requests, identity(50 + turn)))
        ledger = CoreResources(self.root, decision_model=Wait(), clock=lambda: self.now)
        self.assertTrue(ledger.preview(requests)["fairness_forced"])
        result = ledger.allocate(requests, identity(60))
        self.assertEqual(result["result"]["grant"]["member_id"], identity(2))
        self.assertEqual(ledger.allocate(requests, identity(61))["reason"], "no_feasible_candidate")

    def test_model_cannot_bypass_an_eligible_member_indefinitely(self):
        self.provision(slots=1)
        second = "openai:" + "b" * 64
        self.ledger.observe(second, self.observation(), identity(902))

        class PreferLast:
            def evaluate(self, projection, candidates, **binding):
                return {"status": "selected", "candidate_id": candidates[-2]["id"], "reason": "selected"}

        ledger = CoreResources(self.root, decision_model=PreferLast(), clock=lambda: self.now)
        requests = [{"member_id": identity(1), "account_ref": self.account,
                     "operation_id": identity(10), "binding_version": 0},
                    {"member_id": identity(2), "account_ref": second,
                     "operation_id": identity(20), "binding_version": 0}]
        chosen = []
        for round_number in range(4):
            allocated = ledger.allocate(requests, identity(50 + round_number))
            if round_number == 0:
                self.assertEqual("model", allocated["result"]["decision"]["state"])
            grant = allocated["result"]["grant"]
            chosen.append(grant["member_id"])
            ledger.finish(grant["operation_id"], "ended")
            for request in requests:
                if request["member_id"] == grant["member_id"]:
                    request["operation_id"] = identity(100 + round_number)
        self.assertEqual([identity(2), identity(2), identity(2), identity(1)], chosen)

    def test_experiment_configuration_is_rejected_and_a_stored_quota_does_not_block(self):
        self.provision()
        with self.assertRaisesRegex(ValueError, "Invalid dated provider observation"):
            self.ledger.observe(self.account, self.observation(experiment={
                "configured_fraction": .15, "enforcement": "unverified", "measured_fraction": None}), identity(902))
        with self.ledger._database(write=True) as db:
            row = db.execute("SELECT data FROM observations").fetchone()
            stored = json.loads(row[0])
            stored["experiment"] = {"configured_fraction": .15, "enforcement": "unverified",
                                    "measured_fraction": .2}
            db.execute("UPDATE observations SET data=?", (json.dumps(stored),))
        self.assertEqual("known", self.admit()["status"])
        published = self.ledger.snapshot()
        self.assertNotIn("experiment", published["observations"][0])
        self.assertNotIn("experiment_configuration", published)

    def test_tool_reconciliation_is_independent_of_provider_observation_expiry(self):
        self.provision()
        self.admit()
        self.now += 61_000_000_000
        self.assertEqual("provider_observation_expired", self.ledger.dispatch(identity(10), identity(30), kind="model")["reason"])
        self.assertTrue(self.ledger.dispatch(identity(10), identity(31), kind="tool")["result"]["admitted"])

    def test_confirmed_subscription_loss_holds_new_tools_but_keeps_original_evidence(self):
        self.provision()
        self.admit()
        self.ledger.dispatch(identity(10), identity(30), kind="tool")
        self.ledger.observe(self.account, self.observation(availability="limited", included_only="unverified"), identity(902))
        self.assertEqual("known", self.ledger.dispatch(identity(10), identity(31), kind="tool")["status"])
        self.assertEqual("known", self.ledger.dispatch(identity(10), identity(32), kind="model")["status"])
        self.assertEqual(self.ledger.settle_dispatch(identity(10), identity(30), "settled")["status"], "known")
        self.ledger.observe(self.account, self.observation(authorization="required"), identity(903))
        self.assertEqual(self.ledger.dispatch(identity(10), identity(31), kind="tool")["reason"], "auth_required")
        self.now += 61_000_000_000
        self.assertEqual(self.ledger.dispatch(identity(10), identity(31), kind="tool")["reason"], "auth_required")
        self.ledger.observe(self.account, self.observation(), identity(904))
        self.assertTrue(self.ledger.dispatch(identity(10), identity(31), kind="tool")["result"]["admitted"])

    def test_event_gap_requires_snapshot_instead_of_inventing_missing_changes(self):
        with patch("reef.core._impl.resources._EVENTS", 2):
            self.provision()
            self.admit()
            self.assertEqual("resource_cursor_expired", self.ledger.events(0)["reason"])
            self.assertEqual("known", self.ledger.events(self.ledger.snapshot()["revision"])["status"])

    def test_observation_updates_do_not_relabel_generic_errors_as_no_allowance(self):
        self.provision()
        for index, code in enumerate(("server_error", "rate_limit_exceeded", "unsupported_model")):
            self.ledger.observe(self.account, self.observation(), identity(910 + index))
            self.ledger.provider_feedback(self.account, {"code": code, "phase": "http_admission", "http_status": 429})
            self.assertEqual("provider_availability_unknown", self.admit(operation=10 + index)["reason"])

    def test_storage_pressure_preserves_settlement_and_reopens_only_for_new_wakes(self):
        self.provision()
        self.admit()
        self.ledger.dispatch(identity(10), identity(30), kind="model")
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024
            refused = self.admit(member=2, operation=20)
            self.assertEqual("resource_ledger_capacity", refused["reason"])
            self.assertTrue(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
            self.assertEqual("known", self.ledger.stop(identity(40), identity(10), identity(1))["status"])
            self.assertEqual("known", self.ledger.settle_dispatch(identity(10), identity(30), "settled")["status"])
            self.assertEqual("ended", self.ledger.finish(identity(10), "ended")["result"]["state"])
        self.ledger = CoreResources(self.root, clock=lambda: self.now)
        self.assertFalse(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
        self.assertEqual("rejected", self.admit(member=2, operation=20)["status"])
        self.assertEqual("known", self.admit(member=2, operation=21)["status"])

    def test_same_account_registrations_share_ownership_but_not_route_assurance(self):
        self.provision()
        first_route, second_route = identity(700), identity(701)
        self.ledger.observe(self.account, self.observation(), identity(902), route_id=first_route)
        first = self.ledger.admit(identity(1), self.account, identity(10),
            binding_version=0, route_id=first_route)
        self.assertEqual("known", first["status"])
        busy = self.ledger.admit(identity(2), self.account, identity(20),
            binding_version=0, route_id=second_route)
        self.assertEqual("account_busy", busy["reason"])
        self.ledger.finish(identity(10), "ended")
        unverified = self.ledger.admit(identity(2), self.account, identity(21),
            binding_version=0, route_id=second_route)
        self.assertEqual("provider_availability_unknown", unverified["reason"])
        self.ledger.observe(self.account, self.observation(), identity(903), route_id=second_route)
        self.ledger.provider_feedback(self.account,
            {"code": "subscription_sharing_usage_limit_exceeded", "phase": "http_admission"},
            route_id=first_route)
        allowed = self.ledger.admit(identity(2), self.account, identity(22),
            binding_version=0, route_id=second_route)
        self.assertEqual("known", allowed["status"])
        self.assertEqual([second_route], [item["route_id"] for item in self.ledger.snapshot(identity(2))["observations"]])

    def test_stale_positive_observation_cannot_erase_newer_provider_restriction(self):
        self.provision()
        old = self.observation()
        self.now += 10_000_000_000
        self.ledger.provider_feedback(self.account, {"code": "subscription_expired", "phase": "model"})
        self.assertEqual("observation_stale", self.ledger.observe(self.account, old, identity(902))["reason"])
        self.assertEqual("provider_restricted", self.admit()["reason"])
        self.ledger.provider_feedback(self.account, {"code": "usage_limit_reached", "phase": "model"})
        self.assertEqual("provider_restricted", self.admit(operation=11)["reason"])

    def test_one_feasible_candidate_needs_no_decision_inference(self):
        self.provision()
        calls = []

        class Decision:
            def evaluate(self, *arguments, **binding):
                calls.append(arguments)
                raise RuntimeError("No decision should be necessary")

        ledger = CoreResources(self.root, decision_model=Decision(), clock=lambda: self.now)
        result = ledger.allocate([{"member_id": identity(1), "account_ref": self.account,
            "operation_id": identity(10), "binding_version": 0}], identity(50))
        self.assertEqual("known", result["status"])
        self.assertEqual("single_feasible_candidate", result["result"]["decision"]["reason"])
        self.assertEqual([], calls)

    def test_final_authority_guard_prevents_stale_allocation_and_replay(self):
        self.provision()
        requests = [{"member_id": identity(1), "account_ref": self.account,
                     "operation_id": identity(10), "binding_version": 0}]

        @contextmanager
        def changed_binding(chosen):
            self.assertEqual(identity(1), chosen["member_id"])
            yield False

        result = self.ledger.allocate(requests, identity(50), commit_guard=changed_binding)
        self.assertEqual("allocation_authority_changed", result["reason"])
        self.assertIsNone(self.ledger.owner(identity(1)))
        self.assertEqual(result, self.ledger.allocate(requests, identity(50)))

    def test_final_authority_lock_is_held_until_grant_commit_is_visible(self):
        self.provision()
        observed = []

        @contextmanager
        def authority_lock(chosen):
            yield True
            observed.append(self.ledger.owner(chosen["member_id"]))

        result = self.ledger.allocate([{"member_id": identity(1), "account_ref": self.account,
            "operation_id": identity(10), "binding_version": 0}], identity(50), commit_guard=authority_lock)
        self.assertEqual("known", result["status"])
        self.assertEqual(identity(10), observed[0]["operation_id"])

    def test_never_active_member_receives_bound_route_changes_without_other_activity(self):
        self.provision()
        route = identity(700)
        self.ledger.observe(self.account, self.observation(), identity(902), route_id=route)
        self.ledger.admit(identity(1), self.account, identity(10), binding_version=0, route_id=route)
        events = self.ledger.events(0, member_id=identity(2), authorized_routes={(self.account, route)})
        self.assertEqual(["supply_changed", "provider_observation_changed"],
                         [item["kind"] for item in events["result"]["events"]])
        self.assertTrue(all(item["member_id"] is None for item in events["result"]["events"]))

    def test_unknown_observation_retains_worker_until_quiescence_is_confirmed(self):
        self.provision(slots=1)
        self.admit()
        self.ledger.dispatch(identity(10), identity(30), kind="model")
        for state in ("unknown", "held", "ended"):
            self.ledger.finish(identity(10), state)
            self.assertEqual(1, self.ledger.snapshot()["occupancy"]["workers"])
        self.ledger.finish(identity(10), "unknown", worker_quiescent=True)
        snapshot = self.ledger.snapshot()
        self.assertEqual(0, snapshot["occupancy"]["workers"])
        self.assertEqual(1, snapshot["occupancy"]["account_owners"])
        self.assertEqual("account_busy", self.admit(member=2, operation=20)["reason"])

    def test_original_allocation_lookup_does_not_depend_on_current_candidate_binding(self):
        self.provision()
        requests = [{"member_id": identity(1), "account_ref": self.account,
                     "operation_id": identity(10), "binding_version": 0}]
        fingerprint = "a" * 64
        self.assertEqual("unknown", self.ledger.allocation_lookup(identity(50), fingerprint)["status"])
        first = self.ledger.allocate(requests, identity(50), request_hash=fingerprint)
        self.ledger.finish(identity(10), "ended")
        requests[0]["binding_version"] = 5
        self.assertEqual(first, self.ledger.allocate(requests, identity(50), request_hash=fingerprint))
        self.assertEqual(first, self.ledger.allocation_lookup(identity(50), fingerprint))
        self.assertEqual(fingerprint, first["result"]["request_hash"])
        self.assertEqual("operation_conflict", self.ledger.allocation_lookup(identity(50), "b" * 64)["reason"])
        self.assertEqual("operation_conflict", self.ledger.allocate(requests, identity(50), request_hash="b" * 64)["reason"])
        self.assertIsNone(self.ledger.owner(identity(1)))


if __name__ == "__main__":
    unittest.main()
