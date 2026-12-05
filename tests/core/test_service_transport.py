"""Real local sockets preserve admission when a desktop connection disappears."""

from contextlib import contextmanager
import json
import os
import socket
import stat
import sys
import threading
import time
import unittest
from uuid import uuid4

from reef.core import CoreService, CoreServiceClient
from tests.core import test_runtime as fixtures


@unittest.skipUnless(sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED")
                     and hasattr(os, "geteuid") and os.geteuid() != 0,
                     "Requires the production non-root Linux same-UID socket transport")
class CoreServiceTransportTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    @contextmanager
    def serving(self):
        stop, errors = threading.Event(), []
        with CoreService(self.core) as service:
            def serve():
                try:
                    service.serve_forever(stop_event=stop)
                except BaseException as error:
                    errors.append(error)

            worker = threading.Thread(target=serve, name="test-core-socket")
            worker.start()
            try:
                client = CoreServiceClient(self.root)
                deadline = time.monotonic() + 5
                ready = False
                while time.monotonic() < deadline and not errors:
                    try:
                        ready = client.request("snapshot")["status"] == "known"
                    except (FileNotFoundError, PermissionError):
                        pass
                    if ready:
                        break
                    time.sleep(.01)
                self.assertTrue(ready, "Service did not start: " + repr(errors))
                yield client
            finally:
                stop.set()
                worker.join(5)
                self.assertFalse(worker.is_alive(), "Service listener did not stop")
                self.assertEqual(errors, [], "Service listener failed")

    def exchange_raw(self, payload):
        received = bytearray()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(3)
            peer.connect(str(self.root / "control.sock"))
            try:
                peer.sendall(payload)
                peer.shutdown(socket.SHUT_WR)
                while True:
                    part = peer.recv(8192)
                    if not part:
                        break
                    received.extend(part)
                    self.assertLessEqual(len(received), 131072)
            except (BrokenPipeError, ConnectionResetError):
                pass
        return bytes(received)

    def wait_receipt(self, client, operation_id, state):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = client.request("lookup", operation_id=operation_id)
            if result["status"] == "known" and result["result"]["state"] == state:
                return result["result"]
            time.sleep(.01)
        self.fail("Receipt did not reach " + state + ": " + str(result))

    def test_same_uid_client_reads_an_owner_private_socket_without_model_calls(self):
        member_id = self.member(start=False)
        with self.serving() as client:
            path = self.root / "control.sock"
            info = path.stat()
            self.assertTrue(stat.S_ISSOCK(info.st_mode))
            self.assertEqual(info.st_uid, os.geteuid())
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            result = client.request("snapshot")
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["members"][0]["member_id"], member_id)
            self.assertNotIn("Private member note", json.dumps(result))
            self.assertEqual(self.model_requests, [])
        self.assertFalse((self.root / "control.sock").exists())

    def test_malformed_or_oversized_envelopes_do_not_stop_the_listener(self):
        envelope = {"version": 1, "request_id": uuid4().hex,
                    "action": "snapshot", "arguments": {}}
        malformed = [
            b"{\n",
            b"\xff\n",
            b'{}\n{}\n',
            b'{"version":1,"version":1}\n',
            (json.dumps({**envelope, "version": True}) + "\n").encode("ascii"),
            (json.dumps({**envelope, "version": 1.0}) + "\n").encode("ascii"),
            (json.dumps({**envelope, "request_id": "invalid"}) + "\n").encode("ascii"),
            (json.dumps({**envelope, "extra": 1}) + "\n").encode("ascii"),
            b"[" * 1200 + b"]" * 1200 + b"\n",
            b" " * 131073 + b"\n",
        ]
        with self.serving() as client:
            for index, payload in enumerate(malformed):
                with self.subTest(envelope=index):
                    self.assertEqual(self.exchange_raw(payload), b"")
                    result = client.request("snapshot")
                    self.assertEqual(result["status"], "known", result)
                    self.assertEqual(result["result"]["operations"], [])
        self.assertEqual(self.model_requests, [])

    def test_lost_reply_does_not_cancel_or_duplicate_the_accepted_operation(self):
        member_id, operation_id = self.member(), uuid4().hex
        entered, release = threading.Event(), threading.Event()

        def controlled(request):
            entered.set()
            if not release.wait(10):
                raise AssertionError("Controlled model was not released")
            return self.final("Private result after disconnect")

        self.steps.append(controlled)
        arguments = {"member_id": member_id, "operation_id": operation_id,
                     "objective": "Private request before disconnect"}
        with self.serving() as client:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                    peer.settimeout(3)
                    peer.connect(str(self.root / "control.sock"))
                    envelope = {"version": 1, "request_id": uuid4().hex,
                                "action": "run", "arguments": arguments}
                    peer.sendall((json.dumps(envelope) + "\n").encode("ascii"))
                    # Close before reading an acknowledgment. The model barrier
                    # establishes durable admission without using that reply.
                self.assertTrue(entered.wait(5))
                reconnected = CoreServiceClient(self.root)
                lookup = reconnected.request("lookup", operation_id=operation_id)
                self.assertEqual(lookup["result"]["state"], "running", lookup)
                repeated = reconnected.request("run", **arguments)
                self.assertEqual(repeated["result"]["operation_id"], operation_id)
                self.assertEqual(repeated["result"]["state"], "running")
            finally:
                release.set()
            receipt = self.wait_receipt(client, operation_id, "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            self.assertNotIn("Private result", json.dumps(receipt))
            self.assertEqual(len(self.model_requests), 1)

    def test_client_refuses_socket_exposed_to_other_users(self):
        with self.serving() as client:
            path = self.root / "control.sock"
            path.chmod(0o666)
            try:
                with self.assertRaises(PermissionError):
                    client.request("snapshot")
            finally:
                path.chmod(0o600)
            self.assertEqual(client.request("snapshot")["status"], "known")
