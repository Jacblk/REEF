"""Admission and terminal replay controls; no native launch or provider access."""

import copy
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from uuid import uuid4

from tests.experiments.task_lifecycle.test_task_live import manifest as legacy_manifest
from experiments.task_lifecycle.task_live_terminal import draft_manifest, validate_manifest, coordinate_terminal, run, read_binding


def manifest(choice="defer"):
    observed = legacy_manifest()
    return draft_manifest(observed, choice=choice, run_id=uuid4().hex,
                          task_id=uuid4().hex, bootstrap_id=uuid4().hex,
                          not_before_ns=100_000_000_000, expires_ns=400_000_000_000,
                          retain_until_ns=86500_000_000_000)


class TerminalAdmissionTests(unittest.TestCase):
    def test_draft_binds_independent_rule_and_has_no_provider_authority(self):
        row = manifest()
        self.assertEqual(validate_manifest(row, require_live=False), row)
        self.assertNotIn("provider_grant", row)
        self.assertEqual(row["enrolled_rule_ref"]["generation"], 7)
        self.assertEqual(row["rule_ref"]["generation"], 1)
        self.assertEqual(row["limits"]["starts"], 1)
        self.assertEqual(row["limits"]["provider_calls"], 0)
        self.assertEqual(row["limits"]["windows"], 0)
        with self.assertRaisesRegex(ValueError, "authorization"):
            validate_manifest(row, now_ns=150_000_000_000)

    def test_changed_rule_binding_extra_provider_and_expanded_limits_are_rejected(self):
        for mutate in (lambda row: row.update(provider_grant={}),
                       lambda row: row["rule_document"]["rule"].update(task_choice="decline"),
                       lambda row: row["limits"].update(starts=2),
                       lambda row: row["limits"].update(provider_calls=1),
                       lambda row: row["limits"].update(windows=1),
                       lambda row: row.update(task_id=uuid4().hex),
                       lambda row: row.update(enrolled_rule_ref=row["rule_ref"])):
            row = manifest()
            mutate(row)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                validate_manifest(row, require_live=False)

    def test_denied_admission_creates_no_files(self):
        import json
        with tempfile.TemporaryDirectory(prefix="reef-terminal-admission-") as scratch:
            root = Path(scratch)
            path = root / "draft.json"
            path.write_text(json.dumps(manifest()), encoding="ascii")
            with self.assertRaises(ValueError):
                run(path, root / "out", root / "state", root / "grants", root / "runtime")
            self.assertEqual([p.name for p in root.iterdir()], ["draft.json"])

    def test_current_approval_must_bind_the_bootstrap_and_integer_ceilings(self):
        row = manifest("decline")
        row["authorization"].update(authorized=True, reference="fresh-terminal-approval")
        row["bootstrap"]["approval_ref"] = "fresh-terminal-approval"
        self.assertEqual(validate_manifest(row, now_ns=150_000_000_000), row)
        changed = copy.deepcopy(row)
        changed["limits"]["starts"] = True
        with self.assertRaises(ValueError):
            validate_manifest(changed, now_ns=150_000_000_000)
        row["bootstrap"]["approval_ref"] = "different-approval"
        with self.assertRaises(ValueError):
            validate_manifest(row, now_ns=150_000_000_000)

    def test_duplicate_binding_fields_are_rejected_before_admission(self):
        import json
        row = manifest()
        with tempfile.TemporaryDirectory(prefix="reef-terminal-binding-") as scratch:
            path = Path(scratch) / "binding.json"
            path.write_text(json.dumps(row)[:-1] + ',"run_id":"' + row["run_id"] + '"}', encoding="ascii")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                read_binding(path)

    def test_prepare_cli_produces_only_an_unauthorized_draft_and_refuses_overwrite(self):
        import json
        with tempfile.TemporaryDirectory(prefix="reef-terminal-prepare-") as scratch:
            root = Path(scratch)
            source, output = root / "inspection.json", root / "draft.json"
            source.write_text(json.dumps(legacy_manifest()), encoding="ascii")
            command = [sys.executable, "-B", "-m", "experiments.task_lifecycle.task_live_terminal",
                "--prepare", str(source), "--out", str(output), "--choice", "decline",
                "--run-id", uuid4().hex, "--task-id", uuid4().hex, "--bootstrap-id", uuid4().hex,
                "--not-before-ns", "100000000000", "--expires-ns", "400000000000",
                "--retain-until-ns", "86500000000000"]
            prepared = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            draft = read_binding(output)
            self.assertEqual(draft["rule_document"]["rule"]["task_choice"], "decline")
            self.assertIs(draft["authorization"]["authorized"], False)
            self.assertEqual(json.loads(prepared.stdout)["starts"], 0)
            original = output.read_bytes()
            repeated = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(repeated.returncode, 0)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual({p.name for p in root.iterdir()}, {"inspection.json", "draft.json"})


class TerminalCoordinatorTests(unittest.TestCase):
    class Adapter:
        def __init__(self, state):
            self.state, self.calls = state, []

        def recover_terminal(self):
            self.calls.append("read")
            return self.state

        def a_worker(self, phase):
            self.calls.append(phase)
            return {"status": "known"}

        def visit(self, number):
            self.calls.append(number)
            return {"state": "deferred", "next_opportunity": None, "reason": None}

    def test_terminal_readback_prevents_a_request_and_any_guest_start(self):
        for state in ("deferred", "declined"):
            adapter = self.Adapter(state)
            self.assertEqual(coordinate_terminal(adapter), {"state": state, "next_opportunity": None,
                "reason": None, "starts": 0, "replayed": True})
            self.assertEqual(adapter.calls, ["read"])

    def test_new_task_can_enter_only_once_and_never_follows_an_opportunity(self):
        adapter = self.Adapter("received")
        result = coordinate_terminal(adapter)
        self.assertEqual(result["starts"], 1)
        self.assertEqual(adapter.calls, ["read", "request", 1])
        adapter = self.Adapter("received")
        adapter.visit = lambda number: {"state": "waiting", "next_opportunity": "aa" * 16, "reason": None}
        with self.assertRaisesRegex(ValueError, "terminal"):
            coordinate_terminal(adapter)

    def test_uncertain_private_state_stops_before_request_or_launch(self):
        adapter = self.Adapter("unknown")
        result = coordinate_terminal(adapter)
        self.assertEqual((result["state"], result["starts"]), ("unknown", 0))
        self.assertEqual(adapter.calls, ["read"])


if __name__ == "__main__":
    unittest.main()
