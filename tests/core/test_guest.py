"""Member guest proxies preserve the public Session and original operation IDs."""

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.core import GuestChannel, GuestWorkspaceAdapter
from reef.core._impl import guest_runtime
from reef.core._impl.guest_runtime import ContainmentLost, GuestService, process_runner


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

    def test_systemd_dispatcher_binds_to_fw_cfg_and_current_guest_boot(self):
        principal = "f" * 32
        binding = {"principal": principal, "scope": self.context.scope}
        boot_id = str(uuid4())
        member = self.root / "fw_cfg"
        boot = self.root / "boot_id"
        member.write_bytes(json.dumps(binding).encode())
        boot.write_text(boot_id + "\n")
        self.assertEqual(guest_runtime.MEMBER_FILE.as_posix(),
                         "/sys/firmware/qemu_fw_cfg/by_name/opt/reef/member/raw")
        with patch.object(guest_runtime, "MEMBER_FILE", member), patch.object(guest_runtime, "BOOT_FILE", boot), \
                patch.object(guest_runtime.os, "getuid", return_value=0, create=True):
            self.assertEqual(guest_runtime.guest_context(), Context(principal, self.context.scope, boot_id))
            member.write_bytes(json.dumps({**binding, "extra": "never"}).encode())
            with self.assertRaises(ValueError):
                guest_runtime.guest_context()
            member.unlink()
            with self.assertRaises(FileNotFoundError):
                guest_runtime.guest_context()

    def test_debian_guest_negotiates_root_and_describes_member_responsibility(self):
        channel = GuestChannel(self.root / "unused", principal=self.context.principal,
                               scope=self.context.scope, verify=lambda: True, peer_pid=1)
        service = GuestService(self.context, self.workspace, self.journal)
        with patch("reef.core._impl.guest_runtime.os.getuid", return_value=0, create=True):
            hello = service.handle({"method": "hello", "request_id": "e" * 32})
        self.assertEqual(hello["result"]["member_uid"], 0)
        hello["result"]["workspace"] = "/state/workspace"
        with patch.object(channel, "request", return_value=hello):
            self.assertEqual(channel.hello(), self.context)
            for uid in (1000, False, None):
                hello["result"]["member_uid"] = uid
                with self.assertRaises(ValueError):
                    channel.hello()

        description = self.session.describe()[0]["commands"]["run"]["description"]
        for term in ("root", "Debian 13", "NAT", "install", "snapshot", "data loss"):
            self.assertIn(term, description)

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux QEMU socket identity")
    def test_delayed_debian_boot_can_repeat_hello_but_never_execute(self):
        control = self.root / "ttyS1"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(control))
            channel = GuestChannel(control, principal=self.context.principal, scope=self.context.scope,
                                   verify=lambda: True, peer_pid=100)
            with patch("reef.core._impl.guest.socket.socket") as create:
                peer = create.return_value.__enter__.return_value
                peer.getsockopt.return_value = struct.pack("3i", 100, os.getuid(), os.getgid())

                def receive(limit):
                    if peer.sendall.call_count == 1:
                        raise TimeoutError
                    request = json.loads(peer.sendall.call_args.args[0])
                    hello = self.service.handle(request)
                    hello["result"].update(service_uid=0, workspace="/state/workspace")
                    return json.dumps(hello).encode() + b"\n"

                peer.recv.side_effect = receive
                self.assertEqual(channel.hello(), self.context)
                self.assertEqual(peer.sendall.call_args_list[0], peer.sendall.call_args_list[1])
                peer.reset_mock()
                peer.recv.side_effect = [TimeoutError, AssertionError("Unexpected retry")]
                with self.assertRaises(TimeoutError):
                    channel.request("execute", context=self.context, command={"action": "run"})
                self.assertEqual(peer.sendall.call_count, 1)

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux QEMU socket identity")
    def test_malformed_hello_is_a_protocol_failure_even_from_the_correct_qemu(self):
        control = self.root / "ttyS1"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(control))
            channel = GuestChannel(control, principal=self.context.principal, scope=self.context.scope,
                                   verify=lambda: True, peer_pid=100)
            with patch("reef.core._impl.guest.socket.socket") as create:
                peer = create.return_value.__enter__.return_value
                peer.getsockopt.return_value = struct.pack("3i", 100, os.getuid(), os.getgid())
                for kind in ("array", "extra", "missing", "boot_type", "nested"):
                    def receive(limit):
                        if kind == "array":
                            return b"[]\n"
                        if kind == "nested":
                            return b"[" * 2000 + b"]" * 2000 + b"\n"
                        hello = self.service.handle(json.loads(peer.sendall.call_args.args[0]))
                        if kind == "missing":
                            del hello["result"]
                        elif kind == "extra":
                            hello["context"]["other"] = "misleading"
                        else:
                            hello["context"]["guest_boot"] = []
                        return json.dumps(hello).encode() + b"\n"

                    peer.recv.side_effect = receive
                    with self.subTest(kind=kind), self.assertRaises(ValueError):
                        channel.hello()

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

    @contextmanager
    def runner_io(self, launch, *, events="populated 0"):
        module = "reef.core._impl.guest_runtime."
        temporary_file = tempfile.TemporaryFile
        command_group = MagicMock()
        command_group.__truediv__.side_effect = self.root.__truediv__
        (self.root / "cgroup.events").write_text(events)
        with patch(module + "tempfile.TemporaryFile", side_effect=lambda **kw: temporary_file()), \
                patch(module + "subprocess.Popen", side_effect=launch), \
                patch(module + "COMMAND_GROUP", command_group), patch(module + "sync_state"), \
                patch(module + "time.sleep"):
            yield command_group

    def test_command_is_guest_root_with_a_clean_environment_and_scoped_cleanup(self):
        def launch(command, **kwargs):
            self.assertEqual((kwargs["user"], kwargs["group"]), (0, 0))
            self.assertEqual(kwargs["env"]["HOME"], "/root")
            self.assertIn("/usr/sbin", kwargs["env"]["PATH"].split(":"))
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            kwargs["preexec_fn"]()
            return Mock(returncode=0, poll=Mock(return_value=0))

        with patch.dict("os.environ", {"OPENAI_API_KEY": "never-in-the-guest"}), self.runner_io(launch):
            result = process_runner(["id", "-u"], cwd=self.workspace, timeout_seconds=5)
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual((self.root / "cgroup.procs").read_text().strip(), "0")
        self.assertEqual((self.root / "cgroup.kill").read_text().strip(), "1")

    def test_definite_missing_command_is_terminal_and_a_corrected_command_can_run(self):
        self.service = GuestService(self.context, self.workspace, self.journal, runner=process_runner)

        def launch(command, **kwargs):
            if command[0] == "missing-command":
                raise FileNotFoundError(errno.ENOENT, "Private host diagnostic", command[0])
            kwargs["stdout"].write(b"corrected\n")
            return Mock(returncode=0, poll=Mock(return_value=0))

        with self.runner_io(launch):
            for index, command in enumerate(("missing-command", "python3")):
                result = self.session.execute("workspace", {"version": 1, "action": "run", "arguments": {
                    "command": [command], "timeout_seconds": 5}, "operation_id": str(index) * 32})
                self.assertEqual(result["status"], "known")
                self.assertTrue(self.session.operation_complete(result["operation"], result))
                self.assertEqual(result["result"]["exit_code"], 127 if index == 0 else 0)
                self.assertNotIn("Private", json.dumps(result))
            self.assertEqual(result["result"]["stdout"], "corrected\n")

    def test_missing_working_directory_does_not_claim_definite_command_failure(self):
        with self.runner_io(FileNotFoundError(errno.ENOENT, "gone", "/state/workspace")):
            with self.assertRaises(FileNotFoundError):
                process_runner(["python3"], cwd=self.workspace, timeout_seconds=5)

    def test_an_existing_command_group_cannot_be_reused_or_killed(self):
        launch = Mock()
        with self.runner_io(launch) as group:
            group.mkdir.side_effect = FileExistsError()
            with self.assertRaises(ContainmentLost):
                process_runner(["id"], cwd=self.workspace, timeout_seconds=5)
        launch.assert_not_called()
        self.assertFalse((self.root / "cgroup.kill").exists())

    def test_unconfirmed_process_cleanup_cannot_be_downgraded_to_tool_error(self):
        self.service = GuestService(self.context, self.workspace, self.journal, runner=process_runner)
        launched = Mock(return_value=Mock(returncode=0, poll=Mock(return_value=0)))
        with self.runner_io(launched, events="populated 1"):
            with self.assertRaises(ContainmentLost):
                self.session.execute("workspace", {"version": 1, "action": "run", "arguments": {
                    "command": ["busy"], "timeout_seconds": 5}, "operation_id": "a" * 32})
        self.assertFalse(issubclass(ContainmentLost, Exception))
        self.assertEqual((self.root / "cgroup.kill").read_text().strip(), "1")

    def test_missing_command_group_evidence_stops_the_dispatcher(self):
        def launch(command, **kwargs):
            (self.root / "cgroup.events").unlink()
            return Mock(returncode=0, poll=Mock(return_value=0))

        with self.runner_io(launch):
            with self.assertRaises(ContainmentLost):
                process_runner(["id"], cwd=self.workspace, timeout_seconds=5)


if __name__ == "__main__":
    unittest.main()
