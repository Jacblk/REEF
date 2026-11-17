"""Exercise the frozen B shell client's wait and resume paths without a Habitat."""
from pathlib import Path
import shutil
import subprocess
import unittest


HERE = Path(__file__).resolve().parent
BOOT = "66389c35-fe39-48ea-82eb-d113e7853f4a"
OP = "a1" * 16
NONCE = "b2" * 16
NOTE = "fern-tray-two-new-fronds-0123456789ab"


class GuestControls(unittest.TestCase):
    def exchange(self, steps, error=None):
        shell = shutil.which("sh")
        self.assertIsNotNone(shell, "Controls require a POSIX shell")
        steps = [(f"G4 READY {BOOT} fixture", f"CHALLENGE {NONCE}"),
                 (f"G4 CHALLENGE {NONCE} {BOOT}", None), *steps]
        if error is None:
            steps += [(f"G4 DONE waiting {BOOT}", f"CLOSE {BOOT}"), (f"G4 POWEROFF {BOOT}", None)]
        else:
            steps.append((f"G4 ERROR {error}", None))
        # Substitute only kernel-provided boot identity, version and randomness.
        script = '. ./guest_init.sh; boot=$1; release=fixture; id=$2; new_operation() { printf %s "$id"; }; session'
        wire = "".join(response + "\n" for _, response in steps if response is not None).encode("ascii")
        result = subprocess.run([shell, "-c", script, "guest-control", BOOT, OP], cwd=HERE,
                                input=wire, capture_output=True, timeout=5)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout.decode("ascii").splitlines(), [sent for sent, _ in steps])
        self.assertEqual(result.returncode, 2 if error else 0)

    def fresh(self, reason):
        return [("G4 REQ READ_NOTE", "RES NOTE " + NOTE),
                ("G4 REQ READ_WAIT", "RES EMPTY"),
                ("G4 REQ ASK " + OP, f"RES WAIT {reason} {OP}"),
                (f"G4 REQ SAVE_WAIT {OP} {reason}", f"RES SAVED {OP} {reason}"),
                ("G4 REQ READ_WAIT", f"RES WAIT {reason} {OP}")]

    def test_missing_disclosure(self):
        self.exchange(self.fresh("disclosure"))

    def test_missing_budget(self):
        self.exchange(self.fresh("budget"))

    def test_resumed_checkpoint_issues_no_ask(self):
        self.exchange([("G4 REQ READ_NOTE", "RES NOTE " + NOTE),
                       ("G4 REQ READ_WAIT", f"RES WAIT disclosure {NONCE}")])

    def test_guest_rejects_misattributed_result(self):
        self.exchange(self.fresh("budget")[:2] + [("G4 REQ ASK " + OP, f"RES WAIT budget {NONCE}")],
                      error="operation-mismatch")

    def test_guest_requires_persisted_reason_on_readback(self):
        self.exchange(self.fresh("budget")[:-1] + [("G4 REQ READ_WAIT", f"RES WAIT disclosure {OP}")],
                      error="unexpected-reply")

    def test_absent_note_rejects_before_ask(self):
        self.exchange([("G4 REQ READ_NOTE", "RES EMPTY")], error="invalid-note")


if __name__ == "__main__":
    unittest.main()
