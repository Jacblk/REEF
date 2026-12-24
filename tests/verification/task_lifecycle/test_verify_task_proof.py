"""Audit real local captures and reject independently resealed contradictions."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import tests.experiments.task_lifecycle.test_task_workflow as workflow
from verification.task_lifecycle.verify_task_proof import audit


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class InputBudgetTests(unittest.TestCase):
    def test_oversized_member_is_rejected_before_any_unbounded_read(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        member = root / "huge"
        with member.open("wb") as stream:
            stream.truncate((64 << 20) + 1)
        manifest = {"format": "reef-task-proof-v1", "mode": "substituted", "provider_mode": "substituted",
                    "task_id": "1" * 32, "run_id": "2" * 32, "operations": {},
                    "members": {"huge": {"bytes": 1, "sha256": "e" * 64}}}
        (root / "manifest.json").write_bytes(encoded(manifest))
        original = Path.read_bytes

        def guarded(path):
            if path == member:
                self.fail("Unbounded member read")
            return original(path)

        with patch.object(Path, "read_bytes", guarded):
            result = audit(root)
        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["gates"]["sealed_source"])


class ProofFixture(unittest.TestCase):
    provider = "DeepSeek"

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="reef-task-proof-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.base = Path(cls.temp.name)
        cls.capture = cls.base / "capture"
        if cls.provider == "DeepSeek":
            workflow.capture_local(cls.capture)
        else:
            from experiments.task_lifecycle.task_cognition import draft_grant
            def grant(*args, **kwargs):
                return draft_grant(*args, provider="OpenAI", **kwargs)
            def sender(test, body, grant, record):
                test.calls.append(body)
                return {"id": "substituted-openai", "model": "gpt-6-luna", "service_tier": "default",
                        "choices": [{"finish_reason": "stop", "message": {
                            "role": "assistant", "content": test.candidate, "refusal": None}}],
                        "usage": {"prompt_tokens": 80, "completion_tokens": 7, "total_tokens": 87,
                                  "prompt_tokens_details": {"cached_tokens": 0, "audio_tokens": 0},
                                  "completion_tokens_details": {"reasoning_tokens": 0, "audio_tokens": 0,
                                      "accepted_prediction_tokens": 0, "rejected_prediction_tokens": 0}}}
            with patch("tests.experiments.task_lifecycle.test_task_workflow.draft_grant", side_effect=grant), \
                    patch.object(workflow.WorkflowTests, "sender", sender):
                workflow.capture_local(cls.capture)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="reef-task-proof-copy-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "proof"
        shutil.copytree(self.capture, self.root)

    def update_json(self, name, modify):
        path = self.root / name
        value = json.loads(path.read_bytes())
        modify(value)
        path.write_text(json.dumps(value), encoding="utf-8")
        self.reseal(name)

    def reseal(self, name):
        manifest_path = self.root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        raw = (self.root / name).read_bytes()
        manifest["members"][name] = {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def replace_grant(self, grant):
        """Reseal all grant links so rejection must inspect the provider contract."""
        reservation = json.loads((self.root / "cognition/reservation.json").read_bytes())
        reservation["grant_sha256"] = sha256(encoded(grant)).hexdigest()
        outcome = json.loads((self.root / "cognition/outcome.json").read_bytes())
        outcome["reservation_sha256"] = sha256(encoded(reservation)).hexdigest()
        for name, value in (("grant", grant), ("reservation", reservation), ("outcome", outcome)):
            relative = "cognition/" + name + ".json"
            (self.root / relative).write_bytes(encoded(value))
            self.reseal(relative)

    def replace_response(self, response):
        """Rebind retained provenance; guest records deliberately remain original."""
        raw = encoded(response)
        path = self.root / "cognition/provider-response.json"
        path.write_bytes(raw)
        self.reseal("cognition/provider-response.json")
        self.update_json("cognition/outcome.json", lambda value: value["result"]["provenance"].update(
            response_sha256=sha256(raw).hexdigest(), provider_model=response["model"]))

    def replace_request(self, request):
        """Rebind all request hashes without treating a changed projection as approved."""
        relative = "cognition/request-body.raw"
        raw = encoded(request)
        (self.root / relative).write_bytes(raw)
        self.reseal(relative)
        request_hash = sha256(raw).hexdigest()
        self.update_json("cognition/reservation.json", lambda value: value.update(request_sha256=request_hash))
        grant = json.loads((self.root / "cognition/grant.json").read_bytes())
        self.replace_grant({**grant, "request_sha256": request_hash})

    def fabricate_exchange(self):
        """Build audit inputs only; no network or provider execution is performed."""
        body = (self.root / "cognition/request-body.raw").read_bytes()
        records = {"send-enter.json": {"method": "POST", "host": "api.openai.com",
                   "route": "/v1/chat/completions", "body_sha256": sha256(body).hexdigest(), "body_bytes": len(body)},
                   "send-return.json": {"completed_tls_writes": 1},
                   "tls.json": {"server_name": "api.openai.com", "tls_version": "TLSv1.3",
                                "certificate_sha256": "ab" * 32},
                   "response-headers.json": {"status": 200, "headers": {"content-type": "application/json"}}}
        for name, value in records.items():
            relative = "cognition/" + name
            (self.root / relative).write_bytes(encoded(value))
            self.reseal(relative)
        (self.root / "cognition/response-body.raw").write_bytes(
            (self.root / "cognition/provider-response.json").read_bytes())
        self.reseal("cognition/response-body.raw")
        path = self.root / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["provider_mode"] = "live"
        path.write_bytes(encoded(manifest))


class TaskProofTests(ProofFixture):
    def test_actual_local_capture_passes_only_the_substituted_gates(self):
        target = self.root / "source" / "experiments" / "source-layout.json"
        opened = []
        original = Path.open

        def count(path, *args, **kwargs):
            if path == target:
                opened.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", count):
            result = audit(self.root)
        self.assertEqual(result["status"], "pass", result)
        # Check the outer seal, then verify the frozen source from one read.
        self.assertEqual(len(opened), 2)
        self.assertEqual(result["scope"], "substituted")
        self.assertEqual(result["pending"], ["native", "habitat", "provider"])
        self.assertEqual(audit(self.root, require_live=True)["status"], "incomplete")

    def test_outer_reseal_cannot_replace_frozen_source_bytes(self):
        name = "source/experiments/source-layout.json"
        path = self.root / name
        path.write_bytes(path.read_bytes() + b"\n")
        self.reseal(name)
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["gates"]["sealed_source"])

    def test_legacy_grant_cannot_redirect_the_approved_provider(self):
        grant = json.loads((self.root / "cognition/grant.json").read_bytes())
        self.replace_grant({**grant, "host": "unapproved.invalid"})
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_missing_raw_provider_outcome_cannot_be_replaced_by_completion_summary(self):
        (self.root / "cognition/outcome.json").unlink()
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_resealed_candidate_change_is_rejected_from_original_provider_bytes(self):
        self.update_json("cognition/outcome.json", lambda value: value["result"].update(candidate='{"operation":"sum"}'))
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_resealed_reused_guest_boot_is_rejected(self):
        self.update_json("boots.json", lambda value: value[1].update(guest_boot=value[0]["guest_boot"]))
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_resealed_fabricated_final_state_is_rejected(self):
        self.update_json("completion-readback.json", lambda value: value.update(head_sha256="ff" * 32))
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_substitution_cannot_be_promoted_to_native_or_live_by_a_label(self):
        for mode, provider_mode in (("native", "substituted"), ("habitat", "live")):
            with self.subTest(mode=mode):
                manifest_path = self.root / "manifest.json"
                manifest = json.loads(manifest_path.read_bytes())
                manifest.update(mode=mode, provider_mode=provider_mode)
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                self.assertEqual(audit(self.root)["status"], "fail")

    def test_resealed_changed_enrolled_inventory_is_rejected(self):
        self.update_json("enrolled-after.json", lambda value: value.update(extra={"bytes": 1, "sha256": "00" * 32}))
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_resealed_cognition_reply_without_the_injected_loss_is_rejected(self):
        path = self.root / "events.jsonl"
        events = [json.loads(line) for line in path.read_text().splitlines()]
        submission, = [r for r in events if r["request"].get("capability") == "cognition"
                       and r["request"]["method"] == "execute"]
        submission["response"]["status"] = "known"
        path.write_text("\n".join(json.dumps(row) for row in events) + "\n", encoding="utf-8")
        self.reseal("events.jsonl")
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_resealed_transport_omission_cannot_be_replaced_by_session_observations(self):
        path = self.root / "guest-frames.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        rows = [row for row in rows if row["event"] != "guest-reply-withheld"]
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        self.reseal("guest-frames.jsonl")
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_native_worker_crash_cannot_count_as_an_explicit_permission_denial(self):
        # These are deliberately fabricated audit inputs, never native evidence.
        manifest_path = self.root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["mode"] = "native"
        for identity in manifest["identities"].values():
            identity["groups"] = []
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        for name in ("entry-before.json", "entry-after.json"):
            self.update_json(name, lambda value: value.update(fixture={"bytes": 0, "sha256": "00" * 32}))
        identity = manifest["identities"]["Core"]
        denial = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
        worker = {"role": "Core", "purpose": "negative", "returncode": 7, "stderr": "",
                  "stdout": json.dumps({"identity": identity, "response": denial}), "expected_response": denial}
        path = self.root / "workers.jsonl"
        path.write_text(json.dumps(worker) + "\n", encoding="utf-8")
        self.reseal("workers.jsonl")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["errors"], ["A failed/timed-out worker cannot establish permission denial"])


class OpenAIProofTests(ProofFixture):
    provider = "OpenAI"

    def test_openai_capture_preserves_substitution_and_exact_provider_profile(self):
        result = audit(self.root)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["pending"], ["native", "habitat", "provider"])
        self.assertEqual(audit(self.root, require_live=True)["status"], "incomplete")

    def test_resealed_grant_cannot_mix_providers_or_raise_the_approved_budget(self):
        grant = json.loads((self.root / "cognition/grant.json").read_bytes())
        for changes, reason in (
                ({"provider": "Unapproved"}, "Provider is not explicitly supported"),
                ({"provider": "DeepSeek"}, "Provider grant profile differs"),
                ({"host": "api.deepseek.com"}, "Provider grant profile differs"),
                ({"route": "/v1/responses"}, "Provider grant profile differs"),
                ({"model": "gpt-6-mini"}, "Provider grant profile differs"),
                ({"model_version": "invented-immutable-version"}, "Provider grant profile differs"),
                ({"input_rate_nusd": 100}, "Provider grant profile differs"),
                ({"output_rate_nusd": 100}, "Provider grant profile differs"),
                ({"spending_limit_nusd": 10_000_001}, "Provider reservation, validity, or finite budget differs"),
                ({"max_calls": 2}, "Provider reservation, validity, or finite budget differs"),
                ({"fallback_provider": "DeepSeek"}, "Provider grant fields differ")):
            with self.subTest(changes=changes):
                self.replace_grant({**grant, **changes})
                self.assertEqual(audit(self.root)["errors"], [reason])

    def test_resealed_unapproved_payload_fails_even_with_recomputed_request_hashes(self):
        body = json.loads((self.root / "cognition/request-body.raw").read_bytes())
        body["messages"][0]["content"] += " Additional unapproved material."
        self.replace_request(body)
        self.assertEqual(audit(self.root)["errors"], ["Outgoing projection differs from the reviewed body"])

    def test_resealed_previous_tool_choice_request_is_not_the_corrected_profile(self):
        body = json.loads((self.root / "cognition/request-body.raw").read_bytes())
        body["tool_choice"] = "none"
        self.replace_request(body)
        self.assertEqual(audit(self.root)["errors"], ["Outgoing projection differs from the reviewed body"])

    def test_resealed_response_model_cannot_fall_back_to_another_provider(self):
        response = json.loads((self.root / "cognition/provider-response.json").read_bytes())
        response["model"] = "deepseek-flash"
        self.replace_response(response)
        self.assertEqual(audit(self.root)["errors"], ["Candidate was changed or lacks provenance"])

    def test_resealed_malformed_refusal_is_not_a_valid_candidate(self):
        response = json.loads((self.root / "cognition/provider-response.json").read_bytes())
        response["choices"][0]["message"]["refusal"] = False
        self.replace_response(response)
        self.assertEqual(audit(self.root)["errors"], ["Candidate was changed or lacks provenance"])

    def test_resealed_response_usage_cannot_hide_reasoning_or_paid_modalities(self):
        response = json.loads((self.root / "cognition/provider-response.json").read_bytes())
        for location, field in (("completion_tokens_details", "reasoning_tokens"),
                                ("completion_tokens_details", "audio_tokens"),
                                ("completion_tokens_details", "accepted_prediction_tokens"),
                                ("completion_tokens_details", "rejected_prediction_tokens"),
                                ("prompt_tokens_details", "audio_tokens"),
                                ("prompt_tokens_details", "image_tokens")):
            with self.subTest(field=field, location=location):
                changed = json.loads(encoded(response))
                changed["usage"][location][field] = 1
                self.replace_response(changed)
                self.assertEqual(audit(self.root)["errors"], ["OpenAI usage details exceed the text-only grant"])

    def test_resealed_raw_exchange_requires_the_exact_host_tls_and_request(self):
        self.fabricate_exchange()
        # Synthetic audit inputs cannot establish an actual B Habitat run.
        self.assertEqual(audit(self.root, require_live=True)["status"], "incomplete")
        for name, changes in (("send-enter.json", {"host": "api.deepseek.com"}),
                              ("send-enter.json", {"route": "/v1/responses"}),
                              ("send-enter.json", {"body_sha256": "ff" * 32}),
                              ("send-return.json", {"completed_tls_writes": 2}),
                              ("tls.json", {"server_name": "unapproved.invalid"}),
                              ("tls.json", {"tls_version": "TLSv1"})):
            with self.subTest(name=name, changes=changes):
                relative = "cognition/" + name
                original = (self.root / relative).read_bytes()
                self.update_json(relative, lambda value: value.update(changes))
                self.assertEqual(audit(self.root)["errors"], ["One observed provider exchange was not established"])
                (self.root / relative).write_bytes(original)
                self.reseal(relative)

    def test_resealed_second_exchange_is_not_accepted_as_a_fallback(self):
        relative = "cognition/fallback-send.json"
        (self.root / relative).write_bytes(b'{"provider":"DeepSeek"}')
        self.reseal(relative)
        self.assertEqual(audit(self.root)["errors"], ["Cognition evidence contains missing or extra exchanges"])


if __name__ == "__main__":
    unittest.main()
