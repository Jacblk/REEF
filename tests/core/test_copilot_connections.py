"""Offline owner, account isolation, and one-turn Copilot bridge contracts."""

import json
import os
from pathlib import Path
import shutil
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures


@unittest.skipUnless(sys.platform == "linux", "The optional Core SDK adapter uses Linux pipes")
class CopilotConnectionTests(unittest.TestCase):
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        # A CI tool cache can be group-writable. Give the synthetic adapter a
        # private executable and keep the running interpreter's standard library.
        self.python = self.folder / "bin" / "python"
        self.python.parent.mkdir(mode=0o700)
        shutil.copyfile(sys.executable, self.python)
        self.python.chmod(0o700)
        (self.folder / "lib").symlink_to(Path(sys.base_prefix) / "lib", target_is_directory=True)

    def test_host_opt_in_and_registration_never_start_the_adapter(self):
        params = {"provider": "GitHub-Copilot", "connection_id": "copilot", "auth_method": "oauth", "model": "auto"}
        with patch.dict(os.environ, {"REEF_COPILOT_PYTHON": ""}), CoreService(self.reopen()) as service:
            catalog = service.request("connections")["result"]
            self.assertNotIn("GitHub-Copilot", [p["provider"] for p in catalog["presets"]])
            self.assertEqual(service.request("connection_register", **params)["reason"], "copilot_adapter_unavailable")
            self.assertEqual(service.request("account_register", alias="Work", provider="GitHub-Copilot",
                                             operation_id=uuid4().hex)["reason"], "copilot_adapter_unavailable")
        with patch.dict(os.environ, {"REEF_COPILOT_PYTHON": str(self.python)}), CoreService(self.reopen()) as service, \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected provider process")):
            catalog = service.request("connections")["result"]
            self.assertIn("GitHub-Copilot", [p["provider"] for p in catalog["presets"]])
            for extra in ({"endpoint": "https://other.invalid"}, {"allow_env": True}, {"protocol": "openai-chat"}):
                self.assertEqual(service.request("connection_register", **dict(params, **extra))["status"], "rejected")
            self.assertEqual(service.request("connection_register", **params)["status"], "known")
            account = service.request("account_register", alias="Work", provider="GitHub-Copilot",
                                      operation_id=uuid4().hex)["result"]["account"]
            self.assertEqual(account["provider"], "GitHub-Copilot")
            self.assertEqual(account["state"], "unverified")
            self.assertEqual(service.request("login_start", account_id=account["account_id"],
                                             operation_id=uuid4().hex)["reason"], "copilot_storage_consent_required")
            status = service.request("connections")["result"]["connections"]
            copilot = next(c for c in status if c["connection_id"] == "copilot")
            self.assertEqual(copilot["protocol"], "copilot-sdk")
            self.assertFalse(copilot["credential"]["ready"])
            self.assertEqual(service.request("connection_set_key", connection_id="copilot",
                                             api_key="cannot-be-used")["status"], "rejected")
            row = next(item for item in service.request("snapshot")["result"]["accounts"]
                       if item["account_id"] == account["account_id"])
            self.assertEqual(row["provider"], "GitHub-Copilot")
        with patch.dict(os.environ, {"REEF_COPILOT_PYTHON": ""}), CoreService(self.reopen()) as service:
            listing = service.request("connections")["result"]
            self.assertEqual(next(c for c in listing["connections"] if c["connection_id"] == "copilot")
                             ["credential"]["state"], "adapter_unavailable")

    def test_managed_core_can_discover_an_explicit_private_venv_without_environment_forwarding(self):
        python = self.root / "adapters" / "copilot" / "bin" / "python"
        python.parent.mkdir(mode=0o700, parents=True)
        python.symlink_to(self.python)
        with patch.dict(os.environ, {"REEF_COPILOT_PYTHON": ""}), \
                patch("subprocess.Popen", side_effect=AssertionError("Catalog must stay offline")):
            catalog = self.reopen().connections_snapshot()
            self.assertIn("GitHub-Copilot", [p["provider"] for p in catalog["presets"]])
            for path in (python.parent, self.python.parent, self.python):
                with self.subTest(path=path):
                    path.chmod(0o770)
                    catalog = self.reopen().connections_snapshot()
                    self.assertNotIn("GitHub-Copilot", [p["provider"] for p in catalog["presets"]])
                    path.chmod(0o700)

    def adapter(self):
        self.enterContext(patch.dict(os.environ, {"REEF_COPILOT_PYTHON": str(self.python),
            "GITHUB_TOKEN": "ambient-not-authorized", "GH_TOKEN": "ambient-not-authorized",
            "COPILOT_GITHUB_TOKEN": "ambient-not-authorized", "OPENAI_API_KEY": "ambient-not-authorized"}))
        self.enterContext(patch("reef.core._impl.copilot._RUN_BRIDGE",
                                Path(__file__).with_name("_copilot_fixture.py").read_text(encoding="utf8")))
        self.core = self.reopen()
        service = self.enterContext(CoreService(self.core))
        registration = service.request("account_register", alias="Studio", provider="GitHub-Copilot",
                                       operation_id=uuid4().hex)
        self.assertEqual(registration["status"], "known", registration)
        return service, registration["result"]["account"]["account_id"]

    def wait(self, service, action, operation_id, state):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            result = service.request(action, operation_id=operation_id)
            if (result.get("result") or {}).get("state") == state:
                return result["result"]
            time.sleep(.02)
        self.fail("Operation did not reach " + state + ": " + str(result))

    def test_device_consent_is_ephemeral_and_identity_cannot_cross_provider_boundaries(self):
        service, account_id = self.adapter()
        member = self.member(start=False, bind_account=False)
        op = uuid4().hex
        login = dict(operation_id=op, account_id=account_id, allow_plaintext=True)
        self.assertEqual(service.request("login_start", **login)["status"], "known")
        waiting = self.wait(service, "login_status", op, "waiting")
        self.assertEqual(waiting["verification_uri"], "https://github.com/login/device")
        self.assertEqual(waiting["device_code"], "TEST-ABCD")
        self.assertNotIn("public_url", waiting)
        private = self.root / "accounts" / account_id / "copilot"
        self.assertEqual(private.stat().st_mode & 0o777, 0o700)
        snapshot = service.request("snapshot")
        self.assertNotIn("TEST-ABCD", json.dumps([snapshot, service.request("lookup", operation_id=op)]))
        (private / "approve").touch()
        self.assertNotIn("device_code", self.wait(service, "login_status", op, "succeeded"))
        final = service.request("snapshot")
        account = next(a for a in final["result"]["accounts"] if a["account_id"] == account_id)
        self.assertRegex(account["account_ref"], "^github-copilot:[0-9a-f]{64}$")
        self.assertNotIn("offline-fixture-identity", json.dumps(final))
        self.assertEqual(service.request("account_status", account_id=account_id)["result"]["state"], "ready")
        self.assertEqual(service.request("connection_register", provider="GitHub-Copilot", auth_method="oauth",
                                         connection_id="copilot", model="auto")["status"], "known")
        args = dict(member_id=member, account_id=account_id, expected_version=0, expected_generation=0)
        mismatch = service.request("connection_assign", **args, connection_id="reef-core", operation_id=uuid4().hex)
        self.assertEqual(mismatch["reason"], "account_provider_mismatch")
        assigned = service.request("connection_assign", **args, connection_id="copilot", operation_id=uuid4().hex)
        self.assertEqual(assigned["status"], "known", assigned)
        self.assertEqual(assigned["result"]["binding"]["account_ref"], account["account_ref"])
        logout = uuid4().hex
        service.request("account_logout", operation_id=logout, account_id=account_id)
        self.assertEqual(self.wait(service, "lookup", logout, "settled")["outcome"]["status"], "known")
        self.assertEqual(service.request("account_status", account_id=account_id)["result"]["state"], "auth_required")
        for path in (self.root / "service").rglob("*.sqlite3"):
            for marker in (b"TEST-ABCD", b"offline-fixture-identity", b"ambient-not-authorized"):
                self.assertNotIn(marker, path.read_bytes())
        self.assertEqual(self.credential_binds, [])
        self.assertEqual(self.model_requests, [])

    def test_sdk_exit_before_input_rechecks_the_account_and_completes_the_original(self):
        from tests.core._resource_fixture import observe
        service, account_id = self.adapter()
        member = self.member(bind_account=False)
        self.login(service, account_id)
        self.core.register_copilot("copilot", model="auto")
        self.core.configure_request("copilot", max_retries=1, backoff_seconds=.05)
        assigned = service.request("connection_assign", connection_id="copilot", member_id=member,
                                   account_id=account_id, expected_generation=0, expected_version=0,
                                   operation_id=uuid4().hex)
        self.assertEqual(assigned["status"], "known", assigned)
        self.assertEqual(observe(self.core, account_id)["status"], "known")
        marker = self.root / "accounts" / account_id / "copilot" / "close-once"
        marker.touch()
        op = uuid4().hex
        service.request("run", member_id=member, operation_id=op, objective="Offline")
        receipt = self.wait(service, "lookup", op, "settled")
        self.assertFalse(marker.exists())
        self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
        self.assertNotIn("fenced_by", receipt["outcome"])

    def test_unconfirmed_sdk_response_frees_only_the_original_local_owner(self):
        from tests.core._resource_fixture import observe
        service, account_id = self.adapter()
        member = self.member(bind_account=False)
        self.login(service, account_id)
        self.core.register_copilot("copilot", model="malformed")
        assigned = service.request("connection_assign", connection_id="copilot", member_id=member,
                                   account_id=account_id, expected_generation=0, expected_version=0,
                                   operation_id=uuid4().hex)
        self.assertEqual(assigned["status"], "known", assigned)
        self.assertEqual(observe(self.core, account_id)["status"], "known")
        op = uuid4().hex
        command = dict(member_id=member, operation_id=op, objective="Offline")
        self.assertEqual(service.request("run", **command)["status"], "known")
        first = self.wait(service, "lookup", op, "settled")
        self.assertEqual(first["outcome"]["operation_state"], "unknown", first)
        self.assertTrue(first["outcome"]["automatic"])
        self.assertNotIn("private diagnostic", json.dumps(first))
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
        self.assertEqual(service.request("run", **command)["result"], first)
        self.assertEqual(self.core.member_account(member), assigned["result"]["binding"])

    def test_two_accounts_forward_at_the_same_time(self):
        from concurrent.futures import ThreadPoolExecutor
        from tests.core._resource_fixture import observe, prepare
        service, first = self.adapter()
        prepare(self.core)
        second = service.request("account_register", alias="Other", provider="GitHub-Copilot",
                                 operation_id=uuid4().hex)["result"]["account"]["account_id"]
        self.login(service, first, login="fixture-user")
        self.login(service, second, login="other-user")
        self.core.register_copilot("copilot", model="auto")
        self.core.register_copilot("copilot-other", model="auto")
        members = []
        for account, connection, name in ((first, "copilot", "Fern"), (second, "copilot-other", "Moss")):
            member = self.member(name=name, bind_account=False)
            assigned = service.request("connection_assign", connection_id=connection, member_id=member,
                                       account_id=account, expected_generation=0, expected_version=0,
                                       operation_id=uuid4().hex)
            self.assertEqual(assigned["status"], "known", assigned)
            self.assertEqual(observe(self.core, account)["status"], "known")
            members.append(member)
        (self.root / "copilot-overlap").write_text("1", encoding="ascii")

        def forward(member, connection):
            access, _ = self.core._member_model_access(member, connection)
            return access.for_member(member, lambda *_: True).step(
                model="auto", input_items=[{"role": "user", "content": "Offline"}], tools=[],
                guard=lambda *_: True, timeout_seconds=20)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(forward, member, connection)
                       for member, connection in zip(members, ("copilot", "copilot-other"))]
            results = [item.result(timeout=30) for item in futures]
        self.assertEqual([item["usage"] for item in results],
                         [{"input_tokens": 15, "output_tokens": 7}, {"input_tokens": 15, "output_tokens": 7}])

    def test_one_turn_still_requires_subscription_evidence_and_the_same_sdk_identity(self):
        from tests.core._resource_fixture import assert_expiry_and_renewal
        from reef.brains import AuthRequired, ModelStepError
        service, account_id = self.adapter()
        member = self.member(start=True, bind_account=False)
        folder = self.root / "accounts" / account_id / "copilot"
        self.login(service, account_id)
        identity, = folder.rglob("fixture-login")
        self.core.register_copilot("copilot", model="auto")
        assigned = service.request("connection_assign", connection_id="copilot", member_id=member,
                                   account_id=account_id, expected_generation=0, expected_version=0,
                                   operation_id=uuid4().hex)
        self.assertEqual(assigned["status"], "known", assigned)
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Offline", wait_seconds=5)
        self.assertEqual(result["status"], "rejected", result)
        assert_expiry_and_renewal(self, account_id, member, objective="Offline", wait_seconds=5)
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Offline", wait_seconds=5)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(result["result"]["brain"]["usage"], {"input_tokens": 15, "output_tokens": 7})
        access, _ = self.core._member_model_access(member, "copilot")
        model = access.for_member(member, lambda *_: True)
        step = dict(model="auto", input_items=[{"role": "user", "content": "offline request"}], tools=[],
                    guard=lambda *_: True)
        with patch("subprocess.Popen", side_effect=AssertionError("Unexpected adapter")):
            with self.assertRaises(ModelStepError):
                model.step(**dict(step, guard=lambda *_: False))
            with self.assertRaisesRegex(ModelStepError, "subscription_output_limit_unsupported"):
                model.step(**step, max_output_tokens=5)
        identity.write_text("someone-else", encoding="ascii")
        with self.assertRaisesRegex(AuthRequired, "credential_subject_mismatch"):
            model.step(**step)
        self.assertEqual(self.credential_binds, [])
        self.assertFalse(self.model_requests)

    def test_device_cancel_reaps_the_adapter_and_clears_the_challenge(self):
        service, account_id = self.adapter()
        original = uuid4().hex
        service.request("login_start", operation_id=original, account_id=account_id, allow_plaintext=True)
        waiting = self.wait(service, "login_status", original, "waiting")
        self.assertIn("device_code", waiting)
        cancel = service.request("login_cancel", operation_id=uuid4().hex, target_operation_id=original)
        self.assertEqual(cancel["result"]["state"], "cancelled")
        self.assertNotIn("device_code", self.wait(service, "login_status", original, "cancelled"))
        self.assertNotIn("TEST-ABCD", json.dumps(service.request("lookup", operation_id=original)))
        service._sign_in.close()
        self.assertEqual(list((self.root / "accounts" / account_id / "copilot").iterdir()), [])

    def test_text_progress_renews_idle_but_never_total(self):
        # A three-second stream crosses the first-response limit with room
        # for the isolated Python interpreter to start on a busy host.
        self.progress_turn("progress", first=2.5, expected="completed")

    def test_empty_deltas_do_not_renew_idle_after_handoff(self):
        self.progress_turn("idle", first=6, expected="unknown")

    def test_progress_cannot_extend_the_total_deadline(self):
        self.progress_turn("total", first=6, total=1.65, expected="unknown")

    def progress_turn(self, name, *, first, expected, total=None):
        from tests.core._resource_fixture import observe

        service, account_id = self.adapter()
        self.login(service, account_id)
        member = self.member(start=False, bind_account=False)
        self.core.register_copilot("copilot", model=name)
        self.core.configure_request("copilot", first_response_seconds=first, idle_seconds=1,
                                    total_seconds=total, max_retries=0)
        assigned = service.request("connection_assign", connection_id="copilot", member_id=member,
                                   account_id=account_id, expected_generation=0, expected_version=0,
                                   operation_id=uuid4().hex)
        self.assertEqual(assigned["status"], "known", assigned)
        self.assertEqual(observe(self.core, account_id)["status"], "known")
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Offline", wait_seconds=5)
        self.assertEqual(result["result"]["operation_state"], expected, result)
        self.assertNotIn("never projected", str(result))

    def test_corrupt_provider_reply_or_timeout_is_uncertain_and_cannot_trigger_a_retry(self):
        from reef.brains import ModelStepError
        service, account_id = self.adapter()
        access = self.core.account_access(account_id)
        self.assertEqual(access.status()["state"], "auth_required")
        self.login(service, account_id)
        member = self.member(start=False, bind_account=False)
        generation = 0
        for name in ("malformed", "oversized", "timeout"):
            self.core.register_copilot(name, model=name)
            change = service.request("connection_assign", connection_id=name, member_id=member,
                                     account_id=account_id, expected_generation=generation,
                                     expected_version=generation, operation_id=uuid4().hex)
            self.assertEqual(change["status"], "known", change)
            generation += 1
            access, _ = self.core._member_model_access(member, name)
            model = access.for_member(member, lambda *_: True)
            with self.assertRaises(ModelStepError) as failed:
                model.step(model=name, input_items=[{"role": "user", "content": "offline request"}], tools=[],
                           guard=lambda *_: True, timeout_seconds=1, max_response_bytes=4096)
            self.assertTrue(failed.exception.uncertain)
            self.assertNotIn("private diagnostic", str(failed.exception))
            self.assertEqual(access.status()["state"], "ready")

    def login(self, service, account_id, *, login="fixture-user", outcome="succeeded"):
        op = uuid4().hex
        service.request("login_start", operation_id=op, account_id=account_id, allow_plaintext=True)
        self.wait(service, "login_status", op, "waiting")
        folder = self.root / "accounts" / account_id / "copilot"
        (folder / "approve").write_text(login, encoding="ascii")
        return self.wait(service, "login_status", op, outcome)

    def test_rejected_device_identity_does_not_replace_existing_credentials(self):
        service, account_id = self.adapter()
        self.login(service, account_id)
        wrong = self.login(service, account_id, login="someone-else", outcome="failed")
        self.assertEqual(wrong["reason"], "credential_subject_mismatch")
        self.assertEqual(service.request("account_status", account_id=account_id)["result"]["state"], "ready")
        self.assertEqual(len(list((self.root / "accounts" / account_id).rglob("fixture-login"))), 1)

    def test_late_cancel_after_commit_cannot_report_rolled_back_sign_in(self):
        from threading import Event
        service, account_id = self.adapter()
        committed, release = Event(), Event()
        verify = self.core.verify_account

        def verify_after_commit(account):
            committed.set()
            release.wait(5)
            return verify(account)

        with patch.object(service._sign_in, "_success", verify_after_commit):
            op = uuid4().hex
            service.request("login_start", operation_id=op, account_id=account_id, allow_plaintext=True)
            self.wait(service, "login_status", op, "waiting")
            (self.root / "accounts" / account_id / "copilot" / "approve").touch()
            try:
                self.assertTrue(committed.wait(4))
                cancel = service.request("login_cancel", operation_id=uuid4().hex, target_operation_id=op)
                self.assertEqual(cancel["reason"], "login_completion_pending")
            finally:
                release.set()
            self.wait(service, "login_status", op, "succeeded")

    def test_cancel_after_sdk_write_before_confirmation_keeps_the_old_identity(self):
        service, account_id = self.adapter()
        self.login(service, account_id)
        folder = self.root / "accounts" / account_id / "copilot"
        op = uuid4().hex
        (folder / "delay-reply").touch()
        service.request("login_start", operation_id=op, account_id=account_id, allow_plaintext=True)
        self.wait(service, "login_status", op, "waiting")
        approval = folder / "approve"
        approval.write_text("someone-else", encoding="ascii")
        deadline = time.monotonic() + 4
        while approval.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertFalse(approval.exists())
        cancel = service.request("login_cancel", operation_id=uuid4().hex, target_operation_id=op)
        self.assertEqual(cancel["result"]["state"], "cancelled")
        service._sign_in.close()
        self.assertEqual(service.request("account_status", account_id=account_id)["result"]["state"], "ready")
        self.assertEqual(len(list(folder.rglob("fixture-login"))), 1)
