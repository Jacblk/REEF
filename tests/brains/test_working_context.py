import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from reef.brains._impl.working_context import WorkingContextStore


class TestWorkingContextStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve() / "session"
        self.store = WorkingContextStore(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_save_creates_private_permissions_and_last_good(self) -> None:
        items = [{"type": "message", "role": "user", "content": "hello"}]
        self.store.save(items, mark_good=True)
        self.assertTrue(self.store.transcript_path.is_file())
        self.assertTrue(self.store.last_good_path.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.root.lstat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.store.state_dir.lstat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.store.transcript_path.lstat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.store.last_good_path.lstat().st_mode), 0o600)

    def test_adopt_edit_preserves_in_turn_tail_and_guards_last_good(self) -> None:
        initial = [
            {"role": "user", "content": "step 1"},
            {"role": "assistant", "content": "verbose output"},
        ]
        self.store.save(initial, mark_good=True)

        # Simulate mid-turn edit on disk while an extra tool output is already in memory.
        edited = [{"role": "user", "content": "step 1 (short)"}]
        self.store.transcript_path.write_text(json.dumps({"items": edited}), encoding="utf-8")
        in_memory = [*initial, {"role": "tool", "content": "fresh result"}]

        adoption = self.store.adopt_if_edited(in_memory)
        self.assertTrue(adoption.adopted)
        self.assertIsNone(adoption.error)
        self.assertEqual(adoption.tail_count, 1)
        self.assertEqual(adoption.items, [*edited, {"role": "tool", "content": "fresh result"}])
        self.assertTrue(self.store.edit_pending)
        self.assertEqual(self.store.edit_count, 1)

        # Saving while edit_pending is True must NOT overwrite transcript.last_good.json.
        self.store.save(adoption.items, mark_good=True)
        last_good = json.loads(self.store.last_good_path.read_text(encoding="utf-8"))["items"]
        self.assertEqual(last_good, initial)

        # Rollback restores the last provider-accepted snapshot.
        restored = self.store.rollback()
        self.assertEqual(restored, initial)
        self.assertFalse(self.store.edit_pending)
        on_disk = json.loads(self.store.transcript_path.read_text(encoding="utf-8"))["items"]
        self.assertEqual(on_disk, initial)

    def test_confirm_good_promotes_edited_transcript(self) -> None:
        self.store.save([{"role": "user", "content": "v1"}], mark_good=True)
        self.store.transcript_path.write_text(json.dumps([{"role": "user", "content": "v2"}]), encoding="utf-8")
        adoption = self.store.adopt_if_edited([{"role": "user", "content": "v1"}])
        self.assertTrue(adoption.adopted)

        self.store.confirm_good(adoption.items)
        self.assertFalse(self.store.edit_pending)
        self.assertEqual(self.store.rollback(), [{"role": "user", "content": "v2"}])

    def test_invalid_duplicate_nan_oversized_and_symlink_edits_rejected(self) -> None:
        initial = [{"role": "user", "content": "good"}]
        self.store.save(initial, mark_good=True)

        for bad_text in (
            "{not valid json",
            '{"items":[{"a":1,"a":2}]}',
            '{"items":[{"x":NaN}]}',
            '{"items":["not a dict"]}',
        ):
            self.store.transcript_path.write_text(bad_text, encoding="utf-8")
            adoption = self.store.adopt_if_edited(initial)
            self.assertFalse(adoption.adopted)
            self.assertIsNotNone(adoption.error)
            self.assertEqual(adoption.items, initial)
            self.assertFalse(self.store.edit_pending)

        # Oversized file refused.
        small_store = WorkingContextStore(Path(self._tmp.name).resolve() / "small", max_bytes=128)
        small_store.save([{"a": 1}], mark_good=True)
        small_store.transcript_path.write_text('{"items":[{"pad":"' + ("x" * 200) + '"}]}', encoding="utf-8")
        oversized = small_store.adopt_if_edited([{"a": 1}])
        self.assertFalse(oversized.adopted)
        self.assertIn("max_bytes", oversized.error or "")

        # Symlink replacement refused.
        external = Path(self._tmp.name).resolve() / "external.json"
        external.write_text('{"items":[{"role":"user","content":"hijack"}]}', encoding="utf-8")
        self.store.transcript_path.unlink()
        self.store.transcript_path.symlink_to(external)
        symlink_res = self.store.adopt_if_edited(initial)
        self.assertFalse(symlink_res.adopted)
        self.assertIn("Symlink", symlink_res.error or "")

    def test_symlink_root_directory_rejected(self) -> None:
        real_dir = Path(self._tmp.name).resolve() / "real"
        real_dir.mkdir()
        link_dir = Path(self._tmp.name).resolve() / "link"
        link_dir.symlink_to(real_dir)
        with self.assertRaises(PermissionError):
            WorkingContextStore(link_dir)


if __name__ == "__main__":
    unittest.main()
