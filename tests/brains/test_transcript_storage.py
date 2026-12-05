"""Transcript maintenance rejects redirected or nonprivate storage."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from reef.brains._impl.transcripts import database


class TranscriptStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reef-transcript-storage-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.root = self.folder / "harness"
        self.root.mkdir(mode=0o700)
        self.path = self.root / "harness.sqlite"
        with self.path.open("xb"):
            pass
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("CREATE TABLE marker(value TEXT)")
            connection.execute("INSERT INTO marker VALUES ('original')")
            connection.commit()

    def test_private_database_is_readable_without_rewriting_its_identity(self):
        identity = self.path.stat()
        with database(self.root, self.path.name) as connection:
            self.assertEqual(connection.execute("SELECT value FROM marker").fetchone()[0], "original")
        self.assertEqual(self.path.stat().st_ino, identity.st_ino)

    def test_hardlinked_database_is_rejected(self):
        alias = self.folder / "other-profile.sqlite"
        try:
            os.link(self.path, alias)
        except OSError as error:
            self.skipTest("Hard links unavailable: " + type(error).__name__)
        with self.assertRaises(PermissionError):
            with database(self.root, self.path.name):
                self.fail("Hardlinked database admitted")
        with closing(sqlite3.connect(alias)) as connection:
            self.assertEqual(connection.execute("SELECT value FROM marker").fetchone()[0], "original")

    def test_symlinked_database_is_rejected(self):
        actual = self.folder / "other-profile.sqlite"
        self.path.rename(actual)
        try:
            self.path.symlink_to(actual)
        except OSError as error:
            self.skipTest("Symbolic links unavailable: " + type(error).__name__)
        with self.assertRaises((ValueError, PermissionError)):
            with database(self.root, self.path.name):
                self.fail("Symlinked database admitted")

    def test_redirected_sidecars_are_rejected_before_sqlite_opens(self):
        target = self.folder / "other-private-file"
        target.write_bytes(b"Do not treat another file as a recovery journal")
        target.chmod(0o600)
        for suffix in ("-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                alias = self.path.with_name(self.path.name + suffix)
                try:
                    os.link(target, alias)
                except OSError as error:
                    self.skipTest("Hard links unavailable: " + type(error).__name__)
                try:
                    with self.assertRaises(PermissionError):
                        with database(self.root, self.path.name):
                            self.fail("Hardlinked sidecar admitted")
                finally:
                    alias.unlink()
        self.assertEqual(target.read_bytes(), b"Do not treat another file as a recovery journal")

    @unittest.skipUnless(os.name == "posix", "POSIX mode validation")
    def test_group_readable_database_is_rejected(self):
        self.path.chmod(0o640)
        with self.assertRaises(PermissionError):
            with database(self.root, self.path.name):
                self.fail("Nonprivate database admitted")

    @unittest.skipUnless(os.name == "posix", "POSIX mode validation")
    def test_nonprivate_directory_and_sidecar_are_rejected(self):
        self.root.chmod(0o750)
        with self.assertRaises(PermissionError):
            with database(self.root, self.path.name):
                self.fail("Nonprivate directory admitted")
        self.root.chmod(0o700)
        sidecar = self.path.with_name(self.path.name + "-journal")
        sidecar.write_bytes(b"private journal fixture")
        sidecar.chmod(0o644)
        with self.assertRaises(PermissionError):
            with database(self.root, self.path.name):
                self.fail("Nonprivate sidecar admitted")


if __name__ == "__main__":
    unittest.main()
