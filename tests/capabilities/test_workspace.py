"""Workspace tools use delegated paths, current grants and original operations."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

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
