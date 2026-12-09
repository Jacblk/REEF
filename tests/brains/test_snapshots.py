import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

from reef.brains import opt_in_member_stores
from reef.brains._impl.snapshots import SnapshotConflict, SnapshotError, WorkspaceSnapshots


@unittest.skipUnless(shutil.which("git"), "git executable is required for snapshot tests")
class TestWorkspaceSnapshots(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="reef-snap-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.session_dir = self.base / "session"
        self.workdir = self.base / "work"
        self.workdir.mkdir()

    def test_checkpoint_diff_and_undo_without_polluting_workdir(self) -> None:
        (self.workdir / "app.py").write_text("line1\nline2\nline3\nline4\nline5\n", encoding="utf-8")
        snaps = WorkspaceSnapshots(self.session_dir, self.workdir)

        c1 = snaps.checkpoint("turn 1")
        self.assertIsNotNone(c1)
        self.assertFalse((self.workdir / ".git").exists())

        (self.workdir / "app.py").write_text("line1\nchanged_by_turn1\nline3\nline4\nline5\n", encoding="utf-8")
        (self.workdir / "new.txt").write_text("created\n", encoding="utf-8")
        end1 = snaps.finish(c1)  # type: ignore[arg-type]

        diff = snaps.diff(c1, end1)  # type: ignore[arg-type]
        paths = {f["path"] for f in diff["files"]}
        self.assertEqual(paths, {"app.py", "new.txt"})

        # Non-overlapping external edit on line 5 is preserved when undoing turn 1!
        (self.workdir / "app.py").write_text(
            "line1\nchanged_by_turn1\nline3\nline4\nexternal_line5\n",
            encoding="utf-8",
        )
        preview = snaps.preview_restore_to(c1)  # type: ignore[arg-type]
        by_path = {row["path"]: row for row in preview}
        self.assertTrue(by_path["app.py"]["kept"])
        self.assertFalse(by_path["app.py"]["conflict"])

        undone = snaps.undo(require_end=True)
        self.assertIsNotNone(undone)
        self.assertEqual(
            (self.workdir / "app.py").read_text(encoding="utf-8"),
            "line1\nline2\nline3\nline4\nexternal_line5\n",
        )
        self.assertFalse((self.workdir / "new.txt").exists())

        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.session_dir.lstat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(snaps.index.lstat().st_mode), 0o600)

    def test_default_snapshot_store_is_the_member_opt_in_path(self) -> None:
        member_id = "ab" * 16
        git_dir, index = opt_in_member_stores(self.base, member_id)["workspace_snapshots"]
        session = git_dir.parent
        session.parent.mkdir(mode=0o700)
        snaps = WorkspaceSnapshots(session, self.workdir)
        self.assertEqual(snaps.git_dir, git_dir)
        self.assertEqual(snaps.index, index)
        (self.workdir / "note.txt").write_text("hello\n", encoding="utf-8")
        self.assertIsNotNone(snaps.checkpoint("turn"))
        self.assertTrue(git_dir.is_dir())
        self.assertTrue(index.is_file())

    def test_overlapping_external_edit_raises_conflict_and_force_overwrites(self) -> None:
        (self.workdir / "note.txt").write_text("original\n", encoding="utf-8")
        snaps = WorkspaceSnapshots(self.session_dir, self.workdir)
        c1 = snaps.checkpoint("edit note")
        (self.workdir / "note.txt").write_text("agent edit\n", encoding="utf-8")
        snaps.finish(c1)  # type: ignore[arg-type]

        # External edit touches the exact same line.
        (self.workdir / "note.txt").write_text("human edit\n", encoding="utf-8")
        with self.assertRaises(SnapshotConflict) as ctx:
            snaps.undo(require_end=True)
        self.assertEqual(ctx.exception.paths, ["note.txt"])
        self.assertEqual((self.workdir / "note.txt").read_text(encoding="utf-8"), "human edit\n")

        snaps.undo(require_end=True, force=True)
        self.assertEqual((self.workdir / "note.txt").read_text(encoding="utf-8"), "original\n")
        self.assertIsNotNone(snaps.overwritten)

    def test_large_files_excluded_and_nested_git_repo_protected(self) -> None:
        (self.workdir / "small.txt").write_text("ok\n", encoding="utf-8")
        (self.workdir / "big.bin").write_bytes(b"x" * 2048)
        snaps = WorkspaceSnapshots(self.session_dir, self.workdir, max_file_bytes=512)

        c1 = snaps.checkpoint("with big file")
        self.assertIsNotNone(c1)
        self.assertEqual(snaps.left_out, 1)

        # Create a committed nested git repo inside workdir and try to restore over it.
        nested = self.workdir / "subrepo"
        nested.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=nested, check=True)
        (nested / "inside.txt").write_text("keep me\n", encoding="utf-8")
        subprocess.run(["git", "add", "inside.txt"], cwd=nested, check=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "nested"],
            cwd=nested,
            check=True,
        )
        snaps.finish(c1)  # type: ignore[arg-type]

        with self.assertRaises(SnapshotError):
            snaps.restore_to(c1)  # type: ignore[arg-type]
        self.assertTrue((nested / "inside.txt").is_file())

    def test_borrows_project_objects_without_modifying_project_git(self) -> None:
        subprocess.run(["git", "init", "-q"], cwd=self.workdir, check=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init"],
            cwd=self.workdir,
            check=True,
        )
        head_before = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.workdir, text=True).strip()

        snaps = WorkspaceSnapshots(self.session_dir, self.workdir, store_dir=self.base / "shared_store")
        c1 = snaps.checkpoint("borrow objects")
        self.assertIsNotNone(c1)
        self.assertTrue((snaps.git_dir / "objects" / "info" / "alternates").is_file())
        head_after = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.workdir, text=True).strip()
        self.assertEqual(head_before, head_after)


if __name__ == "__main__":
    unittest.main()
