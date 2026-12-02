"""Offline regressions for the coordinator-loss acceptance boundary."""

from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
import json
import shutil
import unittest

from verification.task_lifecycle.verify_opportunity_handoff import audit


class HandoffEvidenceTests(unittest.TestCase):
    def test_missing_capture_is_not_a_successful_no_wake(self):
        with TemporaryDirectory() as directory:
            result = audit(Path(directory))
        self.assertEqual(result["status"], "fail")

    def test_resealed_claim_or_fabricated_kill_cannot_pass_as_a_revoked_handoff(self):
        from experiments.task_lifecycle.task_opportunity_handoff_local import run_local

        with TemporaryDirectory() as directory:
            proof = Path(directory) / "proof"
            run_local(proof, "revoked")
            self.assertEqual(audit(proof)["status"], "pass")
            for name in ("cut/opportunities.sqlite", "handoff.json", "offline-interval.json", "visits/1/guest-serial.raw"):
                with self.subTest(name=name):
                    target = proof / name
                    original = target.read_bytes()
                    if name.endswith(".sqlite"):
                        shutil.copyfile(proof / "opportunities.sqlite", target)
                    elif name.endswith(".raw"):
                        target.write_bytes(original.replace(b"G4 POWEROFF", b"G4 MISSING"))
                    else:
                        row = json.loads(original)
                        if name == "handoff.json":
                            row["kill"]["pid"] = row["successor"]["pid"]
                        else:
                            row["end_monotonic_ns"] = row["start_monotonic_ns"] - 1
                        target.write_text(json.dumps(row), encoding="utf-8")
                    manifest_path = proof / "manifest.json"
                    sealed = manifest_path.read_bytes()
                    manifest = json.loads(sealed)
                    raw = target.read_bytes()
                    manifest["members"][name] = {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}
                    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                    self.assertEqual(audit(proof)["status"], "fail")
                    target.write_bytes(original)
                    manifest_path.write_bytes(sealed)

