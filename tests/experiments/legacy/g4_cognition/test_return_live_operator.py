"""Offline controls for clone-only preparation and exact cleanup authority."""

import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import experiments.legacy.g4_cognition.return_live_operator as operator


RUN = "1" * 32
UNIT = "reef-g4f-" + RUN + "-bootstrap-b.service"


class StopAuthorityTests(unittest.TestCase):
    def test_only_the_exact_run_names_are_in_scope(self):
        self.assertTrue(operator.scoped_unit(UNIT, RUN))
        self.assertTrue(operator.scoped_unit("reef-g4r-" + RUN + "-" + "2" * 32 + "-b.service", RUN))
        for name in ("reef-g4f-" + "3" * 32 + "-bootstrap-b.service", "ssh.service", UNIT + "extra",
                     "reef-g4r-" + RUN + "-anything-b.service"):
            self.assertFalse(operator.scoped_unit(name, RUN))

    def test_missing_original_evidence_grants_no_stop_authority(self):
        with tempfile.TemporaryDirectory() as value:
            self.assertEqual(operator.original_invocations(Path(value), RUN), {})

    def test_recorded_launch_and_release_must_agree(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            folder = root / "wrapper-run" / "live" / "boot-1"
            folder.mkdir(parents=True)
            invocation = "a" * 32
            (folder / "events.jsonl").write_text(json.dumps({"event": "requested_normal_b_unit", "unit": UNIT}) +
                "\n" + json.dumps({"event": "registered_b", "unit": UNIT,
                "status": {"InvocationID": invocation}}) + "\n")
            post = folder / "post-release.json"
            post.write_text(json.dumps({"unit": UNIT, "invocation": invocation}))
            self.assertEqual(operator.original_invocations(root, RUN), {UNIT: invocation})
            post.write_text(json.dumps({"unit": UNIT, "invocation": "b" * 32}))
            with self.assertRaisesRegex(RuntimeError, "Conflicting"):
                operator.original_invocations(root, RUN)

    def test_foreign_run_evidence_cannot_authorize_cleanup(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            folder = root / "wrapper-run" / "live" / "boot-1"
            folder.mkdir(parents=True)
            (folder / "post-release.json").write_text(json.dumps({"unit": "ssh.service", "invocation": "a" * 32}))
            with self.assertRaisesRegex(RuntimeError, "Malformed"):
                operator.original_invocations(root, RUN)


class ProcessGroupTests(unittest.TestCase):
    def test_exited_leader_does_not_hide_its_remaining_worker(self):
        child = SimpleNamespace(pid=12345, poll=lambda: 0)
        worker = {"pid": 12346, "state": "S", "start_ticks": "10"}
        with tempfile.TemporaryDirectory() as value, \
             patch.object(operator, "group_members", side_effect=[[worker], []]), \
             patch.object(operator.signal, "SIGKILL", 9, create=True), \
             patch.object(operator.os, "killpg", create=True) as kill:
            evidence = Path(value) / "cleanup.json"
            result = operator.drain_owned_group(child, evidence)
            kill.assert_called_once_with(child.pid, operator.signal.SIGTERM)
            self.assertEqual(result["before"], [worker])
            self.assertEqual(result["after"], [])
            self.assertEqual(json.loads(evidence.read_text())["verdict"], "pass")

    def test_already_empty_group_needs_no_signal(self):
        child = SimpleNamespace(pid=12345, poll=lambda: 0)
        with tempfile.TemporaryDirectory() as value, \
             patch.object(operator, "group_members", return_value=[]), \
             patch.object(operator.signal, "SIGKILL", 9, create=True), \
             patch.object(operator.os, "killpg", create=True) as kill:
            result = operator.drain_owned_group(child, Path(value) / "cleanup.json")
            kill.assert_not_called()
            self.assertEqual(result["signals"], [])


@unittest.skipUnless(os.name == "posix", "Clone ownership checks require Linux")
class CloneTests(unittest.TestCase):
    def test_clone_preserves_bytes_and_owners_without_sharing_inodes(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            original = root / "original"
            original.mkdir()
            (original / "private").mkdir(mode=0o700)
            (original / "private" / "state").write_bytes(b"retained synthetic bytes")
            before = operator.tree(original)
            result = operator.copy_tree(original, root / "clone")
            self.assertEqual(operator.tree(original), before)
            self.assertEqual(result["original"], before)
            for name, record in before.items():
                copy = result["clone"][name]
                self.assertNotEqual((record["device"], record["inode"]), (copy["device"], copy["inode"]))
                self.assertEqual(record.get("sha256"), copy.get("sha256"))

    def test_reset_changes_only_the_new_clone_head_and_return_subtree(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            clone = root / "clone-B"
            clone.mkdir()
            (clone / "return").mkdir()
            head = {"format": "reef-private-head-v1", "generation": 4, "principal": "B",
                    "sha256": operator.HEAD4, "uid": 981}
            raw = (json.dumps(head, sort_keys=True, separators=(",", ":")) + "\n").encode()
            (clone / "return" / "base-head.json").write_bytes(raw)
            (clone / "head.json").write_bytes(b"old synthetic head")
            (clone / "retained").write_bytes(b"unchanged history")
            before = operator.tree(clone)["retained"]
            operator.reset_clone(clone, root)
            self.assertEqual((clone / "head.json").read_bytes(), raw)
            self.assertFalse((clone / "return").exists())
            self.assertEqual(operator.tree(clone)["retained"], before)

    def test_reset_refuses_an_unbound_parent_before_writing(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            clone = root / "clone-B"
            clone.mkdir()
            (clone / "retained").write_bytes(b"unchanged")
            before = operator.tree(clone)
            with self.assertRaisesRegex(RuntimeError, "outside the fresh clone"):
                operator.reset_clone(clone, root / "another")
            self.assertEqual(operator.tree(clone), before)


class SourceTests(unittest.TestCase):
    def test_archive_and_extracted_tree_must_have_exact_members_and_hashes(self):
        with tempfile.TemporaryDirectory() as value:
            root = Path(value)
            archive = root / "source.tar.gz"
            raw = b"synthetic frozen source\n"
            with tarfile.open(archive, "w:gz") as package:
                entry = tarfile.TarInfo("prototypes/file.py")
                entry.size = len(raw)
                package.addfile(entry, io.BytesIO(raw))
            expected = {"prototypes/file.py": {"bytes": len(raw),
                        "sha256": operator.hashlib.sha256(raw).hexdigest()}}
            with patch.object(operator, "frozen_files", return_value=expected):
                self.assertEqual(operator.source_check(root, archive, operator.sha(archive)), expected)
            with patch.object(operator, "frozen_files", return_value={}):
                with self.assertRaisesRegex(RuntimeError, "membership or bytes"):
                    operator.source_check(root, archive, operator.sha(archive))
            with self.assertRaisesRegex(RuntimeError, "archive digest"):
                operator.source_check(root, archive, "0" * 64)


if __name__ == "__main__":
    unittest.main()
