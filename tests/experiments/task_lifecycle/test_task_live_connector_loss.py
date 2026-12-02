"""Check the native fault profile, I/O budgets, peer identity and exit observation."""

import copy
from contextlib import ExitStack
import io
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from experiments.task_lifecycle.connector_native_transport import AttachedSerial, _peer, _query
from experiments.task_lifecycle.task_live_connector_loss import ConnectorLossAdapter, draft_manifest, observe_normal_exit, run, validate_manifest
from experiments.task_lifecycle.task_live_terminal import validate_manifest as validate_old
from experiments.task_lifecycle.task_workflow import canonical
from tests.experiments.task_lifecycle.test_task_live import manifest as observation


class NativeProfileTests(unittest.TestCase):
    def setUp(self):
        self.row = draft_manifest(observation(), run_id=uuid4().hex, task_id=uuid4().hex,
                                  bootstrap_id=uuid4().hex, not_before_ns=100, expires_ns=1000,
                                  retain_until_ns=5000)

    def test_distinct_approval_and_decline_are_required(self):
        self.assertEqual(self.row["rule_document"]["rule"]["task_choice"], "decline")
        self.assertEqual(self.row["limits"]["provider_calls"], 0)
        with self.assertRaises(ValueError):
            validate_old(self.row, require_live=False)
        approved = copy.deepcopy(self.row)
        approved["authorization"].update(authorized=True, reference="approved-new-fault")
        approved["bootstrap"]["approval_ref"] = "approved-new-fault"
        self.assertEqual(validate_manifest(approved, now_ns=500), approved)
        for modify in (lambda row: row["authorization"].update(scope="native-terminal-task"),
                       lambda row: row["bootstrap"].update(approval_ref="another-grant"),
                       lambda row: row["connector_loss"].update(external_kills=True),
                       lambda row: row["connector_loss"].update(cut="before-launch"),
                       lambda row: row["limits"].update(starts=2),
                       lambda row: row["limits"].update(provider_calls=1)):
            item = copy.deepcopy(approved)
            modify(item)
            with self.subTest(change=modify), self.assertRaises(ValueError):
                validate_manifest(item, now_ns=500)

    def test_draft_execution_has_no_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "binding.json"
            path.write_bytes(canonical(self.row))
            with self.assertRaisesRegex(ValueError, "authorization"):
                run(path, root / "proof", root / "state", root / "grant", root / "runtime")
            self.assertEqual(list(root.iterdir()), [path])

    def test_native_fault_uses_the_bound_session_and_original_visit_deadline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = self.row
            consumed = root / ("bootstrap-" + manifest["bootstrap"]["grant_id"] + ".json")
            consumed.write_bytes(canonical({"consumed_ns": 140}))
            guest = SimpleNamespace(boot="original-boot", unit="original-unit", unit_id="original-invocation",
                                    instance="original-qemu", pid=os.getpid(), buffer=b"", qmp=Mock(),
                                    launch_qmp_socket=Mock(), serial=Mock(), raw=Mock(), b=SimpleNamespace(
                                        pw_gid=3, pw_uid=4), serial_path=root / "serial", qmp_path=root / "control")
            for path in (guest.serial_path, guest.qmp_path):
                path.touch()
            scope = manifest["run_id"] + ":" + manifest["reef_boot"]
            adapter = SimpleNamespace(manifest=manifest, scope=scope, authority=lambda: True, attempts=1,
                                      grant_root=root, evidence=SimpleNamespace(path=root), one=SimpleNamespace(
                                          cycle=SimpleNamespace(properties=Mock())))
            backend = object()
            outcome = {"state": "declined", "reason": None, "next_opportunity": None}
            with patch("experiments.task_lifecycle.task_connector_loss.run_connector_session",
                       return_value=outcome) as drive, patch(
                           "experiments.task_lifecycle.task_live_connector_loss.observe_normal_exit") as observe:
                result = ConnectorLossAdapter.run_guest(adapter, guest, backend, 1)
            self.assertEqual(result, outcome)
            kwargs = drive.call_args.kwargs
            self.assertIs(kwargs["session"], backend)
            self.assertIs(kwargs["inject_fault"], True)
            self.assertEqual(kwargs["deadline_ns"], manifest["bootstrap"]["expires_ns"])
            self.assertEqual(kwargs["binding"]["guest_boot"], guest.boot)
            self.assertEqual(kwargs["transport"]["guest_pid"], os.getpid())
            for stream in (guest.qmp, guest.launch_qmp_socket, guest.serial, guest.raw):
                stream.close.assert_called_once()
            observe.assert_called_once_with(guest, adapter.one.cycle.properties, kwargs["deadline_ns"])

    @patch("experiments.task_lifecycle.task_live_connector_loss.select.select", return_value=([100], [], []))
    def test_normal_exit_requires_original_invocation_and_exit_code(self, observed):
        guest = SimpleNamespace(pidfd=100, unit="unit", unit_id="old", instance="qemu", boot="guest", log=Mock())
        state = {"InvocationID": "old", "MainPID": "0", "SubState": "exited", "ExecMainCode": "1",
                 "ExecMainStatus": "0", "Result": "success"}
        for changed in ({"InvocationID": "new"}, {"ExecMainCode": "2"}, {"Result": "signal"}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "normal exit"):
                observe_normal_exit(guest, lambda unit: {**state, **changed}, time.time_ns() + 10**9)
        guest.log.assert_not_called()
        observe_normal_exit(guest, lambda unit: state, time.time_ns() + 10**9)
        guest.log.assert_called_once()
        self.assertEqual(observed.call_args.args[0], [guest.pidfd])


class NativeSerialTests(unittest.TestCase):
    def test_qmp_accepts_only_the_current_readback(self):
        with ExitStack() as stack:
            local, peer = socket.socketpair()
            stack.enter_context(local)
            stack.enter_context(peer)
            stream = stack.enter_context(local.makefile("rwb", buffering=0))
            peer.sendall(b'{"event":"RESUME"}\n{"id":"query-uuid","return":{"UUID":"original"}}\n')
            self.assertEqual(_query(stream, local, "query-uuid", time.time_ns() + 10**9), {"UUID": "original"})
            peer.sendall(b'{"id":"different","return":{}}\n')
            with self.assertRaisesRegex(ValueError, "reply identity"):
                _query(stream, local, "query-status", time.time_ns() + 10**9)

    def test_actual_socket_frames_raw_record_and_expiry(self):
        with ExitStack() as stack:
            left, right = socket.socketpair()
            stack.enter_context(left)
            stack.enter_context(right)
            raw, log = io.BytesIO(), Mock()
            stream = AttachedSerial(stack, left, raw, log, time.time_ns() + 10**9, "unit")
            right.sendall(b"console\nG4 DONE declined\r\n")
            self.assertEqual(stream.line("G4 DONE", .5), "G4 DONE declined")
            self.assertEqual(raw.getvalue(), b"console\nG4 DONE declined\r\n")
            stream.send("CLOSE guest")
            self.assertEqual(right.recv(512), b"CLOSE guest\n")
            stream.deadline_ns = time.time_ns() - 1
            with self.assertRaisesRegex(ValueError, "deadline"):
                stream.send("CLOSE guest")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Requires UNIX peer credential observations")
    def test_socket_identity_and_original_peer(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            path = Path(folder) / "serial.sock"
            listener = stack.enter_context(socket.socket(socket.AF_UNIX))
            listener.bind(str(path))
            listener.listen(4)
            inode = path.stat().st_ino
            identity = [os.getpid(), os.getuid(), os.getgid()]
            deadline = time.time_ns() + 10**9
            _, peer = _peer(stack, path, inode, identity, deadline)
            self.assertEqual(peer, identity)
            with self.assertRaisesRegex(ValueError, "socket identity"):
                _peer(stack, path, inode + 1, identity, deadline)
            with self.assertRaisesRegex(ValueError, "original peer"):
                _peer(stack, path, inode, [os.getpid() + 1, *identity[1:]], deadline)
