import os
from pathlib import Path
import stat
import tempfile
import unittest

from reef.brains import opt_in_member_stores
from reef.brains._impl.calltrace import Reader, Trace, mark_cache_points, trace_dir


class TestCallTrace(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_trace_dir_stays_outside_working_session(self) -> None:
        sessions_path = self.base / "sessions" / "s01"
        self.assertEqual(trace_dir(sessions_path), self.base / "trace" / "s01")
        other = self.base / "run1"
        self.assertEqual(trace_dir(other), self.base / ".run1.trace")

    def test_opt_in_member_stores_follow_defaults_and_create_nothing(self) -> None:
        member_id = "ab" * 16
        session = self.base / "sessions" / member_id
        stores = opt_in_member_stores(self.base, member_id)
        self.assertEqual(stores["call_trace"], trace_dir(session))
        self.assertEqual(stores["workspace_snapshots"], (
            session / "snapshots.git", session / "snapshots.json"))
        self.assertFalse(session.exists())
        self.assertFalse(stores["call_trace"].exists())
        self.assertFalse((session / "snapshots.git").exists())
        self.assertFalse((session / "snapshots.json").exists())

    def test_trace_writer_lands_in_the_opt_in_member_directory(self) -> None:
        member_id = "cd" * 16
        directory = opt_in_member_stores(self.base, member_id)["call_trace"]
        directory.parent.mkdir(mode=0o700)
        trace = Trace(directory)
        trace.request({"model": "m1", "input": [{"role": "user", "content": "a"}]}, "input", turn=1)
        self.assertTrue((directory / "requests.jsonl").is_file())
        self.assertTrue((directory / "blobs.jsonl").is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(directory.lstat().st_mode) & 0o077, 0)

    def test_incremental_requests_cache_points_responses_edits_and_resume(self) -> None:
        tdir = self.base / "trace_s1"
        trace = Trace(tdir)

        msg1 = {"role": "user", "content": [{"type": "text", "text": "hello"}]}
        msg2 = {"role": "assistant", "content": [{"type": "text", "text": "hi"}]}
        msg3 = {"role": "user", "content": [{"type": "text", "text": "next"}]}

        n1 = trace.request({"model": "m1", "messages": [msg1]}, "messages", turn=1)
        trace.response(n1, ok=True, output=[msg2], usage={"in": 10, "out": 5})
        trace.note(n1, "summary", text="checked")

        n2 = trace.request({"model": "m1", "messages": [msg1, msg2, msg3]}, "messages", turn=2, cache_points=[1])
        self.assertEqual((n1, n2), (1, 2))
        trace.edit(turn=2, when="mid-turn", old=[msg1, msg2], new=[msg1])

        # Re-open Trace on the same directory to verify resume continuity & deduplication.
        blob_lines_before = len((tdir / "blobs.jsonl").read_text(encoding="utf-8").splitlines())
        resumed = Trace(tdir)
        n3 = resumed.request({"model": "m1", "messages": [msg1, msg3]}, "messages", turn=3)
        self.assertEqual(n3, 3)
        blob_lines_after = len((tdir / "blobs.jsonl").read_text(encoding="utf-8").splitlines())
        self.assertEqual(blob_lines_before, blob_lines_after)

        reader = Reader(tdir)
        self.assertTrue(reader.check(1))
        self.assertTrue(reader.check(2))
        self.assertTrue(reader.check(3))
        self.assertEqual(reader.body(1), {"model": "m1", "messages": [msg1]})
        self.assertEqual(
            reader.body(2),
            {"model": "m1", "messages": mark_cache_points([msg1, msg2, msg3], [1])},
        )
        # Original msg2 in memory was not mutated by mark_cache_points.
        self.assertNotIn("cache_control", msg2["content"][-1])
        self.assertEqual(reader.output(1), [msg2])
        self.assertEqual(len(reader.edits), 1)
        self.assertEqual(len(reader.edits[0]["removed"]), 1)
        self.assertEqual(reader.edits[0]["added"], [])
        self.assertEqual(len(reader.notes), 1)

        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(tdir.lstat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((tdir / "blobs.jsonl").lstat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((tdir / "requests.jsonl").lstat().st_mode), 0o600)

    def test_truncated_trailing_line_tolerated_but_duplicate_key_rejected(self) -> None:
        tdir = self.base / "trace_crash"
        trace = Trace(tdir)
        trace.request({"model": "m1", "input": [{"role": "user", "content": "a"}]}, "input", turn=1)
        with open(tdir / "requests.jsonl", "a", encoding="utf-8") as f:
            f.write('{"n":2,"kind":"request","trun')

        reader = Reader(tdir)
        self.assertEqual(list(reader.requests), [1])
        self.assertTrue(reader.check(1))

        # Corrupt non-trailing line with duplicate JSON key must raise ValueError.
        with open(tdir / "requests.jsonl", "a", encoding="utf-8") as f:
            f.write('\n{"kind":"note","a":1,"a":2}\n')
        with self.assertRaises(ValueError):
            Reader(tdir)

    def test_symlink_and_world_readable_trace_files_rejected(self) -> None:
        tdir = self.base / "trace_sec"
        trace = Trace(tdir)
        trace.request({"model": "m1", "input": []}, "input", turn=1)

        if os.name == "posix":
            os.chmod(tdir / "requests.jsonl", 0o644)
            with self.assertRaises(PermissionError):
                Reader(tdir)
            os.chmod(tdir / "requests.jsonl", 0o600)

        ext = self.base / "outside.jsonl"
        ext.write_text("", encoding="utf-8")
        (tdir / "blobs.jsonl").unlink()
        (tdir / "blobs.jsonl").symlink_to(ext)
        with self.assertRaises(PermissionError):
            Reader(tdir)


if __name__ == "__main__":
    unittest.main()
