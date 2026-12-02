"""Exercise the actual shell's two starts and receipt timeout with an in-memory private service."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import uuid

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.index_protocol as protocol
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell


class IndexGuestTests(unittest.TestCase):
    def exercise(self, source, expected_choice):
        op = uuid.uuid4().hex
        historical = uuid.uuid4().hex
        digest = hashlib.sha256(source.encode("ascii")).hexdigest()
        activity = {"status": "pending", "operation": op, "source_text": source, "source_sha256": digest,
                    "receipt": None}
        state = {"status": "ready", "generation": 1, "head_sha256": "ab" * 32, "activity": activity,
                 "history": {"status": "ready", "task": {"operation": historical}, "result": {"sample_sha256": "cd" * 32,
                             "leaf_a": 6, "leaf_b": 17, "unit": "mm"},
                             "disposition": {"choice": "rest", "followup": None}}}
        submissions = []
        def submit(req, phase):
            self.assertEqual(req["choice"], expected_choice)
            if phase == "first":
                receipt = {k: req[k] for k in ("operation", "choice", "source_sha256", "entries")}
                receipt["generation"] = 2
                activity.update(receipt=receipt, status="complete" if expected_choice == "index" else "deferred")
                state.update(generation=2, head_sha256="ef" * 32)
            submissions.append(req)
            return activity["receipt"]

        def private(req):
            if req == {"op": "query", "operation": historical}:
                return state["history"]
            self.assertTrue(req in ({"op": "open"}, {"op": "query", "operation": op}))
            return state

        busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        command = [busybox, "sh"] if busybox else [shutil.which("bash")]
        code = ('. ./index_guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; ' if busybox else
                '. ./index_guest.sh; bb() { "$@"; }; ')
        code += 'boot=$1; release=fixture; session'
        expected = ("indexed", "recalled-index") if expected_choice == "index" else ("deferred", "recalled-deferred")
        for i, wanted in enumerate(expected):
            boot = str(uuid.uuid4())
            with subprocess.Popen([*command, "-c", code, "index-test", boot], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=HERE) as process:
                channel = Shell(process)
                channel.boot = boot
                try:
                    self.assertEqual(channel.line("G4 READY", 5), f"G4 READY {boot} fixture")
                    nonce = uuid.uuid4().hex
                    channel.send("CHALLENGE " + nonce)
                    self.assertEqual(channel.line("G4 CHALLENGE", 3), f"G4 CHALLENGE {nonce} {boot}")
                    outcome, _ = protocol.exchange(channel, private, submit, lambda record: None)
                    self.assertEqual(outcome, wanted)
                    channel.send("CLOSE " + boot)
                    self.assertEqual(channel.line("G4 POWEROFF", 3), "G4 POWEROFF " + boot)
                    self.assertEqual(process.wait(3), 0)
                finally:
                    if process.poll() is None:
                        process.kill()
            self.assertEqual(len(submissions), 2, f"Unexpected write count after session {i+1}")
        self.assertEqual(submissions[0], submissions[1])
        return activity["receipt"]["entries"]

    def test_index_then_identity_only_recall(self):
        entries = self.exercise((HERE / "index_pages.txt").read_bytes().decode("ascii"), "index")
        self.assertEqual(entries, [{"page": n, "title": title} for n, title in enumerate(
            ("The Brass Dial", "The Ferry Bell", "The Paper Bridge"), 1)])

    def test_defer_over_budget_reading_then_recall(self):
        source = "# One\nShort.\n\n# Two\n" + "word " * 21 + "\n\n# Three\nEnd.\n"
        self.assertEqual(self.exercise(source, "defer"), [])


if __name__ == "__main__":
    unittest.main()
