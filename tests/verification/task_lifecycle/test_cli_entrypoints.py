"""Independent auditor commands start from an unrelated working directory."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
AUDITORS = (
    "verify_connector_loss",
    "verify_controller_proof",
    "verify_live_negative",
    "verify_live_recovery",
    "verify_native_proof",
    "verify_native_terminal",
    "verify_opportunity_handoff",
    "verify_opportunity_proof",
    "verify_recovery_proof",
    "verify_task_native",
    "verify_task_proof",
)


class AuditorCliTests(unittest.TestCase):
    def test_isolated_commands_can_load_their_argument_parser(self):
        with tempfile.TemporaryDirectory(prefix="reef-auditor-cli-") as folder:
            for name in AUDITORS:
                with self.subTest(auditor=name):
                    script = ROOT / "verification" / "task_lifecycle" / (name + ".py")
                    result = subprocess.run(
                        [sys.executable, "-I", "-B", str(script), "--help"],
                        cwd=folder, capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("usage:", result.stdout)


if __name__ == "__main__":
    unittest.main()
