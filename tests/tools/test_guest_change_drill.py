"""The offline D05 drill never launches a guest or uses a real profile."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


@unittest.skipUnless(sys.platform == "linux", "The preserved D05 fixtures import Linux modules.")
class GuestChangeDrillTests(unittest.TestCase):
    def test_independent_authorities_original_receipts_and_no_blind_recovery_retry(self):
        tool = Path(__file__).resolve().parents[2] / "tools" / "guest_change_drill.py"
        run = subprocess.run([sys.executable, "-IB", str(tool)], check=False, capture_output=True,
                             text=True, timeout=150)
        self.assertEqual(run.returncode, 0, (run.stderr[-600:], run.stdout[-600:]))
        report = json.loads(run.stdout)
        self.assertFalse(report["native_guest"])
        self.assertFalse(report["real_profile"])
        self.assertEqual(report["status"], "complete")
        cases = {entry["case"]: entry for entry in report["cases"]}
        self.assertEqual(len(cases), 15)
        for name in ("revoked", "pending", "stop-denied"):
            self.assertEqual(cases[name]["starts"], 0)
            self.assertEqual(cases[name]["head"], "M8")
        for name in ("late-revoke", "start-unknown", "restore-failed"):
            self.assertEqual(cases[name]["starts"], 1)
            self.assertEqual(cases[name]["head"], "M8")
        self.assertEqual(cases["start-unknown"]["startup"], "unknown")
        self.assertEqual(cases["restore-failed"]["startup"], "failed")
        self.assertEqual(cases["positive"]["head"], "C8")
        self.assertEqual(cases["lost-current"]["head"], "C8")
        self.assertEqual(cases["lost-advanced"]["head"], "M9")
        self.assertEqual(cases["stale"]["head"], "M9")
        for name in ("missing-experience", "no-switch", "precommit"):
            self.assertEqual(cases[name]["head"], "M8")
        for name, entry in cases.items():
            self.assertTrue(entry["original_preserved"])
            self.assertEqual(entry["switches"], int(name in {
                "positive", "lost-current", "lost-advanced", "gap", "unauthorized"}))
            self.assertEqual(entry["external_actions"], 0)
        self.assertNotIn("token", run.stdout)
        self.assertNotIn("private.sqlite", run.stdout)
