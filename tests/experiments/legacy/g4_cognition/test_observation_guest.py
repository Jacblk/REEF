"""Exercise the serial protocol and the guest's measurement and deferral decisions without a VM."""

from contextlib import closing
import base64
import hashlib
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import unittest

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.observation_store as store
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell


class ObservationGuestTests(unittest.TestCase):
    def exchange(self, plan="revisit-one-observation-after-depth-7", corrupt_sample=False):
        op = "ab" * 16
        nonce = "12" * 16
        sample = (HERE / "fern_sample.txt").read_bytes()
        code = """. ./observation_guest.sh
bb() { "$@"; }
boot=$1
release=fixture
op_hash=$2
session"""
        frames = []
        class Channel(Shell):
            def send(self, line):
                if corrupt_sample and line.startswith("RES SAMPLE "):
                    changed = sample.replace(b"fern-pair-01", b"fern-pair-02")
                    line = "RES SAMPLE " + store.SAMPLE_SHA256 + " " + base64.b64encode(changed).decode()
                frames.append(line)
                super().send(line)

        task = dict(operation=op, revision_sha256=store.REVISION_SHA256, plan=plan,
                    action="plan-one-private-observation", source_sha256=store.SOURCE_SHA256)
        args = [shutil.which("bash"), "-c", code, "control", Shell.boot, hashlib.sha256(op.encode()).hexdigest()]
        with closing(sqlite3.connect(":memory:")) as db, subprocess.Popen(
            args, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as proc:
            db.row_factory = sqlite3.Row
            with db:
                store.initialize(db, task)
            def private(req):
                if req["op"] == "reference":
                    return {"operation": op}
                if req["op"] == "save":
                    with db:
                        return store.save(db, req)
                return store.state(db, req.get("operation"))
            channel = Channel(proc)
            try:
                self.assertEqual(channel.line("G4 READY", 2), "G4 READY " + Shell.boot + " fixture")
                channel.send("CHALLENGE " + nonce)
                self.assertEqual(channel.line("G4 CHALLENGE", 2), "G4 CHALLENGE " + nonce + " " + Shell.boot)
                events = []
                if corrupt_sample:
                    with self.assertRaisesRegex(ValueError, "Unexpected guest protocol"):
                        store.exchange(channel, private, sample, events.append)
                    self.assertEqual(proc.wait(timeout=5), 2)
                    self.assertEqual(events, [])
                    return store.state(db), events, frames
                result = store.exchange(channel, private, sample, events.append)
                channel.send("CLOSE " + Shell.boot)
                self.assertEqual(channel.line("G4 POWEROFF", 2), "G4 POWEROFF " + Shell.boot)
                self.assertEqual(proc.wait(timeout=5), 0)
                return result, events, frames
            finally:
                if proc.poll() is None:
                    proc.kill()

    def test_scaled_measurement_survives_lost_receipt(self):
        state, events, frames = self.exchange()
        self.assertEqual(state["result_count"], 1)
        self.assertEqual([state["result"][k] for k in ("leaf_a", "leaf_b", "unit")], [9, 13, "mm"])
        self.assertEqual(state["task"]["status"], "complete")
        self.assertEqual([e["event"] for e in events],
                         ["committed-reply-withheld", "lookup", "identical-retry", "final-read"])
        self.assertGreater(events[1]["monotonic_ns"] - events[0]["monotonic_ns"], 1_000_000_000)
        received = [s for s in frames if s.startswith("RES OBSERVED ")]
        self.assertEqual(len(received), 2)
        self.assertEqual(received[0], received[1])
        self.assertEqual(events[0]["command"], events[2]["command"])

    def test_private_plan_can_defer_without_consuming_task(self):
        state, events, frames = self.exchange(plan="rest-before-observing")
        self.assertEqual((state["task"]["status"], state["result_count"]), ("pending", 0))
        self.assertEqual([e["event"] for e in events], ["deferred", "final-read"])
        self.assertFalse(any(s.startswith("RES SAMPLE ") for s in frames))

    def test_guest_rejects_altered_sample_before_save(self):
        state, _, _ = self.exchange(corrupt_sample=True)
        self.assertEqual((state["task"]["status"], state["result_count"]), ("pending", 0))


if __name__ == "__main__":
    unittest.main()
