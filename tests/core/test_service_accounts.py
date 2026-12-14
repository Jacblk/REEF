"""Account controls share durable service IDs without running member work."""

import json
import os
import shutil
import sqlite3
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService, CoreModelAccess
from tests.core import test_runtime as fixtures
from tests.core.test_sign_in import _Access


def _publish_sample(path, text, *, public=False):
    temporary = path.with_name(uuid4().hex)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                   encoding="utf8") as stream:
        stream.write(text)
    if public:
        temporary.chmod(0o644)
    temporary.replace(path)


class ServiceAccountTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def login_fixture(self):
        access = _Access()
        begin = access.begin_login
        access.begin_login = lambda **options: begin()
        access.identity = lambda: {"provider": "openai", "account_identity": "a" * 64}
        access.host_identity = lambda: "urn:uuid:00000000-0000-4000-8000-000000000001"
        self.factories["model_access_factory"] = lambda root, **options: CoreModelAccess(
            root, **options, oauth_factory=lambda _, **__: access)
        self.core = self.reopen()
        return access

    def wait(self, service, action, operation_id, state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = service.request(action, operation_id=operation_id)
            if (result.get("result") or {}).get("state") == state:
                return result["result"]
            time.sleep(.01)
        self.fail("Operation did not reach " + state + ": " + str(result))

    def test_only_authorized_registration_matched_sources_renew_evidence_while_owned(self):
        proof = self.core.resource_snapshot()["observations"][0]
        directory = self.folder / "subscription"
        directory.mkdir(mode=0o700)
        route = proof["route_id"]
        source = directory / (route + ".json")
        sample = {key: proof[key] for key in ("source", "authorization", "availability",
                                               "included_only", "experiment")}
        sample.update(observed_at_ns=time.time_ns(), valid_for_seconds=8000)

        def publish(account_ref):
            _publish_sample(source, json.dumps(dict(account_id=route, account_ref=account_ref,
                                                      observation=sample)))

        with CoreService(self.core, subscription_evidence_dir=directory) as service:
            publish("openai:" + "b" * 64)
            self.assertEqual(service.request("subscription_check", account_id=route)["status"], "rejected")
            self.assertEqual(service.request("subscription_check", account_id=route,
                                             observation=sample)["status"], "rejected")
            self.assertEqual(self.core.resource_snapshot()["observations"][0]["valid_for_seconds"], 3600)
            publish(proof["account_ref"])
            outcome = service.request("subscription_check", account_id=route)
            self.assertEqual(outcome["status"], "known", outcome)
            observation = self.core.resource_snapshot()["observations"][0]
            self.assertEqual(observation["valid_for_seconds"], 8000)
            service.request("subscription_check", account_id=route)
            self.assertEqual(self.core.resource_snapshot()["observations"][0]["revision"], observation["revision"])
            self.assertFalse(self.model_requests)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("subscription_check", account_id=route)["reason"],
                             "subscription_source_not_configured")

    def test_running_verifier_imports_automatically_but_old_evidence_cannot_override_a_new_refusal(self):
        proof = self.core.resource_snapshot()["observations"][0]
        route, reference = proof["route_id"], proof["account_ref"]
        sample = {key: proof[key] for key in ("source", "authorization", "availability", "included_only", "experiment")}
        sample.update(observed_at_ns=time.time_ns(), valid_for_seconds=30000)
        folder = self.folder / "verified"
        folder.mkdir(mode=0o700)
        path = folder / (route + ".json")
        record = {"account_id": route, "account_ref": reference, "observation": sample}
        _publish_sample(path, json.dumps(record))
        with CoreService(self.core, subscription_evidence_dir=folder) as service:
            deadline = time.monotonic() + 3
            while self.core._resources.observation(reference, route)["valid_for_seconds"] != 30000:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
            self.core._resources.provider_feedback(reference, {"code": "subscription_expired"}, route_id=route)
            replay = service.request("subscription_check", account_id=route)
            self.assertFalse(replay["result"]["eligible"])
            self.assertEqual(replay["reason"], "provider_restricted")
            sample["observed_at_ns"] = time.time_ns()
            text = json.dumps(record)
            _publish_sample(path, '{"account_ref":"conflicting",' + text[1:])
            self.assertEqual(service.request("subscription_check", account_id=route)["status"], "rejected")
            if os.name == "posix":
                _publish_sample(path, text, public=True)
                self.assertEqual(service.request("subscription_check", account_id=route)["status"], "rejected")
            _publish_sample(path, text)
            self.assertTrue(service.request("subscription_check", account_id=route)["result"]["eligible"])
        self.assertFalse(self.model_requests)

    def test_login_reconnect_and_events_keep_public_url_out_of_receipts(self):
        from tests.core._resource_fixture import default_account_id
        access = self.login_fixture()
        account_id = default_account_id(self.core)
        operation = uuid4().hex
        with CoreService(self.core) as service:
            cursor = service.request("snapshot")["result"]["cursor"]
            self.assertEqual(service.request("login_start", account_id=account_id,
                                             operation_id=operation)["status"], "known")
            attempt = self.wait(service, "login_status", operation, "waiting")
            self.assertIn("public_url", attempt)
            self.assertNotIn("public_url", str(service.request("snapshot")))
            self.assertNotIn("public_url", str(service.request("lookup", operation_id=operation)))
            conflict_id = uuid4().hex
            refused = service.request("login_start", account_id=account_id, operation_id=conflict_id)
            self.assertEqual(refused["reason"], "login_already_pending")
            self.assertEqual(service.request("login_start", account_id=account_id,
                                             operation_id=conflict_id), refused)
            access.attempts[0].ready.set()
            self.wait(service, "login_status", operation, "succeeded")
            receipt = service.request("lookup", operation_id=operation)["result"]
            self.assertEqual(receipt["state"], "settled")
            events = service.request("events", cursor=cursor)["result"]["events"]
            self.assertTrue(any(event["operation_id"] == operation and event["state"] == "settled" for event in events))
            self.assertNotIn("public_url", str(events))
            self.assertEqual(service.request("accounts")["result"]["accounts"][0]["state"], "verified")

    def test_cancel_reconciles_the_original_after_service_receipt_loss(self):
        from tests.core._resource_fixture import default_account_id
        access = self.login_fixture()
        target, op = uuid4().hex, uuid4().hex
        with CoreService(self.core) as service:
            login = service.request("login_start", account_id=default_account_id(self.core), operation_id=target)
            self.assertEqual(login["status"], "known")
            self.wait(service, "login_status", target, "waiting")
            with service._database() as db:
                db.execute("""CREATE TRIGGER interrupt_cancel BEFORE UPDATE ON receipts
                    WHEN NEW.action='login_cancel' AND NEW.state='settled'
                    BEGIN SELECT RAISE(ABORT, 'Interruption'); END""")
            args = dict(operation_id=op, target_operation_id=target)
            self.assertEqual(service.request("login_cancel", **args)["status"], "unknown")
            with service._database() as db:
                db.execute("DROP TRIGGER interrupt_cancel")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=op)["result"]
            self.assertEqual(receipt["state"], "settled")
            result = service.request("login_cancel", **args)
            self.assertEqual(result, receipt["outcome"])
            self.assertEqual(result["result"]["state"], "cancelled")
            self.assertEqual(result["result"]["operation_id"], target)
            self.assertEqual(result["result"]["cancel_operation_id"], op)
            self.assertNotIn("public_url", str(receipt))
            self.assertEqual(len(access.attempts), 1)

    def test_saved_account_check_and_refresh_are_detached_original_operations(self):
        from tests.core._resource_fixture import default_account_id
        access = self.login_fixture()
        account_id = default_account_id(self.core)
        access.refresh = lambda **options: {"state": "auth_required", "reason": "credential_expired"}
        with CoreService(self.core) as service:
            for action in ("account_verify", "account_refresh"):
                operation = uuid4().hex
                result = service.request(action, account_id=account_id, operation_id=operation)
                self.assertEqual(result["status"], "known", result)
                receipt = self.wait(service, "lookup", operation, "settled")
                self.assertEqual(receipt["outcome"]["status"], "known", receipt)
                if action == "account_refresh":
                    self.assertEqual(receipt["outcome"]["result"]["authorization"]["state"], "auth_required")
            self.assertEqual(access.attempts, [])
            self.assertEqual(self.model_requests, [])

    def test_recovery_preserves_original_activity_account_attribution(self):
        from tests.core._resource_fixture import default_account_id
        account_id = default_account_id(self.core)
        member, operation = self.member(), uuid4().hex
        self.steps.append(self.final("Original task"))
        service = CoreService(self.core)
        update = service._update

        def lose_final(db, op, member, state, outcome, now=None):
            if state == "settled":
                raise sqlite3.OperationalError("Fixture completion loss")
            return update(db, op, member, state, outcome, now)

        with patch.object(service, "_update", side_effect=lose_final):
            with service:
                service.request("run", member_id=member, operation_id=operation, objective="Original task")
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=operation)["result"]
            # The original activity ended before the service lost its final
            # update. Reconciliation settles custody without inventing an answer.
            self.assertEqual(receipt["state"], "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "ended")
            self.assertEqual(receipt["outcome"]["turn_id"], operation)
            self.assertEqual(receipt["outcome"]["account_binding"]["account_id"], account_id)
            self.assertEqual(receipt["outcome"]["account_binding"]["version"], 1)
            self.assertEqual(len(self.model_requests), 1)

    def test_original_binding_can_reconcile_local_receipt_loss_without_model_dispatch(self):
        from tests.core._resource_fixture import default_account_id
        self.login_fixture()
        account_id = default_account_id(self.core)
        member, operation = self.member(start=False, bind_account=False), uuid4().hex
        self.core.verify_account(account_id)
        original_write = self.core._accounts.write
        writes = []

        def fail_final(value):
            writes.append(True)
            if len(writes) == 2:
                raise OSError("Fixture receipt loss")
            return original_write(value)

        arguments = {"member_id": member, "account_id": account_id,
                     "expected_version": 0, "operation_id": operation}
        with CoreService(self.core) as service:
            with patch.object(self.core._accounts, "write", side_effect=fail_final):
                self.assertEqual(service.request("account_bind", **arguments)["status"], "unknown")
            recovered = service.request("account_bind", **arguments)
            self.assertEqual(recovered["status"], "known", recovered)
            self.assertEqual(recovered["result"]["binding"]["version"], 1)
            self.assertEqual(self.model_requests, [])

    def test_binding_failure_after_durable_intent_is_never_a_terminal_refusal(self):
        from tests.core._resource_fixture import default_account_id
        member = self.member(start=False)
        op = uuid4().hex
        args = dict(member_id=member, account_id=default_account_id(self.core),
                    operation_id=op, expected_version=1)
        original = os.replace

        def no_space(source, target):
            if (target == self.core._accounts.path and
                    json.loads(source.read_text(encoding="ascii"))["bindings"][member]["state"] == "bound"):
                raise ValueError("Account registry capacity exceeded")
            return original(source, target)

        with CoreService(self.core) as service:
            with patch("os.replace", side_effect=no_space):
                self.assertEqual(service.request("account_bind", **args)["status"], "unknown")
                self.assertEqual(service.request("account_bind", **args)["status"], "unknown")
                self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "unknown")
            with self.core._brain_session(member, self.core._read_brain(member)):
                self.assertEqual(service.request("account_bind", **args)["status"], "unknown")
            self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "unknown")
        # Enough for a service receipt, below the margin for a new registration.
        low = shutil.disk_usage(self.folder)._replace(free=8 * 1024**2 + 288 * 1024)
        with CoreService(self.reopen()) as service, patch("shutil.disk_usage", return_value=low):
            self.assertEqual(service.request("account_register", alias="New", operation_id=uuid4().hex)["reason"],
                             "account_storage_headroom")
            observed = service.request("account_bind", **args)
            self.assertEqual(observed["result"]["binding"]["version"], 2)
            self.assertEqual(observed, service.request("account_bind", **args))
        self.assertFalse(self.model_requests)

    def test_registration_is_recovered_by_original_operation_and_emits_no_secrets(self):
        operation = uuid4().hex
        with CoreService(self.core) as service:
            before = service.request("snapshot")["result"]["cursor"]
            first = service.request("account_register", alias="Second account", operation_id=operation)
            self.assertEqual(first["status"], "known", first)
            account = first["result"]["account"]
            again = service.request("account_register", alias="Second account", operation_id=operation)
            self.assertEqual(again, first)
            self.assertEqual(service.request("account_register", alias="Different", operation_id=operation)[
                "reason"], "operation_conflict")
            receipt = service.request("lookup", operation_id=operation)["result"]
            self.assertEqual(receipt["outcome"], first)
            events = service.request("events", cursor=before)["result"]["events"]
            self.assertTrue(any(event["operation_id"] == operation for event in events))
            self.assertNotIn("public_url", str(events))
            snapshot = service.request("snapshot")["result"]
            self.assertIn(account["account_id"], [item["account_id"] for item in snapshot["accounts"]])
            self.assertEqual(self.model_requests, [])
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=operation)["result"]["outcome"], first)

    def test_account_operation_id_cannot_be_reused_for_member_execution(self):
        member = self.member(start=False)
        operation = uuid4().hex
        with CoreService(self.core) as service:
            registered = service.request("account_register", alias="Account", operation_id=operation)
            self.assertEqual(registered["status"], "known", registered)
            result = service.request("run", member_id=member, operation_id=operation, objective="Never run")
            self.assertEqual(result["reason"], "operation_conflict", result)

    def test_invalid_account_fields_are_rejected_before_any_registration(self):
        with CoreService(self.core) as service:
            baseline = service.request("accounts")
            for arguments in (
                {"alias": "Account", "operation_id": "invalid"},
                {"alias": "Account", "operation_id": uuid4().hex, "oauth_root": "untrusted"},
                {"alias": "\n", "operation_id": uuid4().hex},
            ):
                self.assertEqual(service.request("account_register", **arguments)["status"], "rejected")
            self.assertEqual(service.request("accounts"), baseline)
