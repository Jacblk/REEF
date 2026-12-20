"""Exercise the public command outside the checkout."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[3] / "verification/ecosystem/verify_ecosystem_proof.py"


class EcosystemCliTests(unittest.TestCase):
    def test_isolated_command_loads_from_an_unrelated_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(SCRIPT), "--help"],
                cwd=folder, capture_output=True, text=True, timeout=15,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage:", result.stdout)
        self.assertIn("--mode {production,trial}", result.stdout)

    def test_command_emits_json_and_signals_refusal_by_exit_code(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "archive"
            root.mkdir(mode=0o700)
            raw = json.dumps([{"kind": "claim", "claim_id": "1" * 32, "owner": "a" * 32}]).encode()
            manifest = {"format": "reef-ecosystem-proof-v1", "events_sha256": sha256(raw).hexdigest()}
            (root / "events.json").write_bytes(raw)
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            for args, code, status in (([], 0, "pass"), (["--mode", "trial"], 1, "fail")):
                with self.subTest(args=args):
                    result = subprocess.run(
                        [sys.executable, "-I", "-B", str(SCRIPT), "archive", *args],
                        cwd=folder, capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], status)
                    self.assertEqual(result.stderr, "")
