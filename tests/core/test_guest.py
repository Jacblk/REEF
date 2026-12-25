"""Member guest proxies preserve the public Session and original operation IDs."""

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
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
            member_commands = True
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

    def test_custom_channel_must_confirm_support_before_offering_unbounded_runs(self):
        class Unversioned:
            principal, scope = self.context.principal, self.context.scope

        proxy = GuestWorkspaceAdapter(self.context, Unversioned())
        session = Session(self.context, [proxy], authorize=lambda *args: True)
        commands = session.describe()[0]["commands"]
        self.assertIn("timeout_seconds", commands["run"]["input_schema"]["required"])
        self.assertNotIn("offset_bytes", commands["read"]["input_schema"]["properties"])
        result = session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["without-deadline"]}, "operation_id": uuid4().hex})
        self.assertEqual(result["reason"], "invalid_command")

    def test_channel_deadline_includes_shared_thread_wait_and_slow_verification(self):
        entered, release = threading.Event(), threading.Event()
        attempts = []

        def verify():
            attempts.append(1)
            entered.set()
            release.wait(1)
            return True

        channel = GuestChannel(self.root / "unused", principal=self.context.principal, scope=self.context.scope,
                               verify=verify, peer_pid=1, timeout_seconds=.08)
        try:
            channel._thread_lock.acquire()
            timer = threading.Timer(.5, channel._thread_lock.release)
            timer.start()
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                channel.hello()
            self.assertLess(time.monotonic() - start, .4)
            self.assertEqual(attempts, [])
            timer.join()
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                channel.hello()
            self.assertTrue(entered.is_set())
            self.assertLess(time.monotonic() - start, .4)
            with self.assertRaises(TimeoutError):
                channel.hello()
            self.assertEqual(attempts, [1])
        finally:
            release.set()
            timer.join()

    def test_legacy_hello_does_not_advertise_features_an_old_guest_lacks(self):
        channel = GuestChannel(self.root / "unused", principal=self.context.principal,
                               scope=self.context.scope, verify=lambda: True, peer_pid=1)
        with patch("reef.core._impl.guest_runtime.os.getuid", return_value=0, create=True):
            hello = self.service.handle({"method": "hello", "request_id": uuid4().hex})
        hello["result"].update(service_uid=0, workspace="/state/workspace")

        def commands():
            with patch.object(channel, "request", return_value=hello):
                context = channel.hello()
                adapter = GuestWorkspaceAdapter(context, channel)
            return Session(context, [adapter], authorize=lambda *args: True).describe()[0]["commands"]

        current = commands()
        self.assertIn("cursor", current["list"]["input_schema"]["properties"])
        hello["result"].pop("directory_pages")
        self.assertNotIn("cursor", commands()["list"]["input_schema"]["properties"])
        self.assertIn("offset_bytes", current["read"]["input_schema"]["properties"])
        self.assertNotIn("timeout_seconds", current["run"]["input_schema"]["required"])
        hello["result"].pop("member_commands")
        legacy = commands()
        self.assertNotIn("offset_bytes", legacy["read"]["input_schema"]["properties"])
        self.assertIn("timeout_seconds", legacy["run"]["input_schema"]["required"])
        self.assertIn("systemd", legacy["run"]["description"])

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

    def test_guest_argv_follows_the_transport_frame_and_guest_os(self):
        argv = ["work", "x" * 4096, *map(str, range(100))]
        for args, status in [(argv, "known"), ([], "rejected"), (["bad\x00arg"], "rejected"),
                             (["work", 1], "rejected"), (["work", "x" * 17000], "rejected")]:
            result = self.session.execute("workspace", {"version": 1, "action": "run",
                "operation_id": uuid4().hex, "arguments": {"command": args}})
            self.assertEqual(result["status"], status)
        self.assertEqual(self.executions, [argv])

    def test_member_chooses_guest_deadline_or_omits_it(self):
        deadlines = []

        def run(command, *, cwd, timeout_seconds):
            deadlines.append(timeout_seconds)
            return {"stdout": "done", "stderr": "", "exit_code": 0}

        self.service = GuestService(self.context, self.workspace, self.journal, runner=run)
        for limit in (None, 61, 86400, 10**30, 0, -1, False, 1.5):
            arguments = {"command": ["work"]}
            if limit is not None:
                arguments["timeout_seconds"] = limit
            command = {"version": 1, "action": "run", "operation_id": uuid4().hex, "arguments": arguments}
            result = self.session.execute("workspace", command)
            if limit is not None and (type(limit) is not int or limit <= 0):
                self.assertEqual(result["reason"], "invalid_command")
            else:
                self.assertEqual(result["status"], "known", result)
                self.assertEqual(self.session.lookup(result["operation"]), result)
        self.assertEqual(deadlines, [None, 61, 86400, 10**30])

    def test_workspace_pages_preserve_utf8_and_raw_bytes_and_can_start_at_tail(self):
        from base64 import b64decode

        def page(**arguments):
            read = self.session.execute("workspace", {"version": 1, "action": "read",
                "arguments": {"path": "log", **arguments}})
            self.assertEqual(read["status"], "known", read)
            return read["result"]

        data = ("a🌿\r\n\x1b[31m红色" * 5500 + "end").encode()
        (self.workspace / "log").write_bytes(data)
        offset, chunks = 0, []
        while True:
            result = page(offset_bytes=offset)
            self.assertEqual(result["offset_bytes"], offset)
            self.assertGreater(result["next_offset_bytes"], offset)
            chunks.append(result["content"].encode())
            offset = result["next_offset_bytes"]
            if result["eof"]:
                break
        self.assertGreater(len(chunks), 1)
        self.assertEqual(b"".join(chunks), data)
        self.assertEqual(page(offset_bytes=-3)["content"], "end")
        self.assertEqual(page(offset_bytes=-5)["content"], "end")
        self.assertEqual(page(max_bytes=4)["content"], "a")
        self.assertEqual(page(offset_bytes=len(data))["content"], "")
        binary = b"\x00\xff\xfc" * 500
        (self.workspace / "log").write_bytes(binary)
        self.assertEqual(b64decode(page(encoding="base64")["content"]), binary)
        self.assertEqual(page()["error"], "file_unavailable_or_not_utf8")

    def test_another_command_finishing_does_not_lose_the_original_receipt(self):
        # SQLite unlinks the temporary rollback journal at commit. The file
        # can be present at one filesystem check and gone at the next.
        lstat = Path.lstat
        transient = self.root / "transient"
        transient.touch(mode=0o600)
        seen = False

        def concurrent_commit(path):
            nonlocal seen
            if not seen and self.executions and path.name.endswith("-journal"):
                seen = True
                # Report the old regular-file metadata exactly once. The
                # real pathname is already absent for all subsequent checks.
                return lstat(transient)
            return lstat(path)

        command = {"version": 1, "action": "run", "arguments": {"command": ["once"]},
                   "operation_id": uuid4().hex}
        with patch.object(Path, "lstat", concurrent_commit):
            result = self.session.execute("workspace", command)
        self.assertTrue(seen)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["stdout"], "42\n")
        self.assertEqual(self.session.lookup(result["operation"]), result)
        self.assertEqual(self.session.execute("workspace", command), result)
        self.assertEqual(self.executions, [["once"]])

    def test_small_output_survives_when_the_guest_cannot_save_the_receipt(self):
        import sqlite3

        connect = sqlite3.connect

        def offline(*args, **kwargs):
            if self.executions:
                raise sqlite3.OperationalError("Storage unavailable")
            return connect(*args, **kwargs)

        op = uuid4().hex
        command = {"version": 1, "action": "run", "arguments": {"command": ["once"]}, "operation_id": op}
        with patch.object(sqlite3, "connect", offline):
            result = self.session.execute("workspace", command)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.session.lookup(result["operation"])["status"], "unknown")
        self.assertEqual(self.session.execute("workspace", command)["status"], "unknown")
        self.assertEqual(self.executions, [["once"]])
        log = self.session.execute("workspace", {"version": 1, "action": "read",
            "arguments": {"path": ".reef-run-" + op + "/stdout"}})
        self.assertEqual(log["result"].get("content"), "42\n", log)

    def test_escaped_output_keeps_exit_timeout_and_both_full_logs_in_guest(self):
        logs = {"stdout": "start\n" + "\x1b[31mX\x1b[0m\n" * 13000 + "done",
                "stderr": "warning\n" + "\x00\n" * 40000 + "last line"}
        executions = []

        def run(command, **kwargs):
            executions.append(command)
            return {"exit_code": -9, "timed_out": True, **logs}

        self.service = GuestService(self.context, self.workspace, self.journal, runner=run)
        command = {"version": 1, "action": "run", "operation_id": uuid4().hex,
                   "arguments": {"command": ["large"]}}
        response = self.session.execute("workspace", command)
        self.assertEqual(response["status"], "known", response)
        self.assertTrue(self.session.operation_complete(response["operation"], response))
        result = response["result"]
        self.assertEqual((result["exit_code"], result["timed_out"]), (-9, True))
        self.assertTrue(result["output_truncated"])
        self.assertLessEqual(len(json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode()), 24576)
        for name, data in logs.items():
            self.assertTrue(result[name].startswith(data[:5]))
            self.assertTrue(result[name].endswith(data[-5:]))
            self.assertEqual((self.workspace / result[name + "_path"]).read_bytes(), data.encode())
        self.assertEqual(self.session.lookup(response["operation"]), response)
        self.assertEqual(self.session.execute("workspace", command), response)
        self.assertEqual(executions, [["large"]])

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
        self.assertEqual(result["reason"], "guest_operation_unconfirmed")
        self.assertEqual(result["result"]["cause"], "guest_channel_timeout")
        self.assertNotIn("diagnostic", json.dumps(result))
        self.assertNotIn("Private transport diagnostic", json.dumps(result))
        fresh = Session(self.context, [GuestWorkspaceAdapter(self.context, self.channel)], authorize=lambda *args: True)
        original = fresh.lookup(result["operation"])
        self.assertEqual(original["status"], "known")
        self.assertTrue(fresh.operation_complete(original["operation"], original))
        self.assertEqual(self.executions, [["create-result"]])

    def test_tracked_worker_is_pending_before_claim_only_for_the_bound_reference(self):
        dispatcher = guest_runtime.GuestDispatcher(self.service)
        operation = uuid4().hex
        dispatcher.workers[101] = operation
        reference = {"principal": self.context.principal, "scope": self.context.scope,
                     "capability": "workspace", "version": 1, "operation_id": operation}
        request = {"method": "lookup", "request_id": uuid4().hex, "operation": reference,
                   "context": {**vars(self.context)}}
        with patch.object(dispatcher, "reap"):
            self.assertEqual(dispatcher.handle(request)["result"]["reason"], "guest_command_pending")
            wrong = {**request, "context": {**request["context"], "guest_boot": str(uuid4())}}
            self.assertEqual(dispatcher.handle(wrong)["result"]["reason"], "guest_binding_mismatch")
            dispatcher.workers.clear()
            self.assertEqual(dispatcher.handle(request)["result"]["reason"], "original_operation_missing")

    def test_run_status_preserves_safe_missing_receipt_and_channel_causes(self):
        command = {"version": 1, "action": "status", "arguments": {"run_id": uuid4().hex}}
        self.assertEqual(self.session.execute("workspace", command)["result"]["cause"], "original_operation_missing")
        self.channel.lost = True
        self.assertEqual(self.session.execute("workspace", command)["result"]["cause"], "guest_channel_timeout")

    def test_legacy_status_uses_only_lookup_and_requires_terminal_proof(self):
        self.channel.member_commands = False
        session = Session(self.context, [GuestWorkspaceAdapter(self.context, self.channel)],
                          authorize=lambda *args: True)
        operation = uuid4().hex
        result = session.execute("workspace", {"version": 1, "action": "run", "operation_id": operation,
            "arguments": {"command": ["once"], "timeout_seconds": 10}})
        self.assertEqual(result["status"], "known")
        status = {"version": 1, "action": "status", "arguments": {"run_id": operation}}
        with patch.object(self.channel, "request", wraps=self.channel.request) as observe:
            observed = session.execute("workspace", status)
            self.assertEqual(observed["result"], {"state": "completed", "result": result["result"]})
            observe.assert_called_once_with("lookup", context=self.context, operation=result["operation"])
        with patch.object(self.channel, "request", return_value={"result": result}):
            self.assertEqual(session.execute("workspace", status)["status"], "unknown")
        self.assertEqual(self.executions, [["once"]])

    def test_status_recognizes_only_a_confirmed_non_run_receipt(self):
        op = uuid4().hex
        written = self.session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "note", "content": "private contents"}, "operation_id": op})
        self.assertEqual(written["status"], "known")
        status = {"version": 1, "action": "status", "arguments": {"run_id": op}}
        self.channel.lost = True
        self.assertEqual(self.session.execute("workspace", status)["status"], "unknown")
        result = self.session.execute("workspace", status)
        self.assertEqual((result["status"], result["reason"], result["result"]),
                         ("rejected", "not_a_run_operation", None))
        self.assertEqual(self.session.lookup(written["operation"]), written)

    def test_status_requires_the_current_lookup_grant_for_that_run(self):
        op = uuid4().hex
        completed = self.session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["private"]}, "operation_id": op})
        allowed = {op, None}

        def authorize(context, capability, action, arguments, operation_id):
            return action == "status" or (action == "lookup" and operation_id in allowed)

        session = Session(self.context, [self.adapter], authorize=authorize)
        status = {"version": 1, "action": "status", "arguments": {"run_id": op}}
        self.assertEqual(session.execute("workspace", status)["result"]["state"], "completed")
        allowed.remove(op)
        self.assertEqual(session.lookup(completed["operation"])["reason"], "not_authorized")
        with patch.object(self.channel, "request") as transport:
            self.assertEqual(session.execute("workspace", status)["reason"], "not_authorized")
            transport.assert_not_called()
        allowed.clear()
        self.assertEqual(session.describe(), [])

    def test_terminal_evidence_requires_the_original_json_types_and_values(self):
        command = {"version": 1, "action": "run", "arguments": {"command": ["once"]},
                   "operation_id": uuid4().hex}
        reply = self.session.execute("workspace", command)
        reference = reply["operation"]
        self.assertTrue(self.session.operation_complete(reference, reply))
        for change in ({"exit_code": False}, {"timed_out": 0}, {"stdout": "other"}):
            with self.subTest(change=change):
                altered = {**reply, "result": {**reply["result"], **change}}
                self.assertFalse(self.session.operation_complete(reference, altered))
        self.assertTrue(self.session.operation_complete(reference, reply))
        self.assertEqual(self.executions, [["once"]])

    def test_status_requires_current_terminal_evidence_even_after_a_previous_success(self):
        op = uuid4().hex
        prior = self.session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["work"]}, "operation_id": op})
        self.assertTrue(self.session.operation_complete(prior["operation"], prior))
        with patch.object(self.channel, "request", return_value={"result": prior, "operation_complete": False}):
            result = self.session.execute("workspace", {"version": 1, "action": "status",
                "arguments": {"run_id": op}})
        self.assertEqual(result["status"], "unknown")

    def test_member_queries_original_command_without_reexecuting_it(self):
        self.channel.lost = True
        op = uuid4().hex
        ran = self.session.execute("workspace", {"version": 1, "action": "run",
            "arguments": {"command": ["work"]}, "operation_id": op})
        self.assertEqual(ran["status"], "unknown")
        status = {"version": 1, "action": "status", "arguments": {"run_id": op}}
        self.assertEqual(self.session.execute("workspace", status)["result"],
            {"state": "completed", "result": self.session.lookup(ran["operation"])["result"]})
        status["arguments"]["run_id"] = uuid4().hex
        self.assertEqual(self.session.execute("workspace", status)["status"], "unknown")
        status["arguments"]["run_id"] = "../unrelated"
        self.assertEqual(self.session.execute("workspace", status)["reason"], "invalid_command")
        self.assertEqual(self.executions, [["work"]])

    @unittest.skipUnless(hasattr(os, "fork") and hasattr(socket, "SOCK_SEQPACKET"), "Linux guest workers")
    def test_slow_command_releases_serial_for_other_work_and_finishes_under_original_id(self):
        import time

        started, finish = self.root / "started", self.root / "finish"

        def runner(command, **kwargs):
            if command == ["slow"]:
                started.touch(exist_ok=False)
                deadline = time.monotonic() + 10
                while not finish.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                return {"exit_code": 7, "stdout": "long result", "stderr": ""}
            return {"exit_code": 0, "stdout": "other work", "stderr": ""}

        service = GuestService(self.context, self.workspace, self.journal, runner=runner)
        self.service = guest_runtime.GuestDispatcher(service, foreground_seconds=1)
        op = uuid4().hex
        status = {"version": 1, "action": "status", "arguments": {"run_id": op}}

        def run(name, identity):
            return self.session.execute("workspace", {"version": 1, "action": "run",
                "operation_id": identity, "arguments": {"command": [name]}})

        try:
            pending = run("slow", op)
            self.assertEqual(pending["status"], "unknown", pending)
            self.assertFalse(self.session.operation_complete(pending["operation"], pending))
            self.assertTrue(started.exists())
            progress = self.session.execute("workspace", status)
            self.assertEqual(progress["result"]["state"], "pending")
            self.assertTrue((self.workspace / progress["result"]["stdout_path"]).is_file())
            short = run("short", uuid4().hex)
            self.assertEqual(short["result"]["stdout"], "other work")
            self.assertEqual(run("slow", op)["status"], "unknown")
        finally:
            finish.touch()
            self.service.reap(wait=True)
        original = self.session.lookup(pending["operation"])
        self.assertTrue(self.session.operation_complete(pending["operation"], original))
        self.assertEqual(original["result"]["exit_code"], 7)
        self.assertEqual(self.session.execute("workspace", status)["result"]["result"], original["result"])
        self.assertEqual(run("slow", op), original)

    @unittest.skipUnless(hasattr(os, "fork") and hasattr(socket, "SOCK_SEQPACKET"), "Linux guest workers")
    def test_malformed_run_does_not_stop_guest_dispatcher_or_start_a_process(self):
        def runner(command, **kwargs):
            return {"exit_code": 0, "stdout": command[0], "stderr": ""}

        op = uuid4().hex
        service = GuestService(self.context, self.workspace, self.journal, runner=runner)
        self.service = guest_runtime.GuestDispatcher(service)
        try:
            with self.assertRaises(ValueError):
                self.service.handle({"method": "execute", "command": {"version": 1, "action": "run",
                    "operation_id": op, "arguments": {"command": ["malformed"]}}})
            valid = self.session.execute("workspace", {"version": 1, "action": "run",
                "operation_id": op, "arguments": {"command": ["valid"]}})
            self.assertEqual(valid["result"]["stdout"], "valid")
        finally:
            self.service.reap(wait=True)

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
        command_group = MagicMock()
        command_group.with_name.return_value = command_group
        command_group.__truediv__.side_effect = self.root.__truediv__
        (self.root / "cgroup.events").write_text(events)
        with patch(module + "subprocess.Popen", side_effect=launch), \
                patch(module + "COMMAND_GROUP", command_group), patch(module + "sync_state"), \
                patch(module + "time.sleep"):
            yield command_group

    def test_guest_runner_keeps_all_bytes_and_honors_only_the_requested_timeout(self):
        import subprocess

        content = b"begin" + b"\x80\x00" * 50000 + b"end"
        self.service = GuestService(self.context, self.workspace, self.journal)

        def launch(command, **kwargs):
            kwargs["stdout"].write(content)
            process = Mock(returncode=0, poll=Mock(return_value=0))
            if command == ["slow"]:
                process.wait.side_effect = [subprocess.TimeoutExpired(command, 61), -9]
                process.poll.return_value = None
                process.returncode = -9
            return process

        with self.runner_io(launch), patch.object(guest_runtime.time, "monotonic_ns",
                                                   side_effect=[0, 0, 61_000_000_000]):
            for name, options in (("normal", {}), ("slow", {"timeout_seconds": 61})):
                reply = self.session.execute("workspace", {"version": 1, "action": "run",
                    "arguments": {"command": [name], **options}, "operation_id": uuid4().hex})
                self.assertEqual(reply["status"], "known", reply)
                terminal = reply["result"]
                self.assertEqual(terminal["exit_code"], -9 if name == "slow" else 0)
                self.assertIs(terminal["timed_out"], name == "slow")
                path = self.workspace / terminal["stdout_path"]
                self.assertEqual(path.read_bytes(), content)
                if os.name == "posix":
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_command_is_guest_root_with_a_clean_environment_and_scoped_cleanup(self):
        def launch(command, **kwargs):
            self.assertEqual((kwargs["user"], kwargs["group"]), (0, 0))
            self.assertEqual(kwargs["env"]["HOME"], "/root")
            self.assertIn("/usr/sbin", kwargs["env"]["PATH"].split(":"))
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            kwargs["preexec_fn"]()
            return Mock(returncode=0, poll=Mock(return_value=0))

        with patch.dict("os.environ", {"OPENAI_API_KEY": "never-in-the-guest"}), self.runner_io(launch):
            with process_runner(["id", "-u"], cwd=self.workspace, timeout_seconds=5) as result:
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
            with self.assertRaises(FileNotFoundError), process_runner(["python3"], cwd=self.workspace, timeout_seconds=5):
                pass

    def test_an_existing_command_group_cannot_be_reused_or_killed(self):
        launch = Mock()
        with self.runner_io(launch) as group:
            group.mkdir.side_effect = FileExistsError()
            with self.assertRaises(ContainmentLost), process_runner(["id"], cwd=self.workspace, timeout_seconds=5):
                pass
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

    def test_busy_guest_channel_lock_wait_ends_with_the_exchange_deadline(self):
        from reef.core._impl.ownership import exclusive_file_lock

        control = self.root / "channel.sock"
        channel = GuestChannel(control, principal=self.context.principal, scope=self.context.scope,
                               verify=lambda: True, peer_pid=1, timeout_seconds=0.2)
        started = time.monotonic()
        with exclusive_file_lock(control.with_name("guest-channel.lock")):
            with self.assertRaises(TimeoutError):
                channel.request("lookup", context=self.context, operation={
                    "principal": self.context.principal, "scope": self.context.scope,
                    "capability": "workspace", "version": 1, "operation_id": "a" * 32})
        self.assertLess(time.monotonic() - started, 1)

    def test_serial_handler_failure_returns_unknown_for_the_original_operation(self):
        operation = "c" * 32
        written = self.session.execute("workspace", {"version": 1, "action": "write",
            "arguments": {"path": "note.txt", "content": "kept"}, "operation_id": operation})
        self.assertEqual(written["status"], "known")

        class Broken:
            context = self.context

            def correlation(self, request):
                return guest_runtime.GuestService.correlation(request)

            def handle(self, request):
                raise RuntimeError("serial handler failed after commit")

        frame = json.dumps({"request_id": "d" * 32, "method": "execute",
                            "context": {"principal": self.context.principal, "scope": self.context.scope,
                                        "guest_boot": self.context.guest_boot},
                            "command": {"version": 1, "action": "write",
                                        "arguments": {"path": "note.txt", "content": "kept"},
                                        "operation_id": operation}}).encode()
        reply = json.loads(guest_runtime.serial_reply(Broken(), frame))
        self.assertEqual(reply["result"]["status"], "unknown")
        self.assertEqual(reply["result"]["reason"], "guest_operation_unconfirmed")
        self.assertEqual(reply["result"]["operation"]["operation_id"], operation)
        recovered = self.session.lookup(reply["result"]["operation"])
        self.assertEqual(recovered["status"], "known")
        self.assertEqual((self.workspace / "note.txt").read_text(), "kept")

    def test_missing_command_group_evidence_stops_the_dispatcher(self):
        def launch(command, **kwargs):
            (self.root / "cgroup.events").unlink()
            return Mock(returncode=0, poll=Mock(return_value=0))

        with self.runner_io(launch):
            with self.assertRaises(ContainmentLost), process_runner(["id"], cwd=self.workspace, timeout_seconds=5):
                pass


if __name__ == "__main__":
    unittest.main()
