"""Exercise ordinary reentry under a sealed current selection and stale alternatives."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.resume_store as store


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ResumeStoreTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.source = root / "released.sqlite"
        self.folder = root / "private"
        self.folder.mkdir()
        self.current = self.folder / "current.json"
        self.db = self.folder / "checkpoint.sqlite"
        self.operation = "5b" * 16
        self.revision = "b4" * 32
        self.parent = "40" * 32
        self.sample = "ae" * 32
        # The live worker runs under B; these controls supply the authorized digest independently.
        stack.enter_context(patch.object(store.prior, "owned"))
        stack.enter_context(patch.object(store, "binding_pin", side_effect=lambda: self.pin))

    def select(self, fmt="completed-observation-v1", status="complete"):
        record = (self.operation, self.revision, "finish-one-reading", "read-one-sample", self.parent, status)
        with closing(sqlite3.connect(self.source)) as db, db:
            if fmt == "completed-observation-v1":
                db.execute("CREATE TABLE task(operation,revision_sha256,plan,action,source_sha256,status,"
                           "sample_sha256,leaf_a,leaf_b,unit)")
                db.execute("INSERT INTO task VALUES(?,?,?,?,?,?,?,?,?,?)", (*record, self.sample, 19, 21, "mm"))
            else:
                db.execute("CREATE TABLE completed_record(operation,revision_sha256,plan,action,source_sha256,"
                           "status,result_json)")
                db.execute("INSERT INTO completed_record VALUES(?,?,?,?,?,?,?)",
                           (self.operation, self.revision, "archive-index", "count-pages", self.parent, status,
                            '{"pages":3,"document":"chapter-four"}'))
        self.current.write_bytes(store.encoded({"format": fmt, "source": str(self.source),
                                                "sha256": digest(self.source)}).encode())
        self.pin = digest(self.current)

    def request(self, action, **fields):
        return store.handle(self.folder, {"op": action, **fields})

    def decide(self, choice="rest", followup=None):
        return self.request("decide", operation=self.operation, revision_sha256=self.revision,
                            choice=choice, followup=followup)

    def test_working_completion_reopens_and_replays_without_changing_source(self):
        self.select()
        original = self.source.read_bytes()
        first = self.request("initialize")
        self.assertEqual(first["result"], {"leaf_a": 19, "leaf_b": 21, "sample_sha256": self.sample, "unit": "mm"})
        self.assertEqual(first, self.request("open"))
        self.assertEqual(first, self.request("query", operation=self.operation))
        saved = self.decide()
        committed_hash = digest(self.db)
        self.assertEqual(self.request("initialize"), saved)
        self.assertEqual(self.decide(), saved)
        self.assertEqual(self.request("open"), saved)
        self.assertEqual(saved["result_count"], 1)
        self.assertEqual(saved["disposition"], {"choice": "rest", "followup": None})
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(digest(self.db), committed_hash)
        with self.assertRaisesRegex(ValueError, "Conflicting disposition"):
            self.decide("close")
        self.assertEqual(digest(self.db), committed_hash)

    def test_other_completed_record_and_concurrent_proposals(self):
        self.operation = "e1" * 16
        self.revision = "c3" * 32
        self.select("completed-record-v1")
        self.request("initialize")
        current = self.request("open")
        self.assertEqual(current["result"], {"pages": 3, "document": "chapter-four"})
        self.assertEqual(current["task"]["operation"], self.operation)
        with self.assertRaisesRegex(ValueError, "Invalid disposition"):
            self.decide("propose", self.operation)
        with ThreadPoolExecutor(max_workers=3) as pool:
            states = list(pool.map(lambda _: self.decide("propose", "f8" * 16), range(3)))
        self.assertEqual(states, [self.request("inspect")] * 3)
        self.assertEqual(states[0]["disposition"], {"choice": "propose", "followup": "f8" * 16})
        self.assertEqual(states[0]["result_count"], 1)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM disposition").fetchone(), (1,))

    def test_stale_candidate_and_missing_selector_pause_without_new_database(self):
        self.select()
        selected = json.loads(self.current.read_bytes())
        selected["sha256"] = self.parent
        self.current.write_bytes(store.encoded(selected).encode())
        for _ in range(2):
            self.assertEqual(self.request("initialize"), store.UNKNOWN)
            self.assertEqual(self.decide("close"), store.UNKNOWN)
            self.assertEqual(self.request("open"), store.UNKNOWN)
            self.assertFalse(self.db.exists())
            self.current.unlink(missing_ok=True)

    def test_unverified_source_does_not_change_existing_working_state(self):
        self.select()
        self.request("initialize")
        self.decide("close")
        committed_hash = digest(self.db)
        self.source.write_bytes(self.source.read_bytes() + b"changed")
        for action in ("open", "inspect", "initialize"):
            self.assertEqual(self.request(action), store.UNKNOWN)
        self.assertEqual(self.decide(), store.UNKNOWN)
        self.assertEqual(digest(self.db), committed_hash)
        self.assertEqual(set(p.name for p in self.folder.iterdir()), {"current.json", "checkpoint.sqlite"})

    def test_missing_working_checkpoint_does_not_recreate_completion(self):
        self.select()
        self.request("initialize")
        self.decide()
        self.db.unlink()
        self.assertEqual(self.request("open"), store.UNKNOWN)
        self.assertEqual(self.decide(), store.UNKNOWN)
        self.assertFalse(self.db.exists())

    def test_inconsistent_working_copy_and_stale_revision(self):
        self.select()
        self.request("initialize")
        with self.assertRaisesRegex(ValueError, "Invalid disposition"):
            self.request("decide", operation=self.operation, revision_sha256="0" * 64, choice="close", followup=None)
        with self.assertRaisesRegex(ValueError, "Unknown original operation"):
            self.request("query", operation="11" * 16)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE completion SET result_json='{}'")
        corrupted_hash = digest(self.db)
        self.assertEqual(self.request("open"), store.UNKNOWN)
        self.assertEqual(self.decide(), store.UNKNOWN)
        self.assertEqual(digest(self.db), corrupted_hash)

    def test_import_rejects_pending_source_and_sidecar(self):
        self.select(status="pending")
        self.assertEqual(self.request("initialize"), store.UNKNOWN)
        self.assertFalse(self.db.exists())
        self.source.unlink()
        self.select()
        self.source.with_suffix(".sqlite-journal").touch()
        self.assertEqual(self.request("initialize"), store.UNKNOWN)
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
