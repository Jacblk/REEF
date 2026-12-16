"""Real local sockets preserve admission when a desktop connection disappears."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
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

    def test_long_send_uses_bounded_frames_and_reassembles_only_the_authorized_original(self):
        from tools.reef_desktop import conversation_history_view
        body = "Long message \U0001f642\u6d4b\n" * 5000
        op = uuid4().hex
        sizes, send = [], socket.socket.sendall

        def checked(peer, frame):
            sizes.append(len(frame))
            return send(peer, frame)

        with self.serving() as client, patch.object(socket.socket, "sendall", checked):
            group = client.request("group_create", title="Private test", operation_id=uuid4().hex)["result"]
            args = dict(conversation_id=group["conversation_id"], membership_id=group["membership_id"],
                        operation_id=op, body=body)
            first = client.request("conversation_send", **args)
            self.assertEqual(first["status"], "known", first)
            self.assertGreater(len(sizes), 6)
            second = client.request("conversation_send", **args)
            self.assertEqual(second["result"]["message_id"], first["result"]["message_id"])
            history = client.request("conversation_history", conversation_id=group["conversation_id"],
                                     before=0, limit=32)
            self.assertEqual(history["status"], "known", history.get("reason"))
            page = conversation_history_view(history, group["conversation_id"])
            self.assertEqual([item["body"] for item in page["messages"]], [body])
            self.assertLessEqual(max(sizes), 131072)
            self.assertEqual(client.request("conversation_send", **{**args, "body": body + "!"})["reason"],
                             "operation_conflict")
        self.assertFalse(self.model_requests)

    def test_interrupted_stage_reports_its_own_id_without_publishing_or_retrying(self):
        body, op = "a" * 71000, uuid4().hex
        with self.serving() as client:
            group = client.request("group_create", title="Draft test", operation_id=uuid4().hex)["result"]
            args = dict(conversation_id=group["conversation_id"], membership_id=group["membership_id"],
                        operation_id=op, body=body)
            reader, recv, replies = threading.current_thread(), socket.socket.recv, []

            def disconnect(peer, *arguments):
                data = recv(peer, *arguments)
                if threading.current_thread() is reader:
                    replies.append(data)
                    if len(replies) == 2:
                        raise ConnectionError("Lost part acknowledgement")
                return data

            with patch.object(socket.socket, "recv", disconnect):
                interrupted = client.request("conversation_send", **args)
            self.assertEqual(interrupted["status"], "unknown")
            self.assertIs(interrupted["result"]["publication_requested"], False)
            part_id = interrupted["result"]["staging_operation_id"]
            self.assertNotEqual(part_id, op)
            self.assertEqual(client.request("conversation_lookup", operation_id=part_id)["status"], "known")
            self.assertEqual(client.request("conversation_lookup", operation_id=op)["status"], "unknown")
            self.assertEqual(len(replies), 2)
            self.assertEqual(client.request("conversation_send", **args)["status"], "known")
            history = client.request("conversation_history", conversation_id=group["conversation_id"],
                                     before=0, limit=32)
            self.assertEqual([row["body"] for row in history["result"]["messages"]], [body])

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

    def test_slow_account_check_does_not_block_an_original_stop(self):
        member = self.member(start=False)
        account_id = self.core.member_account(member)["account_id"]
        entered, release = threading.Event(), threading.Event()
        results = []

        def slow():
            entered.set()
            release.wait(4)
            return {"state": "ready", "email": "never-return@example.invalid"}

        with self.serving() as client, patch.object(self.core, "account_access") as access:
            access.return_value.status.side_effect = slow
            worker = threading.Thread(target=lambda: results.append(
                client.request("account_status", account_id=account_id)))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                response = client.request("activity_stop", member_id=member, operation_id=uuid4().hex,
                                          target_operation_id=uuid4().hex)
                self.assertIn(response["status"], {"known", "rejected"}, response)
                self.assertTrue(worker.is_alive())
            finally:
                release.set()
                worker.join(5)
            self.assertEqual(results[0]["result"], {"account_id": account_id, "state": "ready"})

    def test_a_slow_status_page_does_not_block_an_original_stop(self):
        member = self.member(start=False)
        entered, release = threading.Event(), threading.Event()
        connect = sqlite3.connect

        def slow(path, *args, **kwargs):
            if threading.current_thread().name == "reef-snapshot_page" and "registry.sqlite" in str(path):
                entered.set()
                release.wait(5)
            return connect(path, *args, **kwargs)

        with self.serving() as client, patch("sqlite3.connect", slow):
            worker = threading.Thread(target=client.request, args=("snapshot_page",), kwargs={"section": "members"})
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                response = client.request("activity_stop", member_id=member, operation_id=uuid4().hex,
                                          target_operation_id=uuid4().hex)
                self.assertIn(response["status"], {"known", "rejected"}, response)
                self.assertTrue(worker.is_alive())
            finally:
                release.set()
                worker.join(5)

    def test_desktop_bridge_round_trip_changes_the_selected_core_without_echoing_secrets(self):
        script = Path(__file__).resolve().parents[2] / "tools" / "reef_desktop_bridge.py"
        args = [sys.executable, "-I", "-B", str(script), "--root", str(self.root)]
        key, password, path = "offline-fixture-key", "offline-fixture-password", "private-fixture-path"
        sender, recipient = "team@example.invalid", "human@example.invalid"
        start, busy, release, idle = (threading.Event() for _ in range(4))
        evaluate = self.core.evaluate_birth_reminders

        def poll_once(service):
            if start.wait(15):
                service.poll_reminders()
                idle.set()

        def pause_evaluation():
            busy.set()
            release.wait(15)
            return evaluate()

        with patch("socket.create_connection", side_effect=AssertionError("Unexpected network")), \
                patch.object(CoreService, "_reminder_loop", poll_once), \
                patch.object(self.core, "evaluate_birth_reminders", pause_evaluation), \
                self.serving(), subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                 stderr=subprocess.PIPE, text=True) as child:
            def exchange(action, **arguments):
                req_id = uuid4().hex
                child.stdin.write(json.dumps({"id": req_id, "action": action, "arguments": arguments}) + "\n")
                child.stdin.flush()
                self.assertTrue(select.select([child.stdout], [], [], 10)[0], action)
                line = child.stdout.readline()
                for private in (key, password, sender, recipient, path):
                    self.assertNotIn(private, line)
                frame = json.loads(line)
                self.assertEqual(frame["id"], req_id)
                return frame["reply"]

            def request(action, **arguments):
                reply = exchange(action, **arguments)
                self.assertEqual(reply["status"], "known", reply.get("reason"))
                return reply["result"]

            try:
                member = self.member(start=False, bind_account=False)
                before = request("snapshot_bundle")
                params = dict(connection_id="fixture")
                request("connection_register", provider="Custom", auth_method="api_credentials", model="fixture",
                        endpoint="https://gateway.example.invalid/" + path, protocol="openai-chat",
                        create_only=True, **params)
                self.assertEqual(request("connection_origin", **params)["origin"], "https://gateway.example.invalid")
                request("connection_set_key", api_key=key, create_only=True, **params)
                request("connection_set_default", expected_default=before["default_connection"], **params)
                original = uuid4().hex
                request("connection_assign", member_id=member, expected_generation=0, expected_version=0,
                        operation_id=original, **params)
                self.assertEqual(request("lookup", operation_id=original)["state"], "settled")
                settings = request("mailbox_configure", expected_revision=None, configuration={
                    "sender_address": sender, "recipient_address": recipient, "smtp": {
                        "host": "smtp.example.invalid", "port": 465, "security": "ssl", "username": sender,
                        "password": password}})
                after = request("snapshot_bundle")
                self.assertEqual(after["default_connection"], "fixture")
                self.assertEqual(after["members"][0]["connection"]["connection_id"], "fixture")
                self.assertTrue(after["births"]["mailbox_configured"])
                self.assertTrue(next(c for c in after["connections"] if c["connection_id"] == "fixture")
                                ["credential"]["saved"])
                start.set()
                self.assertTrue(busy.wait(5))
                denied = exchange("mailbox_disable", expected_revision=settings["revision"])
                self.assertEqual((denied["status"], denied["reason"]), ("rejected", "mailbox_busy"))
                self.assertEqual(request("mailbox_status")["revision"], settings["revision"])
                release.set()
                self.assertTrue(idle.wait(5))
                request("mailbox_disable", expected_revision=settings["revision"])
                request("connection_remove_key", **params)
                self.assertFalse(request("mailbox_status")["configured"])
                self.assertFalse(self.model_requests)
                self.assertFalse(self.credential_binds)
            finally:
                start.set()
                release.set()
                child.stdin.close()
                if child.poll() is None:
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        raise
            self.assertEqual(child.returncode, 0)
            self.assertEqual(child.stderr.read(), "")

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
