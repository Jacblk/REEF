"""Exercise process identity and the external cut independently of either Habitat profile."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

from experiments.legacy.g4_cognition.trial_windows import live_boot
from experiments.task_lifecycle.opportunity_handoff import resume_claim, run_handoff
from experiments.task_lifecycle.task_recovery import read_json
import tests.experiments.task_lifecycle.test_task_opportunity as ledger_tests


CHILD = """
from pathlib import Path
import sys
from experiments.task_lifecycle.opportunity_handoff import begin_dispatch, park_after_queue
directory, boot = Path(sys.argv[1]), sys.argv[2]
if sys.argv[-1] == 'receive':
    park_after_queue(directory, boot)
else:
    begin_dispatch(directory, boot)
    assert (directory / 'between').read_text() == 'old process exited'
"""


class HandoffProcessTests(unittest.TestCase):
    def test_failed_successor_preserves_the_external_kill_and_preclaim_checkpoint(self):
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            boot = live_boot() or str(uuid4())
            checkpoint = {"receipt_id": "1" * 32, "operation_id": "2" * 32,
                          "receipt_sha256": "3" * 64, "policy_sha256": "4" * 64,
                          "claim": None, "launch": None}
            command = [sys.executable, "-B", "-c", CHILD, str(directory), boot]
            # The child requires a policy transition marker. Omitting it fails dispatch after the fault.
            with self.assertRaisesRegex(ValueError, "Successor failed"):
                run_handoff(command, directory, reef_boot=boot, inspect_queue=lambda: checkpoint)
            fault = read_json(directory / "handoff-fault.json")
            self.assertEqual(fault["checkpoint"], checkpoint)
            self.assertEqual(fault["kill"]["pid"], read_json(directory / "handoff-receiver.json")["pid"])
            self.assertEqual(fault["kill"]["returncode"], 1 if os.name == "nt" else -9)
            self.assertFalse((directory / "handoff.json").exists())

    def test_revocation_is_read_from_the_reopened_original_ledger(self):
        fixture = ledger_tests.OpportunityTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        receipt = fixture.prepare()
        self.assertEqual(fixture.call("revoke")["status"], "known")
        reopened = fixture.reopen()
        result = resume_claim(reopened, fixture.messages, receipt,
                              authority=lambda: True, observe=lambda: fixture.observation)
        self.assertEqual((result.status, result.reason), ("rejected", "policy_revoked"))
        self.assertIsNone(reopened.state()["claim"])

    def test_external_exit_precedes_fresh_dispatch(self):
        with tempfile.TemporaryDirectory() as scratch:
            destination = Path(scratch)
            boot = live_boot() or str(uuid4())
            checkpoint = {"receipt_id": "1" * 32, "operation_id": "2" * 32,
                          "receipt_sha256": "3" * 64, "policy_sha256": "4" * 64,
                          "claim": None, "launch": None}
            command = [sys.executable, "-B", "-c", CHILD, str(destination), boot]
            report = run_handoff(command, destination, reef_boot=boot, inspect_queue=lambda: checkpoint,
                between=lambda: (destination / "between").write_text("old process exited"))
            self.assertEqual(read_json(destination / "handoff.json"), report)
            self.assertEqual(report["kill"]["returncode"], 1 if os.name == "nt" else -9)
            self.assertEqual(report["successor_returncode"], 0)
            self.assertEqual(report["checkpoint"], checkpoint)
            self.assertNotEqual(report["receiver"]["pid"], report["successor"]["pid"])
            self.assertLessEqual(report["kill"]["exited_ns"], report["successor"]["monotonic_ns"])
            self.assertLessEqual(report["checked_ns"], report["kill"]["requested_ns"])
            self.assertEqual(report["receiver"], read_json(destination / "handoff-receiver.json"))
            self.assertEqual(report["successor"], read_json(destination / "handoff-successor.json"))
