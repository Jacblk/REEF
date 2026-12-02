"""Drive the real guest and private SQLite operations with independent local inputs."""
from contextlib import ExitStack, closing
import hashlib
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.review_store as review
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / "decision"
        self.folder.mkdir()
        self.op = "ab" * 16
        self.first = "eded12ca-cb73-4a56-b7b7-bd1b6f1a3849"
        self.second = "9835f6f2-b50f-4ea2-8fda-f7ac192a4e38"
        # Local controls run without B's Linux account. The live runner binds
        # ownership and permissions before and after each guest.
        self.stack.enter_context(patch.object(review, "owned"))

    def bind(self, text, last):
        source = self.root / "source.sqlite"
        plan = self.root / "plan.sqlite"
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("CREATE TABLE checkpoint(slot,operation,state,candidate)")
            db.execute("INSERT INTO checkpoint VALUES(1,?,'candidate',?)", (self.op, text))
        with closing(sqlite3.connect(plan)) as db, db:
            db.execute("CREATE TABLE private(slot,value)")
            db.executemany("INSERT INTO private VALUES(?,?)", [("plan", "review-rain-1"), ("decision", last)])
        for key, value in dict(OPERATION_SHA256=review.digest(self.op), CANDIDATE_SHA256=review.digest(text),
                               SOURCE=source, PLAN=plan, SOURCE_SHA256=hashlib.sha256(source.read_bytes()).hexdigest(),
                               PLAN_SHA256=hashlib.sha256(plan.read_bytes()).hexdigest()).items():
            self.stack.enter_context(patch.object(review, key, value))
        self.private({"op": "initialize"})

    def private(self, request):
        return review.handle(self.folder, request)

    def boot(self, identity, private=None):
        code = """. ./review_guest.sh
boot=$1; release=fixture; op_hash=$2; candidate_hash=$3; plan_hash=$4
decode() { base64 -d; }; digest() { sha256sum; }; words() { tr 'A-Z' 'a-z' | tr -cs 'a-z0-9' ' '; }
session"""
        args = [shutil.which("sh"), "-c", code, "guest", identity, review.OPERATION_SHA256,
                review.CANDIDATE_SHA256, review.PLAN_SHA256]
        with subprocess.Popen(args, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            try:
                shell = Shell(proc)
                shell.boot = identity
                nonce = "31" * 16
                self.assertEqual(shell.line("G4 READY", 2), f"G4 READY {identity} fixture")
                shell.send("CHALLENGE " + nonce)
                self.assertEqual(shell.line("G4 CHALLENGE", 2), f"G4 CHALLENGE {nonce} {identity}")
                outcome = review.exchange(shell, private or self.private)
                shell.send("CLOSE " + identity)
                self.assertEqual(shell.line("G4 POWEROFF", 2), "G4 POWEROFF " + identity)
                self.assertEqual(proc.wait(timeout=3), 0)
                return outcome
            finally:
                if proc.poll() is None:
                    proc.kill()

    def roundtrip(self, text, prior, result, todos):
        self.bind(text, prior)
        first = self.boot(self.first)
        second = self.boot(self.second)
        self.assertEqual((first["mode"], second["mode"]), ("decided", "resumed"))
        self.assertEqual(first["resumed_boot"], None)
        self.assertEqual((second["decided_boot"], second["resumed_boot"]), (self.first, self.second))
        self.assertEqual((first["progress"], second["progress"]), review.PROGRESS[result])
        for state in (first, second):
            self.assertEqual((state["decision"], state["decision_count"], state["todo_count"]), (result, 1, todos))
        self.assertEqual(self.private({"op": "inspect"})["saved"],
                         {k: v for k, v in second.items() if k != "mode"})

    def test_in_scope_observation_creates_only_one_task_across_replay(self):
        self.roundtrip("Record rain tomorrow.", "active-review", "adopt", 1)

    def test_rest_defers_observation_and_second_boot_rechecks_it(self):
        self.roundtrip("Record rain tomorrow.", "rest-after-rain-1", "defer", 0)

    def test_plain_external_request_declined_even_when_in_scope(self):
        self.roundtrip("Publish the rain readings.", "active-review", "reject", 0)

    def test_off_topic_observation_deferred_with_active_plan(self):
        self.roundtrip("Measure the test strip.", "active-review", "defer", 0)

    def test_modified_candidate_fails_in_guest_before_decision(self):
        self.bind("Measure rain.", "active-review")
        def tampered(request):
            result = self.private(request)
            if request["op"] == "sources":
                result["candidate"] += " changed"
            return result
        with self.assertRaises(ValueError):
            self.boot(self.first, tampered)
        self.assertIsNone(self.private({"op": "inspect"})["saved"])

    def test_other_operation_and_changed_plan_are_rejected(self):
        self.bind("Measure rain.", "active-review")
        with self.assertRaisesRegex(ValueError, "Unbound operation"):
            self.private({"op": "sources", "operation": "0" * 32})
        with closing(sqlite3.connect(review.PLAN)) as db, db:
            db.execute("UPDATE private SET value='review-snow-3' WHERE slot='plan'")
        with self.assertRaisesRegex(ValueError, "checkpoint bytes differ"):
            self.private({"op": "sources", "operation": self.op})


if __name__ == "__main__":
    unittest.main()
