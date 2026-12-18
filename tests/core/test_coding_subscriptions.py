"""Offline service and member contracts for Grok and Kimi Code subscriptions."""

import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError
from reef.core import CoreService
from tests.core import test_runtime as fixtures


_ROUTES = (("Grok", "grok", "grok-4.7"), ("Kimi-Code", "kimi-code", "kimi-for-coding"))


class CodingSubscriptionTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def install_clients(self):
        for slug, name in (("grok", "grok"), ("kimi-code", "kimi")):
            path = self.root / "adapters" / slug / "bin" / name
            path.parent.mkdir(parents=True, mode=0o700)
            source = Path(__file__).with_name("_coding_cli_fixture.py").read_text(encoding="utf8")
            path.write_text(f"#!{sys.executable} -I\n" + source, encoding="utf8")
            path.chmod(0o700)
        self.enterContext(patch.dict(os.environ, {"REEF_GROK_CLI": "", "REEF_KIMI_CLI": "",
            "KIMI_API_KEY": "not-granted", "XAI_API_KEY": "not-granted", "MOONSHOT_API_KEY": "not-granted",
            "GROK_CLI_CHAT_PROXY_BASE_URL": "https://other.invalid", "KIMI_CODE_BASE_URL": "https://other.invalid"}))
        self.core = self.reopen()

    def clients(self):
        self.install_clients()
        return self.enterContext(CoreService(self.core))

    def wait(self, service, op, state, action="login_status"):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = service.request(action, operation_id=op)["result"]
            if result["state"] == state:
                return result
            if result["state"] not in {"starting", "waiting", "accepted", "running"}:
                break
            time.sleep(.02)
        self.fail(f"Expected {state}, received {result}")

    def register(self, service, provider):
        return service.request("account_register", alias=provider, provider=provider,
                               operation_id=uuid4().hex)["result"]["account"]["account_id"]

    def begin(self, service, account_id):
        op = uuid4().hex
        reply = service.request("login_start", operation_id=op, account_id=account_id, allow_plaintext=True)
        self.assertEqual(reply["status"], "known", reply)
        return op

    def approve(self, slug, username="person-private"):
        (self.root / "adapters" / slug / "bin" / "approve").write_text(username, encoding="ascii")

    def refresh(self, service, account_id):
        op = uuid4().hex
        service.request("account_refresh", operation_id=op, account_id=account_id)
        outcome = self.wait(service, op, "settled", "lookup")["outcome"]
        self.assertEqual(outcome["status"], "known", outcome)
        self.assertEqual(outcome["result"]["account_id"], account_id)
        return outcome["result"]["authorization"]

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_only_receipted_refresh_renews_a_saved_login_and_revocation_prevents_dispatch(self):
        service = self.clients()
        for provider, slug, model in _ROUTES:
            with self.subTest(provider=provider):
                member = self.member(name=provider, start=False, bind_account=False)
                account = self.assign(service, provider, slug, model, member)
                home = self.root / "accounts" / account
                control = self.root / "adapters" / slug / "bin"
                (control / "mode").write_text("renew")
                self.assertEqual(service.request("account_status", account_id=account)["result"],
                                 {"account_id": account, "state": "ready"})
                self.assertFalse(list(home.rglob("fixture-refresh")))
                self.assertEqual(self.refresh(service, account)["state"], "ready")
                self.assertEqual(len(list(home.rglob("fixture-refresh"))), 1)
                (control / "mode").write_text("revoked")
                self.assertEqual(self.refresh(service, account)["state"], "auth_required")
                access, _ = self.core._member_model_access(member, slug)
                with self.assertRaises(AuthRequired):
                    access.for_member(member, lambda *_: True).step(model=model, tools=[], guard=lambda *_: True,
                        input_items=[{"role": "user", "content": "Offline"}])
                self.assertFalse((control / "requests").exists())

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_sign_in_consent_private_challenge_verified_identity_refresh_and_local_logout(self):
        service = self.clients()
        for provider, slug, code, url in (
            ("Grok", "grok", "GROK-1234", "https://accounts.x.ai/oauth2/device"),
            ("Kimi-Code", "kimi-code", "KIMI-1234", "https://www.kimi.com/code/authorize_device"),
        ):
            with self.subTest(provider=provider):
                account_id = self.register(service, provider)
                status = lambda: service.request("account_status", account_id=account_id)["result"]["state"]
                self.assertEqual(status(), "auth_required")
                reply = service.request("login_start", operation_id=uuid4().hex, account_id=account_id)
                self.assertEqual(reply["reason"], "coding_cli_storage_consent_required")
                op = self.begin(service, account_id)
                waiting = self.wait(service, op, "waiting")
                self.assertEqual((waiting["device_code"], waiting["verification_uri"]), (code, url))
                self.assertNotIn(code, json.dumps([service.request("snapshot"), service.request("lookup", operation_id=op)]))
                self.approve(slug)
                self.assertNotIn("device_code", self.wait(service, op, "succeeded"))
                account = next(a for a in service.request("snapshot")["result"]["accounts"]
                               if a["account_id"] == account_id)
                self.assertRegex(account["account_ref"], "^" + slug + ":[0-9a-f]{64}$")
                self.assertEqual(status(), "ready")
                for action in ("account_refresh", "account_logout"):
                    maintenance = uuid4().hex
                    service.request(action, operation_id=maintenance, account_id=account_id)
                    outcome = self.wait(service, maintenance, "settled", "lookup")["outcome"]
                    self.assertEqual(outcome["status"], "known", outcome)
                    if action == "account_refresh":
                        self.assertEqual(outcome["result"]["authorization"]["state"], "ready")
                self.assertEqual(status(), "auth_required")
                for path in (self.root / "service").rglob("*.sqlite3"):
                    for value in (code, "person-private", "fixture-local-only", "not-granted"):
                        self.assertNotIn(value.encode(), path.read_bytes())
        self.assertEqual(self.credential_binds, [])
        self.assertFalse(self.model_requests)

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_registration_accepts_only_fixed_cli_routes_and_explicit_non_k3_models(self):
        service = self.clients()
        with patch("subprocess.Popen", side_effect=AssertionError("Registration may not launch a client")):
            for provider, model, connection in (("Grok", "grok-4.7", "grok"), ("Kimi-Code", "kimi-for-coding", "kimi")):
                registration = service.request("account_register", alias=connection, provider=provider,
                                               operation_id=uuid4().hex)
                self.assertEqual(registration["status"], "known", registration)
                self.assertEqual(registration["result"]["account"]["state"], "unverified")
                params = dict(provider=provider, auth_method="oauth", connection_id=connection, model=model)
                for extra in ({"endpoint": "https://other.invalid"}, {"protocol": "openai-chat"},
                              {"auth_method": "api_credentials"}, {"allow_env": True}, {"model": "auto"},
                              {"model": "k3"}, {"model": "kimi-k3.1-pro"}, {"model": "kimi-code/k3"},
                              {"model": "kimi-for-coding-K3"}, {"model": "grok-4" if connection == "kimi" else "kimi-for-coding"}):
                    self.assertEqual(service.request("connection_register", **dict(params, **extra))["status"],
                                     "rejected", extra)
                reply = service.request("connection_register", **params)
                self.assertEqual(reply["status"], "known", reply)
                self.assertEqual(service.request("connection_set_key", connection_id=connection,
                                                 api_key="never-installed")["status"], "rejected")
                row = next(c for c in service.request("connections")["result"]["connections"]
                           if c["connection_id"] == connection)
                self.assertEqual(row["protocol"], "grok-cli" if connection == "grok" else "kimi-code-cli")
                self.assertFalse(row["credential"]["ready"])
                self.assertEqual(row["credential"]["state"], "auth_required")

    def test_account_choices_are_distinct_from_api_keys_and_discovery_is_offline(self):
        with CoreService(self.reopen()) as service, \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected provider process")), \
                patch("socket.create_connection", side_effect=AssertionError("Unexpected network request")):
            presets = service.request("connections")["result"]["presets"]
            choices = {item["provider"]: item for item in presets if item["auth_method"] == "oauth"}
            for provider, _, _ in _ROUTES:
                self.assertIn(provider, choices)
                self.assertEqual(choices[provider]["api_key_env"], "")
                self.assertEqual(choices[provider]["reasoning_efforts"], [])
            self.assertNotIn("k3", str(choices["Kimi-Code"]["suggested_model"]).lower())
            for provider in ("xAI", "Kimi", "Kimi-CN"):
                row, = (item for item in presets if item["provider"] == provider)
                self.assertEqual(row["auth_method"], "api_credentials")

    def test_missing_client_cannot_register_or_fall_back_to_another_provider(self):
        with patch.dict(os.environ, {"REEF_GROK_CLI": "/missing/grok", "REEF_KIMI_CLI": "relative/kimi"}), \
                CoreService(self.reopen()) as service:
            presets = service.request("connections")["result"]["presets"]
            for provider, _, _ in _ROUTES:
                row, = (item for item in presets if item["provider"] == provider)
                self.assertIs(row.get("available"), False)
                reply = service.request("account_register", alias="Work", provider=provider,
                                        operation_id=uuid4().hex)
                self.assertEqual(reply["reason"], "coding_cli_unavailable")
                reply = service.request("connection_register", provider=provider, connection_id="coding",
                                        model=row["suggested_model"], auth_method="oauth")
                self.assertEqual(reply["reason"], "coding_cli_unavailable")

    def test_api_key_presets_sharing_a_client_name_still_use_their_own_protocol(self):
        from reef.core._impl.api_providers import ApiKeyProvider
        self.factories["api_key_providers"] = tuple(ApiKeyProvider(provider, "https://api.example.test/v1/chat/completions",
            service_id=provider.lower() + "-key", protocol="openai-chat") for provider, _, _ in _ROUTES)
        self.core = self.reopen()
        with CoreService(self.core) as service:
            for provider, _, _ in _ROUTES:
                with self.subTest(provider=provider):
                    connection = provider.lower() + "-key"
                    member = self.member(name=provider, start=False, bind_account=False)
                    reply = service.request("connection_register", provider=provider, model="custom-key-model",
                        auth_method="api_credentials", connection_id=connection)
                    self.assertEqual(reply["status"], "known", reply)
                    saved = service.request("connection_set_key", connection_id=connection, api_key="synthetic-test-key")
                    self.assertEqual(saved["status"], "known", saved)
                    result = service.request("connection_assign", connection_id=connection, member_id=member,
                        expected_generation=0, expected_version=0, operation_id=uuid4().hex)
                    self.assertEqual(result["status"], "known", result)
                    row, = (item for item in service.request("connections")["result"]["connections"]
                            if item["connection_id"] == connection)
                    self.assertEqual(row["protocol"], "openai-chat")
                    self.assertTrue(row["credential"]["ready"])

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_cli_discovery_rejects_a_redirectable_node_interpreter_or_a_path_separator(self):
        self.install_clients()
        grok = self.root / "adapters" / "grok" / "bin"
        runtime = self.root / "untrusted"
        runtime.write_text("#!/bin/sh\nexit 1\n")
        runtime.chmod(0o777)
        (grok / "node").symlink_to(runtime)
        folder = self.root / "other:bin"
        folder.mkdir()
        (folder / "kimi").symlink_to(self.root / "adapters" / "kimi-code" / "bin" / "kimi")
        with patch.dict(os.environ, {"REEF_KIMI_CLI": str(folder / "kimi")}), CoreService(self.reopen()) as service:
            presets = service.request("connections")["result"]["presets"]
            for provider, _, _ in _ROUTES:
                row, = (p for p in presets if p["provider"] == provider)
                self.assertIs(row["available"], False)

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_untrusted_device_site_is_never_forwarded_or_saved(self):
        service = self.clients()
        for provider, slug, _ in _ROUTES:
            with self.subTest(provider=provider):
                (self.root / "adapters" / slug / "bin" / "unsafe").touch()
                account = self.register(service, provider)
                op = self.begin(service, account)
                failed = self.wait(service, op, "failed")
                self.assertEqual(failed["reason"], "coding_cli_invalid_challenge")
                self.assertNotIn("device_code", failed)
                self.assertNotIn("verification_uri", failed)
                self.assertNotIn(".invalid/redirect", json.dumps(service.request("snapshot")))
                self.assertEqual(service.request("account_status", account_id=account)["result"]["state"], "auth_required")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_grok_unsuccessful_device_flow_settles_and_allows_new_sign_in(self):
        service = self.clients()
        account = self.register(service, "Grok")
        mode = self.root / "adapters" / "grok" / "bin" / "mode"
        mode.write_text("denied")
        attempt = self.wait(service, self.begin(service, account), "failed")
        self.assertEqual(attempt["reason"], "login_authorization_failed")
        self.assertNotIn("device_code", attempt)
        self.assertNotIn("private failure", json.dumps(attempt))
        mode.unlink()
        self.approve("grok")
        self.wait(service, self.begin(service, account), "succeeded")
        self.assertTrue((mode.parent / "acp-exit").exists(), "Grok must receive EOF before its launcher exits")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_cancel_and_wrong_account_cannot_replace_prior_login(self):
        service = self.clients()
        for provider, slug, _ in _ROUTES:
            with self.subTest(provider=provider):
                account = self.register(service, provider)
                self.approve(slug)
                self.wait(service, self.begin(service, account), "succeeded")
                (self.root / "adapters" / slug / "bin" / "approve").unlink()
                op = self.begin(service, account)
                self.wait(service, op, "waiting")
                cancel = service.request("login_cancel", operation_id=uuid4().hex, target_operation_id=op)
                self.assertEqual(cancel["result"]["state"], "cancelled")
                self.assertNotIn("device_code", self.wait(service, op, "cancelled"))
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    if service.request("account_status", account_id=account)["result"]["state"] == "ready":
                        break
                    time.sleep(.05)
                else:
                    self.fail("Cancelled sign-in still owns the account")
                self.approve(slug, "different-private-user")
                failure = self.wait(service, self.begin(service, account), "failed")
                self.assertEqual(failure["reason"], "credential_subject_mismatch")
                self.assertEqual(service.request("account_status", account_id=account)["result"]["state"], "ready")
                self.assertNotIn("different-private-user", json.dumps(service.request("snapshot")))

    def assign(self, service, provider, slug, model, member):
        account_id = self.register(service, provider)
        self.approve(slug)
        self.wait(service, self.begin(service, account_id), "succeeded")
        reply = service.request("connection_register", provider=provider, auth_method="oauth",
                                connection_id=slug, model=model)
        self.assertEqual(reply["status"], "known", reply)
        args = dict(account_id=account_id, member_id=member, expected_generation=0, expected_version=0)
        mismatch = service.request("connection_assign", connection_id="reef-core", operation_id=uuid4().hex, **args)
        self.assertEqual(mismatch["reason"], "account_provider_mismatch")
        result = service.request("connection_assign", connection_id=slug, operation_id=uuid4().hex, **args)
        self.assertEqual(result["status"], "known", result)
        return account_id

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_members_require_evidence_and_reef_executes_their_tool_requests(self):
        from tests.core._resource_fixture import assert_expiry_and_renewal
        service = self.clients()
        for provider, slug, model in _ROUTES:
            with self.subTest(provider=provider):
                member = self.member(name=provider, bind_account=False)
                account_id = self.assign(service, provider, slug, model, member)
                requests = self.root / "adapters" / slug / "bin" / "requests"
                args = {"objective": "Offline discovery", "wait_seconds": 8}
                denied = self.core.brain(member, "run", operation_id=uuid4().hex, **args)
                self.assertEqual(denied["status"], "rejected", denied)
                self.assertFalse(requests.exists())
                assert_expiry_and_renewal(self, account_id, member, **args)
                outcome = self.core.brain(member, "run", operation_id=uuid4().hex, **args)
                self.assertEqual(outcome["status"], "known", outcome)
                self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
                self.assertEqual(outcome["result"]["brain"]["usage"], {"input_tokens": 22, "output_tokens": 10})
                self.assertEqual(requests.read_text().splitlines(), ["call", "call"])
                events = self.core.brain(member, "events")["result"]["events"]
                self.assertEqual([event["kind"] for event in events], ["output"])
                self.assertTrue(events[0]["content_cleared"])
                self.assertNotIn("text", events[0])
                self.assertNotIn("Verified REEF tools.", json.dumps(events))
                self.assertNotIn("private thinking", json.dumps(events))
                self.assert_no_transcript(account_id, "Offline discovery")
                self.assertEqual(service.request("account_status", account_id=account_id)["result"]["state"], "ready")
        self.assertFalse(self.model_requests)
        self.assertFalse(self.credential_binds)

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_cli_exit_before_input_rechecks_access_and_completes_the_original(self):
        from tests.core._resource_fixture import observe
        service = self.clients()
        for provider, slug, model in _ROUTES:
            with self.subTest(provider=provider):
                member = self.member(name=provider, bind_account=False)
                account = self.assign(service, provider, slug, model, member)
                self.assertEqual(observe(self.core, account)["status"], "known")
                self.core.configure_request(slug, max_retries=1, backoff_seconds=.05)
                control = self.root / "adapters" / slug / "bin"
                (control / "mode").write_text("close-once")
                op = uuid4().hex
                service.request("run", member_id=member, operation_id=op, objective="Offline discovery")
                receipt = self.wait(service, op, "settled", "lookup")
                self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
                self.assertFalse((control / "mode").exists())
                self.assertEqual((control / "requests").read_text().splitlines(), ["call", "call"])
                self.assertNotIn("fenced_by", receipt["outcome"])

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_two_accounts_forward_grok_at_the_same_time(self):
        self.forward_two("Grok", "grok", "grok-4.7")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_two_accounts_forward_kimi_at_the_same_time(self):
        self.forward_two("Kimi-Code", "kimi-code", "kimi-for-coding")

    def forward_two(self, provider, slug, model):
        from concurrent.futures import ThreadPoolExecutor
        from tests.core._resource_fixture import observe, prepare
        service = self.clients()
        prepare(self.core)
        members = []
        for index, name in enumerate(("Fern", "Moss")):
            member = self.member(name=name, bind_account=False)
            account = self.register(service, provider)
            self.approve(slug, "person-" + name)
            self.wait(service, self.begin(service, account), "succeeded")
            connection = slug if index == 0 else slug + "-other"
            registered = service.request("connection_register", provider=provider, auth_method="oauth",
                                        connection_id=connection, model=model)
            self.assertEqual(registered["status"], "known", registered)
            assigned = service.request("connection_assign", connection_id=connection, member_id=member,
                                       account_id=account, expected_generation=0, expected_version=0,
                                       operation_id=uuid4().hex)
            self.assertEqual(assigned["status"], "known", assigned)
            self.assertEqual(observe(self.core, account)["status"], "known")
            members.append(member)
        (self.root / "adapters" / slug / "bin" / "mode").write_text("overlap", encoding="ascii")

        def forward(member, connection):
            access, _ = self.core._member_model_access(member, connection)
            return access.for_member(member, lambda *_: True).step(
                model=model, input_items=[{"role": "user", "content": "Offline"}], tools=[],
                guard=lambda *_: True, timeout_seconds=20)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(forward, member, slug if index == 0 else slug + "-other")
                       for index, member in enumerate(members)]
            results = [item.result(timeout=30) for item in futures]
        self.assertEqual([item["usage"]["output_tokens"] for item in results], [5, 5])

    def assert_no_transcript(self, account_id, marker):
        for item in (self.root / "accounts" / account_id).rglob("*"):
            if item.is_file() and marker.encode("utf8") in item.read_bytes():
                self.fail(f"Retained member prompt in {item.name}")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_reopen_keeps_identity_and_bindings_but_signed_out_profiles_are_not_ready(self):
        self.install_clients()
        accounts = {}
        with CoreService(self.core) as service:
            for provider, slug, model in _ROUTES:
                member = self.member(name=provider, start=False, bind_account=False)
                accounts[slug] = member, self.assign(service, provider, slug, model, member)
        with CoreService(self.reopen()) as reopened:
            for slug, (_, account) in accounts.items():
                self.assertEqual(reopened.request("account_status", account_id=account)["result"]["state"], "ready")
                op = uuid4().hex
                reopened.request("account_logout", operation_id=op, account_id=account)
                self.assertEqual(self.wait(reopened, op, "settled", "lookup")["outcome"]["status"], "known")
        core = self.reopen()
        with CoreService(core) as reopened, patch("subprocess.Popen", side_effect=AssertionError("Launched a CLI")):
            catalog = reopened.request("connections")["result"]["connections"]
            for slug, (member, account) in accounts.items():
                self.assertEqual(core.member_account(member)["account_id"], account)
                self.assertEqual(reopened.request("account_status", account_id=account)["result"]["state"], "auth_required")
                row, = (item for item in catalog if item["connection_id"] == slug)
                self.assertFalse(row["credential"]["ready"])
                self.assertEqual(row["credential"]["state"], "auth_required")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_kimi_account_stays_signed_in_as_available_models_change(self):
        service = self.clients()
        account = self.register(service, "Kimi-Code")
        self.approve("kimi-code")
        self.wait(service, self.begin(service, account), "succeeded")
        control = self.root / "adapters" / "kimi-code" / "bin"
        for variant in ("k3", "unresolved", "redirected", "k2"):
            with self.subTest(variant=variant):
                (control / "change").write_text(variant)
                status = self.refresh(service, account)
                expected = ["kimi-for-coding"] if variant == "k2" else []
                self.assertEqual(status, {"state": "ready", "reason": None, "eligible_models": expected})
                self.assertFalse((control / "requests").exists())

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_member_cannot_switch_subject_model_or_permission_during_a_request(self):
        service = self.clients()
        for provider, slug, name in _ROUTES:
            with self.subTest(provider=provider):
                member = self.member(name=provider, start=False, bind_account=False)
                account_id = self.assign(service, provider, slug, name, member)
                access, _ = self.core._member_model_access(member, slug)
                client = access.for_member(member, lambda *_: True)
                unbound = self.core.model_access(slug).for_member(member, lambda *_: True)
                args = dict(model=name, input_items=[{"role": "user", "content": "Offline confidential request"}],
                            tools=[], guard=lambda *_: True)
                with patch("subprocess.Popen", side_effect=AssertionError("Unexpected client")):
                    with self.assertRaises(AuthRequired):
                        unbound.step(**args)
                    with self.assertRaisesRegex(ModelStepError, "core_model_request_rejected"):
                        client.step(**dict(args, model="k3"))
                    with self.assertRaisesRegex(ModelStepError, "subscription_output_limit_unsupported"):
                        client.step(**args, max_output_tokens=100)
                decisions = iter([True, False])
                with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as failure:
                    client.step(**dict(args, guard=lambda *_: next(decisions)))
                self.assertFalse(failure.exception.uncertain)
                identity, = (self.root / "accounts" / account_id).rglob("fixture-user")
                identity.write_text("other-person", encoding="ascii")
                with self.assertRaisesRegex(AuthRequired, "credential_subject_mismatch"):
                    client.step(**args)
                self.assertFalse((self.root / "adapters" / slug / "bin" / "requests").exists())
                self.assert_no_transcript(account_id, "Offline confidential request")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_kimi_rejects_redirected_configuration_before_launch(self):
        service = self.clients()
        member = self.member(start=False, bind_account=False)
        account = self.assign(service, "Kimi-Code", "kimi-code", "kimi-for-coding", member)
        storage, = (self.root / "accounts" / account).rglob(".kimi-code")
        access, _ = self.core._member_model_access(member, "kimi-code")
        client = access.for_member(member, lambda *_: True)
        for name in ("agents", "config.toml"):
            with self.subTest(name=name):
                original = storage / name
                relocated = original.rename(self.root / name)
                original.symlink_to(relocated)
                try:
                    with patch("subprocess.Popen", side_effect=AssertionError("Unexpected client")):
                        with self.assertRaisesRegex(ModelStepError, "coding_cli_unavailable") as error:
                            client.step(model="kimi-for-coding", input_items=[{"role": "user", "content": "Offline"}],
                                        tools=[], guard=lambda *_: True)
                        self.assertFalse(error.exception.uncertain)
                finally:
                    original.unlink()
                    relocated.rename(original)

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_missing_executable_holds_without_a_request_and_allows_resume_after_repair(self):
        from tests.core._resource_fixture import observe
        service = self.clients()
        member = self.member(bind_account=False)
        account = self.assign(service, "Grok", "grok", "grok-4.7", member)
        binary = self.root / "adapters" / "grok" / "bin" / "grok"
        self.assertEqual(observe(self.core, account)["status"], "known")
        binary.chmod(0o600)
        op = uuid4().hex
        result = self.core.brain(member, "run", operation_id=op, objective="Offline test", wait_seconds=8)
        self.assertEqual(result["result"]["operation_state"], "held")
        self.assertFalse((binary.parent / "requests").exists())
        binary.chmod(0o700)
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, target_operation_id=op, wait_seconds=8)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual((binary.parent / "requests").read_text().splitlines(), ["call", "call"])

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_grok_paywall_holds_the_original_turn_and_requires_new_evidence_before_resume(self):
        from tests.core._resource_fixture import observe
        service = self.clients()
        member = self.member(bind_account=False)
        account = self.assign(service, "Grok", "grok", "grok-4.7", member)
        control = self.root / "adapters" / "grok" / "bin"
        self.assertEqual(observe(self.core, account)["status"], "known")
        (control / "mode").write_text("paywall")
        op = uuid4().hex
        result = self.core.brain(member, "run", operation_id=op, objective="Offline test", wait_seconds=8)
        self.assertEqual(result["result"]["operation_state"], "held")
        self.assertFalse((control / "requests").exists())
        self.assertEqual(self.core.resource_snapshot(member)["observations"][0]["availability"], "restricted")
        (control / "mode").unlink()
        denied = self.core.brain(member, "resume", operation_id=uuid4().hex, target_operation_id=op)
        self.assertEqual(denied["reason"], "provider_restricted")
        self.assertEqual(observe(self.core, account)["status"], "known")
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, target_operation_id=op, wait_seconds=8)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual((control / "requests").read_text().splitlines(), ["call", "call"])

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_grok_paywall_or_external_billing_cannot_initiate_a_model_call(self):
        service = self.clients()
        member = self.member(start=False, bind_account=False)
        self.assign(service, "Grok", "grok", "grok-4.7", member)
        access, _ = self.core._member_model_access(member, "grok")
        client = access.for_member(member, lambda *_: True)
        folder = self.root / "adapters" / "grok" / "bin"
        for mode in ("paywall", "external-billing"):
            with self.subTest(mode=mode):
                (folder / "mode").write_text(mode)
                with self.assertRaisesRegex(ModelStepError, "provider_restricted") as failure:
                    client.step(model="grok-4.7", input_items=[{"role": "user", "content": "Offline"}],
                                tools=[], guard=lambda *_: True)
                self.assertFalse(failure.exception.uncertain)
                self.assertFalse((folder / "requests").exists())

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_member_guard_sees_the_size_of_the_complete_serialized_client_request(self):
        service = self.clients()
        for provider, slug, model in _ROUTES:
            with self.subTest(provider=provider):
                member = self.member(name=provider, start=False, bind_account=False)
                self.assign(service, provider, slug, model, member)
                access, _ = self.core._member_model_access(member, slug)
                client = access.for_member(member, lambda *_: True)
                folder = self.root / "adapters" / slug / "bin"
                (folder / "mode").write_text("count")
                payloads = []

                def guard(*_):
                    return True

                def bind(**payload):
                    payloads.append(payload)
                    return guard

                guard.for_request = bind
                client.step(model=model, input_items=[{"role": "user", "content": 'Offline "測試"' * 512}],
                            tools=[], guard=guard)
                bound, = payloads
                self.assertEqual(bound["request_bytes"], int((folder / "bytes").read_text()))
                self.assertEqual(bound["endpoint"], slug + "-cli")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_lost_cli_reply_allows_new_work_on_the_same_binding_without_repeating_a_prompt(self):
        from tests.core._resource_fixture import observe
        service = self.clients()
        for provider, slug, model in _ROUTES:
            with self.subTest(provider=provider):
                member = self.member(name=provider, bind_account=False)
                account = self.assign(service, provider, slug, model, member)
                self.assertEqual(observe(self.core, account)["status"], "known")
                folder = self.root / "adapters" / slug / "bin"
                (folder / "mode").write_text("failed")
                op = uuid4().hex
                command = dict(member_id=member, operation_id=op, objective="Offline lost reply")
                self.assertEqual(service.request("run", **command)["status"], "known")
                first = self.wait(service, op, "settled", "lookup")
                self.assertEqual(first["outcome"]["operation_state"], "unknown")
                self.assertTrue(first["outcome"]["automatic"])
                self.assertEqual(first["outcome"]["account_binding"], self.core.member_account(member))
                self.assertEqual(service.request("run", **command)["result"], first)
                self.assertEqual((folder / "requests").read_text().splitlines(), ["call"])
                self.assert_no_transcript(account, command["objective"])
                (folder / "mode").write_text("")
                fresh = uuid4().hex
                reply = service.request("run", member_id=member, operation_id=fresh, objective="Offline new work")
                self.assertEqual(reply["status"], "known", reply)
                final = self.wait(service, fresh, "settled", "lookup")
                self.assertEqual(final["outcome"]["operation_state"], "completed", final)
                self.assertEqual((folder / "requests").read_text().splitlines(), ["call"] * 3)

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_unconfirmed_cli_reply_stays_uncertain_without_replay_or_prompt_retention(self):
        service = self.clients()
        for provider, slug, model in _ROUTES:
            member = self.member(name=provider, start=False, bind_account=False)
            account = self.assign(service, provider, slug, model, member)
            access, _ = self.core._member_model_access(member, slug)
            client = access.for_member(member, lambda *_: True)
            folder = self.root / "adapters" / slug / "bin"
            cases = ("failed", "unexpected-turn", "oversized", "ambiguous", "unauthorized", "timeout")
            if provider == "Kimi-Code":
                cases += ("long-reasoning",)
            for i, mode in enumerate(cases, 1):
                with self.subTest(provider=provider, mode=mode):
                    (folder / "mode").write_text(mode)
                    with self.assertRaises(ModelStepError) as error:
                        client.step(model=model, input_items=[{"role": "user", "content": "Offline private turn"}],
                                    tools=[], guard=lambda *_: True, timeout_seconds=1.5, max_response_bytes=4096)
                    self.assertTrue(error.exception.uncertain)
                    self.assertNotIn("private diagnostic", str(error.exception))
                    self.assertEqual((folder / "requests").read_text().splitlines(), ["call"] * i)
                    self.assert_no_transcript(account, "Offline private turn")

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_kimi_entitlement_cannot_follow_the_user_across_regions_or_workspaces(self):
        service = self.clients()
        member = self.member(start=False, bind_account=False)
        self.assign(service, "Kimi-Code", "kimi-code", "kimi-for-coding", member)
        control = self.root / "adapters" / "kimi-code" / "bin"
        access, _ = self.core._member_model_access(member, "kimi-code")
        client = access.for_member(member, lambda *_: True)
        for mode in ("region", "business", "disabled"):
            with self.subTest(mode=mode):
                (control / "mode").write_text(mode)
                with self.assertRaises(AuthRequired):
                    client.step(model="kimi-for-coding", input_items=[{"role": "user", "content": "Offline"}],
                                tools=[], guard=lambda *_: True)
                self.assertFalse((control / "requests").exists())

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_kimi_cannot_use_an_old_k2_catalog_when_the_provider_cannot_confirm_it(self):
        service = self.clients()
        member = self.member(start=False, bind_account=False)
        account = self.assign(service, "Kimi-Code", "kimi-code", "kimi-for-coding", member)
        control = self.root / "adapters" / "kimi-code" / "bin"
        access, _ = self.core._member_model_access(member, "kimi-code")
        client = access.for_member(member, lambda *_: True)
        (control / "mode").write_text("updated")
        self.assertEqual(self.refresh(service, account)["eligible_models"], ["kimi-for-coding"])
        for mode in ("offline", "empty"):
            with self.subTest(mode=mode):
                (control / "mode").write_text(mode)
                with self.assertRaisesRegex(ModelStepError, "kimi_model_unavailable") as failure:
                    client.step(model="kimi-for-coding", input_items=[{"role": "user", "content": "Offline"}],
                                tools=[], guard=lambda *_: True)
                self.assertFalse(failure.exception.uncertain)
                self.assertEqual(self.refresh(service, account)["eligible_models"], [])
                self.assertFalse((control / "requests").exists())

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_kimi_member_refuses_a_k3_session_override_before_submitting_content(self):
        service = self.clients()
        member = self.member(bind_account=False)
        self.assign(service, "Kimi-Code", "kimi-code", "kimi-for-coding", member)
        control = self.root / "adapters" / "kimi-code" / "bin"
        (control / "override").touch()
        access, _ = self.core._member_model_access(member, "kimi-code")
        client = access.for_member(member, lambda *_: True)
        with self.assertRaisesRegex(ModelStepError, "kimi_model_unavailable") as error:
            client.step(model="kimi-for-coding", input_items=[{"role": "user", "content": "Offline"}],
                        tools=[], guard=lambda *_: True)
        self.assertFalse(error.exception.uncertain)
        self.assertFalse((control / "requests").exists())

    @unittest.skipUnless(sys.platform == "linux", "Host CLI profiles use Linux locks")
    def test_grok_long_multibyte_request_stays_inside_the_specified_model_and_private_prompt(self):
        from tests.core._resource_fixture import observe
        service = self.clients()
        member = self.member(bind_account=False)
        account = self.assign(service, "Grok", "grok", "grok-4.7", member)
        self.assertEqual(observe(self.core, account)["status"], "known")
        access, _ = self.core._member_model_access(member, "grok")
        model = access.for_member(member, lambda *_: True)
        text = "Offline long-message " + "界" * 64000 + "finish"
        result = model.step(model="grok-4.7", input_items=[{"role": "user", "content": text}],
                            tools=[], guard=lambda *_: True)
        self.assertEqual(result["output"][0]["content"][0]["text"], "Full transcript received.")
        self.assert_no_transcript(account, "long-message")
