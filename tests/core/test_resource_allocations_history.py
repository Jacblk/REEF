"""Resource history maintenance preserves original allocation and joint dispatch outcomes."""

from pathlib import Path
import tempfile
import unittest

from reef.core._impl.resources import CoreResources
from tests.core.test_resources import identity


class AllocationHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ledger = CoreResources(self.root)
        self.ledger.configure({"worker_slots": 4, "reserve_slots": 0,
            "source": "fixture", "observed_at_ns": 1}, identity(900))
        self.dispatched = []

    @staticmethod
    def candidate(n):
        return {"operation_id": identity(n), "member_id": identity(n + 100),
                "admission": "api_key", "connection_id": "local"}

    def dispatch(self, grant):
        self.dispatched.append(grant["operation_id"])
        return "known"

    def purge(self, operations):
        preview = self.ledger.purge(operations, profile="fixture")
        self.assertEqual(preview["status"], "known", preview)
        result = self.ledger.purge(operations, profile="fixture",
                                   confirmation=preview["result"]["confirmation"])
        self.assertEqual(result["result"]["deleted"], len(operations))
        self.ledger = CoreResources(self.root)

    def test_compaction_preserves_allocation_identity_then_purge_retires_parent_and_controls(self):
        original, parent, control = identity(1), identity(50), identity(51)
        requests, fingerprint = [self.candidate(1)], "a" * 64
        claims = []

        def claim(candidate):
            claims.append(candidate["operation_id"])
            return True

        def allocate(offers, operation):
            return self.ledger.allocate(offers, operation, request_hash=fingerprint, commit_claim=claim)

        admitted = allocate(requests, parent)
        self.assertEqual(admitted["result"]["grant"]["operation_id"], original)
        self.assertEqual(self.ledger.allocation_lookup(parent, fingerprint), admitted)
        self.ledger.stop(control, original, identity(101))
        self.ledger.finish(original, "ended")
        self.ledger.compact()
        self.ledger = CoreResources(self.root)
        proof = self.ledger.allocation_lookup(parent, fingerprint)
        self.assertEqual(proof["result"]["grant"]["state"], "ended")
        self.assertEqual(proof["result"]["request_hash"], fingerprint)
        self.assertEqual(self.ledger.lookup(parent), proof)
        self.assertEqual(allocate(requests, parent), proof)
        self.assertEqual(self.ledger.allocation_lookup(parent, "b" * 64)["reason"], "operation_conflict")
        self.assertEqual(self.ledger.purge([parent], profile="fixture")["status"], "rejected")
        self.purge([original])

        for operation in (original, parent, control):
            self.assertEqual(self.ledger.lookup(operation)["reason"], "operation_retired")
        self.assertEqual(self.ledger.allocation_lookup(parent, fingerprint)["reason"], "operation_retired")
        self.assertEqual(allocate(requests, parent)["reason"], "operation_retired")
        stale = allocate(requests, self.ledger.fresh_id())
        self.assertEqual(stale["status"], "rejected")
        self.assertEqual(stale["result"]["excluded"][0]["reason"], "operation_retired")
        self.assertIsNone(self.ledger.owner(identity(101)))
        fresh = self.ledger.fresh_id()
        admitted = allocate([{**requests[0], "operation_id": fresh}], self.ledger.fresh_id())
        self.assertEqual(admitted["result"]["grant"]["operation_id"], fresh)
        self.assertEqual(self.ledger.stop(control, fresh, identity(101))["reason"], "operation_retired")
        self.assertEqual(self.ledger.stop(self.ledger.fresh_id(), fresh, identity(101))["status"], "known")
        self.assertEqual(claims, [original, fresh])

    def test_joint_replay_keeps_only_the_unselected_sibling_until_both_are_purged(self):
        requests = [self.candidate(1), self.candidate(2)]
        plan = identity(50)
        original = self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch)
        self.assertEqual(self.ledger.lookup(plan), original)
        collision = self.ledger.admit_api_key(identity(103), plan, connection_id="local")
        self.assertEqual(collision["reason"], "operation_conflict")
        self.assertEqual(self.ledger.allocation_lookup(plan, "c" * 64)["reason"], "operation_conflict")
        self.ledger.finish(identity(1), "ended")
        self.assertEqual(self.ledger.compact()["result"]["compacted"], 1)
        self.assertEqual(self.ledger.purge([plan], profile="fixture")["status"], "rejected")
        self.purge([identity(1)])

        partial = self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch)
        self.assertEqual(partial["status"], "known")
        self.assertTrue(partial["result"]["partial_history"])
        self.assertEqual(partial["result"]["outcomes"], original["result"]["outcomes"][1:])
        self.assertEqual(self.ledger.lookup(plan), partial)
        self.assertEqual(self.ledger.lookup(identity(1))["reason"], "operation_retired")
        self.assertEqual(self.ledger.lookup(identity(2))["result"]["state"], "active")
        changed = self.ledger.allocate_joint(requests[1:], plan, dispatch=self.dispatch)
        self.assertEqual(changed["reason"], "operation_conflict")
        self.assertEqual(self.ledger.snapshot()["occupancy"]["workers"], 1)

        self.ledger.finish(identity(2), "ended")
        self.purge([identity(2)])
        replay = self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch)
        self.assertEqual(replay["reason"], "operation_retired")
        self.assertEqual(self.ledger.lookup(plan), replay)
        self.assertEqual(self.ledger.snapshot()["occupancy"]["workers"], 0)
        self.assertEqual(self.dispatched, [identity(1), identity(2)])

        fresh = self.ledger.fresh_id()
        mixed = [requests[0], {**requests[1], "operation_id": fresh}]
        next_plan = self.ledger.fresh_id()
        new = self.ledger.allocate_joint(mixed, next_plan, dispatch=self.dispatch)
        retired, admitted = new["result"]["outcomes"]
        self.assertEqual((retired["state"], retired["reason"]), ("rejected", "operation_retired"))
        self.assertEqual((admitted["state"], admitted["operation_id"]), ("active", fresh))
        self.assertEqual(self.ledger.allocate_joint(mixed, next_plan, dispatch=self.dispatch), new)
        self.assertEqual(self.dispatched, [identity(1), identity(2), fresh])

    def test_unknown_dispatch_stays_charged_when_a_settled_sibling_is_deleted(self):
        requests = [self.candidate(1), self.candidate(2)]
        plan = identity(50)

        def dispatch(grant):
            self.dispatched.append(grant["operation_id"])
            return "unknown" if grant["operation_id"] == identity(2) else "rejected"

        original = self.ledger.allocate_joint(requests, plan, dispatch=dispatch)
        self.assertEqual(self.ledger.compact()["result"]["compacted"], 1)
        blocked = self.ledger.purge([identity(1), identity(2)], profile="fixture")
        self.assertEqual(blocked["reason"], "resource_history_not_settled")
        self.assertEqual(self.ledger.allocate_joint(requests, plan, dispatch=dispatch), original)
        self.purge([identity(1)])
        retained = self.ledger.allocate_joint(requests, plan, dispatch=dispatch)
        self.assertEqual(retained["result"]["outcomes"], original["result"]["outcomes"][1:])
        self.assertEqual(self.ledger.lookup(identity(2))["result"]["state"], "unknown")
        self.assertEqual(self.ledger.snapshot()["occupancy"]["unresolved"], 1)
        self.assertEqual(self.ledger.snapshot()["occupancy"]["workers"], 1)
        self.assertEqual(self.ledger.purge([identity(2)], profile="fixture")["status"], "rejected")
        self.assertEqual(self.dispatched, [identity(1), identity(2)])

    def test_interrupted_joint_plan_protects_its_activities_without_blocking_unrelated_purge(self):
        requests, plan = [self.candidate(1), self.candidate(2)], identity(50)

        class SimulatedExit(BaseException):
            pass

        def interrupt(grant):
            self.dispatched.append(grant["operation_id"])
            self.ledger.finish(grant["operation_id"], "ended")
            raise SimulatedExit()

        with self.assertRaises(SimulatedExit):
            self.ledger.allocate_joint(requests, plan, dispatch=interrupt)
        self.ledger = CoreResources(self.root)
        self.ledger.allocate([self.candidate(3)], identity(51))
        self.ledger.finish(identity(3), "ended")
        self.ledger.compact()
        self.assertEqual(self.ledger.lookup(identity(1))["result"]["state"], "ended")
        self.assertEqual(self.ledger.purge([identity(1)], profile="fixture")["status"], "rejected")
        self.purge([identity(3)])
        interrupted = self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch)
        self.assertEqual(interrupted["status"], "unknown")
        self.assertEqual(interrupted["reason"], "joint_dispatch_reconciliation_required")
        self.assertEqual(self.ledger.lookup(plan), interrupted)
        self.assertEqual(self.dispatched, [identity(1)])

    def test_joint_purge_rejects_changed_history_and_rolls_back_on_event_failure(self):
        requests = [self.candidate(1), self.candidate(2)]
        parent, plan, fingerprint = identity(50), identity(51), "c" * 64
        self.ledger.allocate(requests[:1], parent, request_hash=fingerprint)
        joint = self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch)
        selected = [identity(1), identity(2)]
        for operation in selected:
            self.ledger.finish(operation, "ended")
        prior = self.ledger.purge(selected, profile="fixture")["result"]
        self.ledger.compact()
        stale = self.ledger.purge(selected, profile="fixture", confirmation=prior["confirmation"])
        self.assertEqual(stale["reason"], "resource_history_confirmation_required")
        preview = self.ledger.purge(selected, profile="fixture")["result"]
        self.assertEqual((preview["receipts"], preview["joint_plans"]), (3, 1))
        proof = self.ledger.allocation_lookup(parent, fingerprint)
        events = self.ledger.events()

        # The deletion event needs a timestamp before the transaction can commit.
        def failed_clock():
            raise OSError("clock unavailable")

        failing = CoreResources(self.root, clock=failed_clock)
        with self.assertRaisesRegex(OSError, "clock unavailable"):
            failing.purge(selected, profile="fixture", confirmation=preview["confirmation"])
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.events(), events)
        self.assertEqual(self.ledger.purge(selected, profile="fixture")["result"], preview)
        self.assertEqual(self.ledger.allocation_lookup(parent, fingerprint), proof)
        self.assertEqual(self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch), joint)
        self.assertEqual(self.ledger.fresh_id(identity(40)), identity(40))

        deleted = self.ledger.purge(selected, profile="fixture", confirmation=preview["confirmation"])
        self.assertEqual(deleted["result"]["deleted"], 2)
        self.ledger = CoreResources(self.root)
        for operation in [*selected, parent, plan]:
            self.assertEqual(self.ledger.lookup(operation)["reason"], "operation_retired")
        self.assertEqual(self.ledger.allocate_joint(requests, plan, dispatch=self.dispatch)["reason"],
                         "operation_retired")
        repeated = self.ledger.purge(selected, profile="fixture", confirmation=preview["confirmation"])
        self.assertEqual(repeated["status"], "rejected")
        self.assertEqual(self.dispatched, [identity(2)])
