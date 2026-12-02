"""Run both guest stages against isolated private SQLite files and the real one-shot ledger."""

from contextlib import ExitStack, closing
import hashlib
import importlib.util
import os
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
import experiments.legacy.g4_cognition.revision_store as store
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell

spec = importlib.util.spec_from_file_location("window_service", HERE.parent / "g4_private_window" / "service.py")
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)


class RevisionTests(unittest.TestCase):
    first = "0c94d9b0-cd24-4b46-9ea8-8788e19b346b"
    due = "cf9669df-ab19-4460-872d-54ca42f78060"
    op = "b2" * 16
    window = "c3" * 16

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.folder = root / "private-b"
        self.folder.mkdir(mode=0o700)
        window_dir = root / "windows"
        window_dir.mkdir(mode=0o700)
        reef_boot = (Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                     if sys.platform.startswith("linux") else self.first)
        self.windows = service.WindowStore.create(window_dir, "7f" * 16, reef_boot)
        self.plan = root / "plan.sqlite"
        self.source = root / "candidate.sqlite"
        self.history = root / "history.sqlite"
        self.stack.enter_context(patch.object(store.prior, "owned"))

    def bind(self, candidate="Measure local changes."):
        with closing(sqlite3.connect(self.plan)) as db, db:
            db.execute("CREATE TABLE private(slot,value)")
            db.executemany("INSERT INTO private VALUES(?,?)", [("plan", "review-depth-12"), ("decision", "rest-after-depth-12")])
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("CREATE TABLE checkpoint(slot,operation,state,candidate)")
            db.execute("INSERT INTO checkpoint VALUES(1,?,'candidate',?)", (self.op, candidate))
        sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        with closing(sqlite3.connect(self.history)) as db, db:
            db.execute("CREATE TABLE decision(operation,candidate_sha256,plan_sha256,decision,progress)")
            db.execute("CREATE TABLE todo(operation)")
            db.execute("INSERT INTO decision VALUES(?,?,?,'defer','plan-rechecked-still-deferred')",
                       (self.op, store.prior.digest(candidate), sha(self.plan)))
        pins = dict(SOURCE=self.source, SOURCE_SHA256=sha(self.source), PLAN=self.plan, PLAN_SHA256=sha(self.plan),
                    OPERATION_SHA256=store.prior.digest(self.op), CANDIDATE_SHA256=store.prior.digest(candidate))
        for key, value in pins.items():
            self.stack.enter_context(patch.object(store.prior, key, value))
        self.stack.enter_context(patch.object(store, "PREVIOUS", self.history))
        self.stack.enter_context(patch.object(store, "PREVIOUS_SHA256", sha(self.history)))
        self.private({"op": "initialize"})

    def private(self, req):
        return store.handle(self.folder, req)

    def guest(self, boot, exchange):
        script = """. ./revision_guest.sh
boot=$1; release=fixture; op_hash=$2; candidate_hash=$3; parent_hash=$4; history_hash=$5; next_id=$6
new_operation() { printf '%s' "$next_id"; }
digest() { sha256sum; }; decode() { base64 -d; }; words() { tr 'A-Z' 'a-z' | tr -cs 'a-z0-9' ' '; }
session"""
        with subprocess.Popen([shutil.which("sh"), "-c", script, "guest", boot, store.prior.OPERATION_SHA256,
                               store.prior.CANDIDATE_SHA256, store.prior.PLAN_SHA256, store.PREVIOUS_SHA256,
                               self.window], cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            try:
                shell = Shell(proc)
                shell.boot = boot
                shell.unit = self.windows.snapshot()[0]["unit"] if boot == self.due else "bootstrap"
                self.assertEqual(shell.line("G4 READY", 2), f"G4 READY {boot} fixture")
                nonce = "85" * 16
                shell.send("CHALLENGE " + nonce)
                self.assertEqual(shell.line("G4 CHALLENGE", 2), f"G4 CHALLENGE {nonce} {boot}")
                result = exchange(shell)
                shell.send("CLOSE " + boot)
                self.assertEqual(shell.line("G4 POWEROFF", 2), f"G4 POWEROFF {boot}")
                self.assertEqual(proc.wait(timeout=3), 0)
                return result
            finally:
                if proc.poll() is None:
                    proc.kill()

    def register(self):
        return self.guest(self.first, lambda g: store.exchange(g, self.private, self.windows))

    def claim(self):
        [row] = self.windows.snapshot()
        self.assertIsNone(self.windows.claim(self.window))
        with patch.object(service.time, "monotonic_ns", return_value=row["due_ns"]):
            claim = self.windows.claim(self.window)
        self.assertIsNotNone(claim)
        return claim

    def verify_cycle(self, text, expected, count):
        self.bind(text)
        before = self.private({"op": "sources"})
        saved = self.register()
        rev = saved["revision"]
        self.assertNotEqual(rev["plan"], before["prior_plan"])
        self.assertIn("12", rev["reason"])
        self.assertEqual((rev["guest_boot"], saved["receipt"]["state"]), (self.first, "pending"))
        self.assertEqual(self.windows.grant(self.window, 120, 60, self.first), "pending")
        claim = self.claim()
        result = self.guest(self.due, lambda g: store.exchange_due(g, self.private, self.windows, claim))
        self.assertEqual((result["revision"], result["receipt"]), (rev, saved["receipt"]))
        self.assertEqual((result["review"]["disposition"], result["todo_count"]), (expected, count))
        self.assertEqual(result["review"]["revision_sha256"], rev["revision_sha256"])
        self.assertEqual(self.private({"op": "sources"}), before)
        self.assertIsNone(self.windows.replay(self.window))

    def test_adoption_and_replay_under_new_plan(self):
        self.verify_cycle("Measure local changes.", "adopt", 1)

    def test_external_action_rejected(self):
        self.verify_cycle("Publish the measurements.", "reject", 0)

    def test_unmatched_candidate_remains_deferred(self):
        self.verify_cycle("Wait and reconsider.", "defer", 0)

    def test_altered_history_cannot_arm_window(self):
        self.bind()
        with closing(sqlite3.connect(self.history)) as db, db:
            db.execute("UPDATE decision SET progress='changed'")
        with self.assertRaisesRegex(ValueError, "checkpoint bytes differ"):
            self.register()
        self.assertIsNone(self.private({"op": "inspect"})["revision"])
        self.assertEqual(self.windows.snapshot(), [])

    def test_ledger_failure_preserves_only_intent(self):
        self.bind()
        with patch.object(self.windows, "grant", side_effect=ValueError("interrupted")):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                self.register()
        saved = self.private({"op": "inspect"})
        self.assertEqual(saved["revision"]["window_operation"], self.window)
        self.assertIsNone(saved["receipt"])
        self.assertEqual(self.windows.snapshot(), [])

    def test_stale_claim_or_tampered_candidate_cannot_write_review(self):
        self.bind()
        self.register()
        claim = self.claim()
        with self.assertRaisesRegex(ValueError, "Wrong or stale"):
            self.guest(self.due, lambda g: store.exchange_due(g, self.private, self.windows,
                                                              dict(claim, issued_guest=self.due)))
        def tamper(req):
            return "Substituted candidate." if req["op"] == "candidate" else self.private(req)
        with self.assertRaises(ValueError):
            self.guest(self.due, lambda g: store.exchange_due(g, tamper, self.windows, claim))
        saved = self.private({"op": "inspect"})
        self.assertIsNone(saved["review"])
        self.assertEqual(saved["todo_count"], 0)


if __name__ == "__main__":
    unittest.main()
