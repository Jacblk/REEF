"""A torn conversations database must not take the rest of Core down with it."""

import io
import json
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from reef.core import Core, CoreService
from tests.core import test_runtime as fixtures
from tests.habitats._image import raw_image


def corrupt_conversations(root):
    """Write a SQLite file whose header is intact and whose pages are not."""
    folder = root / "conversations"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / "messages.sqlite3"
    database = sqlite3.connect(path)
    try:
        database.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT)")
        database.execute("INSERT INTO messages VALUES (1, 'evidence that must stay on disk')")
        database.commit()
    finally:
        database.close()
    blob = bytearray(path.read_bytes())
    blob[100:120] = b"\xff" * 20
    path.write_bytes(blob)
    path.chmod(0o600)
    return path, bytes(blob)


def readable_database(root):
    folder = root / "conversations"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / "messages.sqlite3"
    database = sqlite3.connect(path)
    try:
        database.execute("PRAGMA user_version=1")
        database.commit()
    finally:
        database.close()
    path.chmod(0o600)
    return path


def quick_check(path):
    database = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return database.execute("PRAGMA quick_check").fetchall()
    finally:
        database.close()


class ConversationStartupTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def test_corrupt_image_with_sidecars_is_preserved_across_restarts(self):
        path, original = corrupt_conversations(self.root)
        for suffix, contents in (("-journal", b""), ("-journal", b"obsolete journal"),
                                 ("-wal", b"unreadable WAL"), ("-shm", b"private index")):
            with self.subTest(suffix=suffix, size=len(contents)):
                sidecar = path.with_name(path.name + suffix)
                sidecar.touch(mode=0o600, exist_ok=True)
                sidecar.write_bytes(contents)
                expected = {file.name: file.read_bytes() for file in path.parent.iterdir()}
                error = io.StringIO()
                with redirect_stderr(error), CoreService(self.reopen()) as service:
                    snapshot = service.request("snapshot")["result"]
                    self.assertFalse(snapshot["conversations_available"])
                    self.assertEqual(service.request("conversations", cursor="")["reason"],
                                     "conversations_database_malformed")
                    self.assertEqual(service.request("resources")["status"], "known")
                    self.assertEqual(service.request("lifecycle_status")["status"], "known")
                self.assertEqual(json.loads(error.getvalue()), snapshot["conversations_store"])
                self.assertEqual({file.name: file.read_bytes() for file in path.parent.iterdir()}, expected)
                self.assertEqual(path.read_bytes(), original)

    def test_cached_store_is_checked_again_before_wake_recovery(self):
        with CoreService(self.core) as service:
            self.assertEqual(service.request("conversations", cursor="")["status"], "known")
        path = self.root / "conversations" / "messages.sqlite3"
        path.write_bytes(b"not SQLite, private message")
        error = io.StringIO()
        with redirect_stderr(error), CoreService(self.core) as service:
            self.assertFalse(service.request("snapshot")["result"]["conversations_available"])
            self.assertEqual(service.request("resources")["result"]["history"]["state"], "unavailable")
        self.assertNotIn("private", error.getvalue())
        self.assertEqual(path.read_bytes(), b"not SQLite, private message")

    def _crash_writer(self, mode):
        path = readable_database(self.root)
        subprocess.run([sys.executable, "-I", "-c", """
import os, sqlite3, sys
path, mode = sys.argv[1:]
db = sqlite3.connect(path)
db.execute("CREATE TABLE probe (n INTEGER PRIMARY KEY, value BLOB)")
db.execute("INSERT INTO probe VALUES (1, 'original')")
db.commit()
if mode == "wal":
    assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    db.execute("UPDATE probe SET value='committed'")
    db.commit()
else:
    db.execute("PRAGMA cache_size=2")
    db.execute("BEGIN IMMEDIATE")
    db.execute("UPDATE probe SET value='unfinished'")
    db.executemany("INSERT INTO probe VALUES (?, zeroblob(4096))", [(i,) for i in range(2, 64)])
os._exit(0)
""", str(path), mode], check=True)
        sidecar = path.with_name(path.name + "-" + mode)
        self.assertGreater(sidecar.stat().st_size, 512)
        return path

    def test_hot_rollback_journal_is_recovered_before_schema_changes(self):
        path = self._crash_writer("journal")
        self.assertIn(b"unfinished", path.read_bytes())
        self._check_recovered(path, "original")

    def test_committed_wal_is_replayed_on_startup(self):
        path = self._crash_writer("wal")
        self.assertNotIn(b"committed", path.read_bytes())
        self._check_recovered(path, "committed")

    def test_changing_wal_during_check_does_not_pin_a_corruption_report(self):
        path = self._crash_writer("wal")
        copy = shutil.copyfileobj

        def change_during_copy(source, target):
            copy(source, target)
            if Path(source.name) == path:
                # Simulate a concurrent checkpoint replacing the database inode.
                replacement = path.with_name("replacement")
                shutil.copy2(path, replacement)
                replacement.replace(path)

        with patch("shutil.copyfileobj", change_during_copy), self.assertRaises(sqlite3.OperationalError):
            self.core.resource_snapshot()
        with CoreService(self.core) as service:
            self.assertTrue(service.request("snapshot")["result"]["conversations_available"])

    def test_sqlite_access_errors_take_precedence_over_diagnostic_text(self):
        path = readable_database(self.root)
        original = path.read_bytes()
        connect = sqlite3.connect
        for code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY,
                     sqlite3.SQLITE_IOERR, sqlite3.SQLITE_PERM, sqlite3.SQLITE_AUTH):
            error = sqlite3.OperationalError("malformed database schema (private detail)")
            error.sqlite_errorcode = code

            def fail_chat(target, *args, **kwargs):
                if path.name in str(target):
                    raise error
                return connect(target, *args, **kwargs)

            with self.subTest(code=code), patch("sqlite3.connect", fail_chat), self.assertRaises(sqlite3.OperationalError):
                self.core.resource_snapshot()
            self.assertEqual(path.read_bytes(), original)
        with CoreService(self.core) as service:
            self.assertTrue(service.request("snapshot")["result"]["conversations_available"])

    def _check_recovered(self, path, value):
        for _ in range(2):
            with CoreService(self.reopen()) as service:
                self.assertTrue(service.request("snapshot")["result"]["conversations_available"])
                self.assertEqual(service.request("conversations", cursor="")["status"], "known")
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT value FROM probe").fetchall(), [(value,)])

    def test_lock_and_unsafe_sidecar_are_not_classified_as_damage(self):
        path = readable_database(self.root)
        connect = sqlite3.connect

        def short_wait(*args, **kwargs):
            kwargs["timeout"] = 0.05
            return connect(*args, **kwargs)

        with closing(connect(path)) as lock, patch("sqlite3.connect", short_wait):
            lock.execute("BEGIN EXCLUSIVE")
            lock.execute("PRAGMA user_version=2")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"), CoreService(self.core):
                self.fail("Busy storage must not become a permanent corruption report")
        journal = path.with_name(path.name + "-journal")
        journal.mkdir()
        with self.assertRaises(PermissionError), CoreService(self.core):
            self.fail("Unsafe storage must be refused")
        journal.rmdir()
        with CoreService(self.core) as service:
            self.assertTrue(service.request("snapshot")["result"]["conversations_available"])

    def test_malformed_conversations_database_does_not_stop_core(self):
        self.core.enable_conversations()
        member_id = self.member(start=False)
        path, original = corrupt_conversations(self.root)
        noticed = io.StringIO()
        with redirect_stderr(noticed):
            with CoreService(self.core) as service:
                snapshot = service.request("snapshot")
                resources = service.request("resources")
                conversations = service.request("conversations", cursor="")
                lifecycle = service.request("lifecycle_status")
                preserved = path.with_name("messages.sqlite3.preserved")
                path.rename(preserved)
                moved = service.request("conversations", cursor="")
        self.assertEqual(preserved.read_bytes(), original)
        self.assertFalse(path.exists())
        self.assertEqual(sorted(item.name for item in preserved.parent.iterdir()),
                         ["messages.sqlite3.preserved"])
        report = json.loads(noticed.getvalue())
        self.assertEqual(report, {
            "detail": "database disk image is malformed",
            "preserved": True,
            "reason": "conversations_database_malformed",
            "status": "rejected",
            "store": "conversations/messages.sqlite3",
        })
        self.assertEqual(snapshot["status"], "known", snapshot)
        self.assertEqual(snapshot["result"]["service"]["state"], "ready")
        self.assertEqual(snapshot["result"]["members"][0]["member_id"], member_id)
        self.assertFalse(snapshot["result"]["conversations_available"])
        self.assertEqual(snapshot["result"]["conversations_store"], report)
        self.assertIn("lifecycle", snapshot["result"])
        self.assertIn("births", snapshot["result"])
        self.assertEqual(lifecycle["status"], "known", lifecycle)
        self.assertEqual(resources["status"], "known", resources)
        self.assertEqual(resources["result"]["history"]["state"], "unavailable")
        self.assertIsNone(resources["result"]["history"]["used_bytes"])
        self.assertEqual(conversations["status"], "rejected", conversations)
        self.assertEqual(conversations["reason"], "conversations_database_malformed")
        self.assertEqual(conversations["result"]["store"], "conversations/messages.sqlite3")
        self.assertTrue(conversations["result"]["preserved"])
        self.assertEqual(moved["reason"], "conversations_database_malformed")
        self.assertEqual(preserved.read_bytes(), original)

    def test_new_process_creates_an_empty_store_after_the_operator_moves_the_file(self):
        self.core.enable_conversations()
        path, original = corrupt_conversations(self.root)
        with redirect_stderr(io.StringIO()):
            with CoreService(self.core):
                pass
        preserved = path.with_name("messages.sqlite3.preserved")
        path.rename(preserved)
        noticed = io.StringIO()
        with redirect_stderr(noticed):
            with CoreService(self.reopen()) as service:
                snapshot = service.request("snapshot")
                listed = service.request("conversations", cursor="")
        self.assertEqual(preserved.read_bytes(), original)
        self.assertEqual(noticed.getvalue(), "")
        self.assertTrue(snapshot["result"]["conversations_available"])
        self.assertNotIn("conversations_store", snapshot["result"])
        self.assertEqual(listed["status"], "known", listed)
        self.assertEqual(listed["result"]["conversations"], [])
        self.assertEqual(quick_check(path), [("ok",)])

    def test_readable_conversations_database_still_opens(self):
        self.core.enable_conversations()
        path = readable_database(self.root)
        noticed = io.StringIO()
        with redirect_stderr(noticed):
            with CoreService(self.core) as service:
                snapshot = service.request("snapshot")
                listed = service.request("conversations", cursor="")
        self.assertEqual(noticed.getvalue(), "")
        self.assertTrue(snapshot["result"]["conversations_available"])
        self.assertNotIn("conversations_store", snapshot["result"])
        self.assertEqual(listed["status"], "known", listed)
        self.assertEqual(quick_check(path), [("ok",)])

    def test_empty_conversations_file_is_initialized(self):
        folder = self.root / "conversations"
        folder.mkdir(mode=0o700)
        path = folder / "messages.sqlite3"
        path.write_bytes(b"")
        path.chmod(0o600)
        noticed = io.StringIO()
        with redirect_stderr(noticed):
            with CoreService(self.core) as service:
                snapshot = service.request("snapshot")
        self.assertEqual(noticed.getvalue(), "")
        self.assertTrue(snapshot["result"]["conversations_available"])
        self.assertEqual(quick_check(path), [("ok",)])

    def test_serve_names_the_store_and_does_not_use_the_generic_reason(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-conversations-startup-")
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        image = raw_image(folder)
        root = folder / "core"
        Core.provision(root, image=image, disk_mb=32)
        path, original = corrupt_conversations(root)
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(CoreService, "serve_forever", lambda self, stop_event=None: None), \
                patch.object(sys, "argv", ["reef.core", "--root", str(root), "serve"]), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module("reef.core", run_name="__main__")
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(json.loads(stdout.getvalue()),
                         {"result": {"service_stopped": True}, "status": "known"})
        self.assertNotIn("core_configuration_or_access_unavailable", stdout.getvalue())
        self.assertEqual(json.loads(stderr.getvalue())["reason"], "conversations_database_malformed")
        self.assertEqual(json.loads(stderr.getvalue())["store"], "conversations/messages.sqlite3")
        self.assertTrue(json.loads(stderr.getvalue())["preserved"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sorted(item.name for item in path.parent.iterdir()), ["messages.sqlite3"])
