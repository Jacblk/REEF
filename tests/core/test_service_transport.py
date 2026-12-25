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

    def test_received_replies_do_not_exhaust_the_next_control_connection(self):
        from reef.core._impl import service as transport

        # A client can consume a frame before sendall has resumed on the
        # server thread. Keep all sixteen such replies in that window.
        release = threading.Event()
        send = transport._send
        observed = []
        pending = []

        def linger(peer, payload):
            send(peer, payload)
            if "status" in payload:
                observed.append(payload["request_id"])
                if len(observed) <= 16:
                    release.wait(10)

        with self.serving() as client, patch.object(transport, "_send", linger):
            try:
                for _ in range(16):
                    self.assertEqual(client.request("snapshot", health_only=True)["status"], "known")
                # Use one raw request so that an early disconnect is
                # distinguishable from a new worker waiting for its slot.
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                    peer.settimeout(3)
                    peer.connect(str(self.root / "control.sock"))
                    request = {"version": 1, "request_id": uuid4().hex, "action": "snapshot",
                               "arguments": {"health_only": True}}
                    peer.sendall((json.dumps(request) + "\n").encode("ascii"))
                    pending = select.select([peer], [], [], .2)[0]
                    release.set()
                    reply = transport._receive(peer)
                    self.assertEqual(reply["request_id"], request["request_id"])
                    self.assertEqual(reply["status"], "known")
            finally:
                release.set()
        self.assertEqual(pending, [])
        self.assertEqual(len(observed), 17)

    def test_only_a_returning_reply_can_queue_one_peer_for_its_own_uid(self):
        from reef.core._impl.service import _ControlPeers

        class SmallPool(_ControlPeers):
            _PER_USER = _SHARED = 1

        occupied, sending, owner_served = threading.Event(), threading.Event(), threading.Event()
        finish, respond = threading.Event(), threading.Event()
        visits = []

        def serve(name, uid, limits, replying, deadline):
            visits.append((name, uid))
            if name == "shared":
                occupied.set()
                respond.wait(5)
                replying.set()
                sending.set()
                finish.wait(5)
            if name == "owner":
                owner_served.set()

        pool = SmallPool(1, serve, {})
        try:
            self.assertTrue(pool.accept("shared", 2))
            self.assertTrue(occupied.wait(2))
            self.assertFalse(pool.accept("still reading", 2))
            self.assertFalse(pool.accept("other account", 3))
            respond.set()
            self.assertTrue(sending.wait(2))
            self.assertFalse(pool.accept("different UID", 3))
            self.assertTrue(pool.accept("next", 2))
            self.assertFalse(pool.accept("overflow", 2))
            self.assertTrue(pool.accept("owner", 1))
            self.assertTrue(owner_served.wait(2))
        finally:
            respond.set()
            finish.set()
            pool.close()
        self.assertEqual(visits, [("shared", 2), ("owner", 1), ("next", 2)])

    def test_complete_rpc_frame_survives_parse_deadline_but_partial_one_does_not(self):
        from unittest.mock import Mock
        from reef.core._impl import local_rpc

        frame = b'{"answer":1}\n'
        peer = Mock()
        with patch.object(local_rpc, "time") as clock:
            peer.recv.return_value = frame
            clock.monotonic.side_effect = [1, 2]
            self.assertEqual(local_rpc.receive(peer, len(frame), 2), {"answer": 1})
            clock.monotonic.side_effect = [1, 2]
            peer.recv.return_value = frame[:-1]
            with self.assertRaises(TimeoutError):
                local_rpc.receive(peer, len(frame), 2)
            peer.recv.return_value = frame
            with self.assertRaises(ValueError):
                local_rpc.receive(peer, len(frame) - 1, None)

    def test_missing_endpoint_and_oversized_frame_have_no_handoff(self):
        from reef.core._impl import service
        op = uuid4().hex
        client = CoreServiceClient(self.root)
        reply = client.request("run", operation_id=op)
        self.assertEqual((reply["status"], reply["reason"]), ("rejected", "service_unavailable"))
        self.assertEqual(reply["result"]["operation_id"], op)
        with self.serving() as client, patch.object(service.socket, "socket") as connection:
            reply = client.request("run", operation_id=op, objective="x" * service.FRAME_BYTES)
            self.assertEqual((reply["status"], reply["reason"]), ("rejected", "service_frame_too_large"))
            self.assertEqual(reply["result"]["operation_id"], op)
            connection.assert_not_called()

    def test_busy_mutation_declines_only_this_attempt_and_busy_read_remains_unknown(self):
        from unittest.mock import MagicMock
        from reef.core._impl import service
        op = uuid4().hex
        mock = MagicMock()
        slot = MagicMock()
        slot.acquire.return_value = False
        self.addCleanup(setattr, threading.current_thread(), "name", threading.current_thread().name)
        for action, status in (("human_remove", "rejected"), ("connection_configure", "rejected"),
                               ("termination_stage_b", "rejected"), ("snapshot", "unknown"),
                               ("human_departure_status", "unknown")):
            with self.subTest(action=action):
                peer = MagicMock()
                request = dict(version=1, request_id=uuid4().hex, action=action, arguments={"operation_id": op})
                peer.recv.return_value = (json.dumps(request) + "\n").encode()
                service.CoreService._serve_peer(mock, peer, os.getuid(), {action: slot}, threading.Event(),
                                                time.monotonic() + 3)
                reply = json.loads(peer.sendall.call_args.args[0])
                self.assertEqual(reply["status"], status)
                if status == "rejected":
                    self.assertEqual(reply["result"], {"operation_id": op, "dispatched": False})
        mock._dispatch.assert_not_called()

    def test_received_fragments_do_not_restart_the_original_client_wait(self):
        from reef.core._impl import service as transport

        path = self.root / "control.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            with transport.unix_socket_address(path) as address:
                server.bind(address)
            path.chmod(0o600)
            server.listen()
            server.settimeout(3)

            def drip():
                with server.accept()[0] as peer:
                    request = transport._receive(peer)
                    try:
                        for _ in range(6):
                            peer.sendall(b" ")
                            time.sleep(.065)
                        transport._send(peer, {"request_id": request["request_id"], "status": "known"})
                    except OSError:
                        pass

            worker = threading.Thread(target=drip)
            worker.start()
            try:
                op = uuid4().hex
                reply = CoreServiceClient(self.root, timeout_seconds=.25).request("lookup", operation_id=op)
                self.assertEqual((reply["status"], reply["reason"]), ("unknown", "service_reply_unknown"))
                self.assertEqual(reply["result"]["operation_id"], op)
            finally:
                worker.join(4)

    def test_multipart_upload_uses_one_wait_and_keeps_original_publication_unrequested(self):
        from reef.core._impl import service as transport

        path = self.root / "control.sock"
        seen = []
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            with transport.unix_socket_address(path) as address:
                server.bind(address)
            path.chmod(0o600)
            server.listen()
            server.settimeout(1)

            def serve_parts():
                try:
                    for index in range(3):
                        with server.accept()[0] as peer:
                            req = transport._receive(peer)
                            seen.append(req["action"])
                            time.sleep(.21)
                            transport._send(peer, {"request_id": req["request_id"],
                                "result": {"operation_id": req["arguments"]["operation_id"]},
                                "status": "known" if index < 2 else "unknown"})
                except OSError:
                    pass

            worker = threading.Thread(target=serve_parts)
            worker.start()
            try:
                op = uuid4().hex
                reply = CoreServiceClient(self.root, timeout_seconds=.35).request(
                    "conversation_send", operation_id=op, conversation_id=uuid4().hex, body="a" * 70000)
                self.assertEqual(reply["status"], "unknown", reply)
                self.assertFalse(reply["result"]["publication_requested"])
                self.assertEqual(reply["result"]["operation_id"], op)
                self.assertEqual(seen, ["conversation_stage"] * 2)
            finally:
                worker.join(3)

    def test_chat_and_habitat_reads_share_the_incoming_deadline_including_retries(self):
        from reef._foundation import status_deadline
        from reef.core._impl import chat, service as transport

        with CoreService(self.core) as service:
            human = self.core.humans.admin_id
            for owner, method, action, arguments in (
                    (chat, "handle", "conversation_lookup", {"operation_id": uuid4().hex}),
                    (service, "_habitat_read", "habitat", {"member_id": uuid4().hex})):
                with self.subTest(action=action):
                    seen = []
                    deadline = time.monotonic() + 1

                    def load(*args, **kwargs):
                        seen.append(status_deadline(10))
                        if len(seen) == 1:
                            busy = sqlite3.OperationalError("database is locked")
                            busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
                            raise busy
                        return {"status": "known", "result": {}, "reason": None}

                    with patch.object(owner, method, side_effect=load):
                        result = service._dispatch(human, action, arguments, deadline)
                    self.assertEqual(seen, [deadline - transport._MIN_CLIENT_WAIT_SECONDS] * 2)
                    self.assertEqual(result["status"], "known", result)

    def test_waiting_for_a_slot_does_not_restart_the_lookup_budget(self):
        from reef.core._impl import service as transport

        with CoreService(self.core) as service:
            server, client = socket.socketpair()
            with server, client:
                request = {"version": 1, "request_id": uuid4().hex, "action": "lookup",
                           "arguments": {"operation_id": uuid4().hex}}
                transport._send(client, request)
                deadline = time.monotonic() + 1
                with patch.object(service, "_lookup", wraps=service._lookup) as lookup:
                    service._serve_peer(server, os.geteuid(), {}, threading.Event(), deadline)
                self.assertEqual(transport._receive(client)["reason"], "operation_not_found")
                self.assertLessEqual(lookup.call_args.args[-1], deadline - transport._MIN_CLIENT_WAIT_SECONDS)

            server, client = socket.socketpair()
            with server, client:
                with patch.object(service, "_resolve_peer_human") as identify:
                    service._serve_peer(server, os.geteuid(), {}, threading.Event(), time.monotonic() - 1)
                identify.assert_not_called()
                self.assertEqual(client.recv(1), b"")

    def test_lookup_does_not_begin_reconciliation_in_the_reply_reserve(self):
        from reef.core._impl import service as transport

        with CoreService(self.core) as service:
            server, client = socket.socketpair()
            with server, client:
                transport._send(client, {"version": 1, "request_id": uuid4().hex, "action": "lookup",
                                         "arguments": {"operation_id": uuid4().hex}})
                deadline = time.monotonic() + transport._MIN_CLIENT_WAIT_SECONDS
                service._serve_peer(server, os.geteuid(), {}, threading.Event(), deadline)
                reply = transport._receive(client)
                self.assertEqual((reply["status"], reply["reason"]), ("unknown", "status_read_busy"))

    def test_default_client_receives_busy_before_its_own_wait_and_can_check_again(self):
        from contextlib import closing

        op = uuid4().hex
        with self.serving() as client:
            changed = client.request("retained_storage_configure", capacity_bytes=1000000,
                                     alert_remaining_bytes=1000, operation_id=op)
            self.assertEqual(changed["status"], "known", changed)
            default = CoreServiceClient(self.root)
            with closing(sqlite3.connect(self.core._resources.path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                reply = default.request("lookup", operation_id=op)
                self.assertEqual((reply["status"], reply["reason"]), ("unknown", "status_read_busy"))
            released = default.request("lookup", operation_id=op)
            self.assertEqual(released["result"]["operation_id"], op)

    def test_opportunistic_maintenance_defers_during_a_chat_write_and_resumes_afterward(self):
        from contextlib import closing

        member = self.member(start=False)
        self.core.open_private(member, uuid4().hex)
        with CoreService(self.core) as service:
            with closing(sqlite3.connect(self.root / "conversations/messages.sqlite3")) as db:
                db.execute("BEGIN IMMEDIATE")
                for transcripts in (False, True):
                    service._maintain_chat(transcripts=transcripts)
                    self.assertEqual(service._retention["state"], "pending")
                    self.assertEqual(service._retention["reason"], "retention_storage_busy")
            service._maintain_chat(transcripts=True)
            self.assertEqual(service._retention["state"], "available")
            self.assertIn("expired_turns", service._retention)

    def test_chat_maintenance_cannot_delay_receipts_on_the_control_socket(self):
        from contextlib import closing

        member, op = self.member(start=False), uuid4().hex
        with CoreService(self.core) as service:
            service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
            service.request("allocate", member_id=member, operation_id=op)
            self.wait_receipt(service, op, "settled")
            stop, entered = threading.Event(), threading.Event()
            maintain = service._maintain_chat

            def notify(**kwargs):
                entered.set()
                return maintain(**kwargs)

            with closing(sqlite3.connect(self.root / "conversations/messages.sqlite3")) as db, \
                    patch.object(service, "_maintain_chat", side_effect=notify):
                db.execute("BEGIN IMMEDIATE")
                worker = threading.Thread(target=service.serve_forever, kwargs={"stop_event": stop})
                worker.start()
                try:
                    self.assertTrue(entered.wait(3))
                    client = CoreServiceClient(self.root, timeout_seconds=1)
                    status = client.request("lookup", operation_id=op)
                    self.assertEqual(status["status"], "known", status)
                    self.assertEqual(status["result"]["state"], "settled")
                finally:
                    db.rollback()
                    stop.set()
                    worker.join(5)
                    self.assertFalse(worker.is_alive())

    def test_local_readiness_and_member_snapshots_are_bounded_by_one_observation_budget(self):
        from reef.core import LocalReef

        member = self.member()
        entered, release = threading.Event(), threading.Event()
        observe = self.driver.observe

        def slow(guest):
            if "guest-observation" in threading.current_thread().name or threading.current_thread().name == "reef-snapshot":
                entered.set()
                release.wait(5)
            return observe(guest)

        with self.serving() as client, patch.object(self.driver, "observe", side_effect=slow):
            try:
                launcher = LocalReef()
                launcher.root = self.root
                with patch.object(launcher, "_start", side_effect=AssertionError("second owner")):
                    ready = launcher._connect(lambda _: None)
                    self.assertEqual(ready["result"]["service"]["state"], "ready")
                    self.assertFalse(entered.is_set())
                bounded = CoreServiceClient(self.root, timeout_seconds=2)
                item = bounded.request("snapshot")["result"]["members"][0]
                self.assertEqual(item["member_id"], member)
                self.assertTrue(entered.is_set())
                self.assertEqual(item["habitat_observation"], "pending")
                self.assertEqual(item["habitat_state"], "unknown")
            finally:
                release.set()
            self.assertEqual(client.request("snapshot")["result"]["members"][0]["habitat_state"], "running")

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
