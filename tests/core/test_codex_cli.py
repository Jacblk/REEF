"""Public Core and service contract for a native ChatGPT login on the Core host."""

import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import agent
from reef.core import Core, CoreService
from tests.core import test_runtime as fixtures
from tests.core import test_private_chat as chat


@unittest.skipUnless(sys.platform == "linux", "Core CLI integrations use Linux process groups")
class CodexSubscriptionTests(unittest.TestCase):
    member = fixtures.CoreRuntimeTests.member
    reopen = fixtures.CoreRuntimeTests.reopen
    completed = chat.PrivateChatTests.completed

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        image = self.core.profile["image"]
        self.root = self.folder / "native"
        Core.provision(self.root, image=image, disk_mb=32, max_members=4, principal=self.principal)
        self.control = self.root / "adapters" / "codex" / "bin"
        self.control.mkdir(mode=0o700, parents=True)
        client = self.control / "codex"
        source = Path(__file__).with_name("_codex_cli_fixture.py").read_text(encoding="utf8")
        client.write_text(f"#!{sys.executable} -I\n" + source, encoding="utf8")
        client.chmod(0o700)
        self.native = self.folder / "cli-login"
        self.native.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, {"REEF_CODEX_CLI": str(client),
            "CODEX_HOME": str(self.native), "OPENAI_API_KEY": "ambient-credential",
            "CODEX_API_KEY": "ambient-credential", "OPENAI_BASE_URL": "https://untrusted.invalid"}))
        self.core = self.native_core()
        self.core.configure_resources({"worker_slots": 2, "reserve_slots": 0,
            "source": "offline_fixture", "observed_at_ns": time.time_ns()}, uuid4().hex)

    def native_core(self, **options):
        return Core(self.root, principal=self.principal, host_boot=self.host_boot, **options,
                    habitat_factory=self.factories["habitat_factory"], channel_factory=self.factories["channel_factory"])

    def register(self, service):
        value = service.request("account_register", alias="My Codex", operation_id=uuid4().hex)
        self.assertEqual(value["status"], "known", value)
        return value["result"]["account"]["account_id"]

    def test_catalog_replaces_browser_login_but_keeps_explicit_openai_api_keys(self):
        with CoreService(self.core) as service:
            items = service.request("connections")["result"]["presets"]
            presets = {item["service_id"]: item for item in items}
            self.assertNotIn("openai-oauth", presets)
            self.assertEqual(presets["openai"]["auth_method"], "api_credentials")
            self.assertEqual(presets["codex"]["protocol"], "codex-cli")
            self.assertTrue(presets["codex"]["available"])
            account = self.register(service)
            attempt = service.request("login_start", account_id=account, operation_id=uuid4().hex)
            self.assertEqual(attempt["reason"], "codex_cli_login_required")
            self.assertNotIn("public_url", json.dumps(attempt))
            self.assertFalse((self.control / "requests").exists())

    def maintain(self, service, account, action="account_verify"):
        op = uuid4().hex
        response = service.request(action, account_id=account, operation_id=op)
        self.assertEqual(response["status"], "known", response)
        return self.completed(service, op)["result"]["outcome"]

    def mode(self, value):
        (self.control / "mode").write_text(value, encoding="ascii")

    def test_link_reads_included_permission_and_keeps_login_on_the_core_host(self):
        sentinel = self.native / "sentinel"
        sentinel.write_text("owned by CLI")
        with CoreService(self.core) as service:
            account = self.register(service)
            link = self.maintain(service, account)
            self.assertEqual(link["status"], "known", link)
            reference = link["result"]["account"]["account_ref"]
            self.assertRegex(reference, "^codex:[0-9a-f]{64}$")
            snapshot = service.request("accounts")["result"]
            check = snapshot["accounts"][0]["subscription"]
            self.assertTrue(check["eligible"], check)
            self.assertEqual(check["plan"], "plus")
            self.assertEqual(check["models"], {"gpt-test": ["high", "max"]})
            self.assertEqual(check["primary"]["used_percent"], 20)
            observation = self.core.resource_snapshot()["observations"][0]
            self.assertEqual(observation["source"], "codex_cli")
            self.assertNotIn("codex", observation)
            self.assertGreater(check["expires_at_ns"], time.time_ns())
            explicit = service.request("subscription_check", account_id=account)
            self.assertTrue(explicit["result"]["eligible"], explicit)
            self.assertGreater(explicit["result"]["observed_at_ns"], check["observed_at_ns"])
            renewal = self.maintain(service, account, "account_refresh")
            self.assertEqual(renewal["result"]["authorization"]["state"], "ready")
            rendered = json.dumps([link, explicit, snapshot, service.request("snapshot")])
            for private in ("private-workspace", "private-user", "sensitive", "ambient-credential"):
                self.assertNotIn(private, rendered)
            self.assertNotIn("turn/start", (self.control / "requests").read_text())
            self.assertFalse((self.root / "accounts" / account).exists())
            self.assertEqual(self.maintain(service, account, "account_logout")["status"], "known")
            before = (self.control / "requests").read_text()
            disconnected = service.request("subscription_check", account_id=account)
            self.assertEqual(disconnected["reason"], "codex_cli_login_required")
            self.assertEqual(before, (self.control / "requests").read_text())
            self.assertEqual(sentinel.read_text(), "owned by CLI")

    def connection(self, service, name="native", model="gpt-test", effort="high"):
        reply = service.request("connection_register", provider="OpenAI", auth_method="oauth",
                                connection_id=name, model=model, reasoning_effort=effort)
        self.assertEqual(reply["status"], "known", reply)
        return name

    def assign(self, service, account, member, connection="native"):
        return service.request("connection_assign", member_id=member, operation_id=uuid4().hex, account_id=account,
                               connection_id=connection, expected_generation=0, expected_version=0)

    def test_binding_rejects_unknown_permission_charges_wrong_identity_and_unavailable_models(self):
        member = self.member(start=False, bind_account=False)
        with CoreService(self.core) as service:
            account = self.register(service)
            self.assertEqual(self.maintain(service, account)["status"], "known")
            self.connection(service)
            for mode, expected in (("unknown", "provider_availability_unknown"), ("paid", "included_only_unverified"),
                    ("missing_controls", "provider_availability_unknown"), ("conflicting", "no_allowance"),
                    ("missing_credits", "included_only_unverified"), ("limited", "no_allowance"), ("spend", "no_allowance"), ("failure", "codex_cli_check_failed"),
                    ("key", "codex_chatgpt_required"), ("logout", "codex_cli_login_required"),
                    ("wrong_limit", "codex_account_mismatch"), ("workspace", "codex_account_mismatch"),
                    ("user", "codex_account_mismatch"), ("race", "codex_account_mismatch"),
                    ("old", "codex_cli_update_required"), ("fallback", "codex_model_unavailable"),
                    ("override", "codex_provider_unsupported")):
                with self.subTest(mode=mode):
                    self.mode(mode)
                    checked = service.request("subscription_check", account_id=account)
                    self.assertFalse(checked["result"]["eligible"], checked)
                    self.assertEqual(checked["reason"], expected)
                    self.assertNotIn("sensitive", json.dumps(checked))
                    result = self.assign(service, account, member)
                    self.assertEqual(result["reason"], expected, result)
            self.mode("")
            self.assertTrue(service.request("subscription_check", account_id=account)["result"]["eligible"])
            for invalid in (self.connection(service, "effort", effort="low"),
                            self.connection(service, "model", model="gpt-nonexistent")):
                self.assertEqual(self.assign(service, account, member, invalid)["reason"], "codex_model_unavailable")
            self.assertEqual(self.assign(service, account, member)["status"], "known")
            self.assertNotIn("turn/start", (self.control / "requests").read_text())

    def connected(self, service):
        member = self.member(bind_account=False)
        account = self.register(service)
        self.assertEqual(self.maintain(service, account)["status"], "known")
        result = self.assign(service, account, member, self.connection(service))
        self.assertEqual(result["status"], "known", result)
        return member, account

    def test_member_steps_pin_the_workspace_and_return_only_reef_tool_proposals(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
            result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Offline tools", wait_seconds=8)
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["operation_state"], "completed", result)
            self.assertEqual(result["result"]["brain"]["usage"], {"input_tokens": 22, "output_tokens": 10})
            events = self.core.brain(member, "events")["result"]["events"]
            self.assertEqual([event["text"] for event in events], ["Verified REEF tools."])
            self.assertNotIn("private thinking", json.dumps(events))
            self.assertEqual((self.control / "requests").read_text().splitlines().count("turn/start"), 2)
            self.assertFalse((self.root / "accounts" / account).exists())

    def test_switch_between_link_and_dispatch_holds_original_without_sending_content(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
            self.mode("race")
            operation = uuid4().hex
            result = self.core.brain(member, "run", operation_id=operation, objective="Private objective", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "held", result)
            self.assertEqual(result["result"]["brain"]["reason"], "codex_account_mismatch")
            self.assertNotIn("turn/start", (self.control / "requests").read_text())
            self.assertFalse(service.request("accounts")["result"]["accounts"][0]["subscription"]["eligible"])
            self.mode("")
            self.assertTrue(service.request("subscription_check", account_id=account)["result"]["eligible"])
            self.assertNotIn("turn/start", (self.control / "requests").read_text())
            resumed = self.core.brain(member, "resume", operation_id=uuid4().hex,
                                      target_operation_id=operation, wait_seconds=8)
            self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)

    def test_link_does_not_pin_or_refresh_an_identity_rejected_during_a_check(self):
        with CoreService(self.core) as service:
            account = self.register(service)
            for mode in ("race", "wrong_limit"):
                self.mode(mode)
                rejected = self.maintain(service, account)
                self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "codex_account_mismatch"))
                registration = service.request("accounts")["result"]["accounts"][0]
                self.assertFalse(registration["subscription"]["linked"])
                self.assertIsNone(registration.get("account_ref"))
                self.assertEqual(service.request("subscription_check", account_id=account)["status"], "rejected")
            self.mode("workspace")
            self.assertEqual(self.maintain(service, account)["status"], "known")

    def test_service_renews_expired_evidence_without_using_external_claims_or_inference(self):
        with CoreService(self.core) as service:
            account = self.register(service)
            verified = self.maintain(service, account)["result"]["account"]
            first = verified["subscription"]
            self.assertEqual(service.request("snapshot")["result"]["service"]["subscription_evidence"],
                             {"state": "checked", "checked": 1, "unavailable": 0})
        now = first["expires_at_ns"] + 1
        self.core = self.native_core(decision_clock=lambda: now)
        directory = self.folder / "evidence"
        directory.mkdir(mode=0o700)
        forged = {"source": "codex_cli", "observed_at_ns": now, "valid_for_seconds": 7200,
                  "authorization": "authorized", "availability": "available", "included_only": "verified",
                  "experiment": {"configured_fraction": None, "enforcement": "unverified", "measured_fraction": None}}
        source = directory / (account + ".json")
        source.write_text(json.dumps({"account_id": account, "account_ref": verified["account_ref"],
                                      "observation": forged}), encoding="utf8")
        source.chmod(0o600)
        manual = self.core.observe_resources(account, forged, uuid4().hex)
        self.assertEqual(manual["reason"], "codex_cli_check_required")
        self.assertEqual(self.core.accounts_snapshot()["accounts"][0]["subscription"]["reason"],
                         "provider_observation_expired")
        self.mode("limited")
        with CoreService(self.core, subscription_evidence_dir=directory) as service:
            until = time.monotonic() + 5
            while True:
                sample = service.request("accounts")["result"]["accounts"][0]["subscription"]
                if sample.get("observed_at_ns") == now or time.monotonic() >= until:
                    break
                time.sleep(.02)
            self.assertEqual(sample["reason"], "no_allowance", sample)
            self.assertEqual(sample["expires_at_ns"], now + 60_000_000_000)
            self.assertEqual(service.request("snapshot")["result"]["service"]["subscription_evidence"],
                             {"state": "partial", "checked": 1, "unavailable": 1})
            self.assertNotIn("turn/start", (self.control / "requests").read_text())

    def test_standalone_agent_reuses_one_login_and_never_switches_the_pinned_workspace(self):
        self.enterContext(patch.object(agent, "current_principal", return_value="local-operator"))
        root, workspace = self.folder / "agent", self.folder / "delegated"
        workspace.mkdir(mode=0o700)

        def command(*args):
            return agent.run(agent.parser().parse_args(["--root", str(root), *args]))

        self.assertEqual(command("init", "--workspace", str(workspace), "--model", "gpt-test")["status"], "known")
        self.assertFalse(command("status")["result"]["linked"])
        self.assertEqual(command("login")["result"]["plan"], "plus")
        self.assertEqual(command("models")["result"]["models"], {"gpt-test": ["high", "max"]})
        self.assertTrue(command("status")["result"]["linked"])
        self.mode("probe")
        self.assertTrue(command("probe")["result"]["response_completed"])
        self.assertFalse(command("logout")["result"]["linked"])
        self.mode("workspace")
        self.assertEqual(command("login")["reason"], "codex_account_mismatch")
        self.assertFalse(command("status")["result"]["linked"])
        self.assertEqual((self.control / "requests").read_text().count("turn/start"), 1)

    def test_untrusted_cli_home_never_starts_an_account_check(self):
        self.native.chmod(0o777)
        with CoreService(self.core) as service:
            account = self.register(service)
            denied = self.maintain(service, account)
            self.assertEqual(denied["reason"], "codex_home_untrusted")
            self.assertFalse((self.control / "requests").exists())

    def test_refused_run_stays_refused_after_the_subscription_recovers(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
            self.mode("limited")
            self.assertEqual(service.request("subscription_check", account_id=account)["reason"], "no_allowance")
            request = {"operation_id": uuid4().hex, "objective": "Never replay", "wait_seconds": 8}
            refused = self.core.brain(member, "run", **request)
            self.assertEqual(refused["reason"], "no_allowance")
            self.mode("")
            self.assertTrue(service.request("subscription_check", account_id=account)["result"]["eligible"])
            self.assertEqual(self.core.brain(member, "run", **request), refused)
            self.assertNotIn("turn/start", (self.control / "requests").read_text())

    def test_terminal_auth_rejection_waits_for_explicit_recovery(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.mode("unauthorized")
            result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="One step", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "held", result)
            self.assertEqual(result["result"]["brain"]["reason"], "credential_required")
            proof = service.request("accounts")["result"]["accounts"][0]["subscription"]
            self.assertEqual(proof["reason"], "auth_required")
            self.assertFalse(proof["eligible"])
            self.assertEqual((self.control / "requests").read_text().splitlines().count("turn/start"), 1)

    def test_quota_failure_has_no_automatic_retry_or_charge_fallback(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.mode("quota")
            result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Check usage", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "held", result)
            self.assertNotIn("sensitive", json.dumps(result))
            proof = service.request("accounts")["result"]["accounts"][0]["subscription"]
            self.assertEqual(proof["reason"], "no_allowance")
            self.assertFalse(proof["eligible"])
            self.assertEqual((self.control / "requests").read_text().splitlines().count("turn/start"), 1)

    def test_cli_exit_before_input_restarts_preflight_without_repeating_a_turn(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.core.configure_request("native", max_retries=1, backoff_seconds=.05)
            self.mode("close-once")
            op = uuid4().hex
            offset = len((self.control / "requests").read_text())
            service.request("run", member_id=member, operation_id=op, objective="Offline discovery")
            receipt = self.completed(service, op)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            methods = (self.control / "requests").read_text()[offset:].splitlines()
            self.assertEqual(methods.count("thread/start"), 3)
            self.assertEqual(methods.count("turn/start"), 2)
            self.assertEqual(methods.count("account/rateLimits/read"), 2)
            self.assertNotIn("fenced_by", receipt["outcome"])

    def test_cli_exit_respects_disabled_retries_and_keeps_the_original_turn_held(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.core.configure_request("native", max_retries=0)
            self.mode("close-once")
            op = uuid4().hex
            service.request("run", member_id=member, operation_id=op, objective="Offline discovery")
            receipt = self.completed(service, op)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "held", receipt)
            self.assertEqual(receipt["outcome"]["reason"], "codex_cli_check_failed")
            self.assertNotIn("turn/start", (self.control / "requests").read_text())
            self.assertNotIn("fenced_by", receipt["outcome"])

    def test_lost_reply_releases_the_shared_account_without_another_turn_or_login(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
            other = self.member(name="Moss", bind_account=False)
            self.assertEqual(self.assign(service, account, other)["status"], "known")
            binding = self.core.member_account(member)
            self.mode("drop")
            op = uuid4().hex
            args = dict(member_id=member, operation_id=op, objective="Offline once")
            self.assertEqual(service.request("run", **args)["status"], "known")
            receipt = self.completed(service, op)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(receipt["outcome"]["account_binding"], binding)
            self.assertEqual(self.core.member_account(member), binding)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(service.request("run", **args)["result"], receipt)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("turn/start"), 1)
            self.mode("")
            fresh = uuid4().hex
            new = service.request("run", member_id=other, operation_id=fresh, objective="Offline independent task")
            self.assertEqual(new["status"], "known", new)
            result = self.completed(service, fresh)["result"]["outcome"]
            self.assertEqual(result["operation_state"], "completed", result)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("turn/start"), 3)

    def test_uncertain_dispatch_stays_unknown_on_replay_and_after_restart(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.mode("drop")
            operation = uuid4().hex
            result = self.core.brain(member, "run", operation_id=operation, objective="Only once", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "unknown", result)
        self.core = self.native_core()
        with CoreService(self.core):
            replay = self.core.brain(member, "run", operation_id=operation, objective="Only once", wait_seconds=8)
            self.assertEqual(replay["result"], result["result"])
            lookup = self.core.brain(member, "lookup", operation_id=operation)
            self.assertEqual(lookup["result"]["operation_state"], "unknown", lookup)
            current = self.core.brain(member, "read")["result"]["brain"]
            self.assertEqual(current["state"], "bound")
            self.assertEqual(current["generation"], result["result"]["brain"]["generation"] + 1)
            self.assertEqual(current["connection"], result["result"]["brain"]["connection"])
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("turn/start"), 1)

    def test_legacy_route_is_inert_and_binding_requires_a_new_explicit_registration(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
        value = self.core._accounts.read()
        legacy = value["accounts"][account]
        legacy["account_ref"] = "openai:" + "d" * 64
        legacy.pop("codex_linked")
        self.core._accounts.write(value)
        self.core = self.native_core()
        before = (self.control / "requests").read_text()
        with CoreService(self.core) as service:
            snapshot = service.request("snapshot")["result"]
            self.assertEqual(snapshot["members"][0].get("model_hold_reason"), "codex_relink_required")
            self.assertEqual(snapshot["accounts"][0]["subscription"]["reason"], "codex_relink_required")
            self.assertFalse(snapshot["connections"][0]["credential"]["ready"])
            self.assertEqual(self.maintain(service, account)["reason"], "codex_relink_required")
            self.assertEqual(service.request("subscription_check", account_id=account)["reason"], "codex_relink_required")
            self.assertEqual(before, (self.control / "requests").read_text())
            replacement = self.register(service)
            self.assertEqual(self.maintain(service, replacement)["status"], "known")
            current = self.core.member_account(member)
            self.assertEqual(current["account_id"], account)
            rebound = service.request("connection_assign", member_id=member, operation_id=uuid4().hex,
                account_id=replacement, connection_id="native", expected_generation=1, expected_version=1)
            self.assertEqual(rebound["status"], "known", rebound)
            self.assertEqual(self.core.member_account(member)["account_id"], replacement)
            self.assertNotIn("turn/start", (self.control / "requests").read_text())

    def test_stale_or_unsupported_model_cannot_be_advertised_as_ready(self):
        with CoreService(self.core) as service:
            _, account = self.connected(service)
            self.connection(service, "not-available", effort="low")
            def ready():
                items = service.request("connections")["result"]["connections"]
                return {item["connection_id"]: item["credential"]["ready"] for item in items}
            self.assertEqual(ready(), {"native": True, "not-available": False})
            self.mode("limited")
            service.request("subscription_check", account_id=account)
            self.assertFalse(any(ready().values()))
            self.assertEqual(self.maintain(service, account, "account_logout")["status"], "known")
            self.assertFalse(any(ready().values()))
