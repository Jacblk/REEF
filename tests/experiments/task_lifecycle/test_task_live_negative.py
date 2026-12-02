"""Public CLI rejection controls; no native provisioning or provider access."""

from pathlib import Path
import subprocess
import sys
import unittest


class NativeNegativeCliTests(unittest.TestCase):
    def run_rejected(self, scenario, approval, credential="unused-negative-control-credential"):
        result = subprocess.run([
            sys.executable, "-B", "-m", "experiments.task_lifecycle.task_live_negative",
            "--scenario", scenario, "--approval-ref", approval,
            "--run-id", "1" * 32, "--task-id", "2" * 32,
            "--bootstrap-id", "3" * 32, "--provider-id", "4" * 32,
            "--credential-file", credential,
        ], cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("Native fault injection requires Linux root", result.stderr)
        self.assertNotIn("in provision", result.stderr)
        return result

    def test_unknown_scenario_is_rejected_before_native_provisioning(self):
        result = self.run_rejected("unsupported", "native-negative-validation-2026-11-28")
        self.assertIn("invalid choice", result.stderr)

    def test_historical_approval_does_not_authorize_new_negative_control(self):
        result = self.run_rejected("F2U", "user-authorized-ssh-model-recovery-2026-11-25")
        self.assertIn("Current negative-control authorization differs", result.stderr)

    def test_no_send_control_refuses_an_available_credential_before_provisioning(self):
        result = self.run_rejected("GUEST_MISMATCH", "native-negative-validation-2026-11-28", __file__)
        self.assertIn("must not receive an available credential", result.stderr)


if __name__ == "__main__":
    unittest.main()
