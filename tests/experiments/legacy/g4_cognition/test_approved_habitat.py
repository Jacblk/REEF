"""Drive the approved guest's real shell protocol without a provider, credential or VM."""

from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.approved_checkpoint as checkpoint


class Shell:
    boot = "66389c35-fe39-48ea-82eb-d113e7853f4a"

    def __init__(self, process):
        self.process = process

    def send(self, line):
        self.process.stdin.write((line + "\n").encode("ascii"))
        self.process.stdin.flush()

    def line(self, prefix, timeout):
        line = self.process.stdout.readline().decode("ascii").rstrip("\r\n")
        if not line.startswith(prefix):
            raise ValueError("Unexpected guest protocol")
        return line


class ApprovedGuestTests(unittest.TestCase):
    def exchange(self, content, wrong_binding=False):
        state = "candidate" if content is not None else "unknown"
        # Supply the procfs and BusyBox primitives using their POSIX test equivalents.
        code = """. ./approved_init.sh
boot=$1
release=fixture
new_operation() { printf %s "$op_id"; }
op_id=$2
note_sha256=$3
digest_note() { sha256sum; }
digest_b64() { base64 -d | sha256sum; }
session"""
        op = "a1" * 16
        nonce = "b2" * 16
        note = "local-shell-control-object-7"
        note_hash = checkpoint.digest(note)
        store = {"note": note, "saved": None}
        calls = []
        def private(request):
            if request["op"] == "save":
                self.assertIsNone(store["saved"])
                store["saved"] = {k: v for k, v in request.items() if k != "op"}
            return store
        def submit(operation, obj):
            calls.append((operation, obj))
            return {"operation_id": operation, "state": state, "candidate": content}
        bound_hash = "0" * 64 if wrong_binding else note_hash
        with subprocess.Popen([shutil.which("sh"), "-c", code, "control", Shell.boot, op, bound_hash], cwd=HERE,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            try:
                shell = Shell(proc)
                self.assertEqual(shell.line("G4 READY", 2), "G4 READY " + shell.boot + " fixture")
                shell.send("CHALLENGE " + nonce)
                self.assertEqual(shell.line("G4 CHALLENGE", 2), f"G4 CHALLENGE {nonce} {shell.boot}")
                with patch.object(checkpoint, "NOTE_DIGEST", note_hash):
                    if wrong_binding:
                        with self.assertRaisesRegex(ValueError, "Unexpected B operation"):
                            checkpoint.ask(shell, private, submit)
                        self.assertEqual(proc.wait(timeout=5), 2)
                        self.assertEqual(calls, [])
                        return
                    saved, _ = checkpoint.ask(shell, private, submit)
                shell.send("CLOSE " + shell.boot)
                self.assertEqual(shell.line("G4 POWEROFF", 2), "G4 POWEROFF " + shell.boot)
                self.assertEqual(proc.wait(timeout=5), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(calls, [(op, note)])
        self.assertEqual(saved, {"state": state, "candidate": content, "operation": op, "guest_boot": Shell.boot})

    def test_candidate_bytes(self):
        # Multiple frames, Unicode, metacharacters and newlines remain candidate data.
        self.exchange(("Look at the frond's base. $() \n\u2603\n") * 14)

    def test_uncertain_operation_is_saved_without_another_ask(self):
        self.exchange(None)

    def test_wrong_note_stops_before_ask(self):
        self.exchange(None, wrong_binding=True)

    def test_guest_binds_the_same_private_version_as_the_store(self):
        lines = (HERE / "approved_init.sh").read_text().splitlines()
        self.assertEqual([line for line in lines if line.startswith("note_sha256=")],
                         ["note_sha256=" + checkpoint.NOTE_DIGEST])


if __name__ == "__main__":
    unittest.main()
