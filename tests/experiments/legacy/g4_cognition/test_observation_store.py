"""Exercise sealed task import and replay across separate SQLite connections."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
import hashlib
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.observation_store as store


class ObservationStoreTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.folder = root / "new"
        self.folder.mkdir()
        self.source = root / "old.sqlite"
        self.op = "03" * 16
        self.plan = "revisit-one-observation-after-depth-12"
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("CREATE TABLE revision(operation,revision_sha256,plan,candidate_sha256)")
            db.execute("CREATE TABLE review(operation,revision_sha256,candidate_sha256,disposition,progress)")
            db.execute("CREATE TABLE todo(operation,action)")
            db.execute("INSERT INTO revision VALUES(?,?,?,?)", (self.op, store.REVISION_SHA256, self.plan,
                                                                store.prior.CANDIDATE_SHA256))
            db.execute("INSERT INTO review VALUES(?,?,?,'adopt','one-private-observation-planned')",
                       (self.op, store.REVISION_SHA256, store.prior.CANDIDATE_SHA256))
            db.execute("INSERT INTO todo VALUES(?,'plan-one-private-observation')", (self.op,))
        self.sha = hashlib.sha256(self.source.read_bytes()).hexdigest()
        stack.enter_context(patch.object(store, "SOURCE", self.source))
        stack.enter_context(patch.object(store, "SOURCE_SHA256", self.sha))
        stack.enter_context(patch.object(store.prior, "OPERATION_SHA256", store.prior.digest(self.op)))
        # Ownership and the real H32 digest are independently bound in the Reef preflight.
        stack.enter_context(patch.object(store.prior, "owned"))
        self.save = dict(op="save", operation=self.op, revision_sha256=store.REVISION_SHA256,
                         sample_sha256=store.SAMPLE_SHA256, leaf_a=8, leaf_b=15, unit="mm")
        self.initial = self.request(op="initialize")

    def request(self, **req):
        return store.handle(self.folder, req)

    def test_commit_and_original_operation_replay_after_lost_reply(self):
        self.assertEqual(self.request(op="reference"), {"operation": self.op})
        self.assertEqual(self.request(op="read", operation=self.op), self.initial)
        self.request(**self.save)  # Discard the response from the committed transaction.
        recovered = self.request(op="query", operation=self.op)
        self.assertEqual(recovered["task"]["status"], "complete")
        self.assertEqual(recovered["result"], {k: self.save[k] for k in store.RESULT_FIELDS})
        self.assertEqual(self.request(**self.save), recovered)
        self.assertEqual(self.request(op="inspect"), recovered)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.sha)

    def test_defer_keeps_original_task_pending(self):
        self.assertEqual(self.request(op="defer", operation=self.op, revision_sha256=store.REVISION_SHA256),
                         self.initial)
        self.assertEqual(self.request(op="query", operation=self.op)["result_count"], 0)
        self.assertEqual(self.initial["task"]["status"], "pending")

    def test_stale_or_wrong_binding_cannot_change_task(self):
        for key, value in (("revision_sha256", "f" * 64), ("operation", "4" * 32),
                           ("sample_sha256", "f" * 64), ("unit", "in"), ("leaf_b", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.request(**dict(self.save, **{key: value}))
        self.assertEqual(self.request(op="inspect"), self.initial)
        for op in (None, "", "4" * 32):
            with self.assertRaisesRegex(ValueError, "Unknown original operation"):
                self.request(op="query", operation=op)

    def test_concurrent_identical_writes_and_conflicting_replay(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            left, right = pool.map(lambda req: self.request(**req), [self.save, self.save])
        self.assertEqual(left, right)
        with self.assertRaisesRegex(ValueError, "Conflicting result"):
            self.request(**dict(self.save, leaf_a=13))
        self.assertEqual(self.request(op="inspect"), left)
        self.assertEqual(left["result_count"], 1)
        with self.assertRaisesRegex(ValueError, "Cannot defer"):
            self.request(op="defer", operation=self.op, revision_sha256=store.REVISION_SHA256)

    def test_stale_original_rejected_even_after_import(self):
        with self.source.open("ab") as f:
            f.write(b"changed")
        with self.assertRaisesRegex(ValueError, "checkpoint bytes differ"):
            self.request(op="read", operation=self.op)
        self.assertEqual(self.request(op="inspect"), self.initial)

    def test_partial_state_and_reinitialization_rejected(self):
        with self.assertRaises(FileExistsError):
            self.request(op="initialize")
        with closing(sqlite3.connect(self.folder / "checkpoint.sqlite")) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE task SET status='complete'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE task SET leaf_a=1")
        self.assertEqual(self.request(op="inspect"), self.initial)


if __name__ == "__main__":
    unittest.main()
