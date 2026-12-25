"""Workspace tools use delegated paths, current grants and original operations."""

from pathlib import Path
import errno
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from reef.capabilities import Context, Session, WorkspaceAdapter


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-workspace-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace, self.journal = self.root / "workspace", self.root / "operations"
        self.workspace.mkdir(mode=0o700)
        self.journal.mkdir(mode=0o700)
        self.context = Context("member", "delegated", "233cba9d-0c64-47b9-82ad-c75b42d8e2b6")

    def session(self, **options):
        adapter = WorkspaceAdapter(self.context, self.workspace, journal_root=self.journal, **options)
        return Session(self.context, [adapter], authorize=lambda *args: True)

    @staticmethod
    def write_command(content="complete", name="target"):
        return {"version": 1, "action": "write", "arguments": {"path": name, "content": content},
                "operation_id": "ab" * 16}

    def test_positive_byte_offset_inside_a_utf8_character_has_a_safe_read_diagnostic(self):
        session = self.session(member_runner=lambda *args, **kwargs: None)
        (self.workspace / "note").write_bytes("a中文".encode())
        command = {"version": 1, "action": "read", "arguments": {"path": "note", "offset_bytes": 2}}
        self.assertEqual(session.execute("workspace", command)["result"], {"error": "offset_not_utf8_boundary"})
        command["arguments"]["offset_bytes"] = 4
        self.assertEqual(session.execute("workspace", command)["result"]["content"], "文")
        command["arguments"].update(offset_bytes=2, encoding="base64")
        self.assertTrue(session.execute("workspace", command)["result"]["eof"])

    def test_failed_staging_never_truncates_or_replays_the_target(self):
        target = self.workspace / "target"
        target.write_text("old")
        command = self.write_command()
        with patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")):
            failed = self.session().execute("workspace", command)
        self.assertEqual(failed["status"], "unknown")
        self.assertEqual(target.read_text(), "old")
        self.assertEqual(list(self.workspace.iterdir()), [target])
        reopened = self.session()
        self.assertEqual(reopened.lookup(failed["operation"])["status"], "unknown")
        self.assertEqual(reopened.execute("workspace", command)["status"], "unknown")
        self.assertEqual(target.read_text(), "old")

    @unittest.skipUnless(os.name == "posix", "directory fsync and executable file modes")
    def test_lost_parent_sync_has_complete_new_bytes_and_no_second_publication(self):
        target = self.workspace / "target"
        target.write_text("old")
        target.chmod(0o750)
        sync = os.fsync

        def fail_after_replace(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.EIO, "late")
            sync(fd)

        with patch("os.fsync", fail_after_replace), target.open() as original:
            result = self.session().execute("workspace", self.write_command())
            self.assertEqual(original.read(), "old")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(target.read_text(), "complete")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o750)
        target.write_text("later")
        self.assertEqual(self.session().execute("workspace", self.write_command())["status"], "unknown")
        self.assertEqual(target.read_text(), "later")

    def test_changed_target_during_staging_is_not_overwritten(self):
        target = self.workspace / "target"
        target.write_text("old")
        sync = os.fsync

        def race(fd):
            sync(fd)
            target.write_text("concurrent edit")

        with patch("os.fsync", race):
            result = self.session().execute("workspace", self.write_command())
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(target.read_text(), "concurrent edit")
        self.assertEqual(list(self.workspace.iterdir()), [target])

    @unittest.skipUnless(os.name == "posix", "POSIX replacement and process death")
    def test_process_death_during_publication_preserves_the_claim_and_whole_file(self):
        program = """
import json, os, sys
from pathlib import Path
from reef.capabilities import Context, Session, WorkspaceAdapter
ctx = Context("member", "delegated", "233cba9d-0c64-47b9-82ad-c75b42d8e2b6")
root = Path(sys.argv[1])
adapter = WorkspaceAdapter(ctx, root / "workspace", journal_root=root / "operations")
session = Session(ctx, [adapter], authorize=lambda *args: True)
replace = os.replace
def crash(*args, **kwargs):
    if sys.argv[2] == "after":
        replace(*args, **kwargs)
    os._exit(71)
os.replace = crash
session.execute("workspace", json.loads(sys.argv[3]))
"""
        for phase, old_or_new, identifier in (("before", "old", "a"), ("after", "complete", "b")):
            with self.subTest(phase=phase):
                target = self.workspace / phase
                target.write_text("old")
                command = dict(self.write_command(name=phase), operation_id=identifier * 32)
                child = subprocess.run([sys.executable, "-B", "-c", program, str(self.root), phase,
                                        json.dumps(command)], cwd=Path(__file__).resolve().parents[2], timeout=10)
                self.assertEqual(child.returncode, 71)
                self.assertEqual(target.read_text(), old_or_new)
                target.write_text("later")
                session = self.session()
                replay = session.execute("workspace", command)
                self.assertEqual(replay["status"], "unknown")
                self.assertEqual(session.lookup(replay["operation"])["status"], "unknown")
                self.assertEqual(target.read_text(), "later")

    def test_same_size_edit_of_the_staged_file_is_not_published(self):
        target = self.workspace / "target"
        target.write_text("old")
        sync = os.fsync

        def race(fd):
            sync(fd)
            if stat.S_ISREG(os.fstat(fd).st_mode):
                next(self.workspace.glob(".reef-write-*")).write_bytes(b"tampered")

        with patch("os.fsync", race):
            result = self.session().execute("workspace", self.write_command())
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(target.read_text(), "old")

    @unittest.skipUnless(hasattr(os, "setxattr"), "Linux file attributes")
    def test_replacement_never_silently_discards_file_attributes(self):
        target = self.workspace / "target"
        target.write_text("old")
        try:
            os.setxattr(target, "user.fixture", b"preserve")
        except OSError as error:
            if error.errno == errno.ENOTSUP:
                self.skipTest("Filesystem does not support user attributes")
            raise
        refused = self.session().execute("workspace", self.write_command())
        self.assertEqual((refused["status"], refused["reason"]), ("rejected", "workspace_metadata_unsupported"))
        self.assertEqual(self.session().lookup(refused["operation"]), refused)
        self.assertEqual(target.read_text(), "old")
        self.assertEqual(os.getxattr(target, "user.fixture"), b"preserve")

    def test_metadata_refusal_is_durable_and_never_masks_a_completed_write(self):
        target = self.workspace / "target"
        target.write_text("old")
        session = self.session()
        with patch("os.listxattr", side_effect=OSError(errno.ENOTSUP, "unsupported"), create=True):
            refused = session.execute("workspace", self.write_command())
        self.assertEqual((refused["status"], refused["reason"]), ("rejected", "workspace_metadata_unavailable"))
        self.assertEqual(session.lookup(refused["operation"]), refused)
        self.assertEqual(session.execute("workspace", self.write_command()), refused)
        self.assertEqual(target.read_text(), "old")
        second = {**self.write_command(), "operation_id": "17" * 16}
        done = session.execute("workspace", second)
        self.assertEqual(done["status"], "known")
        with patch("os.listxattr", return_value=["security.label"], create=True):
            self.assertEqual(session.execute("workspace", second), done)

    def test_legacy_read_pages_escape_heavy_text_with_exact_byte_offsets(self):
        content = "\x00" * 8192
        (self.workspace / "target").write_bytes(content.encode())
        command = {"version": 1, "action": "read", "arguments": {"path": "target"}}
        session = self.session()
        restored = ""
        for _ in range(5):
            reply = session.execute("workspace", command)
            self.assertEqual(reply["status"], "known", reply)
            page = reply["result"]
            restored += page["content"]
            self.assertEqual(page["next_offset_bytes"], len(restored))
            if page["eof"]:
                break
            command["arguments"]["offset_bytes"] = page["next_offset_bytes"]
        self.assertEqual(restored, content)

    @unittest.skipUnless(os.name == "posix", "Descriptor-based POSIX read")
    def test_read_and_paged_read_open_only_pinned_regular_files(self):
        target = self.workspace / "target"
        target.write_text("ok")
        original = os.open
        seen = []

        def check(name, flags, *args, **kwargs):
            if Path(name).name == target.name:
                self.assertTrue(flags & os.O_NONBLOCK)
                self.assertTrue(flags & os.O_NOFOLLOW)
                self.assertIsNotNone(kwargs.get("dir_fd"))
                seen.append(name)
            return original(name, flags, *args, **kwargs)

        for options in ({}, {"member_runner": lambda: None}):
            with patch("os.open", check):
                result = self.session(**options).execute("workspace", {
                    "version": 1, "action": "read", "arguments": {"path": "target"}})
                self.assertEqual(result["result"]["content"], "ok")
        self.assertEqual(len(seen), 2)
        self.assertFalse((self.workspace / "missing").exists())

    def test_failed_database_setup_closes_the_connection(self):
        adapter = WorkspaceAdapter(self.context, self.workspace, journal_root=self.journal)
        adapter._initialize()
        with patch("sqlite3.connect") as create:
            create.return_value.execute.side_effect = OSError("init")
            with self.assertRaises(OSError):
                adapter._connect()
            create.return_value.close.assert_called_once_with()

    def test_directory_cursor_covers_the_tail_and_detects_scope_or_directory_changes(self):
        session = self.session()
        for folder in ("left", "right"):
            (self.workspace / folder).mkdir()
        names = [f"item-{i:03}" for i in range(129)]
        for name in reversed(names):
            (self.workspace / "left" / name).touch()

        def page(**args):
            result = session.execute("workspace", {"version": 1, "action": "list", "arguments": args})
            self.assertEqual(result["status"], "known", result)
            return result["result"]

        first = page(path="left")
        self.assertEqual(first["entries"], names[:128])
        token = first["next_cursor"]
        last = page(path="left", cursor=token)
        self.assertEqual(last["entries"], names[128:])
        self.assertFalse(last["truncated"])
        self.assertEqual(page(path="right", cursor=token)["error"], "directory_changed")
        (self.workspace / "left" / "added").touch()
        self.assertEqual(page(path="left", cursor=token)["error"], "directory_changed")

    def test_encoded_command_is_refused_before_claiming_a_write(self):
        command = self.write_command("字" * 5500)
        result = self.session().execute("workspace", command)
        self.assertEqual(result["reason"], "command_too_large")
        self.assertFalse(list(self.journal.iterdir()))
        self.assertFalse(list(self.workspace.iterdir()))
        self.assertEqual(self.session().execute("workspace", self.write_command())["status"], "known")

    def test_escaped_process_output_fits_the_terminal_receipt(self):
        def runner(*args, **options):
            return {"exit_code": 42, "stdout": "\x01" * 8192, "stderr": "\x02" * 8192}
        session = self.session(runner=runner)
        result = session.execute("workspace", {"version": 1, "action": "run", "operation_id": "ad" * 16,
            "arguments": {"command": ["escaped"], "timeout_seconds": 1}})
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["exit_code"], 42)
        self.assertTrue(result["result"]["output_truncated"])
        self.assertLessEqual(len(json.dumps(result["result"], separators=(",", ":")).encode()), 24576)
        self.assertEqual(session.lookup(result["operation"]), result)

    def test_write_then_read_and_lookup_original_after_restart(self):
        adapter = WorkspaceAdapter(self.context, self.workspace, journal_root=self.journal)
        session = Session(self.context, [adapter], authorize=lambda *args: True)
        written = session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "answer.txt", "content": "42\n"}, "operation_id": "ab" * 16})
        self.assertEqual(written["status"], "known")
        self.assertTrue(session.operation_complete(written["operation"], written))
        self.assertEqual((self.workspace / "answer.txt").read_text(), "42\n")
        read = session.execute("workspace", {"version": 1, "action": "read",
                                             "arguments": {"path": "answer.txt"}})
        self.assertEqual(read["result"]["content"], "42\n")
        fresh = Session(self.context, [], authorize=lambda *args: True,
            discover=lambda: [WorkspaceAdapter(self.context, self.workspace, journal_root=self.journal)])
        self.assertEqual(fresh.lookup(written["operation"]), written)
        self.assertTrue(fresh.operation_complete(written["operation"], written))
        self.assertFalse(fresh.operation_complete(written["operation"],
            {**written, "result": {"path": "forged.txt", "bytes_written": 3}}))

    def test_member_creates_tests_and_uses_script_through_injected_environment(self):
        calls = []
        def runner(command, *, cwd, timeout_seconds):
            calls.append(command)
            completed = subprocess.run(command, cwd=cwd, timeout=timeout_seconds,
                capture_output=True, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            return {"exit_code": completed.returncode, "stdout": completed.stdout, "stderr": completed.stderr}
        session = Session(self.context, [WorkspaceAdapter(self.context, self.workspace,
            journal_root=self.journal, runner=runner)], authorize=lambda *args: True)
        created = session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "sum_tool.py", "content":
                "import sys\nassert sum([2, 3]) == 5\nprint(sum(int(value) for value in sys.argv[1:]))\n"},
            "operation_id": "ab" * 16})
        self.assertEqual(created["status"], "known")
        result = session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": [sys.executable, "-I", "-B", "sum_tool.py", "19", "23"],
                          "timeout_seconds": 5}, "operation_id": "cd" * 16})
        self.assertEqual(result["result"]["exit_code"], 0)
        self.assertEqual(result["result"]["stdout"].strip(), "42")
        self.assertEqual(len(calls), 1)
        self.assertEqual(session.lookup(result["operation"]), result)

    def test_no_default_host_process_access_and_paths_cannot_escape(self):
        adapter = WorkspaceAdapter(self.context, self.workspace, journal_root=self.journal)
        session = Session(self.context, [adapter], authorize=lambda *args: True)
        self.assertNotIn("run", session.describe()[0]["commands"])
        for path in ("../outside.txt", str(self.root / "outside.txt"), "secret:stream", "..\\outside.txt",
                     "NUL", "con.txt", "trailing.", "trailing ", "folder. /file.txt"):
            with self.subTest(path=path):
                result = session.execute("workspace", {"version": 1, "action": "write",
                    "arguments": {"path": path, "content": "forbidden"}, "operation_id": "ab" * 16})
                self.assertEqual(result["reason"], "invalid_workspace_path")
        self.assertFalse((self.root / "outside.txt").exists())

    def test_unknown_process_outcome_is_not_reexecuted_even_after_restart(self):
        attempts = []
        def runner(command, **kwargs):
            attempts.append(command)
            raise TimeoutError("secret transport token must not leak")
        def create_session():
            return Session(self.context, [WorkspaceAdapter(self.context, self.workspace,
                journal_root=self.journal, runner=runner)], authorize=lambda *args: True)
        command = {"version": 1, "action": "run", "arguments": {
            "command": ["side-effect"], "timeout_seconds": 1}, "operation_id": "ab" * 16}
        original = create_session().execute("workspace", command)
        self.assertEqual(original["status"], "unknown")
        self.assertNotIn("secret", str(original))
        fresh = create_session()
        self.assertEqual(fresh.lookup(original["operation"])["status"], "unknown")
        self.assertFalse(fresh.operation_complete(original["operation"], original))
        self.assertEqual(fresh.execute("workspace", command)["status"], "unknown")
        self.assertEqual(len(attempts), 1)
        changed = {**command, "arguments": {"command": ["replacement"], "timeout_seconds": 1}}
        self.assertEqual(fresh.execute("workspace", changed)["reason"], "operation_conflict")

    def test_incomplete_member_receipts_never_end_or_repeat_a_process(self):
        from contextlib import contextmanager

        calls = []
        receipt = {"stdout": "done", "stderr": "", "exit_code": 0, "timed_out": False,
                   "output_truncated": False, "stdout_bytes": 4, "stderr_bytes": 0}

        @contextmanager
        def runner(command, **kwargs):
            calls.append(command)
            yield observation

        session = Session(self.context, [WorkspaceAdapter(self.context, self.workspace,
            journal_root=self.journal, member_runner=runner)], authorize=lambda *args: True)
        for index, observation in enumerate(({"state": "pending"}, {**receipt, "exit_code": False},
                {**receipt, "timed_out": None}, {**receipt, "output_truncated": True},
                {**receipt, "stderr": []}, {**receipt, "stdout_bytes": -1}, {**receipt, "state": "pending"})):
            with self.subTest(observation=observation):
                command = {"version": 1, "action": "run", "arguments": {"command": ["effect"]},
                           "operation_id": format(index, "032x")}
                response = session.execute("workspace", command)
                self.assertEqual(response["status"], "unknown")
                self.assertFalse(session.operation_complete(response["operation"], response))
                self.assertEqual(session.lookup(response["operation"])["status"], "unknown")
                self.assertEqual(session.execute("workspace", command)["status"], "unknown")
                self.assertEqual(len(calls), index + 1)

    def test_revocation_between_catalog_and_run_prevents_process_dispatch(self):
        allowed, attempts = True, []
        session = Session(self.context, [WorkspaceAdapter(self.context, self.workspace,
            journal_root=self.journal, runner=lambda *args, **kwargs: attempts.append(args))],
            authorize=lambda *args: allowed)
        self.assertIn("run", session.describe()[0]["commands"])
        allowed = False
        rejected = session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["side-effect"], "timeout_seconds": 1}, "operation_id": "ab" * 16})
        self.assertEqual(rejected["reason"], "not_authorized")
        self.assertEqual(attempts, [])

    def test_journal_is_never_writable_via_workspace_commands(self):
        inside = self.workspace / "journal"
        inside.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            WorkspaceAdapter(self.context, self.workspace, journal_root=inside)

    def test_linked_files_do_not_grant_access_outside_workspace(self):
        outside = self.root / "outside.txt"
        outside.write_text("private", encoding="utf-8")
        os.link(outside, self.workspace / "linked.txt")
        session = Session(self.context, [WorkspaceAdapter(self.context, self.workspace,
            journal_root=self.journal)], authorize=lambda *args: True)
        result = session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "linked.txt", "content": "modified"}, "operation_id": "ab" * 16})
        self.assertEqual(result["reason"], "invalid_workspace_path")
        self.assertEqual(outside.read_text(), "private")

    def test_discovery_and_lookup_of_missing_operation_do_not_create_journal(self):
        adapter = WorkspaceAdapter(self.context, self.workspace, journal_root=self.journal)
        session = Session(self.context, [], authorize=lambda *args: True, discover=lambda: [adapter])
        session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        result = session.lookup({"principal": self.context.principal, "scope": self.context.scope,
            "capability": "workspace", "version": 1, "operation_id": "ab" * 16})
        self.assertEqual(result["reason"], "original_operation_missing")
        self.assertEqual(list(self.journal.iterdir()), [])

    def test_large_unicode_process_output_is_bounded_without_losing_terminal_result(self):
        def runner(*args, **kwargs):
            return {"exit_code": 0, "stdout": "\U0001f331" * 10000, "stderr": "\U0001f331" * 10000}
        session = Session(self.context, [WorkspaceAdapter(self.context, self.workspace,
            journal_root=self.journal, runner=runner)], authorize=lambda *args: True)
        result = session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["test-output"], "timeout_seconds": 1}, "operation_id": "ab" * 16})
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"]["exit_code"], 0)
        self.assertTrue(result["result"]["output_truncated"])
        self.assertLessEqual(len(result["result"]["stdout"].encode("utf-8")), 8192)


if __name__ == "__main__":
    unittest.main()
