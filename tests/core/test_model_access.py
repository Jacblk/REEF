"""Core model mediation reuses registered identities and never exports credentials."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.parse import parse_qs
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError, OpenAIPlanOAuth, OpenAIResponsesModel, RefreshUnknown
from reef.capabilities import Context
from reef.core._impl.model_access import CoreModelAccess
from reef.members import MemberRegistry


class OAuthFixture:
    def __init__(self, root):
        self.root = root
        self.calls = []
        self.record = None
        self.now = time.time_ns()

    def status(self):
        self.calls.append("status")
        return {"state": "ready" if self.record else "auth_required", "application": "Reef"}

    def begin_login(self, *, port=0):
        self.calls.append(("login", port))
        self.record = {"access_token": "core-private-access", "refresh_token": "core-private-refresh",
                       "subject": "operator-account", "expires_ns": self.now + 3_600_000_000_000}
        return {"callback_ready": True}

    def bind(self, broker, reference):
        self.calls.append("bind")
        if self.record is None:
            raise AuthRequired("credential_missing")
        broker.register_oauth(reference, load=lambda: self.record, save=lambda value: None,
                              refresh=lambda value: self.fail_refresh(), expected_subject="operator-account")

    def fail_refresh(self):
        raise AssertionError("A current credential must not be renewed automatically")

    def refresh(self, *, refresh_window_seconds=30):
        self.calls.append("refresh")
        self.refresh_window_seconds = refresh_window_seconds
        self.record["access_token"] = "core-private-renewed"
        self.record["expires_ns"] = self.now + 7_200_000_000_000
        return {"state": "ready"}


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
        self.oauth = OAuthFixture(self.root / "oauth")
        self.requests, self.authorizations = [], []
        self.before_dispatch = lambda: None
        self.model_result = {"output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "Answer from the core."}]}],
            "usage": {"input_tokens": 4, "output_tokens": 3}, "response_id": "response-core"}
        self.allowed = True
        owner = self

        class ModelFixture:
            def __init__(self, broker):
                self.broker = broker

            def step(self, **request):
                owner.before_dispatch()
                if not request["guard"]("model_request", {"model": request["model"]}):
                    raise ModelStepError("model_permission_revoked")
                lease = self.broker.acquire(request["credential_ref"], "oauth")
                owner.requests.append({"request": request, "secret_used_by_core": lease.access_token})
                return owner.model_result

            def catalog(self, reference):
                self.broker.acquire(reference, "oauth")
                return [{"slug": "allowed-model", "display_name": "Allowed"},
                        {"slug": "other-model", "display_name": "Other"}]

        self.model_factory = ModelFixture
        self.access = self.make_access()

    def make_access(self, **changes):
        return CoreModelAccess(self.root / "oauth", **{"members": self.registry, "context": self.context,
            "models": ("allowed-model",), "oauth_factory": lambda root: self.oauth,
            "model_factory": self.model_factory, **changes})

    def saved_plan(self, request, *, seed=True, **options):
        clock = lambda: self.oauth.now
        profile = OpenAIPlanOAuth(self.root / "oauth", request=request, clock=clock)
        if seed:
            profile._write({"schema": 1, "issuer": "https://auth.openai.com", "subject": "operator-account",
                "ext_agent_host_id": profile.host_identity(), "client_id": "client", "id_token": "id",
                "scopes": ["openid", "offline_access", "resource.invoke", "chatgpt.tokens.use.direct"],
                "access_token": "old-access", "refresh_token": "old-refresh", "expires_ns": self.oauth.now})
        return self.make_access(clock=clock, oauth_factory=lambda root: profile, **options)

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

    def test_member_step_uses_core_credential_and_registered_member_policy(self):
        self.access.begin_login()
        result = self.step()
        self.assertEqual(result["response_id"], "response-core")
        self.assertEqual(self.requests[0]["secret_used_by_core"], "core-private-access")
        self.assertEqual(self.requests[0]["request"]["credential_ref"], "reef-core-openai-plan")
        self.assertTrue(self.authorizations)
        for context, capability, action, arguments, operation in self.authorizations:
            self.assertEqual(context.principal, self.member_id)
            self.assertEqual(context.scope, self.context.scope)
            self.assertEqual((capability, action), ("brains", "model_request"))
            self.assertEqual(arguments["member_id"], self.member_id)
            self.assertIsNone(operation)
        self.assertNotIn("core-private-", repr(result) + repr(self.access) + repr(self.proxy()))

    def test_authorized_step_rotates_an_expired_plan_before_dispatch_only_once(self):
        exchanges = []

        def renew(method, url, body, headers):
            exchanges.append((method, parse_qs(body.decode("ascii"))))
            return {"access_token": "new-access", "refresh_token": "new-refresh",
                    "token_type": "Bearer", "expires_in": 3600}

        self.access = self.saved_plan(renew)
        self.oauth.now -= 1
        self.step()
        self.assertEqual(exchanges, [])
        self.oauth.now += 1
        self.step()
        self.access = self.saved_plan(renew, seed=False)
        self.step()
        self.assertEqual(len(exchanges), 1)
        method, params = exchanges[0]
        self.assertEqual((method, params["grant_type"], params["refresh_token"]),
                         ("POST", ["refresh_token"], ["old-refresh"]))
        self.assertEqual([call["secret_used_by_core"] for call in self.requests],
                         ["old-access", "new-access", "new-access"])

    def test_expired_plan_is_untouched_by_reads_and_rejected_requests(self):
        exchanges, sent = [], []

        def adapter(broker):
            return OpenAIResponsesModel(broker, transport=lambda *args, **kwargs: sent.append(True))

        self.access = self.saved_plan(lambda *args: exchanges.append(True), model_factory=adapter)
        self.assertEqual(self.access.status()["reason"], "credential_expired")
        self.assertIsNotNone(self.access.identity())
        with self.assertRaisesRegex(AuthRequired, "credential_expired"):
            self.access.catalog()
        with self.assertRaisesRegex(AuthRequired, "credential_expired"):
            self.access.context_limits("allowed-model")
        with self.assertRaisesRegex(ModelStepError, "core_model_not_authorized"):
            self.step(guard=lambda *args: False)
        with self.assertRaisesRegex(ModelStepError, "model_interrupted"):
            self.step(interrupted=lambda: True)
        with self.assertRaisesRegex(ModelStepError, "subscription_output_limit_unsupported"):
            self.step(max_output_tokens=32)
        self.assertEqual((exchanges, sent), ([], []))

    def test_expiry_does_not_override_invalid_credentials_or_subject_mismatch(self):
        for change, reason in (({"refresh_token": ""}, "credential_invalid"),
                               ({"subject": "other-account"}, "credential_subject_mismatch"),
                               ({"expires_ns": 0}, "credential_expiry_invalid")):
            with self.subTest(reason=reason):
                self.access.begin_login()
                self.oauth.record.update({"expires_ns": self.oauth.now, **change})
                with self.assertRaisesRegex(AuthRequired, reason):
                    self.step()
                self.assertEqual(self.requests, [])

    def test_failed_rotation_requires_operator_recovery_even_after_reopening(self):
        for error, failure, state, reason in (
                (AuthRequired("oauth_invalid_grant"), AuthRequired, "auth_required", "oauth_invalid_grant"),
                (OSError("lost response"), RefreshUnknown, "unknown", "credential_exchange_unconfirmed")):
            with self.subTest(state=state):
                exchanges = []

                def fail(*args):
                    exchanges.append(True)
                    raise error

                self.access = self.saved_plan(fail)
                with self.assertRaises(failure) as first:
                    self.step()
                self.access = self.saved_plan(fail, seed=False)
                status = self.access.status()
                self.assertEqual((status["state"], status["reason"]), (state, reason))
                with self.assertRaises(failure) as reopened:
                    self.step()
                if failure is RefreshUnknown:
                    self.assertIs(first.exception.model_not_sent, True)
                    self.assertIs(reopened.exception.model_not_sent, True)
                self.assertEqual(exchanges, [True])
                self.assertEqual(self.requests, [])

    def test_only_pre_dispatch_credential_uncertainty_is_marked_unsent(self):
        class BusyProfile:
            def bind(self, broker, reference):
                raise RefreshUnknown("oauth_profile_busy")

        self.access = self.make_access(oauth_factory=lambda root: BusyProfile())
        with self.assertRaises(RefreshUnknown) as busy:
            self.step()
        self.assertIs(busy.exception.model_not_sent, True)
        self.assertEqual(self.requests, [])

        def uncertain(*args, **options):
            raise RefreshUnknown("provider_reply_unknown")

        self.access = self.make_access(model_factory=lambda broker: OpenAIResponsesModel(
            broker, transport=uncertain))
        self.access.begin_login()
        with self.assertRaises(RefreshUnknown) as sent:
            self.step()
        self.assertFalse(getattr(sent.exception, "model_not_sent", False))

    def test_authority_revoked_during_rotation_blocks_dispatch(self):
        def renew(*args):
            self.allowed = False
            return {"access_token": "new-access", "refresh_token": "new-refresh",
                    "token_type": "Bearer", "expires_in": 3600}

        self.access = self.saved_plan(renew)
        with self.assertRaisesRegex(ModelStepError, "core_model_not_authorized"):
            self.step()
        self.assertEqual(self.access.status()["state"], "ready")
        self.assertEqual(self.requests, [])

    def test_provider_rejection_or_uncertainty_never_triggers_rotation_or_replay(self):
        for status, failure in ((401, AuthRequired), (503, ModelStepError)):
            with self.subTest(status=status):
                sent, exchanges = [], []

                def send(*args, **options):
                    sent.append(True)
                    return status, b""

                self.access = self.saved_plan(lambda *args: exchanges.append(True),
                    model_factory=lambda broker: OpenAIResponsesModel(broker, transport=send))
                self.oauth.now -= 1
                with self.assertRaises(failure):
                    self.step()
                self.assertEqual((sent, exchanges), ([True], []))

    def test_payload_binding_rejects_a_provider_endpoint_outside_the_core_route(self):
        class RedirectedModel(OpenAIResponsesModel):
            endpoint = "https://unapproved.example/responses"

        sent = []
        self.access = self.make_access(model_factory=lambda broker: RedirectedModel(broker,
            transport=lambda *args, **kwargs: sent.append(True)))
        self.access.begin_login()
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as caught:
            self.step()
        self.assertFalse(caught.exception.uncertain)
        self.assertEqual(sent, [])

    def test_request_budget_binding_rejects_unsupported_subscription_output_allowance(self):
        seen, sent = [], []

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            self.assertTrue(guard("model_request", arguments))
            sent.append(body)
            response = {"id": "budget-response", "status": "completed", "output": [],
                        "usage": {"input_tokens": 1, "output_tokens": 1}}
            return 200, ("data: " + json.dumps({"type": "response.completed", "response": response})
                         + "\n\n").encode()

        def allowed(*arguments):
            return True

        def for_request(**payload):
            seen.append(payload)
            return lambda *arguments: True

        allowed.for_request = for_request
        self.access = self.make_access(model_factory=lambda broker: OpenAIResponsesModel(broker,
            transport=transport))
        self.access.begin_login()
        with self.assertRaisesRegex(ModelStepError, "subscription_output_limit_unsupported"):
            self.step(guard=allowed, max_output_tokens=128)
        self.assertEqual(sent, [])
        self.assertEqual(seen, [])
        self.step(guard=allowed)
        self.assertEqual(len(sent), 1)
        self.assertEqual(seen[0]["request_bytes"], len(sent[0]))
        self.assertIsNone(seen[0]["max_output_tokens"])
        self.assertNotIn("max_output_tokens", json.loads(sent[0]))

    def test_unregistered_or_foreign_member_cannot_obtain_proxy(self):
        for member_id in ("invented-member", self.context.principal):
            with self.assertRaises(PermissionError):
                self.access.for_member(member_id, self.authorize)
        foreign = self.make_access(context=Context("another-operator", self.context.scope, self.context.guest_boot))
        with self.assertRaises(PermissionError):
            foreign.for_member(self.member_id, self.authorize)
        self.assertEqual(self.oauth.calls, [])

    def test_revocation_is_checked_again_at_provider_dispatch(self):
        self.access.begin_login()
        proxy = self.proxy()
        self.before_dispatch = lambda: setattr(self, "allowed", False)
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked"):
            self.step(proxy)
        self.assertEqual(self.requests, [])

    def test_outer_harness_guard_and_registry_retention_both_remain_required(self):
        self.access.begin_login()
        with self.assertRaisesRegex(ModelStepError, "core_model_not_authorized"):
            self.step(guard=lambda *args: False)
        self.access = self.make_access(clock=lambda: time.time_ns() + 4_000_000_000_000)
        with self.assertRaises(PermissionError):
            self.proxy()
        self.assertEqual(self.requests, [])

    def test_core_request_budgets_cannot_be_enlarged_by_member(self):
        self.access = self.make_access(timeout_seconds=5, max_response_bytes=4096, max_context_bytes=512)
        self.access.begin_login()
        self.step(timeout_seconds=90, max_response_bytes=8388608)
        request = self.requests[-1]["request"]
        self.assertEqual(request["timeout_seconds"], 5)
        self.assertEqual(request["max_response_bytes"], 4096)
        with self.assertRaisesRegex(ModelStepError, "core_model_request_rejected"):
            self.step(model="other-model")
        with self.assertRaisesRegex(ModelStepError, "core_model_context_budget_exceeded"):
            self.step(input_items=[{"role": "user", "content": "x" * 1024}])
        self.assertEqual(len(self.requests), 1)

    def test_operator_login_and_refresh_are_explicit_and_proxy_survives_login(self):
        proxy = self.proxy()
        self.assertEqual(self.access.status()["state"], "auth_required")
        with self.assertRaises(AuthRequired):
            self.step(proxy)
        self.assertNotIn("refresh", self.oauth.calls)
        self.assertNotIn(("login", 0), self.oauth.calls)
        self.assertEqual(self.access.begin_login(port=1455), {"callback_ready": True})
        self.step(proxy)
        self.assertEqual(self.access.refresh(), {"state": "ready"})
        self.assertEqual(self.oauth.refresh_window_seconds, 30)
        self.assertEqual(self.access.refresh(refresh_window_seconds=300), {"state": "ready"})
        self.assertEqual(self.oauth.refresh_window_seconds, 300)
        self.step(proxy)
        self.assertEqual(self.requests[-1]["secret_used_by_core"], "core-private-renewed")
        self.assertEqual(self.access.catalog(), [{"slug": "allowed-model", "display_name": "Allowed"}])

    def test_unexpected_provider_observation_cannot_export_extra_credential_fields(self):
        self.access.begin_login()
        self.model_result = {"output": [], "access_token": "core-private-access"}
        with self.assertRaisesRegex(ModelStepError, "core_model_outcome_unknown") as caught:
            self.step()
        self.assertTrue(caught.exception.uncertain)
        self.assertNotIn("core-private-access", str(caught.exception))

    def test_input_is_copied_and_proxy_has_no_operator_authentication_methods(self):
        self.access.begin_login()
        proxy = self.proxy()
        for name in ("begin_login", "refresh", "status", "catalog"):
            self.assertFalse(hasattr(proxy, name))
        items = [{"role": "user", "content": "Original"}]
        self.step(proxy, input_items=items)
        self.requests[-1]["request"]["input_items"][0]["content"] = "Changed by provider"
        self.assertEqual(items[0]["content"], "Original")

    def test_construction_and_member_binding_do_not_acquire_oauth_profile_lock(self):
        calls = []

        def busy_profile(root):
            calls.append(root)
            raise RefreshUnknown("oauth_profile_busy")

        self.access = self.make_access(oauth_factory=busy_profile)
        self.proxy()
        self.assertEqual(calls, [])
        with self.assertRaisesRegex(RefreshUnknown, "oauth_profile_busy"):
            self.access.status()
        self.assertEqual(len(calls), 1)
        self.proxy()
        self.assertEqual(len(calls), 1)

    def test_configured_reasoning_reaches_oauth_request_without_member_override(self):
        requests, configurations = [], []

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            self.assertTrue(guard("model_request", arguments))
            requests.append(json.loads(body))
            response = {"id": "resp_effort", "status": "completed", **self.model_result}
            return 200, ("data: " + json.dumps({"type": "response.completed", "response": response}) + "\n\n").encode()

        def model_factory(broker, **configuration):
            configurations.append(configuration)
            return OpenAIResponsesModel(broker, transport=transport, **configuration)

        for model, effort in (("gpt-6-astra", "xhigh"), ("gpt-6.1-sol", "max")):
            with self.subTest(model=model, effort=effort):
                self.access = self.make_access(models=(model,), reasoning_effort=effort, model_factory=model_factory)
                self.access.begin_login()
                self.step(model=model)
                self.assertEqual(configurations[-1], {"reasoning_effort": effort})
                self.assertEqual(requests[-1]["reasoning"], {"effort": effort})
                self.assertEqual(requests[-1]["model"], model)
                with self.assertRaises(TypeError):
                    self.step(model=model, reasoning_effort="low")
        self.assertEqual(len(requests), 2)

    def test_default_reasoning_preserves_existing_factory_contract_and_rejects_invalid_config(self):
        configurations = []

        def model_factory(broker, **configuration):
            configurations.append(configuration)
            return self.model_factory(broker)

        self.access = self.make_access(reasoning_effort=None, model_factory=model_factory)
        self.access.begin_login()
        self.step()
        self.assertEqual(configurations, [{}])
        calls = list(self.oauth.calls)
        for invalid in (True, 1, [], "", "ultra", "ULTRA", "unknown"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.make_access(reasoning_effort=invalid)
        self.assertEqual(self.oauth.calls, calls)


if __name__ == "__main__":
    unittest.main()
