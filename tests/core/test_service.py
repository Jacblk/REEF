"""The desktop service keeps execution independent of a client's connection."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures


class CoreServiceTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_waiting_for_model_admission_cannot_outlive_the_control_wait(self):
        member, op = self.member(), uuid4().hex
        with CoreService(self.core) as service, ThreadPoolExecutor(1) as pool:
            with self.core._model_admission_lock, patch("reef.core._impl.service._CONTROL_WAIT_SECONDS", .55):
                submitted = pool.submit(service.request, "run", member_id=member, operation_id=op,
                                        objective="Do not dispatch while admission is locked")
                reply = submitted.result(timeout=1)
                self.assertEqual(reply["status"], "unknown", reply)
            self.assertEqual(self.model_requests, [])

    def test_brief_brain_commit_during_reservation_keeps_the_admitted_operation(self):
        from reef.core._impl import activity
        from tests.core.test_private_chat import PrivateChatTests

        member, op = self.member(), uuid4().hex
        self.steps.append(self.final("Only once"))
        reserve = activity.reserve
        waiting, release = threading.Event(), threading.Event()

        def pause(core, *args, **options):
            if not waiting.is_set():
                waiting.set()
                self.assertTrue(release.wait(3))
            return reserve(core, *args, **options)

        def write():
            self.assertTrue(waiting.wait(3))
            with closing(sqlite3.connect(self.root / "brains" / "brains.sqlite")) as writer:
                writer.execute("BEGIN EXCLUSIVE")
                release.set()
                time.sleep(.15)
                writer.commit()

        with CoreService(self.core) as service, patch.object(activity, "reserve", side_effect=pause):
            with ThreadPoolExecutor(1) as pool:
                writing = pool.submit(write)
                admitted = service.request("run", member_id=member, operation_id=op, objective="Original demand")
                writing.result()
            self.assertEqual(admitted["status"], "known", admitted)
            final = PrivateChatTests.completed(self, service, op)["result"]
            self.assertEqual(final["outcome"].get("operation_state"), "completed", final)
            self.assertEqual(len(self.model_requests), 1)

    def test_failed_completion_receipt_blocks_new_activity_until_reconciliation(self):
        member_id, operation_id = self.member(), uuid4().hex
        self.steps.append(self.final("Finished once"))
        service = CoreService(self.core)
        update = service._update

        def fail_completion(db, op, member, state, outcome, now=None):
            if state == "settled":
                raise sqlite3.OperationalError("Fixture storage failure")
            return update(db, op, member, state, outcome, now)

        with patch.object(service, "_update", side_effect=fail_completion):
            with service:
                service.request("run", member_id=member_id, operation_id=operation_id,
                                objective="Complete the original activity")
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    with service._lock:
                        finished = not service._workers
                    if finished:
                        break
                    time.sleep(.01)
                self.assertTrue(finished, "Service worker did not finish")
                receipt = service.request("lookup", operation_id=operation_id)["result"]
                self.assertEqual(receipt["state"], "running")
                result = service.request("run", member_id=member_id, operation_id=uuid4().hex,
                                         objective="Do not replace an unresolved operation")
                self.assertEqual(result["reason"], "original_operation_unresolved", result)
        self.assertEqual(len(self.model_requests), 1)

    def test_fully_pruned_event_stream_requires_a_new_snapshot(self):
        member_id = self.member(start=False)
        with CoreService(self.core) as service:
            old_cursor = service.request("snapshot")["result"]["cursor"]
            with service._database() as db:
                db.execute("INSERT INTO events(operation_id,member_id,state,at_ns) VALUES (?,?,?,?)",
                           (uuid4().hex, member_id, "settled", 0))
                db.execute("DELETE FROM events")
            result = service.request("events", cursor=old_cursor)
            self.assertEqual(result["reason"], "snapshot_required", result)
            current_cursor = service.request("snapshot")["result"]["cursor"]
            self.assertEqual(service.request("events", cursor=current_cursor)["result"]["events"], [])

    def test_snapshot_lists_metadata_without_model_or_private_content(self):
        member_id = self.member(start=False)
        with CoreService(self.core) as service:
            result = service.request("snapshot")
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["members"][0]["member_id"], member_id)
            self.assertEqual(result["result"]["conversations"], [])
            self.assertTrue(result["result"]["conversations_available"])
            self.assertNotIn("Private member note", str(result))
            self.assertEqual(self.model_requests, [])

    def test_snapshot_names_an_api_key_connection_without_the_key(self):
        member_id = self.member(start=False)
        self.core.register_deepseek("paid-route")
        self.core.bind_model(member_id, "paid-route")
        secret = "reef-test-api-key-value"
        self.core.model_access("paid-route").set_key(secret)
        with CoreService(self.core) as service:
            result = service.request("snapshot")
        self.assertEqual(result["status"], "known", result)
        connection = result["result"]["members"][0]["connection"]
        self.assertEqual(connection, {"connection_id": "paid-route", "provider": "DeepSeek",
                                      "auth_method": "api_credentials", "model": "deepseek-flash"})
        self.assertNotIn(secret, str(result))
        self.assertNotIn("endpoint", connection)

    def _install_key(self, connection_id="paid-route"):
        secret = "reef-test-api-key-value"
        self.core.model_access(connection_id).set_key(secret)
        return secret

    def _mark_subscription_unverified(self):
        observation = self.core.resource_snapshot()["observations"][0]
        fields = {key: observation[key] for key in (
            "source", "observed_at_ns", "valid_for_seconds", "authorization",
            "availability", "included_only")}
        fields["observed_at_ns"] = time.time_ns()
        fields["included_only"] = "unverified"
        fields["availability"] = "restricted"
        from tests.core._resource_fixture import default_account_id
        self.core.observe_resources(default_account_id(self.core), fields, uuid4().hex)

    def _offline_api_step(self, **kwargs):
        def step(_model, **request):
            if request["guard"]("model_request", {"model": request["model"]}) is not True:
                raise AssertionError("API-key model guard rejected the fixture")
            return self.final("Finished from the API-key route")
        return patch("reef.brains._impl.deepseek_responses.DeepSeekResponsesModel.step", step)

    def test_service_requires_a_ready_api_key_and_ignores_the_subscription_ledger(self):
        oauth_member = self.member("OAuth")
        paid_member = self.member("Paid")
        self.core.register_deepseek("paid-route")
        self.core.bind_model(paid_member, "paid-route")
        with CoreService(self.core) as service:
            missing = service.request("run", member_id=paid_member, operation_id=uuid4().hex,
                                      objective="Do not dispatch without a key")
            self.assertEqual(missing["reason"], "auth_required", missing)
            secret = self._install_key()
            self._mark_subscription_unverified()
            blocked = service.request("run", member_id=oauth_member, operation_id=uuid4().hex,
                                      objective="Subscription evidence is missing")
            self.assertEqual(blocked["reason"], "provider_restricted", blocked)
            with self._offline_api_step():
                admitted = service.request("run", member_id=paid_member, operation_id=uuid4().hex,
                                           objective="Use the ready API key")
                self.assertEqual(admitted["status"], "known", admitted)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    state = service.request("lookup", operation_id=admitted["result"]["operation_id"])
                    if state["result"]["state"] == "settled":
                        break
                    time.sleep(.01)
            self.assertEqual(state["result"]["state"], "settled", state)
            self.assertNotIn(secret, str(state))
            self.assertEqual(self.model_requests, [])
            self.assertEqual("unverified", self.core.resource_snapshot()["observations"][0]["included_only"])

    def test_api_key_and_oauth_members_share_local_worker_capacity(self):
        self.core.configure_resources({"worker_slots": 1, "reserve_slots": 0,
            "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns()}, uuid4().hex)
        paid_member = self.member("Paid")
        oauth_member = self.member("OAuth")
        self.core.register_deepseek("paid-route")
        self.core.bind_model(paid_member, "paid-route")
        self._install_key()
        entered, release = threading.Event(), threading.Event()

        def step(_model, **request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            if request["guard"]("model_request", {"model": request["model"]}) is not True:
                raise AssertionError("API-key model guard rejected the fixture")
            return self.final("Held the only worker")

        with patch("reef.brains._impl.deepseek_responses.DeepSeekResponsesModel.step", step):
            with CoreService(self.core) as service:
                try:
                    running = service.request("run", member_id=paid_member, operation_id=uuid4().hex,
                                              objective="Hold the only worker")
                    self.assertEqual(running["status"], "known", running)
                    self.assertTrue(entered.wait(3))
                    blocked = service.request("run", member_id=oauth_member, operation_id=uuid4().hex,
                                              objective="Need the same worker")
                    self.assertEqual(blocked["reason"], "local_capacity_busy", blocked)
                finally:
                    release.set()

    def test_subscription_pause_preserves_identity_and_does_not_limit_a_local_model(self):
        from tests.core._resource_fixture import default_account_id, observe
        cloud = self.member("Cloud")
        self.core.register_local("loopback", model="local-model")
        local = self.member("Local", bind_account=False)
        self.core.bind_model(local, "loopback")
        observation = self.core.resource_snapshot()["observations"][0]
        fields = {key: observation[key] for key in ("source", "valid_for_seconds", "authorization",
            "included_only")}
        fields.update(availability="restricted", observed_at_ns=time.time_ns())
        self.core.observe_resources(default_account_id(self.core), fields, uuid4().hex)
        with CoreService(self.core) as service:
            def members():
                return {row["member_id"]: row for row in service.request("snapshot")["result"]["members"]}

            before = members()
            self.assertEqual(before[cloud]["identity_state"], "registered")
            self.assertEqual(before[cloud]["model_hold_reason"], "provider_restricted")
            self.assertNotIn("model_hold_reason", before[local])
            self.assertFalse(before[cloud]["lifecycle"]["b55_suspended"])
            denied = service.request("run", member_id=cloud, operation_id=uuid4().hex, objective="Wait")
            self.assertEqual(denied["reason"], "provider_restricted")
            with patch("reef.brains._impl.chat_tools_model.ChatToolsModel.step",
                       return_value=self.final("Local response")) as step:
                op = uuid4().hex
                accepted = service.request("run", member_id=local, operation_id=op, objective="Run locally")
                self.assertEqual(accepted["status"], "known", accepted)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    receipt = service.request("lookup", operation_id=op)["result"]
                    if receipt["state"] == "settled":
                        break
                    time.sleep(.01)
                self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
                step.assert_called_once()
            self.assertEqual(observe(self.core)["status"], "known")
            self.assertNotIn("model_hold_reason", members()[cloud])
            self.assertEqual(self.model_requests, [])

    def test_detached_run_is_deduplicated_and_lookup_survives_reconnect(self):
        member_id = self.member()
        entered, release = threading.Event(), threading.Event()
        def controlled(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            return self.final("private response")
        self.steps.append(controlled)
        op = uuid4().hex
        with CoreService(self.core) as service:
            try:
                first = service.request("run", member_id=member_id, operation_id=op,
                                        objective="private request")
                self.assertEqual(first["status"], "known", first)
                self.assertTrue(entered.wait(3))
                again = service.request("run", member_id=member_id, operation_id=op,
                                        objective="private request")
                self.assertEqual(again["result"]["operation_id"], op)
                conflict = service.request("run", member_id=member_id, operation_id=op,
                                           objective="different request")
                self.assertEqual(conflict["reason"], "operation_conflict")
                state = service.request("lookup", operation_id=op)
                self.assertIn(state["result"]["state"], {"accepted", "running"})
                self.assertNotIn("private request", str(state))
            finally:
                release.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                state = service.request("lookup", operation_id=op)
                if state["result"]["state"] == "settled":
                    break
                time.sleep(.01)
            self.assertEqual(state["result"]["state"], "settled", state)
            self.assertEqual(len(self.model_requests), 1)
            self.assertNotIn("private response", str(state))
        with CoreService(self.reopen()) as service:
            recovered = service.request("lookup", operation_id=op)
            self.assertEqual(recovered["result"]["state"], "settled")
            self.assertEqual(len(self.model_requests), 1)
        for path in self.root.rglob("*"):
            if path.is_file() and path.name.endswith((".sqlite", ".sqlite-wal", ".sqlite-journal")):
                data = path.read_bytes()
                for private in (b"private request", b"private response"):
                    self.assertFalse(private in data, (path.name, private))
