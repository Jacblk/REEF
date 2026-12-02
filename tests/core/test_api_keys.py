"""Core API keys remain private while member identity and policy stay shared."""

import json
import os
from pathlib import Path
import stat
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError
from reef.capabilities import Context
from reef.core._impl.api_keys import CoreApiKeyAccess
from reef.members import MemberRegistry


class ApiKeyAccessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-core-api-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.credentials = self.root / "credentials" / "deepseek"
        MemberRegistry.provision(self.root / "members")
        self.members = MemberRegistry(self.root / "members", authorize=lambda *args: True)
        self.context = Context("core", "members:" + self.members.config["registry_id"], str(uuid4()))
        created = self.members.execute(self.context, "create", {"name": "API member",
            "initial_note": "Use core-mediated inference.", "storage_bytes": 1048576,
            "retention_seconds": 3600}, uuid4().hex)
        self.member_id = created.result["member"]["member_id"]
        self.requests, self.keys = [], []
        self.reasoning = []
        self.allowed, self.before_dispatch = True, lambda: None
        self.result = {"output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "Core-mediated reply."}]}],
            "usage": {"input_tokens": 2, "output_tokens": 3}, "response_id": "fixture-response"}
        owner = self

        class Model:
            def __init__(self, broker, *, reasoning_effort):
                self.broker = broker
                owner.reasoning.append(reasoning_effort)

            def step(self, **request):
                owner.before_dispatch()
                if not request["guard"]("model_request", {"model": request["model"]}):
                    raise ModelStepError("provider_permission_revoked")
                key = self.broker.acquire(request["credential_ref"], "api_credentials").access_token
                owner.keys.append(key)
                owner.requests.append(request)
                return owner.result

        self.factory = Model
        self.access = self.make_access()

    def make_access(self, **changes):
        return CoreApiKeyAccess(self.credentials, **{"members": self.members, "context": self.context,
            "models": ("deepseek-flash",), "model_factory": self.factory, **changes})

    def proxy(self):
        return self.access.for_member(self.member_id, lambda *args: self.allowed)

    def step(self, proxy=None, **changes):
        return (proxy or self.proxy()).step(**{"model": "deepseek-flash",
            "input_items": [{"role": "user", "content": "Use the delegated model."}], "tools": [],
            "credential_ref": "member-supplied-account", "guard": lambda *args: True, **changes})

    def test_missing_key_does_not_write_storage_or_block_member_binding(self):
        proxy = self.proxy()
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        self.assertFalse(self.credentials.parent.exists())
        with self.assertRaises(AuthRequired):
            self.step(proxy)
        self.assertFalse(self.credentials.parent.exists())
        self.assertEqual(self.requests, [])

    def test_installed_key_is_loaded_only_inside_core_with_fixed_credential_reference(self):
        self.assertEqual(self.access.set_key("synthetic-api-key-one"), {"state": "ready"})
        fresh = self.make_access()
        self.assertEqual(fresh.status(), {"state": "ready"})
        result = self.step(fresh.for_member(self.member_id, lambda *args: True))
        self.assertEqual(self.keys, ["synthetic-api-key-one"])
        self.assertEqual(self.requests[0]["credential_ref"], "reef-core-deepseek-api-key")
        self.assertNotIn("synthetic-api", repr(result) + repr(fresh) + repr(self.proxy()))
        self.assertNotIn(str(self.credentials), repr(fresh))

    def test_blank_and_invalid_values_do_not_clear_or_replace_existing_key(self):
        self.access.set_key("synthetic-key-preserved")
        before = (self.credentials / "api-key.json").read_bytes()
        for value in ("", "  ", "\n", None, "embedded whitespace", "non-ascii-\u00e9", "x" * 16385):
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    self.access.set_key(value)
        self.assertEqual((self.credentials / "api-key.json").read_bytes(), before)
        self.step()
        self.assertEqual(self.keys, ["synthetic-key-preserved"])

    def test_atomic_replace_failure_preserves_original_key_and_removes_temporary_file(self):
        self.access.set_key("synthetic-old-key")
        with patch("reef.core._impl.api_keys.os.replace", side_effect=OSError("fixture replacement failure")):
            with self.assertRaises(OSError):
                self.access.set_key("synthetic-new-key")
        self.assertEqual(sorted(item.name for item in self.credentials.iterdir()), ["api-key.json"])
        self.step()
        self.assertEqual(self.keys, ["synthetic-old-key"])

    def test_explicit_rotation_is_observed_by_an_existing_member_proxy(self):
        proxy = self.proxy()
        self.access.set_key("synthetic-key-one")
        self.step(proxy)
        self.access.set_key("synthetic-key-two")
        self.step(proxy)
        self.assertEqual(self.keys, ["synthetic-key-one", "synthetic-key-two"])

    def test_reasoning_effort_defaults_to_max_and_uses_only_trusted_configuration(self):
        self.access.set_key("synthetic-key")
        self.step()
        configured = self.make_access(reasoning_effort="high")
        self.step(configured.for_member(self.member_id, lambda *args: True))
        self.assertEqual(self.reasoning, ["max", "high"])
        with self.assertRaises(TypeError):
            self.step(reasoning_effort="none")
        for value in (None, "medium", "MAX", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.make_access(reasoning_effort=value)

    def test_hardlinked_credential_record_is_not_read_or_replaced(self):
        self.access.set_key("synthetic-linked-key")
        os.link(self.credentials / "api-key.json", self.root / "alias.json")
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        with self.assertRaises(PermissionError):
            self.access.set_key("synthetic-replacement")
        self.assertEqual((self.root / "alias.json").read_bytes(), (self.credentials / "api-key.json").read_bytes())

    def test_credential_link_is_not_followed(self):
        outside = self.root / "outside.json"
        outside.write_bytes(b"private-original")
        self.credentials.mkdir(mode=0o700, parents=True)
        try:
            os.symlink(outside, self.credentials / "api-key.json")
        except OSError:
            self.skipTest("Symbolic link creation unavailable on this host")
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        with self.assertRaises(PermissionError):
            self.access.set_key("synthetic-replacement")
        self.assertEqual(outside.read_bytes(), b"private-original")

    @unittest.skipUnless(os.name == "posix", "POSIX ownership and mode protection")
    def test_posix_key_and_directories_are_private_and_relaxed_permissions_are_rejected(self):
        self.access.set_key("synthetic-posix-key")
        path = self.credentials / "api-key.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.credentials.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.credentials.parent.stat().st_mode), 0o700)
        path.chmod(0o644)
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        with self.assertRaises(PermissionError):
            self.access.set_key("replacement")
        path.chmod(0o600)
        self.credentials.chmod(0o755)
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        with self.assertRaises(PermissionError):
            self.access.set_key("replacement")

    @unittest.skipUnless(os.name == "posix", "POSIX ancestor replacement protection")
    def test_posix_writable_ancestor_cannot_redirect_the_private_store(self):
        self.access.set_key("synthetic-private-key")
        self.credentials.parent.chmod(0o777)
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        with self.assertRaises(PermissionError):
            self.access.set_key("replacement")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI protection")
    def test_windows_record_is_encrypted_and_bound_to_its_core_store(self):
        self.access.set_key("synthetic-windows-private-key")
        raw = (self.credentials / "api-key.json").read_bytes()
        self.assertNotIn(b"synthetic-windows-private-key", raw)
        self.assertEqual(json.loads(raw)["protection"], "dpapi")
        other = self.root / "other-credentials"
        other.mkdir()
        (other / "api-key.json").write_bytes(raw)
        copied = CoreApiKeyAccess(other, members=self.members, context=self.context,
                                  models=("deepseek-flash",), model_factory=self.factory)
        self.assertEqual(copied.status(), {"state": "auth_required"})

    def test_malformed_or_wrong_protection_record_is_not_reported_ready(self):
        self.access.set_key("synthetic-key")
        path = self.credentials / "api-key.json"
        path.write_text('{"version":1,"protection":"unsupported","value":"synthetic-key"}')
        self.assertEqual(self.access.status(), {"state": "auth_required"})
        path.write_text("not a credential record")
        self.assertEqual(self.access.status(), {"state": "auth_required"})

    def test_member_authorization_is_rechecked_and_missing_key_never_grants_model_access(self):
        self.allowed = False
        with self.assertRaisesRegex(ModelStepError, "core_model_not_authorized"):
            self.step()
        self.assertFalse(self.credentials.parent.exists())
        self.allowed = True
        self.access.set_key("synthetic-key")
        proxy = self.proxy()
        self.before_dispatch = lambda: setattr(self, "allowed", False)
        with self.assertRaisesRegex(ModelStepError, "provider_permission_revoked"):
            self.step(proxy)
        self.assertEqual(self.keys, [])

    def test_model_allowlist_outer_guard_and_request_budgets_are_preserved(self):
        self.access = self.make_access(timeout_seconds=5, max_response_bytes=4096, max_context_bytes=512)
        self.access.set_key("synthetic-key")
        with self.assertRaisesRegex(ModelStepError, "core_model_request_rejected"):
            self.step(model="unapproved-model")
        with self.assertRaisesRegex(ModelStepError, "core_model_not_authorized"):
            self.step(guard=lambda *args: False)
        with self.assertRaisesRegex(ModelStepError, "core_model_context_budget_exceeded"):
            self.step(input_items=[{"role": "user", "content": "x" * 1024}])
        self.step(timeout_seconds=90, max_response_bytes=8388608)
        self.assertEqual(self.requests[0]["timeout_seconds"], 5)
        self.assertEqual(self.requests[0]["max_response_bytes"], 4096)

    def test_foreign_expired_or_unregistered_member_cannot_obtain_access(self):
        for member_id in ("invented", self.context.principal):
            with self.assertRaises(PermissionError):
                self.access.for_member(member_id, lambda *args: True)
        foreign = self.make_access(context=Context("foreign", self.context.scope, self.context.guest_boot))
        with self.assertRaises(PermissionError):
            foreign.for_member(self.member_id, lambda *args: True)
        expired = self.make_access(clock=lambda: time.time_ns() + 4_000_000_000_000)
        with self.assertRaises(PermissionError):
            expired.for_member(self.member_id, lambda *args: True)
        self.assertFalse(self.credentials.parent.exists())

    def test_member_proxy_has_no_key_or_operator_authentication_methods(self):
        proxy = self.proxy()
        for name in ("set_key", "status", "catalog", "begin_login", "refresh", "load"):
            self.assertFalse(hasattr(proxy, name))
        for name in ("begin_login", "refresh"):
            self.assertFalse(hasattr(self.access, name))


if __name__ == "__main__":
    unittest.main()
