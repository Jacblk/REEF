"""Check principal-based re-entry and a readable rollback of the mutable working copy."""

from contextlib import closing, ExitStack
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.persistent_store as store


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PersistentStoreTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.role = self.base / "B"
        self.private = self.role / "private"
        self.db = self.private / "checkpoint.sqlite"
        self.source = self.base / "release.sqlite"
        self.op = "0a" * 16
        self.rev = "b8" * 32
        self.record = {"status": "ready", "checkpoint_sha256": "cf" * 32,
                       "task": {"status": "complete", "operation": self.op, "plan": "index",
                                "action": "count-pages", "source_sha256": "2e" * 32, "revision_sha256": self.rev},
                       "result": {"pages": 3}, "result_count": 1}
        with closing(sqlite3.connect(self.source)) as db, db:
            store.resume.initialize(db, self.record)
            db.execute("INSERT INTO disposition VALUES(?, 'rest', NULL)", (self.op,))
        self.head = {"format": "reef-private-head-v1", "principal": "B", "uid": 912,
                     "generation": 1, "sha256": sha(self.source)}

    def simulated_files(self):
        self.private.mkdir(parents=True)
        self.db.write_bytes(self.source.read_bytes())
        self.stack.enter_context(patch.object(store.os, "geteuid", return_value=912, create=True))
        self.stack.enter_context(patch.object(store.os, "getegid", return_value=912, create=True))
        self.stack.enter_context(patch.object(store, "read_head", side_effect=lambda *args: self.head.copy()))
        self.stack.enter_context(patch.object(store.resume.prior, "owned"))

    def request(self, op, **fields):
        return store.handle(self.role, {"op": op, **fields})

    def decision(self, choice):
        return {"operation": self.op, "revision_sha256": self.rev, "choice": choice, "followup": None}

    def test_open_and_exact_replay_return_one_original_release(self):
        self.simulated_files()
        original = {**self.record, "disposition": {"choice": "rest", "followup": None}}
        self.assertEqual(self.request("open"), original)
        self.assertEqual(self.request("query", operation=self.op), original)
        self.assertEqual(self.request("decide", **self.decision("rest")), original)
        with self.assertRaises(ValueError):
            self.request("decide", **self.decision("close"))
        with self.assertRaises(ValueError):
            self.request("query", operation="ac" * 16)
        self.assertEqual(self.db.read_bytes(), self.source.read_bytes())
        self.assertEqual(list(self.private.iterdir()), [self.db])

    def test_valid_alternative_release_needs_the_matching_head(self):
        self.simulated_files()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE disposition SET choice='close'")
        alternative = sha(self.db)
        self.assertNotEqual(alternative, self.head["sha256"])
        self.assertEqual(self.request("open"), store.resume.UNKNOWN)
        self.assertEqual(self.request("decide", **self.decision("close")), store.resume.UNKNOWN)
        self.assertEqual(sha(self.db), alternative)
        self.head.update(sha256=alternative, generation=2)
        self.assertEqual(self.request("open")["disposition"]["choice"], "close")

    def test_replaced_head_or_missing_database_or_live_journal_pauses(self):
        self.simulated_files()
        advanced = {**self.head, "generation": 2}
        with patch.object(store, "read_head", side_effect=[self.head, advanced]):
            self.assertEqual(self.request("open"), store.resume.UNKNOWN)
        journal = self.db.with_suffix(".sqlite-journal")
        journal.write_bytes(b"journal")
        self.assertEqual(self.request("open"), store.resume.UNKNOWN)
        journal.unlink()
        self.db.unlink()
        self.assertEqual(self.request("decide", **self.decision("rest")), store.resume.UNKNOWN)
        self.assertFalse(self.db.exists())

    @unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: -1)() == 0,
                         "requires a Unix root provisioner and a separate unprivileged account")
    def test_install_once_and_hold_across_actual_unprivileged_processes(self):
        import pwd
        account = pwd.getpwnam("nobody")
        uid, gid = account.pw_uid, account.pw_gid
        self.base.chmod(0o711)
        # Deploy only the executable and its two local module dependencies to a traversable directory.
        entry = self.base / "entry"
        entry.mkdir(mode=0o755)
        entry.chmod(0o755)
        program = entry / "persistent_store.py"
        for module in (program.name, "resume_store.py", "review_store.py"):
            target = entry / module
            target.write_bytes((HERE / module).read_bytes())
            target.chmod(0o444)
        params = (self.role, self.source, sha(self.source), uid, gid)
        self.assertTrue(store.install(*params)["created"])
        self.assertFalse(store.install(*params)["created"])
        head_digest = sha(self.role / "head.json")

        def worker(request):
            process = subprocess.run([sys.executable, "-I", "-B", str(program), "private"],
                                     input=json.dumps(request), capture_output=True, text=True, check=True,
                                     user=uid, group=gid, extra_groups=[], cwd="/", timeout=8)
            return json.loads(process.stdout)

        self.assertEqual(worker({"op": "open"})["disposition"]["choice"], "rest")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM disposition")
        stale = sha(self.db)
        for request in ({"op": "open"}, {"op": "decide", **self.decision("rest")}, {"op": "open"}):
            self.assertEqual(worker(request), store.resume.UNKNOWN)
        with self.assertRaises(ValueError):
            store.install(*params)
        self.assertEqual(sha(self.db), stale)
        self.assertEqual(sha(self.role / "head.json"), head_digest)


if __name__ == "__main__":
    unittest.main()
