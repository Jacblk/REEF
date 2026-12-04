"""Member guest proxies preserve the public Session and original operation IDs."""

import json
import errno
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.core._impl.guest import GuestWorkspaceAdapter
from reef.core._impl.guest_runtime import ContainmentLost, GuestService, _member_processes, process_runner, stop_member_processes


class GuestProxyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-guest-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace, self.journal = self.root / "workspace", self.root / "journal"
        self.workspace.mkdir(mode=0o700)
        self.journal.mkdir(mode=0o700)
        self.context = Context("member-guest", "guest-scope", str(uuid4()))
        self.executions = []

        def runner(command, **options):
            self.executions.append(command)
            return {"exit_code": 0, "stdout": "42\n", "stderr": ""}

        self.service = GuestService(self.context, self.workspace, self.journal, runner=runner)
        owner = self

        class Channel:
            principal, scope = owner.context.principal, owner.context.scope
            lost = False

            def request(self, method, *, context, **arguments):
                result = owner.service.handle({"request_id": uuid4().hex, "method": method,
                    "context": {"principal": context.principal, "scope": context.scope,
                                "guest_boot": context.guest_boot}, **arguments})
                if self.lost:
                    self.lost = False
                    raise TimeoutError("Private transport diagnostic")
                return result

        self.channel = Channel()
        self.adapter = GuestWorkspaceAdapter(self.context, self.channel)
        self.session = Session(self.context, [self.adapter], authorize=lambda *args: True)

    def test_all_file_and_process_commands_are_forwarded_to_guest(self):
        written = self.session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "tool.py", "content": "print(42)\n"}, "operation_id": "a" * 32})
        self.assertEqual(written["status"], "known")
        self.assertTrue(self.session.operation_complete(written["operation"], written))
        self.assertEqual((self.workspace / "tool.py").read_text(), "print(42)\n")
        read = self.session.execute("workspace", {"version": 1, "action": "read",
                                                   "arguments": {"path": "tool.py"}})
        self.assertEqual(read["result"]["content"], "print(42)\n")
        ran = self.session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["python3", "tool.py"], "timeout_seconds": 5}, "operation_id": "b" * 32})
        self.assertEqual(ran["result"]["stdout"], "42\n")
        self.assertEqual(self.executions, [["python3", "tool.py"]])

    def test_lost_ack_is_reconciled_through_original_guest_journal_without_reexecution(self):
        self.channel.lost = True
        command = {"version": 1, "action": "run", "arguments": {
            "command": ["create-result"], "timeout_seconds": 5}, "operation_id": "a" * 32}
        result = self.session.execute("workspace", command)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("diagnostic", json.dumps(result))
        fresh = Session(self.context, [GuestWorkspaceAdapter(self.context, self.channel)], authorize=lambda *args: True)
        original = fresh.lookup(result["operation"])
        self.assertEqual(original["status"], "known")
        self.assertTrue(fresh.operation_complete(original["operation"], original))
        self.assertEqual(self.executions, [["create-result"]])

    def test_guest_rejects_old_boot_and_foreign_member_binding(self):
        stale = Context(self.context.principal, self.context.scope, str(uuid4()))
        adapter = GuestWorkspaceAdapter(stale, self.channel)
        stale_session = Session(stale, [adapter], authorize=lambda *args: True)
        response = stale_session.execute("workspace", {"version": 1, "action": "read",
                                                        "arguments": {"path": "anything"}})
        self.assertEqual(response["reason"], "guest_binding_mismatch")
        with self.assertRaises(ValueError):
            GuestWorkspaceAdapter(Context("foreign", self.context.scope, self.context.guest_boot), self.channel)

    def test_host_revocation_prevents_guest_dispatch(self):
        denied = Session(self.context, [self.adapter], authorize=lambda *args: False)
        response = denied.execute("workspace", {"version": 1, "action": "run", "arguments": {
            "command": ["effect"], "timeout_seconds": 5}, "operation_id": "a" * 32})
        self.assertEqual(response["reason"], "not_authorized")
        self.assertEqual(self.executions, [])

    def test_response_for_another_operation_cannot_confirm_requested_effect(self):
        original = self.session.execute("workspace", {"version": 1, "action": "run", "arguments": {
            "command": ["effect"], "timeout_seconds": 5}, "operation_id": "a" * 32})
        with patch.object(self.channel, "request", return_value={"result": original, "operation_complete": True}):
            other = self.session.execute("workspace", {"version": 1, "action": "run", "arguments": {
                "command": ["different"], "timeout_seconds": 5}, "operation_id": "b" * 32})
            self.assertEqual(other["status"], "unknown")
            self.assertFalse(self.session.operation_complete(other["operation"], other))
            queried = self.session.lookup(other["operation"])
            self.assertEqual(queried["status"], "unknown")

    def test_definite_missing_command_is_terminal_and_a_corrected_command_can_run(self):
        module = "reef.core._impl.guest_runtime."
        temporary_file = tempfile.TemporaryFile
        self.service = GuestService(self.context, self.workspace, self.journal, runner=process_runner)

        def launch(command, **kwargs):
            if command[0] == "missing-command":
                raise FileNotFoundError(errno.ENOENT, "Private host diagnostic", command[0])
            kwargs["stdout"].write(b"corrected\n")
            return Mock(returncode=0, poll=Mock(return_value=0))

        with patch(module + "tempfile.TemporaryFile", side_effect=lambda **kw: temporary_file()), \
                patch(module + "subprocess.Popen", side_effect=launch), \
                patch(module + "stop_member_processes"), patch(module + "sync_state"):
            for index, command in enumerate(("missing-command", "python3")):
                result = self.session.execute("workspace", {"version": 1, "action": "run", "arguments": {
                    "command": [command], "timeout_seconds": 5}, "operation_id": str(index) * 32})
                self.assertEqual(result["status"], "known")
                self.assertTrue(self.session.operation_complete(result["operation"], result))
                self.assertEqual(result["result"]["exit_code"], 127 if index == 0 else 0)
                self.assertNotIn("Private", json.dumps(result))
            self.assertEqual(result["result"]["stdout"], "corrected\n")

    def test_missing_working_directory_does_not_claim_definite_command_failure(self):
        module = "reef.core._impl.guest_runtime."
        temporary_file = tempfile.TemporaryFile
        with patch(module + "tempfile.TemporaryFile", side_effect=lambda **kw: temporary_file()), \
                patch(module + "subprocess.Popen", side_effect=FileNotFoundError(errno.ENOENT, "gone", "/state/workspace")):
            with self.assertRaises(FileNotFoundError):
                process_runner(["python3"], cwd=self.workspace, timeout_seconds=5)

    def test_unconfirmed_process_cleanup_cannot_be_downgraded_to_tool_error(self):
        module = "reef.core._impl.guest_runtime."
        with patch(module + "_member_processes", return_value=[77]), patch(module + "_reap"), \
                patch(module + "os.kill"), patch(module + "time.sleep"), \
                patch(module + "signal", SimpleNamespace(SIGSTOP=19, SIGKILL=9)):
            with self.assertRaises(ContainmentLost):
                stop_member_processes()
        self.assertFalse(issubclass(ContainmentLost, Exception))

    def test_member_identity_uses_kernel_uid_fields_instead_of_proc_directory_owner(self):
        process = self.root / "77"
        process.mkdir()
        (process / "status").write_text("Name:\tprivate\nUid:\t1000\t1000\t1000\t1000\n")
        with patch("reef.core._impl.guest_runtime.Path", return_value=self.root):
            self.assertEqual(_member_processes(), [77])

    def test_disappearing_process_cannot_conceal_a_new_descendant(self):
        (self.root / "77").mkdir()
        with patch("reef.core._impl.guest_runtime.Path", return_value=self.root):
            with self.assertRaises(ContainmentLost):
                _member_processes()

    def test_cleanup_requires_an_observed_empty_member_process_set(self):
        module = "reef.core._impl.guest_runtime."
        with patch(module + "_member_processes", side_effect=[[77], [88], []]) as observed, \
                patch(module + "_reap"), patch(module + "os.kill") as kill, patch(module + "time.sleep"), \
                patch(module + "signal", SimpleNamespace(SIGSTOP=19, SIGKILL=9)):
            stop_member_processes()
        self.assertEqual(observed.call_count, 3)
        self.assertEqual(kill.call_count, 4)


if __name__ == "__main__":
    unittest.main()
