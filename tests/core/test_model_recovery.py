"""Core isolates an uncertain model turn without repeating it."""

from contextlib import closing
import errno
from functools import partial, update_wrapper
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired, ContextCompactionPolicy, DeepSeekResponsesModel, ModelStepError
from reef.core import CoreService
from reef.core._impl.api_keys import CoreApiKeyAccess
from reef.core._impl.api_providers import API_KEY_PROVIDERS, build_adapter_factory, protocol_for
from tests.brains._tls_peer import TLSPeer
from tests.core import test_runtime as fixtures
from tests.core import test_private_chat as chat
from tests.core import test_multi_human_service as people


class DirectRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    member = fixtures.CoreRuntimeTests.member
    reopen = fixtures.CoreRuntimeTests.reopen
    completed = chat.PrivateChatTests.completed

    def test_local_connection_recovers_after_refusal_without_resubmitting_the_prompt(self):
        sent = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                sent.append(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'data: {"id":"ok","choices":[{"delta":{"content":"Done"}}]}\n\ndata: [DONE]\n\n')

            def log_message(self, *args):
                pass

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False))
        server.server_bind()
        member = self.member(bind_account=False)
        self.core.register_api_key("local", "Custom", model="offline-test", auth_method="none",
            endpoint=f"http://127.0.0.1:{server.server_port}/v1/chat/completions")
        self.core.configure_request("local", max_retries=1, backoff_seconds=.05)
        self.core.bind_model(member, "local")
        original = uuid4().hex
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Answer once.")
            outcome = self.completed(service, original)["result"]["outcome"]
            self.assertEqual(outcome["operation_state"], "held", outcome)
            self.assertEqual(outcome["reason"], "model_connection_unavailable")
            server.server_activate()
            threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
            self.addCleanup(server.shutdown)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                result = self.core.brain(member, "lookup", operation_id=original)["result"]
                if result["operation_state"] == "completed":
                    break
                time.sleep(.05)
            self.assertEqual(result["operation_state"], "completed", result)
            self.assertEqual(len(sent), 1)

    def tls_route(self, peer, *, retries):
        member = self.member(bind_account=False)
        self.core.register_api_key("loop", "Custom", model="offline-test", auth_method="none",
            endpoint=peer.endpoint.replace("/responses", "/v1/chat/completions"))
        self.core.configure_request("loop", total_seconds=90, max_retries=retries, backoff_seconds=.05)
        self.core.bind_model(member, "loop")
        return member

    def test_tls_outage_preserves_one_turn_and_backoff_across_service_restart(self):
        complete = b'data: {"id":"ok","choices":[{"delta":{"content":"Done"}}]}\n\ndata: [DONE]\n\n'
        peer = TLSPeer(self, lambda _: complete, drops=4)
        member = self.tls_route(peer, retries=1)
        original = uuid4().hex
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Answer once.")
            outcome = self.completed(service, original)["result"]["outcome"]
            self.assertEqual((outcome["operation_state"], outcome["reason"]), ("held", "model_connection_unavailable"))
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                pending = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
                if pending and pending["attempt"] == 2:
                    break
                time.sleep(.05)
            self.assertEqual((pending["operation_id"], pending["attempt"]), (original, 2))
            self.assertEqual((len(peer.connections), peer.posts), (4, []))
        self.core = self.reopen()
        with CoreService(self.core) as service:
            self.assertEqual(service.request("snapshot")["result"]["members"][0]["activity_recovery"], pending)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                result = self.core.brain(member, "lookup", operation_id=original)["result"]
                if result["operation_state"] == "completed":
                    break
                time.sleep(.05)
            self.assertEqual((result["operation_state"], result["brain"]["turn_id"]), ("completed", original))
            self.assertEqual((len(peer.connections), len(peer.posts)), (5, 1))
            self.assertGreaterEqual(peer.connections[2] - peer.connections[1], 1.9)
            self.assertGreaterEqual(peer.connections[4] - peer.connections[3], 3.9)
            self.assertIn("Answer once.", str(peer.posts[0]["messages"]))

    def test_operator_stop_cancels_tls_recovery_across_restart(self):
        peer = TLSPeer(self, lambda _: None, drops=2)
        member = self.tls_route(peer, retries=1)
        original = uuid4().hex
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Answer once.")
            self.assertEqual(self.completed(service, original)["result"]["outcome"]["operation_state"], "held")
            pending = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertEqual(pending["operation_id"], original)
            stop = uuid4().hex
            service.request("activity_stop", member_id=member, operation_id=stop, target_operation_id=original)
            self.assertEqual(self.completed(service, stop)["result"]["outcome"]["operation_state"], "cancelled")
        self.core = self.reopen()
        with CoreService(self.core) as service:
            member_state, = service.request("snapshot")["result"]["members"]
            self.assertEqual(member_state["member_id"], member)
            self.assertIsNone(member_state["activity_recovery"])
            self.assertEqual(self.core.brain(member, "lookup", operation_id=original)["result"]["operation_state"],
                             "cancelled")
            self.assertEqual((len(peer.connections), peer.posts), (2, []))

    def test_zero_tls_retries_never_install_a_background_watch(self):
        peer = TLSPeer(self, lambda _: None)
        member = self.tls_route(peer, retries=0)
        original = uuid4().hex
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Once.")
            outcome = self.completed(service, original)["result"]["outcome"]
            self.assertEqual((outcome["operation_state"], outcome["reason"]), ("held", "model_connection_unavailable"))
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
        self.core = self.reopen()
        with CoreService(self.core) as service:
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
            self.assertEqual((len(peer.connections), peer.posts), (1, []))

    def test_http_responses_cannot_trigger_automatic_resubmission(self):
        delivered = []

        class Refusal(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                delivered.append(self.server.refusal)
                self.server.server_close()
                self.send_response(self.server.refusal)
                self.send_header("Content-Length", "0")
                self.send_header("Retry-After", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        with CoreService(self.core) as service:
            for status in (408, 503):
                with self.subTest(status=status), ThreadingHTTPServer(("127.0.0.1", 0), Refusal) as server:
                    server.refusal = status
                    server.timeout = 5
                    threading.Thread(target=server.handle_request, daemon=True).start()
                    connection = f"local-{status}"
                    member = self.member(name=f"User {status}", bind_account=False)
                    self.core.register_api_key(connection, "Custom", model="offline", auth_method="none",
                        endpoint=f"http://127.0.0.1:{server.server_port}/v1/chat/completions")
                    self.core.configure_request(connection, max_retries=1, backoff_seconds=.05)
                    self.core.bind_model(member, connection)
                    original = uuid4().hex
                    service.request("run", member_id=member, operation_id=original, objective="Respond once.")
                    outcome = self.completed(service, original)["result"]["outcome"]
                    self.assertEqual(outcome["operation_state"], "failed" if status == 408 else "unknown")
                    if status == 408:
                        self.assertEqual(outcome["reason"], "model_http_408")
                    snapshot = service.request("snapshot")["result"]["members"]
                    self.assertIsNone(next(m["activity_recovery"] for m in snapshot if m["member_id"] == member))
        self.assertEqual(delivered, [408, 503])

    def test_network_unreachable_before_connect_is_a_resumable_outage(self):
        member = self.member(bind_account=False)
        self.core.register_api_key("local", "Custom", model="offline-test", auth_method="none",
            endpoint="http://127.0.0.1:11434/v1/chat/completions")
        self.core.configure_request("local", max_retries=1, backoff_seconds=.05)
        self.core.bind_model(member, "local")
        original = uuid4().hex
        with CoreService(self.core) as service, patch("socket.socket.connect", side_effect=OSError(
                errno.ENETUNREACH, "Network unreachable")):
            service.request("run", member_id=member, operation_id=original, objective="Answer once.")
            outcome = self.completed(service, original)["result"]["outcome"]
            self.assertEqual(outcome["operation_state"], "held", outcome)
            self.assertEqual(outcome["reason"], "model_connection_unavailable")
            retry = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertEqual(retry["operation_id"], original)

    def test_suspending_the_creator_defers_background_recovery_without_exposing_their_turn(self):
        self.factories["decision_model"] = people._AllowAllDecisionModel()
        self.core = self.reopen()
        original = uuid4().hex
        with CoreService(self.core) as service:
            humans = people.MultiHumanServiceTests
            creator = humans._add_human(self, service, "Alice", 2001)
            other = humans._add_human(self, service, "Bob", 2002)
            call = partial(service.request_as, creator)
            humans._configure_human_mailbox(self, service, creator, "alice@example.com")
            _, member = humans._birth_member(self, service, creator, "Personal")
            for action in ("allocate", "start"):
                operation = uuid4().hex
                self.assertEqual(call(action, member_id=member, operation_id=operation)["status"], "known")
                self.assertEqual(self.completed(service, operation)["result"]["state"], "settled")
            self.assertEqual(call("connection_register", connection_id="personal", provider="Custom",
                protocol="openai-chat", endpoint="https://offline.invalid/v1/chat/completions",
                model="offline", auth_method="api_credentials")["status"], "known")
            self.assertEqual(call("connection_set_key", connection_id="personal", api_key="offline-test-key")
                             ["status"], "known")
            self.assertEqual(call("connection_set_default", expected_default=None, connection_id="personal")
                             ["status"], "known")
            self.core.configure_request("personal", max_retries=1, backoff_seconds=.05)
            with patch("socket.getaddrinfo", side_effect=socket.gaierror(socket.EAI_AGAIN, "Offline")):
                self.assertEqual(call("run", member_id=member, operation_id=original, objective="Once.")
                                 ["status"], "known")
                self.assertEqual(self.completed(service, original)["result"]["outcome"]["operation_state"], "held")
                current = call("snapshot")["result"]["members"][0]["activity_recovery"]
                self.assertEqual(current["operation_id"], original)
                self.assertNotIn(original, str(service.request_as(other, "snapshot")))
                self.assertEqual(service.request_as(other, "resume", member_id=member,
                    target_operation_id=original, operation_id=uuid4().hex)["reason"], "member_creator_required")
                service.request("human_suspend", human_id=creator, operation_id=uuid4().hex)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    paused = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
                    if paused and paused["next_check_ns"] > current["next_check_ns"]:
                        break
                    time.sleep(.1)
                self.assertGreater(paused["next_check_ns"], current["next_check_ns"])
                self.assertFalse(any(op["action"] == "resume" for op in service.request("snapshot")["result"]["operations"]))
                service.request("human_resume", human_id=creator, operation_id=uuid4().hex)
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    retry = call("snapshot")["result"]["members"][0]["activity_recovery"]
                    if retry and retry["attempt"] == 2:
                        break
                    time.sleep(.1)
                self.assertEqual(retry["attempt"], 2)
                self.assertEqual(retry["operation_id"], original)
                self.assertNotIn(original, str(service.request_as(other, "snapshot")))

    def test_interrupted_direct_protocols_keep_the_selected_route_and_allow_new_work(self):
        requests = []

        def disconnected(endpoint, *args, **kwargs):
            requests.append(endpoint.geturl())
            raise ConnectionResetError("fixture stream lost")

        def access(root, **options):
            route = self.core.connection(root.name)
            auth = route["auth_method"]
            factory = build_adapter_factory(protocol_for(route), route["endpoint"], auth_method=auth)
            adapter = update_wrapper(partial(factory, transport=disconnected), factory)
            client = CoreApiKeyAccess(root, **options, auth_method=auth, model_factory=adapter)
            client.endpoint = route["endpoint"]
            return client

        self.factories["api_model_access_factory"] = access
        self.core = self.reopen()
        member = self.member(bind_account=False)
        routes = [(preset.service_id, preset.provider, {
            "auth_method": preset.auth_method, "model": "offline-test"}) for preset in API_KEY_PROVIDERS]
        routes.extend(("custom-" + protocol, "Custom", {"model": "custom-test", "protocol": protocol,
                       "endpoint": "https://example.invalid/v1/" + path}) for protocol, path in (
            ("openai-chat", "chat/completions"), ("openai-responses", "responses"), ("anthropic", "messages")))
        routes.append(("local", "Custom", {"model": "local-test", "auth_method": "none",
                                           "endpoint": "http://127.0.0.1:11434/v1/chat/completions"}))
        with CoreService(self.core) as service:
            for number, (name, provider, options) in enumerate(routes):
                with self.subTest(connection=name, provider=provider):
                    self.core.register_api_key(name, provider, **options)
                    if options.get("auth_method") != "none":
                        self.core.model_access(name).set_key("offline-test-key")
                    before = service.request("read", member_id=member)["result"]
                    assigned = service.request("connection_assign", connection_id=name, member_id=member,
                        expected_generation=before["generation"], operation_id=uuid4().hex,
                        expected_version=self.core.member_account(member)["version"])
                    self.assertEqual(assigned["status"], "known", assigned)
                    op = uuid4().hex
                    command = dict(member_id=member, operation_id=op, objective="Independent request")
                    self.assertEqual(service.request("run", **command)["status"], "known")
                    receipt = self.completed(service, op)["result"]
                    self.assertTrue(requests, receipt)
                    self.assertEqual(requests[-1], self.core.connection(name)["endpoint"])
                    self.assertEqual(receipt["state"], "settled", receipt)
                    self.assertTrue(receipt["outcome"]["automatic"])
                    self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
                    current = self.core.brain(member, "read")["result"]["brain"]
                    self.assertEqual(current["connection"]["connection_id"], name)
                    self.assertEqual(current["generation"], before["generation"] + 2)
                    self.assertEqual(service.request("run", **command)["result"], receipt)
                    self.assertEqual(len(requests), number + 1)

    def test_lookup_does_not_observe_an_unknown_receipt_before_automatic_isolation(self):
        def disconnected(endpoint, *args, **kwargs):
            raise ConnectionResetError("fixture stream lost")

        def access(root, **options):
            route = self.core.connection(root.name)
            auth = route["auth_method"]
            factory = build_adapter_factory(protocol_for(route), route["endpoint"], auth_method=auth)
            adapter = update_wrapper(partial(factory, transport=disconnected), factory)
            client = CoreApiKeyAccess(root, **options, auth_method=auth, model_factory=adapter)
            client.endpoint = route["endpoint"]
            return client

        self.factories["api_model_access_factory"] = access
        self.core = self.reopen()
        member = self.member(bind_account=False)
        self.core.register_api_key("local", "Custom", model="local-test", auth_method="none",
                                   endpoint="http://127.0.0.1:11434/v1/chat/completions")
        with CoreService(self.core) as service:
            before = service.request("read", member_id=member)["result"]
            assigned = service.request("connection_assign", connection_id="local", member_id=member,
                expected_generation=before["generation"], operation_id=uuid4().hex,
                expected_version=self.core.member_account(member)["version"])
            self.assertEqual(assigned["status"], "known", assigned)
            persist = service._locked_receipts

            def yield_after_receipt(writer, after=None):
                result = persist(writer, after=after)
                # If isolation is deferred until after the receipt write
                # returns, lookup can observe the unfinished unknown turn.
                time.sleep(.05)
                return result

            service._locked_receipts = yield_after_receipt
            op = uuid4().hex
            self.assertEqual(service.request("run", member_id=member, operation_id=op,
                                             objective="Independent request")["status"], "known")
            receipt = self.completed(service, op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertTrue(receipt["outcome"]["automatic"], receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(receipt["outcome"]["reason"], "model_stream_unconfirmed")


class SubscriptionRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    member = fixtures.CoreRuntimeTests.member
    reopen = fixtures.CoreRuntimeTests.reopen
    completed = chat.PrivateChatTests.completed
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    @staticmethod
    def lost(request):
        raise ModelStepError("model_timeout", uncertain=True)

    def test_service_resume_of_held_foreground_subscription_recovers_the_exact_resume(self):
        member, op, resumed = self.member(), uuid4().hex, uuid4().hex

        def hold(request):
            raise AuthRequired("credential_required")

        self.steps.extend((hold, self.lost))
        held = self.core.brain(member, "run", operation_id=op, objective="Once")
        self.assertEqual(held["result"]["operation_state"], "auth_required", held)
        with CoreService(self.reopen()) as service:
            service.request("resume", member_id=member, operation_id=resumed)
            receipt = self.completed(service, resumed)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["target_operation_id"], op)
            self.assertTrue(receipt["outcome"]["automatic"])
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(len(self.model_requests), 2)

    def test_allocated_foreground_work_can_recover_without_reselecting_the_interrupted_activity(self):
        member, original, follow = self.member(), uuid4().hex, uuid4().hex
        self.steps.extend((self.lost, self.final("Independent work")))
        first = [{"member_id": member, "operation_id": original, "objective": "Selected task"}]
        command = uuid4().hex
        lost = self.core.allocate_activities(first, command)
        self.assertEqual(lost["result"]["activity"]["result"]["operation_state"], "unknown", lost)
        replay = self.core.allocate_activities(first, command)
        self.assertEqual(replay["result"]["activity"]["result"]["operation_state"], "unknown", replay)
        self.assertEqual(len(self.model_requests), 1)
        second = [{"member_id": member, "operation_id": follow, "objective": "New task"}]
        recovered = self.core.allocate_activities(second, uuid4().hex)
        self.assertEqual(recovered["status"], "known", recovered)
        outcome = recovered["result"]["activity"]["result"]
        self.assertEqual(outcome["operation_state"], "completed", outcome)
        self.assertEqual(outcome["brain"]["generation"], 2)
        self.assertEqual(len(self.model_requests), 2)

    def test_inflight_foreground_work_cannot_be_released_by_another_facade(self):
        from concurrent.futures import ThreadPoolExecutor
        member = self.member()
        entered, release = threading.Event(), threading.Event()

        def working(request):
            entered.set()
            self.assertTrue(release.wait(8))
            return self.final("Finished without interruption")

        self.steps.append(working)
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.core.brain, member, "run", operation_id=uuid4().hex, objective="First")
            try:
                self.assertTrue(entered.wait(5))
                observer = self.reopen()
                attempt = observer.brain(member, "run", operation_id=uuid4().hex, objective="Second")
                self.assertEqual(attempt["status"], "rejected", attempt)
                self.assertEqual(observer.brain(member, "read")["result"]["brain"]["generation"], 1)
                self.assertEqual(len(self.model_requests), 1)
            finally:
                release.set()
            self.assertEqual(result.result(timeout=5)["result"]["operation_state"], "completed")

    def test_foreground_subscription_releases_only_on_independent_work_and_preserves_the_original(self):
        member, op = self.member(), uuid4().hex
        self.steps.extend((self.lost, self.final("A separate request")))
        command = dict(operation_id=op, objective="Original")
        original = self.core.brain(member, "run", **command)
        self.assertEqual(original["result"]["operation_state"], "unknown", original)
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "run", **command)["result"], original["result"])
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        fresh = self.core.brain(member, "run", operation_id=uuid4().hex, objective="New work")
        self.assertEqual(fresh["result"]["operation_state"], "completed", fresh)
        self.assertEqual(len(self.model_requests), 2)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=op)["result"], original["result"])
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
        closed = next(a for a in self.core.resource_snapshot()["activities"] if a["operation_id"] == op)
        self.assertTrue(closed["automatic"])
        fence = self.core.brain(member, "lookup", operation_id=closed["fenced_by"])
        self.assertEqual(fence["result"]["previous_operation"]["operation_id"], op)

    def test_independent_service_run_can_follow_an_interrupted_foreground_subscription(self):
        member, op = self.member(), uuid4().hex
        self.steps.extend((self.lost, self.final("Independent service request")))
        first = self.core.brain(member, "run", operation_id=op, objective="Foreground")
        self.assertEqual(first["result"]["operation_state"], "unknown", first)
        with CoreService(self.reopen()) as service:
            fresh = uuid4().hex
            started = service.request("run", member_id=member, operation_id=fresh, objective="New input")
            self.assertEqual(started["status"], "known", started)
            receipt = self.completed(service, fresh)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            self.assertEqual(len(self.model_requests), 2)
            self.assertEqual(self.core.brain(member, "lookup", operation_id=op)["result"], first["result"])

    def test_service_recovers_a_foreground_claim_before_another_member_needs_the_account(self):
        member, other, op = self.member(), self.member("Second"), uuid4().hex
        self.steps.extend((self.lost, self.final("Separate request")))
        first = self.core.brain(member, "run", operation_id=op, objective="Interrupted")
        self.assertEqual(first["result"]["operation_state"], "unknown")
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(len(self.model_requests), 1)
            fresh = uuid4().hex
            started = service.request("run", member_id=other, operation_id=fresh, objective="New work")
            self.assertEqual(started["status"], "known", started)
            receipt = self.completed(service, fresh)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            self.assertEqual(len(self.model_requests), 2)
            self.assertEqual(self.core.brain(member, "lookup", operation_id=op)["result"], first["result"])

    def test_missing_service_receipt_does_not_prove_a_foreground_claim(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.lost)
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", member_id=member, operation_id=op, objective="Once")
            self.assertEqual(self.completed(service, op)["result"]["state"], "unknown")
        with closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
            db.execute("DELETE FROM receipts WHERE operation_id=?", (op,))
            db.commit()
        with CoreService(self.reopen()) as service:
            check = service.request("model_recovery_check", member_id=member, target_operation_id=op)
            self.assertEqual(check["status"], "rejected", check)
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 1)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
            self.assertEqual(len(self.model_requests), 1)

    def test_service_reconciles_lost_foreground_release_without_rotating_again(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.lost)
        self.core.brain(member, "run", operation_id=op, objective="Once")
        with closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
            db.execute("""CREATE TRIGGER lose_commit BEFORE INSERT ON grants WHEN new.state='ended'
                        BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
            fresh = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Independent")
            self.assertEqual(fresh["status"], "rejected", fresh)
            db.execute("DROP TRIGGER lose_commit")
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], 2)
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(len(self.model_requests), 1)

    def test_unrelated_rotation_cannot_release_a_foreground_account(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.lost)
        first = self.core.brain(member, "run", operation_id=op, objective="Once")
        original = first["result"]["brain"]
        changed = self.core.rotate_model(member, original["connection"]["connection_id"],
                                         original["generation"], uuid4().hex)
        self.assertEqual(changed["status"], "known", changed)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
            self.assertEqual(len(self.model_requests), 1)

    def test_foreground_may_not_bypass_manual_recovery_of_a_service_request(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.lost)
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", member_id=member, operation_id=op, objective="Once")
            self.assertEqual(self.completed(service, op)["result"]["state"], "unknown")
        fresh = self.reopen().brain(member, "run", operation_id=uuid4().hex, objective="Separate")
        self.assertEqual(fresh["status"], "rejected", fresh)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)

    def test_uncertain_compaction_after_settled_tools_is_isolated_without_resending(self):
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=32000,
            auto_compact_token_limit=4000, retained_history_tokens=1000))
        member, op = self.member(), uuid4().hex

        def large(request):
            result = self.choose("memories.catalog", {}, "directory")(request)
            result["output"].extend(self.final("x" * 18000)["output"])
            result["usage"] = {"input_tokens": 20, "output_tokens": 4000}
            return result

        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"), large,
                           self.lost, self.final("New work")))
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=op, objective="Summarize this turn")
            receipt = self.completed(service, op)["result"]
            self.assertEqual(len(self.model_requests), 3, receipt)
            self.assertFalse(self.model_requests[-1].get("tools"))
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertTrue(receipt["outcome"]["automatic"])
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            fresh = uuid4().hex
            service.request("run", member_id=member, operation_id=fresh, objective="New work")
            result = self.completed(service, fresh)["result"]
            self.assertEqual(result["outcome"]["operation_state"], "completed", result)
            self.assertEqual(len(self.model_requests), 4)

    def test_mismatched_account_version_keeps_the_original_owner_across_restart(self):
        member, op = self.member(), uuid4().hex
        self.steps.append(self.lost)
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", member_id=member, operation_id=op, objective="Once")
            receipt = self.completed(service, op)["result"]
            self.assertEqual(receipt["state"], "unknown")
            generation = service.request("read", member_id=member)["result"]["generation"]
        receipt["outcome"]["account_binding"]["version"] += 1
        with closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
            db.execute("UPDATE receipts SET outcome=? WHERE operation_id=?", (json.dumps(receipt["outcome"]), op))
            db.commit()
        with CoreService(self.reopen()) as service:
            checked = service.request("model_recovery_check", member_id=member, target_operation_id=op)
            self.assertEqual(checked["reason"], "model_recovery_unavailable", checked)
            self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "unknown")
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], generation)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
            self.assertEqual(len(self.model_requests), 1)


class DeepSeekRecoveryTests(unittest.TestCase):
    member = fixtures.CoreRuntimeTests.member
    reopen = fixtures.CoreRuntimeTests.reopen
    completed = chat.PrivateChatTests.completed

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        self.sent = []

        def model(broker, **options):
            return DeepSeekResponsesModel(broker, transport=self.exchange, **options)

        def access(root, **options):
            return CoreApiKeyAccess(root, model_factory=model, **options)

        self.factories["api_model_access_factory"] = access
        self.core = self.reopen()
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("offline-test-key")
        self.target = self.member(bind_account=False)
        self.core.bind_model(self.target, "deepseek-flash")

    def exchange(self, endpoint, body, *args, **kwargs):
        payload = json.loads(body)
        standalone = "This is your one-time wake notice" in str(payload)
        if standalone and not self.consume_startup_steps:
            self.startup_requests.append(payload)
            response = {"id": "resp_startup", "status": "completed",
                        **fixtures.CoreRuntimeTests.final("Rest")}
            return 200, ("event: response.completed\ndata: " + json.dumps({
                "type": "response.completed", "response": response}) + "\n\n").encode()
        self.sent.append(payload)
        if standalone:
            self.startup_requests.append(payload)
        if len(self.sent) == 1:
            return 200, b'event: response.created\ndata: {"type":"response.created"}\n\n'
        response = {"id": "resp_second", "status": "completed",
                    **fixtures.CoreRuntimeTests.final("Finished an independent request")}
        return 200, ("event: response.completed\ndata: " + json.dumps({
            "type": "response.completed", "response": response}) + "\n\n").encode()

    def interrupt_stream(self, service):
        self.chat = service.request("conversation_open", member_id=self.target,
            operation_id=uuid4().hex)["result"]["conversation_id"]
        saved = service.request("conversation_send", conversation_id=self.chat,
            body="First private question", operation_id=uuid4().hex)
        self.original = saved["result"]["wake"]["operation_id"]
        receipt = self.completed(service, self.original)["result"]
        self.assertEqual(receipt["state"], "unknown", receipt)
        self.assertEqual(receipt["outcome"]["reason"], "model_stream_unconfirmed", receipt)
        self.assertEqual(len(self.sent), 1)
        return {"member_id": self.target, "target_operation_id": self.original}

    def hold_for_resume(self):
        exchange = self.exchange
        def hold(*args, **kwargs):
            self.exchange = exchange
            return 429, b"{}"
        self.exchange = hold
        op = uuid4().hex
        first = self.core.brain(self.target, "run", operation_id=op, objective="Pause this task")
        self.assertEqual(first["result"]["operation_state"], "held", first)
        return op

    def test_brief_api_grant_collision_does_not_repeat_an_interrupted_stream(self):
        op = uuid4().hex
        args = dict(member_id=self.target, operation_id=op, objective="One API request")
        ledger = self.core._resources
        grant = ledger.admit_api_key
        attempts = []

        def collide_once(member, original, **options):
            if original == op:
                attempts.append(original)
                if len(attempts) == 1:
                    with closing(sqlite3.connect(ledger.path)) as writer:
                        writer.execute("BEGIN IMMEDIATE")
                        return grant(member, original, **options)
            return grant(member, original, **options)

        with CoreService(self.core) as service:
            with patch.object(ledger, "admit_api_key", side_effect=collide_once):
                result = service.request("run", **args)
            self.assertEqual(result["result"]["state"], "accepted", result)
            self.assertEqual(attempts, [op, op])
            receipt = self.completed(service, op)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown", receipt)
            self.assertEqual(service.request("run", **args)["result"], receipt)
        self.assertEqual(len(self.sent), 1)

    def test_service_can_resume_an_exact_foreground_api_turn_after_key_restoration(self):
        access = self.core.model_access("deepseek-flash")
        access.remove_key()
        original = uuid4().hex
        paused = self.core.brain(self.target, "run", operation_id=original, objective="Pause for key")
        self.assertEqual(paused["result"]["operation_state"], "auth_required", paused)
        self.assertEqual(self.sent, [])
        access.set_key("offline-test-key")
        with CoreService(self.reopen()) as service:
            resume = uuid4().hex
            service.request("resume", member_id=self.target, operation_id=resume)
            receipt = self.completed(service, resume)["result"]
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertTrue(receipt["outcome"].get("automatic"), receipt)
            self.assertEqual(len(self.sent), 1)

    def test_temporary_worker_denial_does_not_consume_a_foreground_api_resume(self):
        original = self.hold_for_resume()
        with CoreService(self.core) as service:
            with patch.object(self.core._resources, "_worker_reason", return_value="local_capacity_busy"):
                failed = uuid4().hex
                service.request("resume", member_id=self.target, operation_id=failed)
                denial = self.completed(service, failed)["result"]
                self.assertEqual(denial["outcome"]["reason"], "local_capacity_busy", denial)
            self.assertEqual(self.sent, [])
            retry = uuid4().hex
            service.request("resume", member_id=self.target, operation_id=retry)
            receipt = self.completed(service, retry)["result"]
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertTrue(receipt["outcome"].get("automatic"), receipt)
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(service.request("lookup", operation_id=failed)["result"], denial)

    def test_service_resume_of_a_foreground_api_call_acquires_a_recoverable_claim(self):
        original = self.hold_for_resume()
        with CoreService(self.reopen()) as service:
            resume = uuid4().hex
            service.request("resume", member_id=self.target, operation_id=resume)
            receipt = self.completed(service, resume)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertTrue(receipt["outcome"]["automatic"])
            self.assertEqual(len(self.sent), 1)

    def test_foreground_call_cannot_bypass_the_unconfirmed_service_resume(self):
        original = self.hold_for_resume()
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            resume = uuid4().hex
            service.request("resume", member_id=self.target, operation_id=resume)
            self.assertEqual(self.completed(service, resume)["result"]["state"], "unknown")
        blocked = self.reopen().brain(self.target, "run", operation_id=uuid4().hex, objective="Independent")
        self.assertEqual(blocked["status"], "rejected", blocked)
        with CoreService(self.reopen()) as service:
            verified = service.request("lookup", operation_id=resume)["result"]
            self.assertEqual(verified["state"], "settled", verified)
            self.assertEqual(verified["outcome"]["target_operation_id"], original)
            self.assertTrue(verified["outcome"]["automatic"])
            self.assertEqual(len(self.sent), 1)

    def test_foreground_direct_calls_keep_unknown_receipts_and_accept_independent_work(self):
        command = dict(operation_id=uuid4().hex, objective="Original")
        original = self.core.brain(self.target, "run", **command)
        self.assertEqual(original["result"]["operation_state"], "unknown", original)
        self.core = self.reopen()
        self.assertEqual(self.core.brain(self.target, "run", **command)["result"], original["result"])
        self.assertEqual(len(self.sent), 1)
        fresh = self.core.brain(self.target, "run", operation_id=uuid4().hex, objective="New work")
        self.assertEqual(fresh["result"]["operation_state"], "completed", fresh)
        self.assertEqual(fresh["result"]["brain"]["generation"], original["result"]["brain"]["generation"] + 1)
        lookup = self.core.brain(self.target, "lookup", operation_id=command["operation_id"])
        self.assertEqual(lookup["result"], original["result"])
        self.assertEqual(len(self.sent), 2)

    def test_service_run_after_an_interrupted_foreground_direct_turn_uses_the_new_generation(self):
        op = uuid4().hex
        first = self.core.brain(self.target, "run", operation_id=op, objective="Foreground")
        self.assertEqual(first["result"]["operation_state"], "unknown", first)
        with CoreService(self.reopen()) as service:
            fresh = uuid4().hex
            started = service.request("run", member_id=self.target, operation_id=fresh, objective="Independent")
            self.assertEqual(started["status"], "known", started)
            receipt = self.completed(service, fresh)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            self.assertEqual(len(self.sent), 2)
            self.assertEqual(self.core.brain(self.target, "lookup", operation_id=op)["result"], first["result"])

    def test_lost_stream_is_isolated_before_the_next_message_without_replay(self):
        with CoreService(self.core) as service:
            chat = service.request("conversation_open", member_id=self.target,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            sent = service.request("conversation_send", conversation_id=chat,
                body="First private question", operation_id=uuid4().hex)
            original = sent["result"]["wake"]["operation_id"]
            receipt = self.completed(service, original)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(receipt["outcome"]["reason"], "model_stream_unconfirmed")
            control = service.request("lookup", operation_id=receipt["outcome"]["fenced_by"])["result"]
            self.assertTrue(control["outcome"]["automatic"])
            self.assertEqual(control["outcome"]["target_operation_id"], original)
            self.assertEqual(len(self.sent), 1)
            page = service.request("conversation_history", conversation_id=chat, before=0, limit=32)
            wake = page["result"]["messages"][0]["wake"]
            self.assertEqual(wake["activity_state"], "isolated")
            self.assertTrue(wake["automatic"])
            follow = service.request("conversation_send", conversation_id=chat,
                body="Independent request", operation_id=uuid4().hex)
            fresh = follow["result"]["wake"]
            self.assertEqual(fresh["state"], "admitted", follow)
            result = self.completed(service, fresh["operation_id"])
            self.assertEqual(result["result"]["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.sent), 2)

    def test_concurrent_workers_can_recheck_api_and_subscription_grants_without_losing_either(self):
        from reef.core._impl import activity

        # The unrelated member must not have an independent startup wake.
        service = self.enterContext(CoreService(self.core))
        # Two running guest fixtures and two workers need additional host CPU slots.
        from reef.core._impl import measurements
        _, source, memory = measurements._cpu_memory()
        self.enterContext(patch.object(measurements, "_cpu_memory", return_value=(8, source, memory)))
        other = self.member("Second")
        self.steps.append(fixtures.CoreRuntimeTests.final("Independent result"))
        both_reserved = threading.Barrier(2)
        reserve = activity.reserve

        def align_workers(core, member, operation, *args, **kwargs):
            if core._resources.owner(member):
                # Both service workers have a reservation. Exercise concurrent
                # validation before either worker can claim or send anything.
                both_reserved.wait(5)
            return reserve(core, member, operation, *args, **kwargs)

        with patch.object(activity, "reserve", side_effect=align_workers):
            first, second = uuid4().hex, uuid4().hex
            for target, op in ((self.target, first), (other, second)):
                accepted = service.request("run", member_id=target, operation_id=op, objective="Once")
                self.assertEqual(accepted["status"], "known", accepted)
            api = self.completed(service, first)["result"]
            subscription = self.completed(service, second)["result"]
            self.assertTrue(api["outcome"].get("automatic"), api)
            self.assertEqual(subscription["outcome"].get("operation_state"), "completed", subscription)
            occupancy = self.core.resource_snapshot()["occupancy"]
            self.assertEqual((occupancy["workers"], occupancy["account_owners"]), (0, 0))
            self.assertEqual((len(self.sent), len(self.model_requests)), (1, 1))

    def test_initial_binding_can_overlap_another_members_service_admission(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from reef.core._impl import activity

        service = self.enterContext(CoreService(self.core))
        # Two running guest fixtures and two workers need additional host CPU slots.
        from reef.core._impl import measurements
        _, source, memory = measurements._cpu_memory()
        self.enterContext(patch.object(measurements, "_cpu_memory", return_value=(8, source, memory)))
        other = self.member("First use")
        self.steps.append(fixtures.CoreRuntimeTests.final("Independent result"))
        binding, waiting, release = threading.Event(), threading.Event(), threading.Event()
        admit_memory = self.core._memory_binding_admission
        reserve = activity.reserve

        @contextmanager
        def pause_binding(member):
            with admit_memory(member):
                if member == other:
                    binding.set()
                    self.assertTrue(release.wait(5))
                yield

        def observe_admission(core, member, *args, **kwargs):
            if member == self.target:
                waiting.set()
            return reserve(core, member, *args, **kwargs)

        with ThreadPoolExecutor(1) as pool, \
                patch.object(self.core, "_memory_binding_admission", pause_binding), \
                patch.object(activity, "reserve", side_effect=observe_admission):
            first, second = uuid4().hex, uuid4().hex
            try:
                service.request("run", member_id=other, operation_id=first, objective="First task")
                self.assertTrue(binding.wait(5))
                api = pool.submit(service.request, "run", member_id=self.target,
                                  operation_id=second, objective="Separate task")
                self.assertTrue(waiting.wait(5))
                with self.assertRaises(TimeoutError):
                    api.result(timeout=.1)
            finally:
                release.set()
            self.assertEqual(api.result(timeout=5)["status"], "known")
            self.assertEqual(self.completed(service, first)["result"]["outcome"]["operation_state"], "completed")
            self.assertTrue(self.completed(service, second)["result"]["outcome"]["automatic"])
            self.assertEqual((len(self.sent), len(self.model_requests)), (1, 1))

    def test_startup_isolates_an_existing_unconfirmed_stream_without_a_second_prompt(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            self.interrupt_stream(service)
            before = service.request("read", member_id=self.target)["result"]["generation"]
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=self.original)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertTrue(receipt["outcome"]["automatic"])
            service.poll_startup_wakes()
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"], before + 1)
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["restart_recovery"])
            self.assertEqual(len(self.sent), 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=self.original)["result"], receipt)
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"], before + 1)
        self.assertEqual(len(self.sent), 1)

    def test_review_correlates_the_original_and_does_not_dispatch(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            refused = service.request("conversation_send", conversation_id=self.chat,
                body="Next question", operation_id=uuid4().hex)
            self.assertEqual(refused["result"]["wake"]["reason"], "original_operation_unresolved")
            check = service.request("model_recovery_check", **args)
            self.assertEqual(check["status"], "known", check)
            review = check["result"]
            self.assertEqual(review["target_operation_id"], self.original)
            self.assertEqual(review["provider"], "DeepSeek")
            self.assertEqual(review["reason"], "model_stream_unconfirmed")
            self.assertEqual(review["model_requests"], 1)
            occupancy = service.request("resources")["result"]["occupancy"]
            self.assertEqual(occupancy["unresolved"], 1)
            self.assertEqual(occupancy["account_owners"], 0)
            self.assertEqual(len(review["confirmation"]), 64)
            self.assertNotIn("First private question", str(review))
            self.assertNotIn("offline-test-key", str(review))
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(service.request("model_recovery_check", member_id=self.target,
                target_operation_id=uuid4().hex)["status"], "rejected")

    def test_confirmation_is_bound_to_one_turn_and_allows_only_new_work(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            checked = service.request("model_recovery_check", **args)["result"]
            command = {**args, "operation_id": uuid4().hex, "confirmation": checked["confirmation"]}
            stale = {**command, "operation_id": uuid4().hex, "confirmation": "0" * 64}
            self.assertEqual(service.request("model_recovery_fence", **stale)["reason"],
                             "model_recovery_changed")
            applied = service.request("model_recovery_fence", **command)
            self.assertEqual(applied["status"], "known", applied)
            self.assertEqual(applied["result"]["outcome"]["generation"], checked["generation"] + 1)
            self.assertEqual(len(self.sent), 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(applied, service.request("model_recovery_fence", **command))
            self.assertEqual(applied, service.request("lookup", operation_id=command["operation_id"]))
            prior = service.request("lookup", operation_id=self.original)["result"]["outcome"]
            self.assertEqual(prior["operation_state"], "unknown")
            self.assertEqual(prior["reason"], "model_stream_unconfirmed")
            self.assertEqual(prior["fenced_by"], command["operation_id"])
            self.assertEqual(service.request("model_recovery_fence",
                **{**command, "operation_id": uuid4().hex})["status"], "rejected")
            self.assertEqual(len(self.sent), 1)
            fresh = service.request("conversation_send", conversation_id=self.chat,
                body="An independent question", operation_id=uuid4().hex)
            next_wake = fresh["result"]["wake"]
            self.assertEqual(next_wake["state"], "admitted", fresh)
            result = self.completed(service, next_wake["operation_id"])
            self.assertEqual(result["result"]["outcome"]["operation_state"], "completed", result)
            self.assertEqual(len(self.sent), 2)
            self.assertIn("An independent question", str(self.sent[-1]))
            page = service.request("conversation_history", conversation_id=self.chat, before=0, limit=32)
            self.assertEqual(page["result"]["messages"][0]["wake"]["activity_state"], "isolated")
        old = self.reopen().brain(self.target, "lookup", operation_id=self.original)
        self.assertEqual(old["result"]["operation_state"], "unknown")
        self.assertEqual(old["result"]["brain"]["generation"], checked["generation"])

    def test_history_tracks_a_resumed_activity_and_isolation_by_its_original_id(self):
        entered, release = threading.Event(), threading.Event()
        exchange = self.exchange

        def controlled(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                return 429, b"{}"
            if not release.wait(5):
                raise AssertionError("Test did not release the resumed step")
            return exchange(*args, **kwargs)

        self.exchange = controlled
        with CoreService(self.core) as service:
            chat_id = service.request("conversation_open", member_id=self.target,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            saved = service.request("conversation_send", conversation_id=chat_id, body="Resume once",
                operation_id=uuid4().hex)
            original = saved["result"]["wake"]["operation_id"]
            def history():
                page = service.request("conversation_history", conversation_id=chat_id, before=0, limit=32)
                return page["result"]["messages"][0]["wake"]
            first = self.completed(service, original)["result"]
            self.assertEqual(first["outcome"]["operation_state"], "held", first)
            self.assertEqual(history()["activity_state"], "held")
            resume = uuid4().hex
            try:
                accepted = service.request("resume", member_id=self.target, operation_id=resume)
                self.assertEqual(accepted["status"], "known", accepted)
                self.assertIn(history()["activity_state"], {"accepted", "running"})
                self.assertIsNone(history()["reason"])
            finally:
                release.set()
            resumed = self.completed(service, resume)["result"]
            self.assertEqual(resumed["state"], "settled", resumed)
            self.assertEqual(history()["reason"], "model_stream_unconfirmed")
            self.assertEqual(history()["activity_state"], "isolated")
            self.assertTrue(history()["automatic"])
            control = service.request("lookup", operation_id=resumed["outcome"]["fenced_by"])["result"]
            self.assertEqual(control["outcome"]["target_operation_id"], original)
            self.assertEqual(service.request("lookup", operation_id=original)["result"], first)
            self.assertEqual(resumed["outcome"]["operation_state"], "unknown")
            self.assertEqual(len(self.sent), 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(history()["activity_state"], "isolated")

    def test_startup_invitation_can_be_isolated_without_replaying_the_wake(self):
        self.consume_startup_steps = True
        with CoreService(self.core) as service:
            service.poll_startup_wakes()
            original = self.core.startup_wake(self.target)["operation_id"]
            first = self.completed(service, original)
            self.assertEqual(first["result"]["state"], "settled", first)
            self.assertEqual(first["result"]["outcome"]["operation_state"], "unknown")
            self.assertTrue(first["result"]["outcome"]["automatic"])
            service.poll_startup_wakes()
            self.assertEqual(len(self.sent), 1)
            task = uuid4().hex
            fresh = service.request("run", member_id=self.target, operation_id=task, objective="New request")
            self.assertEqual(fresh["status"], "known", fresh)
            self.assertEqual(self.completed(service, task)["result"]["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.sent), 2)

    def test_unsettled_tool_or_second_request_blocks_isolation_even_with_a_previous_review(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            review = service.request("model_recovery_check", **args)["result"]
            with closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
                for kind, state in (("tool", "active"), ("model", "unknown")):
                    with self.subTest(kind=kind):
                        effect = uuid4().hex
                        db.execute("INSERT INTO dispatches VALUES (?,?,?,?)", (self.original, effect, kind, state))
                        db.commit()
                        self.assertEqual(service.request("model_recovery_check", **args)["reason"],
                                         "effects_unresolved")
                        result = service.request("model_recovery_fence", **args, operation_id=uuid4().hex,
                                                 confirmation=review["confirmation"])
                        self.assertEqual(result["reason"], "effects_unresolved")
                        db.execute("DELETE FROM dispatches WHERE dispatch_id=?", (effect,))
                        db.commit()
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"],
                             review["generation"])

    def test_malformed_or_contradictory_receipts_never_allow_isolation(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            outcome = service.request("lookup", operation_id=self.original)["result"]["outcome"]
        invalid = [("unknown", {**outcome, "generation": 9}),
                   ("unknown", {**outcome, "turn_id": uuid4().hex}),
                   ("settled", {**outcome, "operation_state": "held", "brain_state": "held"}),
                   ("unknown", []), ("unknown", None), ("unknown", 9),
                   ("running", False), ("running", {"turn_id": uuid4().hex}),
                   ("accepted", {"generation": 5}), ("running", {"target_operation_id": 3})]
        for state, value in invalid:
            with self.subTest(state=state, outcome=value):
                with closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
                    db.execute("UPDATE receipts SET state=?,outcome=? WHERE operation_id=?",
                               (state, json.dumps(value), self.original))
                    db.commit()
                with CoreService(self.reopen()) as service:
                    check = service.request("model_recovery_check", **args)
                    self.assertEqual(check["status"], "rejected", check)
                    generation = service.request("read", member_id=self.target)["result"]["generation"]
                    self.assertEqual(generation, outcome["generation"])
                    self.assertEqual(len(self.sent), 1)

    def test_a_different_uncertain_dispatch_cannot_release_the_original_turn_at_startup(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            generation = service.request("read", member_id=self.target)["result"]["generation"]
        with closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
            db.execute("UPDATE dispatches SET dispatch_id=? WHERE operation_id=?", (uuid4().hex, self.original))
            db.commit()
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"], generation)
            self.assertEqual(service.request("model_recovery_check", **args)["reason"], "effects_unresolved")
            blocked = service.request("run", member_id=self.target, operation_id=uuid4().hex, objective="Fresh")
            self.assertEqual(blocked["reason"], "original_operation_unresolved")
            self.assertEqual(len(self.sent), 1)

    def test_interruption_before_rotation_only_allows_lookup_of_the_pending_control(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            review = service.request("model_recovery_check", **args)["result"]
            control = uuid4().hex
            with patch.object(self.core, "rotate_model", side_effect=OSError("interrupted handoff")):
                lost = service.request("model_recovery_fence", **args, operation_id=control,
                                       confirmation=review["confirmation"])
            self.assertEqual(lost["status"], "unknown", lost)
            pending = service.request("model_recovery_check", **args)
            self.assertEqual(pending["reason"], "model_recovery_pending", pending)
            self.assertEqual(pending["result"], {**args, "operation_id": control})
            retry = service.request("model_recovery_fence", **args, operation_id=uuid4().hex,
                                    confirmation=review["confirmation"])
            self.assertEqual(retry["status"], "rejected", retry)
            self.assertEqual(retry["reason"], "model_recovery_pending")
            receipt = service.request("lookup", operation_id=control)["result"]
            self.assertEqual(receipt["state"], "refused", receipt)
            self.assertEqual(receipt["outcome"]["reason"], "model_rotation_not_applied")
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"],
                             review["generation"])
            self.assertEqual(service.request("model_recovery_check", **args)["status"], "known")
            self.assertEqual(len(self.sent), 1)

    def test_operator_stop_prevents_deferred_automatic_isolation(self):
        with CoreService(self.core) as service, closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
            db.execute("""CREATE TRIGGER lose_journal BEFORE INSERT ON receipts WHEN new.action='model_recovery_fence'
                        BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
            args = self.interrupt_stream(service)
            stop = uuid4().hex
            service.request("activity_stop", **args, operation_id=stop)
            self.completed(service, stop)
            db.execute("DROP TRIGGER lose_journal")
            # Let maintenance pass the first retry window while the service stays open.
            tick = threading.Event()
            with patch.object(service, "poll_autonomy", side_effect=tick.set):
                for _ in range(2):
                    self.assertTrue(tick.wait(4))
                    tick.clear()
            receipt = service.request("lookup", operation_id=self.original)["result"]
            self.assertEqual(receipt["state"], "unknown", receipt)
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=self.original)["result"]
            self.assertEqual(receipt["state"], "unknown", receipt)
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"], 1)
            self.assertEqual(len(self.sent), 1)

    def test_automatic_isolation_repairs_a_lost_worker_receipt_without_a_restart(self):
        with CoreService(self.core) as service, closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
            db.execute("""CREATE TRIGGER lose_receipt BEFORE UPDATE ON receipts
                        WHEN new.action='run' AND new.state='unknown'
                        BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
            self.original = uuid4().hex
            finished, perform = threading.Event(), service._perform

            def worker(*args):
                perform(*args)
                finished.set()

            with patch.object(service, "_perform", worker):
                request = service.request("run", member_id=self.target, operation_id=self.original, objective="Once")
                self.assertEqual(request["status"], "known", request)
                self.assertTrue(finished.wait(5))
            db.execute("DROP TRIGGER lose_receipt")
            self.assert_automatically_isolated(service, 2)
            receipt = service.request("lookup", operation_id=self.original)["result"]
            self.assertEqual(receipt["outcome"]["reason"], "model_stream_unconfirmed")

    def test_a_temporary_loss_of_the_dispatch_observation_does_not_require_a_restart(self):
        with CoreService(self.core) as service, closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
            db.execute("""CREATE TRIGGER lose_dispatch BEFORE UPDATE ON dispatches WHEN new.state='unknown'
                        BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
            op = uuid4().hex
            accepted = service.request("run", member_id=self.target, operation_id=op, objective="Offline once")
            self.assertEqual(accepted["status"], "known", accepted)
            outcome = self.completed(service, op)["result"]
            self.assertEqual(outcome["state"], "unknown", outcome)
            self.original = op
            db.execute("DROP TRIGGER lose_dispatch")
            self.assert_automatically_isolated(service, outcome["outcome"]["generation"] + 1)

    def test_automatic_isolation_repairs_a_lost_handoff_without_an_operator_or_restart(self):
        with CoreService(self.core) as service:
            with patch.object(self.core, "rotate_model", side_effect=OSError("interrupted handoff")) as rotate:
                self.interrupt_stream(service)
                generation = service.request("read", member_id=self.target)["result"]["generation"]
                first = rotate.call_args.args[-1]
            self.assert_automatically_isolated(service, generation + 1)
            failed = service.request("lookup", operation_id=first)["result"]
            self.assertEqual(failed["state"], "refused")
            self.assertEqual(failed["outcome"]["reason"], "model_rotation_not_applied")

    def test_automatic_isolation_rechecks_after_local_journal_becomes_available(self):
        with CoreService(self.core) as service, closing(sqlite3.connect(self.root / "service" / "receipts.sqlite3")) as db:
            db.execute("""CREATE TRIGGER lose_journal BEFORE INSERT ON receipts WHEN new.action='model_recovery_fence'
                        BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
            self.interrupt_stream(service)
            generation = service.request("read", member_id=self.target)["result"]["generation"]
            db.execute("DROP TRIGGER lose_journal")
            self.assert_automatically_isolated(service, generation + 1)

    def test_automatic_isolation_retries_a_local_fence_storage_error(self):
        with CoreService(self.core) as service, closing(sqlite3.connect(self.root / "harness" / "harness.sqlite")) as db:
            db.execute("""CREATE TRIGGER unavailable BEFORE INSERT ON interruptions
                        BEGIN SELECT RAISE(ABORT, 'temporary failure'); END""")
            self.interrupt_stream(service)
            db.execute("DROP TRIGGER unavailable")
            self.assert_automatically_isolated(service, 2)

    def test_automatic_isolation_repairs_a_lost_local_commit_without_an_operator_or_restart(self):
        with CoreService(self.core) as service, closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
            db.execute("""CREATE TRIGGER lose_commit BEFORE INSERT ON grants WHEN new.state='ended'
                        BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
            self.interrupt_stream(service)
            generation = service.request("read", member_id=self.target)["result"]["generation"]
            db.execute("DROP TRIGGER lose_commit")
            with patch("shutil.disk_usage") as usage:
                usage.return_value.free = 1024
                self.assert_automatically_isolated(service, generation)

    def assert_automatically_isolated(self, service, generation):
        deadline = time.monotonic() + 6
        receipt = None
        while time.monotonic() < deadline:
            # A busy or not-yet-visible lookup has no receipt body. Keep
            # waiting for the original isolation instead of treating that as
            # a settled result.
            receipt = service.request("lookup", operation_id=self.original).get("result")
            if receipt and receipt.get("state") == "settled":
                break
            time.sleep(.03)
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt["state"], "settled", receipt)
        self.assertTrue(receipt["outcome"]["automatic"])
        self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"], generation)
        self.assertEqual(len(self.sent), 1)

    def test_lost_resource_commit_reconciles_only_the_recorded_rotation_at_restart(self):
        with CoreService(self.core, auto_isolate_models=False) as service:
            args = self.interrupt_stream(service)
            checked = service.request("model_recovery_check", **args)["result"]
            command = {**args, "operation_id": uuid4().hex, "confirmation": checked["confirmation"]}
            # Fail the resource commit after the brain has durably fenced the old generation.
            with closing(sqlite3.connect(self.root / "resources" / "ledger.sqlite3")) as db:
                db.execute("""CREATE TRIGGER lose_commit BEFORE INSERT ON grants WHEN new.state='ended'
                            BEGIN SELECT RAISE(ABORT, 'fixture unavailable'); END""")
                lost = service.request("model_recovery_fence", **command)
                self.assertEqual(lost["status"], "unknown", lost)
                db.execute("DROP TRIGGER lose_commit")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=command["operation_id"])["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["generation"], checked["generation"] + 1)
            self.assertEqual(len(self.sent), 1)
            original = service.request("lookup", operation_id=self.original)["result"]
            self.assertEqual(original["outcome"]["operation_state"], "unknown")
            self.assertEqual(original["outcome"]["fenced_by"], command["operation_id"])
            self.assertEqual(service.request("read", member_id=self.target)["result"]["generation"],
                             checked["generation"] + 1)
