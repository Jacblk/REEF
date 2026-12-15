"""Core model mediation reuses registered identities and never exports credentials."""

from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError
from reef.capabilities import Context
from reef.core._impl.model_access import CoreModelAccess
from reef.members import MemberRegistry


class CoreModelAccessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-core-model-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        MemberRegistry.provision(self.root / "members")
        self.registry = MemberRegistry(self.root / "members", authorize=lambda *args: True)
        self.context = Context("operator", "members:" + self.registry.config["registry_id"], str(uuid4()))
        created = self.registry.execute(self.context, "create", {"name": "Model member",
            "initial_note": "Use delegated model access.", "storage_bytes": 1048576,
            "retention_seconds": 3600}, uuid4().hex)
        self.assertEqual(created.status, "known")
        self.member_id = created.result["member"]["member_id"]
        self.bindings = []
        self.requests, self.authorizations = [], []
        self.before_dispatch = lambda: None
        self.model_result = {"output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "Answer from the core."}]}],
            "usage": {"input_tokens": 4, "output_tokens": 3}, "response_id": "response-core"}
        self.allowed = True
        owner = self

        class Client:
            def model(self, expected, effort, *, linked):
                owner.bindings.append((expected, effort))
                return self

            def step(self, **request):
                owner.before_dispatch()
                if not request["guard"]("model_request", {"model": request["model"]}):
                    raise ModelStepError("model_permission_revoked")
                owner.requests.append({"request": request})
                return owner.model_result

        self.client = Client()
        self.access = self.make_access()

    def make_access(self, **changes):
        return CoreModelAccess(self.root, **{"members": self.registry, "context": self.context,
            "models": ("allowed-model",), "client": self.client, "linked": lambda: True,
            "expected_ref": "codex:" + "c" * 64, **changes})

    def authorize(self, *arguments):
        self.authorizations.append(arguments)
        return self.allowed

    def proxy(self):
        return self.access.for_member(self.member_id, self.authorize)

    def step(self, proxy=None, **changes):
        return (proxy or self.proxy()).step(**{"model": "allowed-model",
            "input_items": [{"role": "user", "content": "Work within the delegated capability."}],
            "tools": [], "credential_ref": "member-cannot-select-another-account", "guard": lambda *args: True,
            **changes})

    def test_member_step_uses_core_binding_and_registered_member_policy(self):
        result = self.step()
        self.assertEqual(result["response_id"], "response-core")
        self.assertEqual(self.bindings, [("codex:" + "c" * 64, None)])
        self.assertIsNone(self.requests[0]["request"]["credential_ref"])
        self.assertTrue(self.authorizations)
        for context, capability, action, arguments, operation in self.authorizations:
            self.assertEqual(context.principal, self.member_id)
            self.assertEqual(context.scope, self.context.scope)
            self.assertEqual((capability, action), ("brains", "model_request"))
            self.assertEqual(arguments["member_id"], self.member_id)
            self.assertIsNone(operation)
        self.assertNotIn("core-private-", repr(result) + repr(self.access) + repr(self.proxy()))

    def test_unbound_profile_cannot_use_an_ambient_login(self):
        self.access = self.make_access(expected_ref=None)
        with self.assertRaisesRegex(AuthRequired, "codex_cli_login_required"):
            self.step()
        self.assertFalse(self.bindings)

    def test_payload_binding_rejects_a_provider_endpoint_outside_the_core_route(self):
        def wrong_route(**request):
            request["guard"].for_request(model=request["model"], input_items=request["input_items"],
                tools=request["tools"], endpoint="https://unapproved.invalid", request_bytes=100,
                max_output_tokens=None)

        self.client.step = wrong_route
        with self.assertRaisesRegex(ModelStepError, "core_model_recipient_rejected") as caught:
            self.step()
        self.assertFalse(caught.exception.uncertain)
        self.assertFalse(self.requests)

    def test_output_cap_is_never_silently_omitted_before_dispatch(self):
        self.access = self.make_access(client=None)
        with self.assertRaisesRegex(ModelStepError, "subscription_output_limit_unsupported"):
            self.step(max_output_tokens=17)
        self.assertFalse(self.bindings)

    def test_unregistered_or_foreign_member_cannot_obtain_proxy(self):
        for member_id in ("invented-member", self.context.principal):
            with self.assertRaises(PermissionError):
                self.access.for_member(member_id, self.authorize)
        foreign = self.make_access(context=Context("another-operator", self.context.scope, self.context.guest_boot))
        with self.assertRaises(PermissionError):
            foreign.for_member(self.member_id, self.authorize)
        self.assertEqual(self.bindings, [])

    def test_revocation_is_checked_again_at_provider_dispatch(self):
        proxy = self.proxy()
        self.before_dispatch = lambda: setattr(self, "allowed", False)
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked"):
            self.step(proxy)
        self.assertEqual(self.requests, [])

    def test_outer_harness_guard_and_registry_retention_both_remain_required(self):
        with self.assertRaisesRegex(ModelStepError, "core_model_not_authorized"):
            self.step(guard=lambda *args: False)
        self.access = self.make_access(clock=lambda: time.time_ns() + 4_000_000_000_000)
        with self.assertRaises(PermissionError):
            self.proxy()
        self.assertEqual(self.requests, [])

    def test_core_request_budgets_cannot_be_enlarged_by_member(self):
        self.access = self.make_access(timeout_seconds=5, max_response_bytes=4096, max_context_bytes=512)
        self.step(timeout_seconds=90, max_response_bytes=8388608)
        request = self.requests[-1]["request"]
        self.assertEqual(request["timeout_seconds"], 5)
        self.assertEqual(request["max_response_bytes"], 4096)
        with self.assertRaisesRegex(ModelStepError, "core_model_request_rejected"):
            self.step(model="other-model")
        with self.assertRaisesRegex(ModelStepError, "core_model_context_budget_exceeded"):
            self.step(input_items=[{"role": "user", "content": "x" * 1024}])
        self.assertEqual(len(self.requests), 1)

    def test_unexpected_provider_observation_cannot_export_extra_credential_fields(self):
        self.model_result = {"output": [], "access_token": "core-private-access"}
        with self.assertRaisesRegex(ModelStepError, "core_model_outcome_unknown") as caught:
            self.step()
        self.assertTrue(caught.exception.uncertain)
        self.assertNotIn("core-private-access", str(caught.exception))

    def test_input_is_copied_and_proxy_has_no_operator_authentication_methods(self):
        proxy = self.proxy()
        for name in ("begin_login", "refresh", "status", "catalog"):
            self.assertFalse(hasattr(proxy, name))
        items = [{"role": "user", "content": "Original"}]
        self.step(proxy, input_items=items)
        self.requests[-1]["request"]["input_items"][0]["content"] = "Changed by provider"
        self.assertEqual(items[0]["content"], "Original")

    def test_configured_reasoning_reaches_the_bound_client_without_member_override(self):
        self.access = self.make_access(reasoning_effort="high")
        self.assertEqual(self.bindings, [])
        self.step()
        self.assertEqual(self.bindings, [("codex:" + "c" * 64, "high")])
        for invalid in (True, 1, [], "", "ultra", "ULTRA", "unknown"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.make_access(reasoning_effort=invalid)


if __name__ == "__main__":
    unittest.main()
