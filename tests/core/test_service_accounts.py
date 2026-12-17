"""Account controls share durable service IDs without running member work."""

import json
import os
import shutil
import sqlite3
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core._subscription_access import SyntheticSubscriptionAccess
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

    def test_requested_subscription_refresh_wakes_only_the_linked_route_and_coalesces(self):
        import threading
        from types import SimpleNamespace

        from reef.core._impl.subscription_evidence import SubscriptionEvidence

        entered, release, checked = threading.Event(), threading.Event(), threading.Event()
        calls = []
        accounts = {name: {"account_id": name, "codex_linked": True} for name in ("wanted", "other")}

        def summary(account):
            if account["account_id"] == "wanted":
                entered.set()
                release.wait(5)
            return {"renewal_due": False}

        def check(route, interrupted):
            calls.append(route)
            checked.set()
            return {"status": "known", "result": {"eligible": len(calls) == 1}}

        core = SimpleNamespace(
            _accounts=SimpleNamespace(read=lambda: {"accounts": accounts}),
            _codex=SimpleNamespace(enabled=True, available=True, applies=lambda row: True,
                                   summary=summary, check=check))
        reader = SubscriptionEvidence(core, None)
        reader.start()
        try:
            self.assertTrue(entered.wait(2))
            first = reader.request_refresh("wanted")
            second = reader.request_refresh("wanted")
            release.set()
            self.assertTrue(checked.wait(2), "The recovery request slept through the regular scan")
            self.assertIs(first, second)
            self.assertTrue(first.wait(2))
            self.assertEqual(calls, ["wanted"])
            checked.clear()
            denied = reader.request_refresh("wanted")
            self.assertTrue(checked.wait(2))
        finally:
            release.set()
            reader.close()
        self.assertFalse(denied.is_set())
        self.assertEqual(calls, ["wanted", "wanted"])

    def login_fixture(self):
        access = _Access()
        begin = access.begin_login
        access.begin_login = lambda **options: begin()
        access.identity = lambda: {"provider": "codex", "account_identity": "a" * 64}
        access.host_identity = lambda: "urn:uuid:00000000-0000-4000-8000-000000000001"
        self.factories["model_access_factory"] = lambda root, **options: SyntheticSubscriptionAccess(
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

    def test_member_selects_a_connection_and_its_verified_account_in_one_versioned_operation(self):
        member = self.member(start=False, bind_account=False)
        account = self.core.accounts_snapshot()["accounts"][0]["account_id"]
        self.core.register_local("local", model="llama3.2")
        self.core.set_default_connection(clear=True)
        with CoreService(self.core) as service:
            def select(connection, generation, version, **extra):
                return service.request("connection_assign", member_id=member, connection_id=connection,
                                       expected_generation=generation, expected_version=version,
                                       operation_id=uuid4().hex, **extra)

            initial = service.request("snapshot")["result"]["members"][0]
            self.assertEqual(initial.get("brain_generation"), 0)
            self.assertNotIn("connection", initial)
            first = select("local", 0, 0)
            self.assertEqual(first["status"], "known", first)
            self.assertEqual(select("reef-core", 1, 1)["reason"], "account_not_verified")
            self.assertEqual(select("local", 1, 1, account_id=account)["reason"], "account_requires_oauth_model")
            op = uuid4().hex
            args = dict(member_id=member, connection_id="reef-core", account_id=account,
                        expected_generation=1, expected_version=1, operation_id=op)
            oauth = service.request("connection_assign", **args)
            self.assertEqual(oauth["status"], "known", oauth)
            self.assertEqual(oauth["result"]["binding"]["account_id"], account)
            self.assertEqual(service.request("connection_assign", **args), oauth)
            self.assertEqual(service.request("connection_assign", **dict(args, connection_id="local"))["reason"],
                             "operation_conflict")
            self.assertEqual(select("local", 1, 2)["reason"], "stale_generation")
            self.assertEqual(select("local", 2, 1)["reason"], "stale_account_binding")
            direct = select("local", 2, 2)
            self.assertEqual(direct["status"], "known", direct)
            self.assertEqual(direct["result"]["binding"]["state"], "unbound")
            self.assertEqual(service.request("lookup", operation_id=op)["result"]["state"], "settled")
        with CoreService(self.reopen()) as service:
            snapshot = service.request("snapshot")["result"]
            self.assertEqual(snapshot["members"][0]["connection"]["connection_id"], "local")
            self.assertEqual(snapshot["members"][0]["brain_generation"], 3)
            self.assertEqual(snapshot["account_bindings"][0]["version"], 3)
            self.assertIsNone(snapshot["account_bindings"][0]["account_id"])
            self.assertEqual(self.model_requests, [])
            self.assertEqual(self.credential_binds, [])

    def test_assignment_recovers_a_missing_service_receipt_without_repeating_the_model_change(self):
        member = self.member(start=False)
        self.core.register_local("local", model="llama3.2")
        original = uuid4().hex
        args = dict(member_id=member, connection_id="local", expected_version=1,
                    expected_generation=0, operation_id=original)
        update = CoreService._update

        def fail_settlement(db, op, member_id, state, outcome, now=None):
            if op == original and state == "settled":
                raise sqlite3.OperationalError("Lost final acknowledgement")
            update(db, op, member_id, state, outcome, now)

        with CoreService(self.core) as service, patch.object(service, "_update", side_effect=fail_settlement):
            self.assertEqual(service.request("connection_assign", **args)["status"], "unknown")
            self.assertEqual(self.core.account_lookup(original)["status"], "known")
        core = self.reopen()
        with patch.object(core, "assign_connection", side_effect=AssertionError("Do not repeat")), \
                CoreService(core) as service:
            receipt = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(receipt["state"], "settled")
            self.assertEqual(receipt["outcome"]["result"]["generation"], 1)
            self.assertEqual(service.request("connection_assign", **args)["status"], "known")
            self.assertEqual(service.request("connection_assign", **dict(args, expected_version=2))["reason"],
                             "operation_conflict")
            self.assertEqual(service.request("snapshot")["result"]["members"][0]["brain_generation"], 1)
            self.assertEqual(self.model_requests, [])

    def test_before_intent_loss_is_settled_without_creating_a_new_binding(self):
        member = self.member(start=False)
        self.core.register_local("local", model="llama3.2")
        args = dict(member_id=member, connection_id="local", expected_version=1,
                    expected_generation=0, operation_id=uuid4().hex)
        with CoreService(self.core) as service, patch.object(self.core._accounts, "write", side_effect=OSError()):
            self.assertEqual(service.request("connection_assign", **args)["status"], "unknown")
        with CoreService(self.reopen()) as service:
            checked = service.request("lookup", operation_id=args["operation_id"])["result"]
            self.assertEqual(checked["state"], "settled")
            self.assertEqual(checked["outcome"]["reason"], "assignment_not_applied")
            self.assertEqual(service.request("connection_assign", **args)["status"], "rejected")
            self.assertEqual(service.request("snapshot")["result"]["members"][0]["brain_generation"], 0)
            changed = service.request("connection_assign", **dict(args, operation_id=uuid4().hex))
            self.assertEqual(changed["status"], "known", changed)
            self.assertEqual(changed["result"]["generation"], 1)

    def test_interrupted_assignment_exposes_only_the_original_selection_and_blocks_replacement(self):
        member = self.member(start=False)
        self.core.register_local("local", model="llama3.2")
        original = os.replace
        args = dict(member_id=member, connection_id="local", expected_version=1,
                    expected_generation=0, operation_id=uuid4().hex)

        def no_space(source, target):
            if (target == self.core._accounts.path and
                    json.loads(source.read_text(encoding="ascii"))["bindings"][member]["state"] == "unbound"):
                raise OSError("Storage interrupted")
            return original(source, target)

        with CoreService(self.core) as service, patch("os.replace", side_effect=no_space):
            first = service.request("connection_assign", **args)
            self.assertEqual(first["status"], "unknown", first)
        with CoreService(self.reopen()) as service:
            pending = service.request("snapshot")["result"]["account_bindings"][0]
            self.assertEqual(pending["state"], "pending")
            self.assertEqual(pending.get("pending_assignment"),
                             {"connection_id": "local", "expected_version": 1, "expected_generation": 0})
            self.assertEqual(service.request("connection_assign", **dict(args, operation_id=uuid4().hex))["reason"],
                             "original_operation_unresolved")
            recovered = service.request("connection_assign", member_id=member,
                                        operation_id=pending["pending_operation_id"], **pending["pending_assignment"])
            self.assertEqual(recovered["status"], "known", recovered)
            self.assertEqual(recovered["result"]["generation"], 1)
            self.assertEqual(recovered["result"]["binding"]["version"], 2)
            self.assertNotIn("pending_assignment", recovered["result"]["binding"])
            self.assertEqual(self.model_requests, [])
            self.assertEqual(self.credential_binds, [])

    def test_legacy_sign_out_and_malformed_status_fail_closed_without_diagnostics(self):
        access = self.login_fixture()
        account_id = self.core.accounts_snapshot()["accounts"][0]["account_id"]
        access.status = lambda: None
        with CoreService(self.core) as service:
            reply = service.request("account_logout", account_id=account_id)
            self.assertEqual(reply["status"], "rejected")
            self.assertNotIn("private diagnostic", json.dumps(reply))
            self.assertEqual(service.request("account_status", account_id=account_id)["result"]["state"], "unknown")

    def test_account_status_and_sign_out_do_not_expose_identity_or_lose_the_binding(self):
        access = self.login_fixture()
        secret = "real-name@example.invalid"
        sessions = ["ready"]
        access.status = lambda: {"state": sessions[-1], "account": secret, "client_id": "private-client"}

        def sign_out():
            sessions.append("auth_required")
            return {"state": "auth_required", "revoked": False, "account": secret}

        access.logout = sign_out
        member = self.member(start=False)
        original = self.core.member_account(member)
        account_id = original["account_id"]
        with CoreService(self.core) as service:
            checked = service.request("account_status", account_id=account_id)
            self.assertEqual(checked["result"], {"account_id": account_id, "state": "ready"})
            op = uuid4().hex
            self.assertEqual(service.request("account_logout", operation_id=op)["status"], "rejected")
            self.assertEqual(service.request("account_logout", operation_id=op, account_id=account_id)["status"],
                             "known")
            receipt = self.wait(service, "lookup", op, "settled")
            self.assertEqual(receipt["outcome"]["result"]["revoked"], False)
            service.request("account_logout", operation_id=op, account_id=account_id)
            self.assertEqual(sessions, ["ready", "auth_required"])
            status = service.request("account_status", account_id=account_id)
            self.assertEqual(status["result"]["state"], "auth_required")
            self.assertNotIn(secret, json.dumps([receipt, checked, status, service.request("snapshot")]))
            self.assertEqual(self.core.member_account(member), original)
            self.assertFalse(self.model_requests)

    def test_route_renewal_does_not_refresh_an_expired_file_and_is_scoped_to_the_reader(self):
        proof = self.core.resource_snapshot()["observations"][0]
        directory = self.folder / "external-claims"
        directory.mkdir(mode=0o700)
        route = proof["route_id"]
        sample = {key: proof[key] for key in ("source", "authorization", "availability", "included_only")}
        sample.update(observed_at_ns=time.time_ns(), valid_for_seconds=120)
        source = directory / (route + ".json")
        record = {"account_id": route, "account_ref": proof["account_ref"], "observation": sample}
        _publish_sample(source, json.dumps(record))
        with CoreService(self.core, subscription_evidence_dir=directory) as service:
            person = service.request("human_add", display_name="Robin", linux_uid=2183,
                                     operation_id=uuid4().hex)["result"]["human"]["human_id"]
            first = service.request("subscription_check", account_id=route)["result"]
            self.assertTrue(first["eligible"])
            account = self.core._accounts.account(self.core._accounts.read(), route)
            with patch("reef.core._impl.subscription_evidence._read", return_value=sample):
                other = dict(account, account_ref="openai:" + "a" * 64)
                refused = service._subscriptions.check(route, other)
            self.assertEqual(refused["reason"], "account_identity_unverified")
            self.assertIsNone(self.core._resources.observation(other["account_ref"], route))
            self.assertEqual(service.request_as(person, "subscription_check", account_id=route)["reason"],
                             "account_unavailable")
            with patch.object(self.core._resources, "_clock", return_value=first["expires_at_ns"]):
                again = service.request("subscription_check", account_id=route)
                self.assertEqual(again["reason"], "provider_observation_expired")
                self.assertEqual(again["result"]["expires_at_ns"], first["expires_at_ns"])
                local = service.request("snapshot")["result"]["service"]
                self.assertEqual(local["subscription_evidence"], {"state": "partial", "checked": 1, "unavailable": 1})
                peer = service.request_as(person, "snapshot")["result"]["service"]
                self.assertEqual(peer["subscription_evidence"].get("checked", 0), 0)
                policies = {p["provider"]: p for p in local["subscription_routes"]}
                self.assertEqual(set(policies), {"Grok", "Kimi-Code", "GitHub-Copilot", "OpenAI"})
                for name in ("Grok", "Kimi-Code", "GitHub-Copilot"):
                    row = policies[name]
                    self.assertEqual(row["version"], 1)
                    self.assertEqual(row["method"], "private_feed")
                    self.assertEqual(row["renewal_owner"], "host_operator")
                sample["observed_at_ns"] = first["expires_at_ns"]
                sample.update(included_only="unverified", availability="limited")
                _publish_sample(source, json.dumps(record))
                self.assertTrue(service.request("subscription_check", account_id=route)["result"]["eligible"])
                self.assertEqual(service.request("snapshot")["result"]["service"]["subscription_evidence"]["state"],
                                 "checked")
        with CoreService(self.reopen()) as service:
            overview = service.request("snapshot")["result"]["service"]
            row = next(p for p in overview["subscription_routes"] if p["provider"] == "Grok")
            self.assertEqual(row["method"], "offline_import")
        self.assertFalse(self.model_requests)

    def test_resource_observation_exposes_the_same_expiry_as_admission_on_both_read_paths(self):
        with CoreService(self.core) as service:
            current = service.request("resources")["result"]["observations"][0]
            self.assertIsNone(current["admission_reason"])
            with patch.object(self.core._resources, "_clock", return_value=current["expires_at_ns"]):
                for action, params in [("resources", {}), ("snapshot_page", {"section": "observations"})]:
                    result = service.request(action, **params)
                    self.assertEqual(result["status"], "known", result)
                    evidence = result["result"]["observations" if action == "resources" else "items"][0]
                    self.assertEqual(evidence["availability"], "available")
                    self.assertEqual(evidence["admission_reason"], "provider_observation_expired")

    def test_only_authorized_registration_matched_sources_renew_evidence_while_owned(self):
        proof = self.core.resource_snapshot()["observations"][0]
        directory = self.folder / "subscription"
        directory.mkdir(mode=0o700)
        route = proof["route_id"]
        source = directory / (route + ".json")
        sample = {key: proof[key] for key in ("source", "authorization", "availability",
                                               "included_only")}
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
        sample = {key: proof[key] for key in ("source", "authorization", "availability", "included_only")}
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

    def device_account(self):
        access = self.login_fixture()
        self.core._copilot_python = "test-only"
        account = self.core.register_account("Device", uuid4().hex, provider="GitHub-Copilot")
        route = account["result"]["account"]["account_id"]
        original = self.core.account_access
        access.identity = lambda: {"provider": "github-copilot", "account_identity": "d" * 64}
        self.core.account_access = lambda account: access if account == route else original(account)
        return access, route

    def test_login_reconnect_and_events_keep_device_codes_out_of_receipts(self):
        access, account_id = self.device_account()
        operation = uuid4().hex
        with CoreService(self.core) as service:
            cursor = service.request("snapshot")["result"]["cursor"]
            self.assertEqual(service.request("login_start", account_id=account_id, allow_plaintext=True,
                                             operation_id=operation)["status"], "known")
            attempt = self.wait(service, "login_status", operation, "waiting")
            self.assertEqual(attempt["account_id"], account_id)
            self.assertEqual(attempt["operation_id"], operation)
            self.assertIn("device_code", attempt)
            self.assertNotIn("device_code", str(service.request("snapshot")))
            self.assertNotIn("device_code", str(service.request("lookup", operation_id=operation)))
            conflict_id = uuid4().hex
            refused = service.request("login_start", account_id=account_id, allow_plaintext=True, operation_id=conflict_id)
            self.assertEqual(refused["reason"], "login_already_pending")
            self.assertEqual(service.request("login_start", account_id=account_id, allow_plaintext=True,
                                             operation_id=conflict_id), refused)
            access.attempts[0].ready.set()
            self.wait(service, "login_status", operation, "succeeded")
            receipt = service.request("lookup", operation_id=operation)["result"]
            self.assertEqual(receipt["state"], "settled")
            events = service.request("events", cursor=cursor)["result"]["events"]
            self.assertTrue(any(event["operation_id"] == operation and event["state"] == "settled" for event in events))
            self.assertNotIn("device_code", str(events))
            self.assertEqual(service.request("accounts")["result"]["accounts"][0]["state"], "verified")

    def test_cancel_reconciles_the_original_after_service_receipt_loss(self):
        access, account_id = self.device_account()
        target, op = uuid4().hex, uuid4().hex
        with CoreService(self.core) as service:
            login = service.request("login_start", account_id=account_id, allow_plaintext=True, operation_id=target)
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
            self.assertNotIn("device_code", str(receipt))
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
            # Matching original turn and dispatch evidence proves completion.
            self.assertEqual(receipt["state"], "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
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
            self.assertNotIn("device_code", str(events))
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
