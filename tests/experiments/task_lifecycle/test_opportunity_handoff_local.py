"""Public, real-process regressions at the queued, unclaimed handoff."""

import json
from pathlib import Path
import tempfile
import unittest


class StoppedOpportunityHandoffTests(unittest.TestCase):
    def run_case(self, case):
        from experiments.task_lifecycle.task_opportunity_handoff_local import run_local

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "case"
            result = run_local(root, case)
            replay = json.loads((root / "replay.json").read_bytes())
            self.assertEqual(replay["before"], replay["after"])
            self.assertEqual(len(list((root / "visits").glob("*/release.json"))), result["starts"])
            self.assertTrue((root / "manifest.json").is_file())
            return result

    def test_replacement_wakes_original_message_once(self):
        self.assertEqual(self.run_case("valid"), {"case": "valid", "starts": 2, "state": "declined"})

    def test_policy_revoked_after_receiver_death_prevents_wake(self):
        self.assertEqual(self.run_case("revoked"), {"case": "revoked", "starts": 1, "state": "policy_revoked"})

    def test_policy_expires_while_both_coordinators_are_absent(self):
        self.assertEqual(self.run_case("expired"), {"case": "expired", "starts": 1, "state": "policy_expired"})

    def test_worker_rejects_a_different_policy_before_dispatch(self):
        from experiments.task_lifecycle.task_opportunity_handoff_local import LocalProfile, provision

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "proof"
            provision(root, "valid")
            with self.assertRaisesRegex(ValueError, "Original policy"):
                LocalProfile(root, "00" * 32)
            self.assertFalse((root / "visits").exists())


if __name__ == "__main__":
    unittest.main()
