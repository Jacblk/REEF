"""Exercise the bounded page-index receipt and the installed identity-only entry."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.index_store as store


class BoundedSource:
    def setUp(self):
        self.source = b"# First Note\nA clock strikes.\n\n# Maps\nPaper folds.\n\n# Glass\nRain falls.\n"
        self.original = "15" * 16
        self.base_sha = "b3" * 32
        self.source_sha = hashlib.sha256(self.source).hexdigest()
        self.offer = {"format": "reef-private-index-offer-v1", "operation": self.original,
                      "base_generation": 1, "base_head_sha256": self.base_sha, "source_sha256": self.source_sha}
        self.entries = [{"page": 1, "title": "First Note"}, {"page": 2, "title": "Maps"},
                        {"page": 3, "title": "Glass"}]
        self.request = {"op": "submit-index", "operation": self.original, "expected_generation": 1,
                        "expected_head_sha256": self.base_sha, "source_sha256": self.source_sha,
                        "choice": "index", "entries": self.entries}


class ReceiptTests(BoundedSource, unittest.TestCase):
    def test_receipt_preserves_submitted_result_and_bound_source(self):
        self.assertEqual(store.receipt_for(self.offer, self.request),
                         {"operation": self.original, "source_sha256": self.source_sha,
                          "generation": 2, "choice": "index", "entries": self.entries})

    def test_defer_and_mismatched_bindings(self):
        deferred = {**self.request, "choice": "defer", "entries": []}
        self.assertEqual(store.receipt_for(self.offer, deferred)["choice"], "defer")
        for change in ({"expected_generation": True}, {"expected_generation": 2}, {"entries": []},
                       {"choice": "defer"}, {"operation": "a1" * 16}, {"source_sha256": "a1" * 32},
                       {"expected_head_sha256": "bb" * 32}, {"destination": "arbitrary"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                store.receipt_for(self.offer, {**self.request, **change})


@unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: -1)() == 0,
                     "requires Unix file ownership and a distinct unprivileged reader")
class InstalledEntryTests(BoundedSource, unittest.TestCase):
    def setUp(self):
        super().setUp()
        import pwd
        account = pwd.getpwnam("nobody")
        self.uid, self.gid = account.pw_uid, account.pw_gid
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.registry = Path(temp.name).resolve()
        self.registry.chmod(0o711)
        self.role = self.registry / "B"
        entry = self.registry / "entry"
        entry.mkdir()
        self.program = entry / "persistent_store.py"
        for name in ("persistent_store.py", "index_store.py", "resume_store.py", "review_store.py"):
            target = entry / name
            shutil.copyfile(HERE / name, target)
            target.chmod(0o444)
        entry.chmod(0o711)
        old = self.registry / "prior.sqlite"
        operation = "e0" * 16
        selected = {"checkpoint_sha256": "ab" * 32, "result": {"count": 9}, "task": {
            "operation": operation, "revision_sha256": "cb" * 32, "source_sha256": "aa" * 32,
            "plan": "prior", "action": "observe", "status": "complete"}}
        with closing(sqlite3.connect(old)) as db, db:
            store.legacy.resume.initialize(db, selected)
            db.execute("INSERT INTO disposition VALUES(?, 'rest', NULL)", (operation,))
        before = old.read_bytes()
        self.base_sha = hashlib.sha256(before).hexdigest()
        self.request["expected_head_sha256"] = self.base_sha
        store.legacy.install(self.role, old, self.base_sha, self.uid, self.gid)
        self.old = self.role / "private" / "checkpoint.sqlite"
        self.head = self.role / "head.json"
        self.legacy_head = self.head.read_bytes()
        store.offer(self.role, self.uid, self.gid, self.original, self.source, self.source_sha)

    def session(self, request):
        proc = subprocess.run([sys.executable, "-I", "-B", str(self.program), "private"],
                              input=json.dumps(request), text=True, capture_output=True,
                              user=self.uid, group=self.gid, extra_groups=[], cwd="/", timeout=8)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def publish(self, req):
        return store.publish(self.role, self.uid, self.gid, req)

    def test_concurrent_replay_and_new_identity_only_session(self):
        before = self.session({"op": "open"})
        self.assertEqual(before["activity"]["status"], "pending")
        self.assertEqual(before["history"]["disposition"]["choice"], "rest")
        self.assertEqual(before["activity"]["source_text"], self.source.decode("ascii"))
        request = self.session(self.request)["request"]
        with ThreadPoolExecutor(max_workers=2) as executor:
            first, replay = executor.map(self.publish, (request, request))
        self.assertEqual(first, replay)
        raw = self.head.read_bytes()
        inode = self.head.stat().st_ino
        current = self.session({"op": "open"})
        self.assertEqual(current["history"], before["history"])
        self.assertEqual(current["generation"], 2)
        self.assertEqual(current["activity"]["receipt"], first)
        self.assertEqual(first["entries"], self.entries)
        self.assertEqual(self.session({"op": "query", "operation": self.original}), current)
        self.assertEqual(self.publish(self.session(self.request)["request"]), first)
        self.assertEqual(self.head.read_bytes(), raw)
        self.assertEqual(self.head.stat().st_ino, inode)
        self.assertEqual((self.role / "index-offer" / "base-head.json").read_bytes(), self.legacy_head)
        self.assertEqual(hashlib.sha256(self.old.read_bytes()).hexdigest(), self.base_sha)
        self.assertEqual(len(list((self.role / "editions").iterdir())), 1)
        with self.assertRaises(ValueError):
            self.publish({**self.request, "choice": "defer", "entries": []})

    def test_deferral_is_retained_without_an_index(self):
        req = {**self.request, "choice": "defer", "entries": []}
        self.publish(self.session(req)["request"])
        saved = self.session({"op": "open"})
        self.assertEqual(saved["activity"]["status"], "deferred")
        self.assertEqual(saved["activity"]["receipt"]["entries"], [])

    def test_missing_history_or_mismatched_head_holds_writes(self):
        self.publish(self.request)
        edition = next((self.role / "editions").iterdir())
        raw = edition.read_bytes()
        edition.unlink()
        for req in ({"op": "open"}, self.request):
            self.assertEqual(self.session(req), {"status": "unknown", "writes_paused": True})
        self.assertEqual(self.head.read_bytes(), store.canonical(json.loads(self.head.read_bytes())))
        store.sealed_file(edition, raw, self.gid)
        self.old.unlink()
        self.assertEqual(self.session(self.request), {"status": "unknown", "writes_paused": True})

if __name__ == "__main__":
    unittest.main()
