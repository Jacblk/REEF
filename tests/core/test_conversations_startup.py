"""A torn conversations database must not take the rest of Core down with it."""

import io
import json
import runpy
import sqlite3
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from reef.core import Core, CoreService
from tests.core import test_runtime as fixtures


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
        kernel = folder / "vmlinuz"
        kernel.write_bytes(b"trusted-test-kernel")
        kernel.chmod(0o600)
        root = folder / "core"
        Core.provision(root, kernel=kernel, model="fixture-model")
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
