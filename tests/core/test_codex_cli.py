"""Public Core and service contract for a native ChatGPT login on the Core host."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import CodexCLI, agent, ReefAgentBackend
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

    def test_link_checks_identity_and_catalog_and_keeps_login_on_the_core_host(self):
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
            self.assertNotIn("primary", check)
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
            for private in ("private-workspace", "private-user", "sensitive", "ambient-credential",
                            "access-secret", "refresh-secret"):
                self.assertNotIn(private, rendered)
            recorded = (self.control / "requests").read_text()
            self.assertNotIn("exec", recorded)
            self.assertNotIn("account/rateLimits/read", recorded)
            home = self.root / "accounts" / account / "codex"
            self.assertEqual({Path(line) for line in (self.control / "homes").read_text().splitlines()}, {home})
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

    def test_binding_ignores_usage_windows_and_rejects_wrong_identity_or_unavailable_models(self):
        member = self.member(start=False, bind_account=False)
        with CoreService(self.core) as service:
            account = self.register(service)
            self.assertEqual(self.maintain(service, account)["status"], "known")
            self.connection(service)
            for mode in ("unknown", "paid", "missing_controls", "conflicting", "missing_credits",
                         "limited", "spend", "wrong_limit"):
                with self.subTest(mode=mode):
                    self.mode(mode)
                    checked = service.request("subscription_check", account_id=account)
                    self.assertTrue(checked["result"]["eligible"], checked)
                    self.assertIsNone(checked.get("reason"), checked)
            for mode, expected in (("key", "codex_chatgpt_required"), ("logout", "codex_cli_login_required"),
                    ("workspace", "codex_account_mismatch"),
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
            self.assertNotIn("exec", (self.control / "requests").read_text())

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
            self.assertEqual([event["kind"] for event in events], ["output"])
            self.assertTrue(events[0]["content_cleared"])
            self.assertNotIn("text", events[0])
            self.assertNotIn("Verified REEF tools.", json.dumps(events))
            self.assertNotIn("private thinking", json.dumps(events))
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)
            self.assertEqual({Path(line) for line in (self.control / "homes").read_text().splitlines()},
                             {self.root / "accounts" / account / "codex"})

    def test_switch_between_link_and_dispatch_holds_original_without_sending_content(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
            self.mode("race")
            operation = uuid4().hex
            result = self.core.brain(member, "run", operation_id=operation, objective="Private objective", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "held", result)
            self.assertEqual(result["result"]["brain"]["reason"], "codex_account_mismatch")
            self.assertNotIn("exec", (self.control / "requests").read_text())
            self.assertFalse(service.request("accounts")["result"]["accounts"][0]["subscription"]["eligible"])
            self.mode("")
            self.assertTrue(service.request("subscription_check", account_id=account)["result"]["eligible"])
            self.assertNotIn("exec", (self.control / "requests").read_text())
            resumed = self.core.brain(member, "resume", operation_id=uuid4().hex,
                                      target_operation_id=operation, wait_seconds=8)
            self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)

    def test_link_does_not_pin_or_refresh_an_identity_rejected_during_a_check(self):
        with CoreService(self.core) as service:
            account = self.register(service)
            for mode in ("race",):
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
            status = service.request("snapshot")["result"]["service"]
            row = next(p for p in status["subscription_routes"] if p["provider"] == "OpenAI")
            self.assertEqual((row["version"], row["method"], row["renewal_owner"]),
                             (1, "codex_cli", "core_service"))
            first = verified["subscription"]
            self.assertEqual(service.request("snapshot")["result"]["service"]["subscription_evidence"],
                             {"state": "checked", "checked": 1, "unavailable": 0})
        now = first["expires_at_ns"] + 1
        self.core = self.native_core(decision_clock=lambda: now)
        directory = self.folder / "evidence"
        directory.mkdir(mode=0o700)
        forged = {"source": "codex_cli", "observed_at_ns": now, "valid_for_seconds": 7200,
                  "authorization": "authorized", "availability": "available", "included_only": "verified"}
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
            self.assertTrue(sample["eligible"], sample)
            self.assertIsNone(sample.get("reason"), sample)
            self.assertEqual(sample["expires_at_ns"], now + 600_000_000_000)
            self.assertEqual(service.request("snapshot")["result"]["service"]["subscription_evidence"],
                             {"state": "checked", "checked": 1, "unavailable": 0})
            recorded = (self.control / "requests").read_text()
            self.assertNotIn("exec", recorded)
            self.assertNotIn("account/rateLimits/read", recorded)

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
        self.assertEqual((self.control / "requests").read_text().count("exec"), 1)

    def test_untrusted_cli_home_never_starts_an_account_check(self):
        with CoreService(self.core) as service:
            account = self.register(service)
            account_root = self.root / "accounts" / account
            account_root.parent.mkdir(mode=0o700, exist_ok=True)
            account_root.mkdir(mode=0o700)
            (account_root / "codex").mkdir(mode=0o777)
            # Exercise an untrusted home even under a restrictive process umask.
            (account_root / "codex").chmod(0o777)
            denied = self.maintain(service, account)
            self.assertEqual(denied["reason"], "codex_home_untrusted")
            self.assertFalse((self.control / "requests").exists())

    def test_refused_run_stays_refused_after_the_subscription_recovers(self):
        with CoreService(self.core) as service:
            member, account = self.connected(service)
            self.mode("logout")
            self.assertEqual(service.request("subscription_check", account_id=account)["reason"], "codex_cli_login_required")
            request = {"operation_id": uuid4().hex, "objective": "Never replay", "wait_seconds": 8}
            refused = self.core.brain(member, "run", **request)
            self.assertEqual(refused["reason"], "codex_cli_login_required")
            self.mode("")
            self.assertTrue(service.request("subscription_check", account_id=account)["result"]["eligible"])
            self.assertEqual(self.core.brain(member, "run", **request), refused)
            self.assertNotIn("exec", (self.control / "requests").read_text())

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
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 1)

    def test_quota_failure_has_no_automatic_retry_or_charge_fallback(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.mode("quota")
            result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Check usage", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "held", result)
            self.assertEqual(result["result"]["brain"]["reason"], "model_quota_exhausted")
            self.assertNotIn("sensitive", json.dumps(result))
            proof = service.request("accounts")["result"]["accounts"][0]["subscription"]
            self.assertTrue(proof["eligible"], proof)
            self.assertIsNone(proof.get("reason"), proof)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 1)

    def test_cli_exit_before_input_restarts_preflight_without_repeating_a_turn(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.core.configure_request("native", max_retries=1, backoff_seconds=.05)
            self.mode("close-once")
            op = uuid4().hex
            offset = len((self.control / "requests").read_text())
            service.request("run", member_id=member, operation_id=op, objective="Offline discovery")
            # Allow for three catalog probes and two CLI processes on a slow
            # host. Keep observing the single original service operation.
            receipt = self.completed(service, op, timeout_seconds=15)["result"]
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            methods = (self.control / "requests").read_text()[offset:].splitlines()
            self.assertEqual(methods.count("debug/models"), 3)
            self.assertEqual(methods.count("exec"), 2)
            self.assertNotIn("account/rateLimits/read", methods)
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
            self.assertNotIn("exec", (self.control / "requests").read_text())
            self.assertNotIn("fenced_by", receipt["outcome"])

    def paused_chat(self, service, *, retries=1, failure="offline"):
        member, account = self.connected(service)
        self.core.configure_request("native", max_retries=retries, backoff_seconds=.05)
        conversation = service.request("conversation_open", member_id=member,
                                       operation_id=uuid4().hex)["result"]["conversation_id"]
        self.mode(failure)
        sent = service.request("conversation_send", conversation_id=conversation,
                               body="Inspect the workspace once", operation_id=uuid4().hex)
        original = sent["result"]["wake"]["operation_id"]
        receipt = self.completed(service, original)["result"]
        self.assertEqual(receipt["outcome"]["operation_state"], "held", receipt)
        self.assertEqual(receipt["outcome"]["reason"], "codex_cli_check_failed")
        self.assertNotIn("exec", (self.control / "requests").read_text())
        return member, account, conversation, original

    def chat_wake(self, service, conversation):
        messages = service.request("conversation_history", conversation_id=conversation,
                                   before=0, limit=32)["result"]["messages"]
        self.assertEqual(len(messages), 1)
        return messages[0]["wake"]

    def wait_for_wake(self, service, conversation, expected):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            wake = self.chat_wake(service, conversation)
            if wake.get("activity_state") == expected:
                return wake
            time.sleep(.05)
        self.fail(f"Expected {expected}, got {wake}")

    def test_chat_continues_the_same_turn_after_cli_preflight_retries_run_out(self):
        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
            self.mode("")
            wake = self.wait_for_wake(service, conversation, "completed")
            self.assertEqual(wake["operation_id"], original)
            self.assertTrue(wake["automatic"])
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)
            first = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(first["outcome"]["operation_state"], "held")
            resumes = [row for row in service.request("snapshot")["result"]["operations"]
                       if row["action"] == "resume"]
            self.assertEqual(len(resumes), 1)
            outcome = service.request("lookup", operation_id=resumes[0]["operation_id"])["result"]["outcome"]
            self.assertEqual(outcome["target_operation_id"], original)
            self.assertTrue(outcome["automatic"])

    def test_service_restart_rediscovers_a_paused_cli_without_a_decision_model(self):
        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
        self.mode("")
        self.core = self.native_core()
        with CoreService(self.core) as service:
            wake = self.wait_for_wake(service, conversation, "completed")
            self.assertEqual(wake["operation_id"], original)
            self.assertTrue(wake["automatic"])
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def test_stopping_a_paused_chat_cancels_automatic_recovery_and_updates_history(self):
        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
            pending = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertEqual(pending["operation_id"], original)
            stop = uuid4().hex
            service.request("activity_stop", member_id=member, operation_id=stop, target_operation_id=original)
            stopped = self.completed(service, stop)["result"]["outcome"]
            self.assertEqual(stopped["operation_state"], "cancelled")
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
            self.assertEqual(self.chat_wake(service, conversation)["activity_state"], "cancelled")
            self.mode("")
            self.assertNotIn("exec", (self.control / "requests").read_text())
        with CoreService(self.native_core()) as service:
            self.assertEqual(self.chat_wake(service, conversation)["activity_state"], "cancelled")
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])

    def test_a_refreshed_subscription_rechecks_the_original_pause_and_current_authority(self):
        # Drive the normal scheduler explicitly so the passage of wall time
        # cannot make a stale refresh look like a successful wakeup.
        with patch.object(CoreService, "_autonomy_loop", return_value=None), CoreService(self.core) as service:
            member, account, conversation, original = self.paused_chat(service, failure="failure")
            self.mode("")
            pause = service._pauses.pending[member]
            pause.due_ns = 0
            service._pauses.poll()
            self.assertIsNotNone(pause.refresh)
            self.assertTrue(pause.refresh.wait(5))
            self.assertTrue(service.request("accounts")["result"]["accounts"][0]["subscription"]["eligible"])
            pause.due_ns = time.time_ns() + 60_000_000_000
            with patch.object(self.core.humans, "activity_paused", return_value=True) as held:
                service._pauses.poll()
                held.assert_called_once_with(member)
            self.assertIsNone(pause.refresh)
            self.assertNotIn("exec", (self.control / "requests").read_text())
            self.assertEqual(self.chat_wake(service, conversation)["operation_id"], original)
            self.assertIs(service._pauses.pending[member], pause)

    def test_a_temporary_subscription_check_failure_refreshes_access_before_continuing(self):
        with CoreService(self.core) as service:
            _, account, conversation, original = self.paused_chat(service, failure="failure")
            self.assertFalse(service.request("accounts")["result"]["accounts"][0]["subscription"]["eligible"])
            self.mode("")
            wake = self.wait_for_wake(service, conversation, "completed")
            self.assertEqual(wake["operation_id"], original)
            self.assertTrue(wake["automatic"])
            self.assertTrue(service.request("accounts")["result"]["accounts"][0]["subscription"]["eligible"])
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def test_resume_from_a_chat_cannot_act_on_a_newer_paused_turn(self):
        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
            self.mode("")
            stale = service.request("resume", member_id=member, operation_id=uuid4().hex,
                                    target_operation_id=uuid4().hex)
            self.assertEqual(stale["reason"], "target_activity_changed", stale)
            self.assertNotIn("exec", (self.control / "requests").read_text())
            request = dict(member_id=member, operation_id=uuid4().hex, target_operation_id=original)
            self.assertEqual(service.request("resume", **request)["status"], "known")
            result = self.completed(service, request["operation_id"])["result"]
            self.assertEqual(result["outcome"]["operation_state"], "completed")
            self.assertEqual(self.chat_wake(service, conversation)["activity_state"], "completed")
            self.assertEqual(service.request("resume", **request)["result"], result)
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def check_manual_resume(self, *, manual=False, retries=1):
        with CoreService(self.core, auto_isolate_models=not manual) as service:
            member, _, conversation, original = self.paused_chat(service, retries=retries)
            self.mode("")
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
            operation = uuid4().hex
            service.request("resume", member_id=member, operation_id=operation, target_operation_id=original)
            self.assertEqual(self.completed(service, operation)["result"]["outcome"]["operation_state"], "completed")
            self.assertEqual(self.chat_wake(service, conversation)["activity_state"], "completed")

    def test_operator_can_disable_background_recovery_and_still_resume_manually(self):
        self.check_manual_resume(manual=True)

    def test_disabled_inference_retries_do_not_become_automatic_resumes(self):
        self.check_manual_resume(retries=0)

    def test_repeated_outage_preserves_the_backoff_and_turn_across_restart(self):
        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                retry = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
                if retry and retry["attempt"] == 2:
                    break
                time.sleep(.1)
            self.assertIsNotNone(retry)
            self.assertEqual(retry["attempt"], 2)
            self.assertGreater(retry["next_check_ns"], time.time_ns() + 2_000_000_000)
            self.assertNotIn("exec", (self.control / "requests").read_text())
        self.mode("")
        self.core = self.native_core()
        with CoreService(self.core) as service:
            self.assertEqual(service.request("snapshot")["result"]["members"][0]["activity_recovery"], retry)
            wake = self.wait_for_wake(service, conversation, "completed")
            self.assertEqual(wake["operation_id"], original)
            self.assertTrue(wake["automatic"])
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def test_restart_recovers_a_pause_even_when_core_died_before_writing_the_service_reply(self):
        original = uuid4().hex
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.core.configure_request("native", max_retries=1, backoff_seconds=.05)
        self.mode("offline")
        child = os.fork()
        if child == 0:
            try:
                core = self.native_core()
                brain = core.brain

                def lose_service(*args, **kwargs):
                    reply = brain(*args, **kwargs)
                    if (kwargs.get("operation_id") == original
                            and (reply.get("result") or {}).get("operation_state") == "held"):
                        os._exit(42)
                    return reply

                with patch.object(core, "brain", lose_service), CoreService(core) as service:
                    service.request("run", member_id=member, operation_id=original, objective="Show my tools.")
                os._exit(1)
            except BaseException:
                os._exit(2)
        _, code = os.waitpid(child, 0)
        self.assertEqual(os.waitstatus_to_exitcode(code), 42)
        self.assertNotIn("exec", (self.control / "requests").read_text())
        self.mode("")
        self.core = self.native_core()
        with CoreService(self.core) as service:
            retry = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertIsNotNone(retry)
            self.assertEqual(retry["operation_id"], original)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                outcome = self.core.brain(member, "lookup", operation_id=original)["result"]
                if outcome["operation_state"] == "completed":
                    break
                time.sleep(.05)
            self.assertEqual(outcome["operation_state"], "completed")
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def test_losing_worker_capacity_during_resume_preserves_the_pending_chat_across_restart(self):
        def reserve(slots):
            supply = {"worker_slots": 1, "reserve_slots": slots, "source": "offline_fixture",
                      "observed_at_ns": time.time_ns()}
            self.assertEqual(self.core.configure_resources(supply, uuid4().hex)["status"], "known")

        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
            reserve(1)
            command = uuid4().hex
            service.request("resume", member_id=member, operation_id=command, target_operation_id=original)
            refused = self.completed(service, command)["result"]["outcome"]
            self.assertEqual(refused["reason"], "local_capacity_busy", refused)
            self.assertEqual(self.chat_wake(service, conversation)["activity_state"], "held")
            self.assertEqual(service.request("snapshot")["result"]["members"][0]["activity_recovery"]
                             ["operation_id"], original)
            self.assertNotIn("exec", (self.control / "requests").read_text())
        self.mode("")
        self.core = self.native_core()
        with CoreService(self.core) as service:
            reserve(0)
            wake = self.wait_for_wake(service, conversation, "completed")
            self.assertEqual(wake["operation_id"], original)
            self.assertTrue(wake["automatic"])
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def crash_before_control_claim(self, action, *, stage="service"):
        with CoreService(self.core) as service:
            member, _, conversation, original = self.paused_chat(service)
        command = uuid4().hex
        child = os.fork()
        if child == 0:
            try:
                core = self.native_core()
                if stage == "refused":
                    core.configure_resources({"worker_slots": 1, "reserve_slots": 1, "source": "offline_fixture",
                                              "observed_at_ns": time.time_ns()}, uuid4().hex)
                target, name = {"service": (core, "brain"), "admitted": (core._resources, "begin"),
                                "claimed": (core, "_operate_brain"), "refused": (core, "brain")}[stage]
                original_call = getattr(target, name)

                def before_claim(*args, **kwargs):
                    if command in (kwargs.get("operation_id"), kwargs.get("service_resume")):
                        if stage == "refused" and original_call(*args, **kwargs).get("reason") != "local_capacity_busy":
                            os._exit(3)
                        os._exit(42)
                    return original_call(*args, **kwargs)

                with patch.object(target, name, before_claim), CoreService(core) as service:
                    service.request(action, member_id=member, operation_id=command, target_operation_id=original)
                os._exit(1)
            except BaseException:
                os._exit(2)
        _, code = os.waitpid(child, 0)
        self.assertEqual(os.waitstatus_to_exitcode(code), 42)
        self.mode("")
        self.core = self.native_core()
        return member, conversation, original, command

    def test_restart_finishes_an_accepted_stop_before_recovering_the_paused_chat(self):
        member, conversation, original, stop = self.crash_before_control_claim("activity_stop")
        with CoreService(self.core) as service:
            receipt = service.request("lookup", operation_id=stop)["result"]
            self.assertEqual(receipt["state"], "settled")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(self.chat_wake(service, conversation)["activity_state"], "cancelled")
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
            self.assertNotIn("exec", (self.control / "requests").read_text())

    def test_restart_keeps_original_pause_if_resume_was_accepted_but_never_claimed(self):
        self.assert_unstarted_resume_recovers("service")

    def test_restart_keeps_pause_if_resume_acquired_capacity_before_exit(self):
        self.assert_unstarted_resume_recovers("admitted")

    def test_restart_keeps_pause_if_resume_claimed_capacity_before_exit(self):
        self.assert_unstarted_resume_recovers("claimed")

    def test_restart_reconciles_a_capacity_refusal_before_the_resume_reply(self):
        self.assert_unstarted_resume_recovers("refused", reason="local_capacity_busy")

    def assert_unstarted_resume_recovers(self, stage, *, reason="resume_not_started"):
        _, conversation, original, command = self.crash_before_control_claim("resume", stage=stage)
        if stage == "refused":
            self.core.configure_resources({"worker_slots": 1, "reserve_slots": 0, "source": "offline_fixture",
                                           "observed_at_ns": time.time_ns()}, uuid4().hex)
        with CoreService(self.core) as service:
            self.assertEqual(service.request("lookup", operation_id=command)["result"]["outcome"]
                             ["reason"], reason)
            retry = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertIsNotNone(retry)
            self.assertEqual(retry["operation_id"], original)
            wake = self.wait_for_wake(service, conversation, "completed")
            self.assertEqual(wake["operation_id"], original)
            self.assertTrue(wake["automatic"])
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 2)

    def test_operator_can_stop_while_core_is_reading_the_paused_turn_journal(self):
        entered, release = threading.Event(), threading.Event()
        read = ReefAgentBackend.resumable_inference

        def slow_read(*args, **kwargs):
            entered.set()
            release.wait(10)
            return read(*args, **kwargs)

        with CoreService(self.core) as service, ThreadPoolExecutor(max_workers=1) as pool:
            member, _ = self.connected(service)
            self.core.configure_request("native", max_retries=1, backoff_seconds=.05)
            self.mode("offline")
            original, stop = uuid4().hex, uuid4().hex
            with patch.object(ReefAgentBackend, "resumable_inference", slow_read):
                service.request("run", member_id=member, operation_id=original, objective="Pause here.")
                try:
                    self.assertTrue(entered.wait(8))
                    request = pool.submit(service.request, "activity_stop", member_id=member,
                                          operation_id=stop, target_operation_id=original)
                    self.assertEqual(request.result(2)["status"], "known")
                    self.assertEqual(self.completed(service, stop)["result"]["outcome"]["operation_state"], "cancelled")
                finally:
                    release.set()
            self.completed(service, original)
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertNotIn("exec", (self.control / "requests").read_text())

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
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 1)
            self.mode("")
            fresh = uuid4().hex
            new = service.request("run", member_id=other, operation_id=fresh, objective="Offline independent task")
            self.assertEqual(new["status"], "known", new)
            result = self.completed(service, fresh)["result"]["outcome"]
            self.assertEqual(result["operation_state"], "completed", result)
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 3)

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
            self.assertEqual((self.control / "requests").read_text().splitlines().count("exec"), 1)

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
            self.assertNotIn("exec", (self.control / "requests").read_text())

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
            self.assertEqual(ready(), {"native": True, "not-available": False})
            self.mode("failure")
            service.request("subscription_check", account_id=account)
            self.assertFalse(any(ready().values()))
            self.assertEqual(self.maintain(service, account, "account_logout")["status"], "known")
            self.assertFalse(any(ready().values()))

    def test_codex_json_lines_use_the_turn_event_budget_within_the_total_body(self):
        with CoreService(self.core) as service:
            member, _ = self.connected(service)
            self.mode("large-event")
            result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                     objective="Offline tools", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "completed", result)
            self.core.configure_request("native", max_event_bytes=65536)
            sent = (self.control / "requests").read_text().count("exec")
            result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                     objective="Continue.", wait_seconds=8)
            self.assertEqual(result["result"]["operation_state"], "unknown", result)
            self.assertEqual((self.control / "requests").read_text().count("exec"), sent + 1)

    def test_local_command_or_second_turn_does_not_complete_the_forward(self):
        for failure in ("command", "second-turn"):
            with self.subTest(failure=failure):
                with CoreService(self.core) as service:
                    member, _ = self.connected(service)
                    self.mode(failure)
                    result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                             objective="Offline tools", wait_seconds=8)
                    self.assertEqual(result["result"]["operation_state"], "unknown", result)
                    self.assertNotIn("local", json.dumps(result))
                    self.assertNotIn("Verified REEF tools.", json.dumps(result))

    def test_two_accounts_forward_at_the_same_time(self):
        homes = []
        for name in ("a" * 32, "b" * 32):
            home = self.root / "accounts" / name / "codex"
            home.parent.mkdir(mode=0o700, parents=True)
            home.mkdir(mode=0o700)
            homes.append(home)
        self.mode("overlap")

        def forward(home):
            client = CodexCLI(self.root, home=home)
            report = client.inspect()
            self.assertIsNone(report["reason"], report)
            model = client.model(report["account_ref"], "high")
            return model.step(model="gpt-test", input_items=[{"role": "user", "content": "Offline"}],
                              tools=[], guard=lambda *_: True, timeout_seconds=20)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(forward, home) for home in homes]
            results = [item.result(timeout=30) for item in futures]
        self.assertEqual([item["usage"] for item in results],
                         [{"input_tokens": 11, "output_tokens": 5}, {"input_tokens": 11, "output_tokens": 5}])
