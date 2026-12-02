"""Check the bounded follow-up publisher and B's normal private entry."""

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
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.followup_store as store


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.base = "ba" * 32
        self.index = "ee" * 16
        self.source = "# A\nAlpha.\n\n# B\nBeta.\n\n# C\nGamma.\n"
        source_sha = hashlib.sha256(self.source.encode()).hexdigest()
        self.view = {"history": {"task": {"operation": "ff" * 16}},
                     "activity": {"source_sha256": source_sha, "source_text": self.source, "operation": self.index,
                                  "receipt": {"entries": [{"page": n, "title": t} for n, t in enumerate("ABC", 1)]}},
                     "plan": None, "note": None}
        self.plan = {"op": "submit-plan", "operation": "11" * 16, "expected_generation": 2,
                     "expected_head_sha256": self.base, "source_sha256": source_sha, "index_operation": self.index,
                     "guest_boot": "ac177560-f9df-4a1b-a808-318c08adace2", "choice": "review", "page": 2,
                     "reason": "Review a short heading.", "window_operation": "22" * 16,
                     "delay_seconds": 120, "width_seconds": 60}

        self.note = {"op": "submit-note", "operation": "33" * 16, "expected_generation": 3,
                     "expected_head_sha256": "ef" * 32, "source_sha256": source_sha,
                     "index_operation": self.index, "guest_boot": "8f954fff-bd75-4a49-94ef-a10cdbc5fda7",
                     "plan_operation": self.plan["operation"], "window_operation": self.plan["window_operation"],
                     "page": 2, "quote": "Beta."}

    def test_rest_has_no_implicit_return(self):
        req = {**self.plan, "choice": "rest", "page": None, "window_operation": None,
               "delay_seconds": 0, "width_seconds": 0}
        saved = store.receipt_for(self.view, {2: self.base}, req)
        self.assertEqual(saved["choice"], "rest")
        self.assertIsNone(saved["window_operation"])
        self.assertEqual(saved["generation"], 3)
        with self.assertRaises(ValueError):
            store.receipt_for(self.view, {2: self.base}, {**req, "window_operation": "44" * 16})

    def test_note_requires_the_selected_page_and_another_boot(self):
        parents = {2: self.base, 3: self.note["expected_head_sha256"]}
        self.view["plan"] = store.receipt_for(self.view, parents, self.plan)
        receipt = store.receipt_for(self.view, parents, self.note)
        self.assertEqual((receipt["generation"], receipt["quote"]), (4, "Beta."))
        for change in ({"page": 1}, {"quote": "Alpha."}, {"source_sha256": "00" * 32},
                       {"expected_generation": True}, {"expected_head_sha256": self.base},
                       {"index_operation": self.plan["operation"]}, {"guest_boot": self.plan["guest_boot"]},
                       {"window_operation": ""}, {"operation": self.index}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                store.receipt_for(self.view, parents, {**self.note, **change})


@unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: -1)() == 0,
                     "requires the real Unix ownership and fresh unprivileged workers")
class InstalledFollowupTests(unittest.TestCase):
    def setUp(self):
        import pwd
        account = pwd.getpwnam("nobody")
        self.uid, self.gid = account.pw_uid, account.pw_gid
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        base.chmod(0o711)
        entry = base / "entry"
        entry.mkdir()
        for name in ("persistent_store", "resume_store", "review_store", "index_store", "followup_store"):
            dest = entry / (name + ".py")
            shutil.copyfile(HERE / dest.name, dest)
            dest.chmod(0o444)
        entry.chmod(0o711)
        self.role = base / "B"
        self.program = entry / "persistent_store.py"
        self.head = self.role / "head.json"
        historical = base / "release.sqlite"
        fern = "aa" * 16
        selected = {"checkpoint_sha256": "ab" * 32, "result": {"leaf_a": 9}, "task": {
            "operation": fern, "revision_sha256": "bb" * 32, "source_sha256": "cd" * 32,
            "plan": "prior", "action": "observe", "status": "complete"}}
        with closing(sqlite3.connect(historical)) as db, db:
            store.legacy.resume.initialize(db, selected)
            db.execute("INSERT INTO disposition VALUES(?, 'rest', NULL)", (fern,))
        parent = store.index.sha(historical.read_bytes())
        store.legacy.install(self.role, historical, parent, self.uid, self.gid)
        text = b"# One\nFirst.\n\n# Two\nSecond.\n\n# Three\nThird.\n"
        source = store.index.sha(text)
        idx = "ba" * 16
        store.index.offer(self.role, self.uid, self.gid, idx, text, source)
        self.index_request = {"op": "submit-index", "expected_generation": 1, "expected_head_sha256": parent,
                              "source_sha256": source, "operation": idx, "choice": "index",
                              "entries": [{"page": i, "title": t} for i, t in enumerate(("One", "Two", "Three"), 1)]}
        self.old_receipt = store.index.publish(self.role, self.uid, self.gid, self.index_request)
        self.base = json.loads(self.head.read_bytes())["sha256"]
        self.before = self.open({"op": "open"})
        store.enable(self.role, self.uid, self.gid, self.base)
        self.editions = self.role / "followup" / "editions"
        self.plan = {"op": "submit-plan", "operation": "15" * 16, "expected_generation": 2,
                     "expected_head_sha256": self.base, "source_sha256": source, "index_operation": idx,
                     "guest_boot": "fcf4bef1-ad4d-43f9-a35e-7d4a50e367cb", "choice": "review", "page": 2,
                     "reason": "Review page two.", "window_operation": "34" * 16,
                     "delay_seconds": 120, "width_seconds": 60}
        self.note = {"op": "submit-note", "operation": "71" * 16, "expected_generation": 3,
                     "index_operation": idx, "guest_boot": "0fb59a77-00ab-4c06-baab-9dd46f1822d0",
                     "plan_operation": self.plan["operation"], "window_operation": self.plan["window_operation"],
                     "page": 2, "quote": "Second.", "source_sha256": source}

    def open(self, req):
        proc = subprocess.run([sys.executable, "-I", "-B", str(self.program), "private"], input=json.dumps(req),
                              text=True, capture_output=True, cwd="/", user=self.uid, group=self.gid,
                              extra_groups=[], timeout=8)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def publish(self, req):
        return store.publish(self.role, self.uid, self.gid, req)

    def test_original_receipts_survive_two_distinct_publications(self):
        self.assertEqual(self.open({"op": "open"}), {**self.before, "plan": None, "note": None})
        authorized = self.open(self.plan)["request"]
        with ThreadPoolExecutor(max_workers=2) as workers:
            saved_plan, replay = workers.map(self.publish, (authorized, authorized))
        self.assertEqual(saved_plan, replay)
        self.note["expected_head_sha256"] = json.loads(self.head.read_bytes())["sha256"]
        saved_note = self.publish(self.open(self.note)["request"])
        old_head = (self.head.read_bytes(), self.head.stat().st_ino, self.head.stat().st_mtime_ns)
        for req, expected in ((self.plan, saved_plan), (self.note, saved_note), (self.index_request, self.old_receipt)):
            self.assertEqual(self.publish(self.open(req)["request"]), expected)
        self.assertEqual(old_head, (self.head.read_bytes(), self.head.stat().st_ino, self.head.stat().st_mtime_ns))
        view = self.open({"op": "open"})
        self.assertEqual(view["history"], self.before["history"])
        self.assertEqual(view["activity"], self.before["activity"])
        self.assertEqual((view["generation"], len(list(self.editions.iterdir()))), (4, 2))
        for receipt in (saved_plan, saved_note):
            self.assertEqual(self.open({"op": "query", "operation": receipt["operation"]})["receipt"], receipt)

    def test_rest_closes_the_plan_without_a_note(self):
        req = {**self.plan, "choice": "rest", "page": None, "window_operation": None, "delay_seconds": 0,
               "width_seconds": 0, "reason": "Rest now."}
        self.publish(self.open(req)["request"])
        view = self.open({"op": "open"})
        self.assertEqual((view["generation"], view["plan"]["choice"], view["note"]), (3, "rest", None))
        with self.assertRaises(ValueError):
            self.publish({**self.note, "expected_head_sha256": view["head_sha256"]})

    def test_prepared_edition_and_old_head_only_recover_on_exact_retry(self):
        old_head = self.head.read_bytes()
        receipt = self.publish(self.open(self.plan)["request"])
        self.head.unlink()
        store.index.sealed_file(self.head, old_head, self.gid)
        self.assertEqual(self.open({"op": "open"}), {"status": "unknown", "writes_paused": True})
        self.assertEqual(self.open({**self.plan, "reason": "Conflicting submission."}),
                         {"status": "unknown", "writes_paused": True})
        self.assertEqual(self.publish(self.open(self.plan)["request"]), receipt)
        self.assertEqual(len(list(self.editions.iterdir())), 1)
        next(self.editions.iterdir()).unlink()
        self.assertEqual(self.open({"op": "open"}), {"status": "unknown", "writes_paused": True})
        self.assertEqual(self.open(self.plan), {"status": "unknown", "writes_paused": True})


if __name__ == "__main__":
    unittest.main()
