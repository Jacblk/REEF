"""Live headroom and control-path guarantees at the Core resource ledger."""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from reef.core._impl.resources import CoreResources
from tests.core.test_resources import identity


class ResourceCapacityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ledger = CoreResources(self.root)
        self.supply = {"worker_slots": 2, "reserve_slots": 0, "source": "fixture", "observed_at_ns": 1}
        self.ledger.configure(self.supply, identity(900))

    def direct(self, operation):
        return self.ledger.admit_api_key(identity(1), identity(operation), connection_id="local")

    def test_pressure_excludes_candidates_before_ranking_and_is_rechecked_at_commit(self):
        candidates = [{"member_id": identity(index), "operation_id": identity(index + 10),
                       "admission": "api_key", "connection_id": "local"} for index in (1, 2)]
        calls = []
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024

            class FillDuringRanking:
                def evaluate(self, projection, choices, **binding):
                    calls.append(projection)
                    usage.return_value.free = 1024
                    return {"status": "selected", "candidate_id": choices[0]["id"], "reason": "selected"}

            ledger = CoreResources(self.root, decision_model=FillDuringRanking())
            preview = ledger.preview(candidates)
            self.assertEqual(preview["eligible"], [])
            self.assertEqual([item["reason"] for item in preview["excluded"]], ["resource_ledger_capacity"] * 2)
            self.assertEqual(ledger.allocate(candidates, identity(50))["reason"], "resource_ledger_capacity")
            self.assertEqual(calls, [])
            usage.return_value.free = 1024**3
            self.assertEqual(ledger.allocate(candidates, identity(51))["reason"], "resource_ledger_capacity")
            self.assertEqual(len(calls), 1)
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 0)
        self.assertEqual(ledger.allocate(candidates, identity(50))["status"], "rejected")
        self.assertEqual(ledger.allocate(candidates, identity(51))["status"], "rejected")
        self.assertEqual(len(calls), 1)

    def test_direct_admission_requires_known_headroom_and_reopens_without_restart(self):
        with patch("shutil.disk_usage", side_effect=OSError):
            refused = self.direct(10)
            self.assertEqual(refused["reason"], "resource_ledger_capacity")
            storage = self.ledger.snapshot()["ledger_storage"]
            self.assertIsNone(storage["free_bytes"])
            self.assertTrue(storage["admission_closed"])
        self.assertEqual(self.direct(10), refused)
        self.assertEqual(self.direct(11)["status"], "known")
        storage = self.ledger.snapshot()["ledger_storage"]
        self.assertFalse(storage["admission_closed"])
        self.assertIsNone(storage["limit_bytes"])
        self.assertIsNone(storage["admission_bytes"])
        self.assertGreater(storage["reserve_bytes"], 4 * 1024**2)

    def test_birth_commit_checks_ledger_headroom_before_new_registration(self):
        with patch("shutil.disk_usage", side_effect=OSError):
            self.assertEqual(self.ledger.retained_admission_reason(new_storage=1048576),
                             "resource_ledger_capacity")
            result = self.ledger.commit_birth(identity(100), inspect_capacity=lambda: {"admissible": True},
                                              commit=lambda: self.fail("unfunded registration"))
            self.assertEqual(result["reason"], "resource_ledger_capacity")

    def test_new_dispatches_respect_independent_freezes_after_headroom_recovers(self):
        self.direct(10)
        self.ledger.dispatch(identity(10), identity(20), kind="tool")
        active = self.ledger.snapshot()["ledger_storage"]
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = active["reserve_bytes"]
            self.assertTrue(self.ledger.dispatch(identity(10), identity(20), kind="tool")["result"]["admitted"])
            for index, kind in enumerate(("tool", "model", "compaction")):
                denied = self.ledger.dispatch(identity(10), identity(21 + index), kind=kind)
                self.assertEqual(denied["reason"], "resource_ledger_capacity")
            self.assertEqual(self.ledger.settle_dispatch(identity(10), identity(20), "settled")["status"], "known")
            self.assertLess(self.ledger.snapshot()["ledger_storage"]["reserve_bytes"], active["reserve_bytes"])
            self.ledger.freeze_admissions("host_collapse_resource_use", identity(30))
        self.assertFalse(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
        self.assertEqual(self.ledger.dispatch(identity(10), identity(24), kind="model")["reason"],
                         "host_exhaustion_admission_frozen")
        self.ledger.restore_admissions({"source": "fixture", "observed_at_ns": time.time_ns(),
                                        "safe_headroom": True}, identity(31))
        self.ledger.configure_retained(1024, 512, identity(32))
        self.ledger.track_retained("sealed_member", identity(1), 512)
        self.assertTrue(self.ledger.dispatch(identity(10), identity(24), kind="model")["result"]["admitted"])
        self.ledger.settle_dispatch(identity(10), identity(24), "settled")
        self.ledger.release_retained("sealed_member", identity(1))
        self.ledger.observe_retained_release("sealed_member", identity(1), 512, identity(33))
        self.assertTrue(self.ledger.dispatch(identity(10), identity(25), kind="model")["result"]["admitted"])

    def test_retained_pressure_never_claims_workers_or_replaces_host_protection(self):
        self.direct(10)
        self.ledger.finish(identity(10), "held", worker_quiescent=True)
        self.ledger.configure_retained(10000, 1000, identity(30))
        self.ledger.track_retained("sealed_member", identity(1), 10000)
        ledger = CoreResources(self.root)
        self.assertTrue(ledger.snapshot()["retained_storage"]["pressure"])
        self.assertEqual(ledger.retained_admission_reason(new_storage=1), "retained_storage_pressure")
        self.assertIsNone(ledger.retained_admission_reason())
        self.assertEqual(ledger.resume(identity(10), identity(31))["status"], "known")
        self.assertEqual(ledger.admit_api_key(identity(2), identity(11), connection_id="local")["status"], "known")
        for index, kind in enumerate(("model", "compaction", "tool")):
            self.assertEqual(ledger.dispatch(identity(10), identity(40 + index), kind=kind)["status"], "known")
            ledger.settle_dispatch(identity(10), identity(40 + index), "settled")
        ledger.freeze_admissions("host_collapse_resource_use", identity(50))
        self.assertEqual(ledger.dispatch(identity(10), identity(51), kind="tool")["reason"],
                         "host_exhaustion_admission_frozen")
        self.assertEqual(ledger.retained_admission_reason(new_storage=1), "host_exhaustion_admission_frozen")
        self.assertEqual(ledger.stop(identity(52), identity(10), identity(1))["status"], "known")
        self.assertEqual(ledger.finish(identity(10), "ended")["status"], "known")
        self.assertEqual(ledger.snapshot()["retained_storage"]["occupied_bytes"], 10000)

    def test_retained_warning_reaches_operator_and_scheduler_without_obligation_details(self):
        projections = []

        class Scheduler:
            def evaluate(self, projection, candidates, **binding):
                projections.append(projection)
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "ranked"}

        ledger = CoreResources(self.root, decision_model=Scheduler())
        ledger.configure_retained(10000, 1000, identity(30))
        ledger.track_retained("sealed_member", identity(31), 8999)
        self.assertFalse(ledger.snapshot()["retained_storage"]["alert"])
        warning = ledger.track_retained("birth_record", identity(32), 1)
        self.assertTrue(warning["alert"])
        self.assertFalse(warning["pressure"])
        self.assertIsNone(ledger.retained_admission_reason(new_storage=1000))
        self.assertEqual(ledger.retained_admission_reason(new_storage=1001), "retained_storage_pressure")
        candidates = [{"member_id": identity(i), "operation_id": identity(i + 10),
                       "admission": "api_key", "connection_id": "local"} for i in (1, 2)]
        allocation = ledger.allocate(candidates, identity(33))
        self.assertEqual(allocation["result"]["state"], "admitted")
        self.assertEqual(projections[0]["retained_storage"], {"alert": True, "pressure": False})
        self.assertNotIn(identity(31), str(projections[0]))
        full = ledger.track_retained("birth_record", identity(32), 1001)
        self.assertTrue(full["pressure"])
        alerts = [event for event in ledger.events()["result"]["events"]
                  if event["kind"] in {"retained_storage_alert", "retained_storage_pressure"}]
        self.assertEqual([e["kind"] for e in alerts], ["retained_storage_alert", "retained_storage_pressure"])
        self.assertTrue(all(e["operation_id"] is None for e in alerts))

    def test_smaller_charge_cannot_bypass_observed_release(self):
        self.ledger.configure_retained(10000, 1000, identity(30))
        self.ledger.track_retained("sealed_member", identity(31), 10000)
        self.ledger.release_retained("sealed_member", identity(31))
        retained = self.ledger.track_retained("sealed_member", identity(31), 0)
        self.assertTrue(retained["pressure"])
        self.assertEqual(retained["occupied_bytes"], 10000)
        self.ledger.observe_retained_release("sealed_member", identity(31), 500, identity(32))
        observed = self.ledger.snapshot()["retained_storage"]
        self.assertEqual(observed["occupied_bytes"], 9500)
        self.assertTrue(observed["alert"])
        self.assertFalse(observed["pressure"])

    def test_pressure_refusals_cannot_reconfigure_or_resume_after_recovery(self):
        self.direct(10)
        self.ledger.finish(identity(10), "held", "fixture", worker_quiescent=True)
        supply = dict(self.supply, worker_slots=8)
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024
            self.assertEqual(self.ledger.configure(supply, identity(20))["reason"], "resource_ledger_capacity")
            self.assertEqual(self.ledger.resume(identity(10), identity(21))["reason"], "resource_ledger_capacity")
        self.assertEqual(self.ledger.configure(supply, identity(20))["status"], "rejected")
        self.assertEqual(self.ledger.resume(identity(10), identity(21))["status"], "rejected")
        self.assertEqual(self.ledger.snapshot()["supply"], self.supply)
        self.assertEqual(self.ledger.resume(identity(10), identity(22))["status"], "known")

    def test_repeated_pressure_refusals_cannot_grow_into_the_control_reserve(self):
        self.direct(10)
        before = self.ledger.path.stat().st_size
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024
            for op in range(1000, 1200):
                answer = self.direct(op)
                if answer["status"] == "unknown":
                    self.assertEqual(answer["reason"], "resource_refusal_unrecorded")
                    self.assertEqual(self.direct(op)["reason"], "operation_retired")
                else:
                    self.assertEqual(answer["status"], "rejected")
                    self.assertEqual(self.ledger.lookup(identity(op)), answer)
            self.assertEqual(self.ledger.path.stat().st_size, before)
            self.assertEqual(self.ledger.stop(self.ledger.fresh_id(), identity(10), identity(1))["status"], "known")
            self.assertEqual(self.ledger.finish(identity(10), "ended")["status"], "known")
        ledger = CoreResources(self.root)
        self.assertEqual(self.direct(1199)["status"], "rejected")
        self.assertEqual(ledger.admit_api_key(identity(1), ledger.fresh_id(), connection_id="local")["status"], "known")
