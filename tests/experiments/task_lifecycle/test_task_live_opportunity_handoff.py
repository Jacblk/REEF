"""Admission and launch ceilings for a fresh native coordinator handoff."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import experiments.task_lifecycle.task_live_opportunity_handoff as handoff
from reef.capabilities import Context
from experiments.task_lifecycle.task_evidence import Evidence
from experiments.task_lifecycle.task_live_opportunity_handoff import NativeHandoffAdapter, draft_manifest, run, validate_manifest
from experiments.task_lifecycle.task_workflow import canonical
from tests.experiments.task_lifecycle.test_task_live import manifest as inspection


class NativeHandoffAdmissionTests(unittest.TestCase):
    def draft(self, case):
        return draft_manifest(inspection(), case=case, run_id=uuid4().hex,
            task_id=uuid4().hex, bootstrap_id=uuid4().hex, not_before_ns=100_000_000_000,
            expires_ns=400_000_000_000, retain_until_ns=86500_000_000_000)

    def test_each_fault_case_binds_its_own_start_budget_and_policy(self):
        for case, starts in (("valid", 2), ("revoked", 1), ("expired", 1)):
            row = self.draft(case)
            self.assertFalse(row["authorization"]["authorized"])
            self.assertEqual(row["limits"]["starts"], starts)
            self.assertEqual(row["limits"]["provider_calls"], 0)
            self.assertEqual(row["wake_policy"]["width_seconds"], 180)
            expected_expiry = row["not_before_ns"] + 70 * 10**9 if case == "expired" else row["expires_ns"]
            self.assertEqual(row["wake_policy"]["expires_ns"], expected_expiry)
            row["authorization"].update(authorized=True, reference="fresh-handoff")
            row["bootstrap"]["approval_ref"] = "fresh-handoff"
            self.assertEqual(validate_manifest(row, now_ns=150_000_000_000), row)
            for mutate in (lambda m: m["limits"].update(starts=3),
                           lambda m: m["wake_policy"].update(width_seconds=9),
                           lambda m: m["wake_policy"].update(expires_ns=m["expires_ns"] - 1),
                           lambda m: m["authorization"].update(scope="native-opportunity-loop"),
                           lambda m: m.update(handoff_case="other")):
                changed = copy.deepcopy(row)
                mutate(changed)
                with self.subTest(case=case, row=changed), self.assertRaises(ValueError):
                    validate_manifest(changed, now_ns=150_000_000_000)

    def test_draft_refuses_effects_without_creating_run_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            document = root / "pending.json"
            document.write_bytes(canonical(self.draft("revoked")))
            with self.assertRaises(ValueError):
                run(document, root / "proof", root / "state", root / "grants", root / "runtime")
            self.assertEqual(list(root.iterdir()), [document])

    def test_denial_profiles_cannot_enter_a_second_native_launch(self):
        for case in ("revoked", "expired"):
            adapter = SimpleNamespace(manifest=self.draft(case), attempts=1)
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, "start budget"):
                NativeHandoffAdapter.visit(adapter, 2, {"unit": "unavailable"})

    def test_both_native_workers_initialize_their_original_inbox_before_any_guest_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            scope = "native-handoff-inbox"
            store = SimpleNamespace(scope=scope)
            contexts = {name: Context(name, scope, str(uuid4())) for name in ("A", "B")}
            evidence = Evidence(runtime / "observations")
            for phase in ("receive", "dispatch"):
                endpoint = handoff.coordinator_inbox(runtime, store, contexts, phase=phase,
                    authority=lambda: True, evidence=evidence)
                if sys.platform.startswith("linux"):
                    with endpoint:
                        self.assertTrue((runtime / "handoff-inbox.sock").is_socket())
                    self.assertFalse((runtime / "handoff-inbox.sock").exists())
                else:
                    with self.assertRaisesRegex(RuntimeError, "requires Linux"):
                        with endpoint:
                            self.fail("A native socket opened outside Linux")
