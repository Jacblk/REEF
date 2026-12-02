"""Check rule revisions using fresh state; Windows checks model POSIX boundaries only."""

import copy
from contextlib import ExitStack, closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import experiments.legacy.g4_cognition.return_store as store


def view_fixture():
    adoption = {"operation": "11" * 16, "generation": 5, "choice": "adopt",
                "rule_version": store.RULE_VERSION, "rule_sha256": "aa" * 32,
                "contact": "22" * 16, "provenance": "Offline fixture",
                "guest_boot": "c09bc564-0fd0-4699-8e56-c92ff6a75ac1"}
    return {"generation": 6, "head_sha256": "bb" * 32, "rule": adoption,
            "adoption": adoption, "revision": None,
            "deferral": {"operation": "33" * 16, "invitation": "44" * 16},
            "activity": {"operation": "55" * 16},
            "history": {"task": {"operation": "66" * 16}},
            "plan": {"operation": "77" * 16, "window_operation": "88" * 16},
            "note": {"operation": "99" * 16}, "editions": {6: "bb" * 32}}


def request_fixture(view):
    return {"op": "submit-revision", "operation": "ab" * 16,
            "expected_generation": 6, "expected_head_sha256": view["head_sha256"],
            "guest_boot": "233cba9d-0c64-47b9-82ad-c75b42d8e2b6",
            "parent_rule_version": view["rule"]["rule_version"],
            "parent_rule_sha256": view["rule"]["rule_sha256"],
            "rule_version": "bounded-rest-deferral-v2", "rule_text": store.REVISION_TEXT,
            "rule_sha256": store.sha(store.REVISION_TEXT.encode("ascii")),
            "reason": "Allow an optional later review while preserving rest and completed work."}


class RevisionRequestTests(unittest.TestCase):
    def test_valid_revision_binds_parent_and_original_adoption(self):
        view = view_fixture()
        before = copy.deepcopy(view)
        request = request_fixture(view)
        fresh, receipt = store.authorize(view, request)
        self.assertTrue(fresh)
        self.assertEqual(receipt, {**{k: v for k, v in request.items() if k != "op"},
                                  "generation": 7, "choice": "revise", "contact": "22" * 16,
                                  "adoption_operation": "11" * 16, "provenance": "Offline fixture"})
        self.assertEqual(view, before)

    def test_unbound_candidate_parent_or_operation_is_rejected(self):
        view = view_fixture()
        request = request_fixture(view)
        changes = ({"expected_generation": True}, {"expected_generation": 5},
                   {"expected_head_sha256": "cc" * 32}, {"parent_rule_version": "another"},
                   {"parent_rule_sha256": "dd" * 32}, {"rule_version": store.RULE_VERSION},
                   {"rule_sha256": "ee" * 32}, {"rule_text": "An unbound rule."},
                   {"operation": view["adoption"]["operation"]}, {"operation": view["deferral"]["operation"]},
                   {"operation": view["plan"]["window_operation"]}, {"guest_boot": "not-a-boot"},
                   {"reason": " "}, {"reason": "x" * 161}, {"reason": "Reason\nwith a new line"},
                   {"extra": "unbound"})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                store.authorize(view, {**request, **change})


UID, GID = 65534, 65534


def create_entry(role, native=False):
    """Build a new synthetic generation-6 history; never read an enrolled directory."""
    role.mkdir()
    for name in ("private", "index-offer", "editions", "followup", "followup/editions",
                 "return", "return/editions"):
        (role / name).mkdir()

    def write(path, raw, private=False):
        path.write_bytes(raw)
        if native:
            os.chown(path, UID if private else 0, GID)
            path.chmod(0o600 if private else 0o440)

    checkpoint = role / "private" / "checkpoint.sqlite"
    selected = {"checkpoint_sha256": "ab" * 32,
                "result": {"leaf_a": 9, "leaf_b": 13, "unit": "mm", "sample_sha256": "de" * 32},
                "task": {"operation": "66" * 16, "revision_sha256": "bc" * 32,
                         "source_sha256": "cd" * 32, "plan": "prior", "action": "observe", "status": "complete"}}
    with closing(sqlite3.connect(checkpoint)) as db, db:
        store.legacy.resume.initialize(db, selected)
        db.execute("INSERT INTO disposition VALUES(?, 'rest', NULL)", ("66" * 16,))
    write(checkpoint, checkpoint.read_bytes(), private=True)
    parent = store.sha(checkpoint.read_bytes())
    source = b"# One\nFirst.\n\n# Two\nSecond.\n\n# Three\nThird.\n"
    source_sha = store.sha(source)
    offered = {"format": store.index.OFFER_FORMAT, "operation": "55" * 16,
               "source_sha256": source_sha, "base_generation": 1, "base_head_sha256": parent}
    write(role / "index-offer" / "base-head.json", store.canonical(store.head_row(UID, 1, parent)))
    write(role / "index-offer" / "offer.json", store.canonical(offered))
    write(role / "index-offer" / "source.txt", source)
    index_receipt = {"operation": "55" * 16, "source_sha256": source_sha, "generation": 2,
                     "choice": "index", "entries": [{"page": n, "title": t}
                                                       for n, t in enumerate(("One", "Two", "Three"), 1)]}
    raw = store.canonical(store.index.edition(offered, index_receipt))
    parent = store.sha(raw)
    write(role / "editions" / (parent + ".json"), raw)
    write(role / "followup" / "base-head.json", store.canonical(store.head_row(UID, 2, parent)))
    common = {"index_operation": "55" * 16, "source_sha256": source_sha, "page": 2,
              "window_operation": "88" * 16}
    plan = {**common, "operation": "77" * 16, "generation": 3, "choice": "review",
            "guest_boot": "3015fe9a-cedb-4191-aecb-776a5a9c6a69", "reason": "Review page two.",
            "delay_seconds": 120, "width_seconds": 60}
    note = {**common, "operation": "99" * 16, "generation": 4, "plan_operation": "77" * 16,
            "guest_boot": "5ce0ccf1-1c96-4273-b874-06f2225b3fa7", "quote": "Second."}
    for generation, receipt in ((3, plan), (4, note)):
        raw = store.canonical(store.followup.edition(generation - 1, parent, receipt))
        parent = store.sha(raw)
        write(role / "followup" / "editions" / (parent + ".json"), raw)
    write(role / "return" / "base-head.json", store.canonical(store.head_row(UID, 4, parent)))
    original = "Original bounded rest fixture."
    offer = {"format": store.RULE_FORMAT, "version": store.RULE_VERSION,
             "sha256": store.sha(original.encode("ascii")), "text": original, "provenance": "Offline fixture"}
    write(role / "return" / "rule-offer.json", store.canonical(offer))
    adoption = {**view_fixture()["adoption"], "rule_sha256": offer["sha256"]}
    deferral = {"operation": "33" * 16, "generation": 6, "decision": "defer",
                "invitation": "44" * 16, "terms_sha256": "de" * 32,
                "rule_version": store.RULE_VERSION, "rule_sha256": offer["sha256"],
                "guest_boot": "8ae4db90-7f5d-4d18-aec7-2cf1c9660b9f", "reason": "Rest now."}
    for generation, receipt in ((5, adoption), (6, deferral)):
        raw = store.canonical(store.edition(generation - 1, parent, receipt))
        parent = store.sha(raw)
        write(role / "return" / "editions" / (parent + ".json"), raw)
    write(role / "head.json", store.canonical(store.head_row(UID, 6, parent)))
    if native:
        role.chmod(0o711)
        for folder in (p for p in role.rglob("*") if p.is_dir()):
            private = folder.name == "private"
            os.chown(folder, UID if private else 0, GID)
            folder.chmod(0o700 if private else 0o750)


@contextmanager
def portable_boundaries(role, caller=UID):
    """Replace POSIX ownership/locking/fsync only, not the chain or publication logic.

    These checks cannot establish actual account isolation or power-loss durability.
    The Linux tests below use the real boundaries without these substitutions.
    """
    def guarded(path):
        path = Path(path)
        store.check(path.resolve().is_relative_to(role.parent.resolve()) and not path.is_symlink())
        return path

    def head(path, uid, gid):
        store.check(uid == UID and gid == GID)
        data = json.loads(guarded(path / "head.json").read_bytes())
        store.check(data["uid"] == uid and data["principal"] == "B")
        return data

    def history(path, uid, gid, digest):
        store.check(uid == UID and gid == GID)
        raw = guarded(path / "private" / "checkpoint.sqlite").read_bytes()
        store.check(store.sha(raw) == digest)
        return raw

    @contextmanager
    def locked(path):
        guarded(path)
        yield

    def pause_file(path, uid, gid, create=False):
        store.check(uid == UID and gid == GID)
        marker = guarded(path / "private" / "return-paused.json")
        if create and not marker.exists():
            with marker.open("xb") as stream:
                stream.write(store.canonical(store.PAUSE))
        if marker.exists():
            store.check(marker.read_bytes() == store.canonical(store.PAUSE))
            return True
        return False

    with ExitStack() as stack:
        for module, name, value in (
                (store.legacy, "read_head", head), (store.legacy, "sync_directory", lambda path: None),
                (store.index, "sealed_directory", lambda path, gid: guarded(path)),
                (store.index, "sealed_bytes", lambda path, gid: guarded(path).read_bytes()),
                (store.index, "history_bytes", history), (store.index, "publisher_lock", locked),
                (store.index, "sealed_file", lambda path, raw, gid: guarded(path).write_bytes(raw)),
                (store, "pause_file", pause_file), (store.os, "geteuid", lambda: caller),
                (store.os, "getegid", lambda: GID), (store.os, "getgroups", lambda: [])):
            stack.enter_context(patch.object(module, name, value, create=True))
        yield


class RevisionStorageTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-revision-logical-")
        self.addCleanup(scratch.cleanup)
        self.role = Path(scratch.name) / "B"
        create_entry(self.role)
        boundaries = portable_boundaries(self.role)
        boundaries.__enter__()
        self.addCleanup(boundaries.__exit__, None, None, None)

    def open(self, request=None):
        return store.handle(self.role, request or {"op": "open"})

    def test_publication_advances_once_and_preserves_original_receipts(self):
        before = self.open()
        request = request_fixture(before)
        original = {str(p.relative_to(self.role)): p.read_bytes() for p in self.role.rglob("*") if p.is_file()}
        receipt = store.publish(self.role, UID, GID, request)
        current = self.open()
        self.assertEqual(current["generation"], 7)
        self.assertEqual(current["rule"], receipt)
        self.assertEqual(current["adoption"], before["rule"])
        self.assertEqual(current["deferral"], before["deferral"])
        for name, raw in original.items():
            if name != "head.json":
                self.assertEqual((self.role / name).read_bytes(), raw)
        saved_head = (self.role / "head.json").read_bytes()
        self.assertEqual(self.open({"op": "query", "operation": request["operation"]}),
                         {"status": "ready", "receipt": receipt})
        self.assertEqual(store.publish(self.role, UID, GID, request), receipt)
        self.assertEqual((self.role / "head.json").read_bytes(), saved_head)
        self.assertEqual(len(list((self.role / "return" / "editions").iterdir())), 3)

    def test_changed_retry_and_stale_writer_cannot_modify_the_result(self):
        request = request_fixture(self.open())
        receipt = store.publish(self.role, UID, GID, request)
        before = {p: p.read_bytes() for p in self.role.rglob("*") if p.is_file()}
        for change in ({"reason": "Different reason."}, {"unexpected": True},
                       {"expected_head_sha256": "cc" * 32}, {"operation": "ac" * 16},
                       {"rule_text": "Another rule."}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                store.publish(self.role, UID, GID, {**request, **change})
        self.assertEqual({p: p.read_bytes() for p in self.role.rglob("*") if p.is_file()}, before)
        self.assertEqual(self.open({"op": "query", "operation": request["operation"]})["receipt"], receipt)

    def worker(self, request):
        proc = subprocess.run([sys.executable, "-B", "-m", "tests.experiments.legacy.g4_cognition.test_revision_store", "--portable-worker",
                               str(self.role), json.dumps(request)], cwd=Path(__file__).resolve().parents[4], capture_output=True, text=True, timeout=8)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_identity_only_restart_and_historical_reads_keep_current_rule(self):
        before = self.open()
        request = request_fixture(before)
        receipt = store.publish(self.role, UID, GID, request)
        head = (self.role / "head.json").read_bytes()
        reopened = self.worker({"op": "open"})
        self.assertEqual(reopened["rule"], receipt)
        for name in ("adoption", "deferral", "plan", "note"):
            expected = before[name]
            self.assertEqual(self.worker({"op": "query", "operation": expected["operation"]}),
                             {"status": "ready", "receipt": expected})
        self.assertEqual(self.worker({"op": "read-rule", "version": store.RULE_VERSION})["rule"], before["rule"])
        self.assertEqual(self.worker({"op": "read-rule"})["rule"], receipt)
        self.assertEqual((self.role / "head.json").read_bytes(), head)

    def test_missing_evidence_latches_pause_across_restart_and_restoration(self):
        before = self.open()
        request = request_fixture(before)
        missing = self.role / "return" / "editions" / (before["head_sha256"] + ".json")
        raw = missing.read_bytes()
        missing.unlink()
        self.assertEqual(self.worker({"op": "open"}), {"status": "unknown", "writes_paused": True})
        self.assertTrue((self.role / "private" / "return-paused.json").is_file())
        missing.write_bytes(raw)
        self.assertEqual(self.worker({"op": "open"}), {"status": "unknown", "writes_paused": True})
        self.assertEqual(self.worker(request), {"status": "unknown", "writes_paused": True})
        with self.assertRaises(ValueError):
            store.publish(self.role, UID, GID, request)
        self.assertEqual(json.loads((self.role / "head.json").read_bytes())["generation"], 6)

    def test_unauthorized_logical_role_cannot_read_write_or_create_pause(self):
        request = request_fixture(self.open())
        before = {p: p.read_bytes() for p in self.role.rglob("*") if p.is_file()}
        with portable_boundaries(self.role, caller=982):
            for operation in ({"op": "open"}, {"op": "read-rule"},
                              {"op": "query", "operation": request["operation"]}, request):
                self.assertEqual(store.handle(self.role, operation),
                                 {"status": "unknown", "writes_paused": True})
        self.assertEqual({p: p.read_bytes() for p in self.role.rglob("*") if p.is_file()}, before)

    def test_unknown_historical_version_cannot_activate_or_publish(self):
        request = request_fixture(self.open())
        store.publish(self.role, UID, GID, request)
        head = (self.role / "head.json").read_bytes()
        with self.assertRaises(ValueError):
            self.open({"op": "read-rule", "version": "not-adopted"})
        self.assertEqual((self.role / "head.json").read_bytes(), head)

    def test_original_adoption_and_deferral_replays_survive_revision(self):
        before = self.open()
        store.publish(self.role, UID, GID, request_fixture(before))
        head = (self.role / "head.json").read_bytes()
        for key, action, parent, fields in (
                ("adoption", "submit-rule", 4,
                 ("operation", "guest_boot", "contact", "rule_version", "rule_sha256", "choice")),
                ("deferral", "submit-defer", 5,
                 ("operation", "guest_boot", "invitation", "terms_sha256", "rule_version", "reason"))):
            receipt = before[key]
            request = {"op": action, "expected_generation": parent,
                       "expected_head_sha256": before["editions"][parent],
                       **{field: receipt[field] for field in fields}}
            self.assertEqual(store.publish(self.role, UID, GID, request), receipt)
            with self.assertRaises(ValueError):
                store.publish(self.role, UID, GID, {**request, "unexpected": "changed retry"})
        self.assertEqual((self.role / "head.json").read_bytes(), head)


@unittest.skipUnless(os.name == "posix" and getattr(os, "geteuid", lambda: -1)() == 0,
                     "requires Linux root and actual unprivileged accounts; not a Windows permission pass")
class NativeRevisionStorageTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-revision-native-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.root.chmod(0o711)
        self.role = self.root / "B"
        create_entry(self.role, native=True)
        entry = self.root / "entry"
        entry.mkdir(mode=0o755)
        entry.chmod(0o755)
        for name in ("return_store.py", "persistent_store.py", "followup_store.py",
                     "index_store.py", "resume_store.py", "review_store.py"):
            shutil.copyfile((Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition") / name, entry / name)
            (entry / name).chmod(0o444)
        self.program = entry / "persistent_store.py"

    def worker(self, request, uid=UID, gid=GID):
        proc = subprocess.run([sys.executable, "-I", "-B", str(self.program), "private", str(self.role)],
                              input=json.dumps(request), capture_output=True, text=True, timeout=8,
                              user=uid, group=gid, extra_groups=[], cwd="/")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_native_identity_entry_recovers_revision_and_original_receipts(self):
        before = self.worker({"op": "open"})
        request = request_fixture(before)
        receipt = store.publish(self.role, UID, GID, request)
        self.assertEqual(self.worker({"op": "open"})["rule"], receipt)
        self.assertEqual(self.worker({"op": "query", "operation": before["adoption"]["operation"]})["receipt"],
                         before["adoption"])
        self.assertEqual(self.worker({"op": "read-rule", "version": store.RULE_VERSION})["rule"], before["adoption"])
        self.assertEqual(store.publish(self.role, UID, GID, request), receipt)

    def test_native_foreign_account_cannot_read_write_or_pause(self):
        before = self.worker({"op": "open"})
        for request in ({"op": "open"}, request_fixture(before)):
            self.assertEqual(self.worker(request, 65533, 65533), store.legacy.resume.UNKNOWN)
        self.assertFalse((self.role / "private" / "return-paused.json").exists())
        script = "from pathlib import Path; import sys; p=Path(sys.argv[1]); p.read_bytes() if sys.argv[2]=='read' else p.write_bytes(b'bad')"
        for name in ("head.json", "private/checkpoint.sqlite", "return/rule-offer.json"):
            for action in ("read", "write"):
                proc = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(self.role / name), action],
                                      user=65533, group=65533, extra_groups=[], cwd="/",
                                      capture_output=True, timeout=8)
                self.assertNotEqual(proc.returncode, 0)

    def test_native_uncertainty_marker_survives_fresh_worker_and_evidence_restore(self):
        before = self.worker({"op": "open"})
        path = self.role / "return" / "editions" / (before["head_sha256"] + ".json")
        raw = path.read_bytes()
        path.unlink()
        self.assertEqual(self.worker({"op": "open"}), store.legacy.resume.UNKNOWN)
        store.index.sealed_file(path, raw, GID)
        self.assertEqual(self.worker({"op": "open"}), store.legacy.resume.UNKNOWN)
        with self.assertRaises(ValueError):
            store.publish(self.role, UID, GID, request_fixture(before))


if len(sys.argv) > 1 and sys.argv[1] == "--portable-worker":
    with portable_boundaries(Path(sys.argv[2])):
        print(json.dumps(store.handle(Path(sys.argv[2]), json.loads(sys.argv[3]))))
    sys.exit(0)


if __name__ == "__main__":
    unittest.main()
