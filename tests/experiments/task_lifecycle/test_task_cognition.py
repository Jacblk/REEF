"""Exercise bounded cognition through Session with a substituted provider only."""

from pathlib import Path
from contextlib import nullcontext
from hashlib import sha256
import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_cognition import CognitionAdapter, CognitionBackend, draft_grant, validate_candidate
import experiments.task_lifecycle.task_cognition as cognition


class CognitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="reef-task-cognition-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.context = Context("B", "run:outer-boot", "00000000-0000-4000-8000-000000000001")
        self.args = {"task_id": "a1" * 16, "fixture_sha256": "b2" * 32,
                     "source_sha256": "c3" * 32, "rule_sha256": "d4" * 32,
                     "projection": {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}}
        self.grant = draft_grant(self.context.scope, **self.args, grant_id="e5" * 16,
                                 not_before=100, expires_at=200, retain_until=300)
        self.grant.update(authorized=True, approval_ref="local-substituted-test")
        self.folder = CognitionBackend.provision(self.root, self.grant)
        self.calls = []
        self.operation = "f6" * 16

    def sender(self, body, grant, record):
        self.calls.append(body)
        return {"id": "substituted-provider-response", "model": "deepseek-flash",
                "choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": '{"operation":"compare"}'}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 7, "total_tokens": 87}}

    def session(self, *, sender=None, authorize=None, context=None):
        backend = CognitionBackend(self.folder, sender=sender or self.sender,
                                   authorize=authorize or (lambda *args: True), now=lambda: 150)
        context = context or self.context
        return Session(context, [CognitionAdapter(context, backend)], authorize=lambda *args: True)

    def submit(self, session, **changes):
        return session.execute("cognition", {"version": 1, "action": "submit",
                                             "operation_id": self.operation,
                                             "arguments": {**self.args, **changes}})

    def test_original_candidate_survives_session_and_backend_reconstruction(self):
        first = self.submit(self.session())
        self.assertEqual(first["status"], "known")
        self.assertEqual(first["result"]["candidate"], '{"operation":"compare"}')
        recovered = self.session().lookup(first["operation"])
        self.assertEqual(recovered, first)
        self.assertEqual(self.submit(self.session()), first)
        self.assertEqual(len(self.calls), 1)

    def test_lost_reply_after_durable_candidate_recovers_on_a_new_boot(self):
        class LoseReply(CognitionAdapter):
            def execute(self, *args):
                super().execute(*args)
                raise TimeoutError("Guest did not receive the durable candidate")
        backend = CognitionBackend(self.folder, sender=self.sender,
                                   authorize=lambda *args: True, now=lambda: 150)
        session = Session(self.context, [LoseReply(self.context, backend)], authorize=lambda *args: True)
        uncertain = self.submit(session)
        self.assertEqual(uncertain["status"], "unknown")
        next_boot = Context("B", self.context.scope, "00000000-0000-4000-8000-000000000002")
        original = self.session(context=next_boot).lookup(uncertain["operation"])
        self.assertEqual(original["status"], "known")
        self.assertEqual(original["result"]["candidate"], '{"operation":"compare"}')
        self.assertEqual(len(self.calls), 1)

    def test_provider_timeout_retains_reservation_and_never_resubmits(self):
        def timeout(body, grant, record):
            self.calls.append(body)
            raise TimeoutError("Possibly disclosed or charged")
        first = self.submit(self.session(sender=timeout))
        self.assertEqual(first["status"], "unknown")
        self.assertEqual(self.session().lookup(first["operation"]), first)
        self.assertEqual(self.submit(self.session()), first)
        self.operation = "07" * 16
        self.assertEqual(self.submit(self.session())["reason"], "call_allowance_exhausted")
        self.assertEqual(len(self.calls), 1)

    def test_process_crash_without_outcome_keeps_the_original_unknown(self):
        def crash(body, grant, record):
            self.calls.append(body)
            raise SystemExit(19)
        with self.assertRaises(SystemExit):
            self.submit(self.session(sender=crash))
        response = self.submit(self.session())
        self.assertEqual(response["status"], "unknown")
        self.assertEqual(response["reason"], "reserved_without_verified_outcome")
        self.assertEqual(len(self.calls), 1)

    def test_explicit_permission_denial_is_rejected_before_submission(self):
        response = self.submit(self.session(authorize=lambda *args: False))
        self.assertEqual(response["status"], "rejected")
        self.assertEqual(response["reason"], "not_authorized")
        self.assertEqual(self.calls, [])

    def test_revocation_at_send_keeps_consumed_reservation_without_sender_call(self):
        response = self.submit(self.session(authorize=lambda context, grant, phase: phase != "send"))
        self.assertEqual(response["status"], "unknown")
        self.assertEqual(response["reason"], "provider_PermissionError")
        self.assertEqual(self.submit(self.session()), response)
        self.assertEqual(self.calls, [])

    def test_unapproved_expired_revoked_and_exhausted_grants_cannot_send(self):
        cases = [({"authorized": False}, "grant_not_active"),
                 ({"expires_at": 149}, "grant_not_active"),
                 ({"pricing_expires_at": 149}, "grant_not_active"),
                 ({"max_calls": 0}, "call_allowance_exhausted"),
                 ({"input_token_limit": 4095}, "token_allowance_exhausted"),
                 ({"output_token_limit": 127}, "token_allowance_exhausted"),
                 ({"spending_limit_nusd": 1_382_399}, "spending_allowance_exhausted"),
                 ({"rights": {**self.grant["rights"], "disclose": False}}, "grant_not_active")]
        for changes, reason in cases:
            with self.subTest(changes=changes):
                (self.folder / "grant.json").write_text(json.dumps({**self.grant, **changes}), encoding="utf-8")
                response = self.submit(self.session())
                self.assertEqual(response["status"], "rejected")
                self.assertEqual(response["reason"], reason)
        self.assertEqual(self.calls, [])

    def test_foreign_identity_and_new_scope_cannot_use_original_grant(self):
        original = self.submit(self.session())
        contexts = [Context("A", self.context.scope, self.context.guest_boot),
                    Context("Core", self.context.scope, self.context.guest_boot),
                    Context("B", "new-run:outer-boot", self.context.guest_boot)]
        for context in contexts:
            with self.subTest(principal=context.principal, scope=context.scope):
                session = self.session(context=context)
                self.assertEqual(self.submit(session)["reason"], "not_authorized")
                self.assertEqual(session.lookup(original["operation"])["reason"], "invalid_operation_reference")
                forged = {**original["operation"], "principal": context.principal, "scope": context.scope}
                self.assertEqual(session.lookup(forged)["reason"], "not_authorized")
        self.assertEqual(len(self.calls), 1)

    def test_changed_payload_extra_fields_and_non_integer_measurements_are_rejected(self):
        self.submit(self.session())
        cases = [{"source_sha256": "e9" * 32}, {"extra": "not allowed"},
                 {"projection": {**self.args["projection"], "command": "sh"}},
                 {"projection": {**self.args["projection"], "measurements": [True, 29]}}]
        for changes in cases:
            with self.subTest(changes=changes):
                self.assertEqual(self.submit(self.session(), **changes)["status"], "rejected")
        self.assertEqual(len(self.calls), 1)

    def test_missing_provider_evidence_prevents_candidate_recovery_and_new_send(self):
        first = self.submit(self.session())
        (self.folder / "provider-response.json").unlink()
        self.assertEqual(self.session().lookup(first["operation"])["status"], "unknown")
        self.assertEqual(self.submit(self.session())["status"], "unknown")
        self.assertEqual(len(self.calls), 1)

    def test_tampered_candidate_cannot_override_the_original_provider_response(self):
        first = self.submit(self.session())
        path = self.folder / "outcome.json"
        outcome = json.loads(path.read_bytes())
        outcome["result"]["candidate"] = '{"operation":"sum"}'
        path.write_text(json.dumps(outcome), encoding="utf-8")
        self.assertEqual(self.session().lookup(first["operation"])["status"], "unknown")
        self.assertEqual(len(self.calls), 1)

    def test_malformed_candidate_is_retained_but_cannot_become_an_operation(self):
        def malformed(body, grant, record):
            result = self.sender(body, grant, record)
            result["choices"][0]["message"]["content"] = '{"operation":"sum","command":"rm"}'
            return result
        response = self.submit(self.session(sender=malformed))
        self.assertEqual(response["status"], "known")
        with self.assertRaises(ValueError):
            validate_candidate(response["result"]["candidate"])
        self.assertEqual(self.session().lookup(response["operation"]), response)

    def test_candidate_whitelist_rejects_code_duplicate_keys_and_unbounded_fields(self):
        for text in ('print(17+29)', '{"operation":"shell"}',
                     '{"operation":"sum","operation":"compare"}', '{"operation":true}', '{}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate_candidate(text)
        self.assertEqual(validate_candidate('{"operation":"sum"}'), {"operation": "sum"})

    def test_new_run_cannot_reprovision_an_already_consumed_grant(self):
        self.submit(self.session())
        changed = {**self.grant, "scope": "another-run:outer-boot"}
        with self.assertRaises(FileExistsError):
            CognitionBackend.provision(self.root, changed)
        self.assertEqual(len(self.calls), 1)


class OpenAICognitionTests(unittest.TestCase):
    session = CognitionTests.session
    submit = CognitionTests.submit

    def setUp(self):
        CognitionTests.setUp(self)
        self.legacy_folder, self.legacy_grant = self.folder, self.grant
        self.grant = draft_grant(self.context.scope, **self.args, grant_id="19" * 16,
            not_before=100, expires_at=200, retain_until=300, provider="OpenAI")
        self.grant.update(authorized=True, approval_ref="local-substituted-openai-test")
        self.folder = CognitionBackend.provision(self.root, self.grant)

    def sender(self, body, grant, record):
        response = CognitionTests.sender(self, body, grant, record)
        response.update(model="gpt-6-luna", service_tier="default")
        response["usage"].update(prompt_tokens_details={"cached_tokens": 0, "cache_write_tokens": 80},
                                 completion_tokens_details={"reasoning_tokens": 0, "text_tokens": 7})
        return response

    def test_explicit_profile_keeps_exact_payload_and_finite_reservation(self):
        first = self.submit(self.session())
        self.assertEqual(first["status"], "known", first)
        body = json.loads(self.calls[0])
        self.assertEqual(set(body), {"model", "messages", "max_completion_tokens", "reasoning_effort",
                                    "stream", "store", "service_tier"})
        self.assertEqual({k: v for k, v in body.items() if k != "messages"}, {
            "model": "gpt-6-luna", "max_completion_tokens": 128, "reasoning_effort": "none",
            "stream": False, "store": False, "service_tier": "default"})
        legacy = cognition.request_body(self.args["projection"])
        self.assertEqual(sha256(legacy).hexdigest(), "dafbb029c2141c9a3ef2780e08a50e5b835d47fc441776f8d087065d8fe24ea0")
        self.assertEqual(body["messages"], json.loads(legacy)["messages"])
        reservation = json.loads((self.folder / "reservation.json").read_bytes())
        self.assertEqual(reservation["spending_nusd"], 1_088_000)
        self.assertEqual(self.grant["spending_limit_nusd"], 10_000_000)
        self.assertEqual(self.session().lookup(first["operation"]), first)
        self.assertEqual(len(self.calls), 1)

    def test_lost_reply_recovers_the_original_openai_candidate_without_resubmission(self):
        CognitionTests.test_lost_reply_after_durable_candidate_recovers_on_a_new_boot(self)

    def test_openai_timeout_consumes_its_grant_without_provider_fallback(self):
        CognitionTests.test_provider_timeout_retains_reservation_and_never_resubmits(self)
        self.assertFalse((self.legacy_folder / "reservation.json").exists())

    def test_openai_missing_authority_or_budget_prevents_submission(self):
        for change, reason in (({"authorized": False}, "grant_not_active"),
                               ({"max_calls": 0}, "call_allowance_exhausted"),
                               ({"input_token_limit": 4095}, "token_allowance_exhausted"),
                               ({"spending_limit_nusd": 1_087_999}, "spending_allowance_exhausted")):
            with self.subTest(change=change):
                (self.folder / "grant.json").write_text(json.dumps({**self.grant, **change}), encoding="utf-8")
                self.assertEqual(self.submit(self.session())["reason"], reason)
        self.assertEqual(self.calls, [])

    def test_mixed_provider_host_model_version_rates_and_body_binding_are_rejected(self):
        for change in ({"provider": "DeepSeek"}, {"host": "api.deepseek.com"}, {"route": "/chat/completions"},
                       {"model": "gpt-6.2-astra"}, {"model_version": "gpt-6-luna-2026-11-24"},
                       {"input_rate_nusd": 100}, {"output_rate_nusd": 1200},
                       {"request_sha256": self.legacy_grant["request_sha256"]}, {"spending_limit_nusd": 10_000_001}):
            with self.subTest(change=change):
                grant = {**self.grant, **change}
                with self.assertRaises(ValueError):
                    cognition.validate_grant(grant)
                (self.folder / "grant.json").write_text(json.dumps(grant), encoding="utf-8")
                self.assertEqual(self.submit(self.session())["status"], "unknown")
        self.assertEqual(self.calls, [])
        self.assertFalse((self.folder / "reservation.json").exists())

    def test_profile_mismatched_or_unbounded_provider_outcome_stays_unknown(self):
        changes = [{"model": "deepseek-flash"}, {"model": "gpt-6-luna-unknown-snapshot"},
                   {"service_tier": "priority"}, {"completion_tokens_details": {"reasoning_tokens": 1}},
                   {"prompt_tokens_details": {"cache_write_tokens": 81}},
                   {"prompt_tokens_details": {"cached_tokens": 80, "cache_write_tokens": 1}},
                   {"prompt_tokens_details": {"audio_tokens": 1}},
                   {"completion_tokens_details": {"text_tokens": True}}, {"refusal": "refused"}]
        for index, change in enumerate(changes):
            with self.subTest(change=change):
                grant = {**self.grant, "grant_id": format(index + 100, "032x")}
                self.folder = CognitionBackend.provision(self.root, grant)
                def invalid(body, supplied, record):
                    response = self.sender(body, supplied, record)
                    for key, value in change.items():
                        if key.endswith("_details"):
                            response["usage"][key] = value
                        elif key == "refusal":
                            response["choices"][0]["message"][key] = value
                        else:
                            response[key] = value
                    return response
                first = self.submit(self.session(sender=invalid))
                self.assertEqual(first["status"], "unknown", first)
                self.assertEqual(self.session().lookup(first["operation"]), first)
                self.assertTrue((self.folder / "provider-response.json").exists())
        self.assertEqual(len(self.calls), len(changes))

    def test_sender_is_bound_before_any_credential_or_network_access(self):
        key_reads = []
        sender = cognition.provider_sender(self.grant, lambda: key_reads.append(True) or "not-a-live-key")
        body = cognition.request_body(self.args["projection"], provider="OpenAI")
        with patch.object(cognition.socket, "getaddrinfo", side_effect=AssertionError("No network allowed")) as connection:
            for request, grant in ((body, self.legacy_grant),
                                   (body, {**self.grant, "approval_ref": "changed"}),
                                   (cognition.request_body(self.args["projection"]), self.grant)):
                with self.subTest(grant=grant["provider"]), self.assertRaises(ValueError):
                    sender(request, grant, lambda *args: None)
            connection.assert_not_called()
        self.assertEqual(key_reads, [])

    def test_bound_openai_transport_tls_failure_never_changes_provider_or_retries(self):
        key_reads = []
        sender = cognition.provider_sender(self.grant, lambda: key_reads.append(True) or "local-test-key")
        tls_context = MagicMock()
        tls_context.wrap_socket.side_effect = cognition.ssl.SSLEOFError("Substituted handshake failure")
        with patch.object(type(sender), "_deadline", return_value=nullcontext()), \
                patch.object(cognition.ssl, "SSLContext", return_value=tls_context), \
                patch.object(cognition.socket, "getaddrinfo", return_value=[
                    (cognition.socket.AF_INET, cognition.socket.SOCK_STREAM, cognition.socket.IPPROTO_TCP,
                     "", ("192.0.2.1", 443))]) as resolve, \
                patch.object(cognition.socket, "socket") as connect:
            first = self.submit(self.session(sender=sender))
            self.assertEqual(first["status"], "unknown")
            self.assertEqual(first["reason"], "provider_SSLEOFError")
            self.assertEqual(self.submit(self.session(sender=sender)), first)
            self.assertEqual(self.session(sender=sender).lookup(first["operation"]), first)
            resolve.assert_called_once_with("api.openai.com", 443, 0, cognition.socket.SOCK_STREAM)
            connect.assert_called_once_with(cognition.socket.AF_INET, cognition.socket.SOCK_STREAM, cognition.socket.IPPROTO_TCP)
            connect.return_value.settimeout.assert_called_once_with(35)
            connect.return_value.connect.assert_called_once_with(("192.0.2.1", 443))
            self.assertEqual(tls_context.wrap_socket.call_args.kwargs, {"server_hostname": "api.openai.com"})
        self.assertEqual(key_reads, [True])
        self.assertEqual({p.name for p in self.folder.iterdir()},
                         {"grant.json", "reservation.json", "request-body.raw", "outcome.json", "network-diagnostics.json"})
        self.assertFalse((self.legacy_folder / "reservation.json").exists())

    def test_an_openai_profile_cannot_replenish_a_consumed_deepseek_grant(self):
        original_folder = self.folder
        self.folder = self.legacy_folder
        self.submit(self.session(sender=lambda body, grant, record: CognitionTests.sender(self, body, grant, record)))
        with self.assertRaises(FileExistsError):
            CognitionBackend.provision(self.root, {**self.grant, "grant_id": self.legacy_grant["grant_id"]})
        self.folder = original_folder
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
