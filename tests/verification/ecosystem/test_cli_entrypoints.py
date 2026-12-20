"""Exercise the public command outside the checkout."""

import json
import subprocess
import sys
from pathlib import Path

from ._archive import CLAIM, ArchiveFixture

SCRIPT = Path(__file__).resolve().parents[3] / "verification/ecosystem/verify_ecosystem_proof.py"


class EcosystemCliTests(ArchiveFixture):
    def command(self, *args):
        return subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPT), *args],
            cwd=self.root.parent, check=False, capture_output=True, text=True, timeout=15,
        )

    def test_isolated_command_loads_from_an_unrelated_directory(self):
        result = self.command("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage:", result.stdout)
        self.assertIn("--mode {production,trial}", result.stdout)
        self.assertIn("experimental_trial=true", result.stdout)

    def test_command_emits_json_and_signals_refusal_by_exit_code(self):
        self.archive([CLAIM])
        for args, code, status in (([], 0, "pass"), (["--mode", "trial"], 1, "fail")):
            with self.subTest(args=args):
                result = self.command("archive", *args)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], status)
                self.assertEqual(result.stderr, "")

    def test_trial_reports_each_claim_once_without_changing_the_archive(self):
        second = {**CLAIM, "claim_id": "2" * 32}
        third = {**CLAIM, "claim_id": "3" * 32}
        root = self.archive([
            CLAIM, second, third,
            {**second, "kind": "artifact", "before_sha256": "d" * 64, "after_sha256": "e" * 64},
            {**third, "kind": "verification", "verifier": "b" * 32, "operation_id": "4" * 32,
             "confirmed": True},
        ], experimental_trial=True)

        def snapshot():
            return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.iterdir()}

        before = snapshot()
        result = self.command("archive", "--mode", "trial")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["mode"], "trial")
        self.assertEqual(report["outcomes"], {"L0": ["1" * 32], "L1": ["2" * 32], "L2": ["3" * 32]})
        self.assertEqual(snapshot(), before)
