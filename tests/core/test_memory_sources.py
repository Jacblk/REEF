"""Source eligibility through retained memory and actual Core model input."""

import json
import unittest
from uuid import uuid4

from tests.core import test_runtime as fixtures
from tests.core import test_memory_versions as versions


class MemorySourceTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    enable_memories = fixtures.CoreRuntimeTests.enable_memories
    allow_source = fixtures.CoreRuntimeTests.allow_source
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    memory = staticmethod(versions.MemoryRevisionTests.memory)
    commit = versions.MemoryRevisionTests.commit
    run_turn = versions.MemoryRevisionTests.run_turn

    @staticmethod
    def record():
        return {"record_id": "5" * 32, "kind": "self_description",
                "body": "Judgment retained from the original supporting evidence.",
                "source": {"source_id": "synthetic:source-lifecycle", "revision": "original-v1",
                           "content_sha256": "e" * 64}}

    def test_unknown_source_withholds_optional_judgment_and_on_demand_read(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        saved = self.commit(member, 0, record=record, adopt=True, initial="optional")
        inputs = self.run_turn(member, "Continue using only eligible evidence.")
        self.assertNotIn(record["body"], json.dumps(inputs))
        self.assertNotIn(record["source"]["source_id"], json.dumps(inputs))
        read = self.memory(self.core.workspace(member), "read", saved["result"]["record"])
        self.assertEqual(read["status"], "rejected", read)
        self.assertNotIn(record["body"], json.dumps(read))
        self.assertEqual(self.core.workspace(member).lookup(saved["operation"]), saved)

    def test_required_source_unavailable_is_known_unsent_before_model_construction(self):
        self.enable_memories()
        member = self.member()
        saved = self.commit(member, 0, record=self.record(), adopt=True, initial="required")
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                objective="Wait for original supporting material.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "failed", result)
        self.assertEqual(result["result"]["brain"]["reason"], "required_memory_unavailable")
        self.assertEqual((self.model_requests, self.credential_binds), ([], []))
        self.assertEqual(self.core.workspace(member).lookup(saved["operation"]), saved)

    def test_only_exact_authorized_source_recovery_restores_adopted_judgment(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"])
        saved = self.commit(member, 0, record=record, adopt=True, initial="optional")
        reference = saved["result"]["record"]
        self.assertIn(record["body"], json.dumps(self.run_turn(member, "Use the original evidence.")))
        for change in ({"readable": False}, {"revision": "corrected-v2"},
                       {"content_sha256": "f" * 64}, {"current": False}, {"use_allowed": False}):
            with self.subTest(change=change):
                self.allow_source(member, record["source"], **change)
                self.core = self.reopen()
                inputs = self.run_turn(member, "Continue without unsupported judgments.")
                self.assertNotIn(record["body"], json.dumps(inputs))
                read = self.memory(self.core.workspace(member), "read", reference)
                self.assertEqual(read["status"], "rejected", read)
                self.assertNotIn(record["body"], json.dumps(read))
        # The same path/identity with another revision or digest was insufficient.
        # Explicitly verifying the original source and rights restores use, not adoption.
        self.allow_source(member, record["source"])
        self.core = self.reopen()
        self.assertIn(record["body"], json.dumps(self.run_turn(member, "Use recovered original support.")))
        catalog = self.memory(self.core.workspace(member), "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["current"]), (1, reference))
        self.assertEqual(self.core.workspace(member).lookup(saved["operation"]), saved)
        self.commit(member, 1, withdraw=[reference])
        self.allow_source(member, record["source"])
        self.assertNotIn(record["body"], json.dumps(self.run_turn(member, "A withdrawn record stays withdrawn.")))

    def test_local_read_right_does_not_disclose_body_or_catalog_metadata_to_denied_recipient(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"], recipients=[])
        saved = self.commit(member, 0, record=record, adopt=True, initial="optional")
        reference = saved["result"]["record"]
        local = self.memory(self.core.workspace(member), "read", reference)
        self.assertEqual(local["result"]["record"]["body"], record["body"])
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
                           self.choose("memories.read", reference, "held-read"),
                           self.choose("memories.catalog", {}, "held-directory"),
                           self.final("Continue without restricted evidence.")))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                objective="Use only recipient-authorized information.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 4)
        for request in self.model_requests:
            payload = json.dumps({"input_items": request["input_items"], "tools": request["tools"]})
            for secret in (record["body"], record["source"]["source_id"], reference["revision"]):
                self.assertNotIn(secret, payload)
        last = self.model_requests[-1]["input_items"]
        self.assertFalse(any(item.get("call_id") in {"held-read", "held-directory"} for item in last))

    def test_source_revoke_and_restore_between_steps_invalidates_previous_derivation(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"])
        self.commit(member, 0, record=record, adopt=True, initial="optional")

        def derive(request):
            result = self.choose("tools.discover", {}, "old-choice")(request)
            result["output"].extend(self.final("Derived statement from the previous source epoch.")["output"])
            return result

        def revoke_and_restore(request):
            if len(self.model_requests) == 1:
                self.allow_source(member, record["source"], readable=False)
                self.allow_source(member, record["source"])

        self.after_model = revoke_and_restore
        self.steps.extend((derive, self.final("Reassess the recovered original evidence.")))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                objective="Continue through a source availability change.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        payload = json.dumps(self.model_requests[-1]["input_items"])
        self.assertIn(record["body"], payload)
        self.assertNotIn("Derived statement from the previous source epoch.", payload)
        self.assertNotIn("old-choice", payload)

    def test_selection_receipt_cannot_send_withdrawn_reference_back_to_model(self):
        self.enable_memories()
        member = self.member()
        record = {**self.record(), "kind": "experience"}
        self.allow_source(member, record["source"])
        saved = self.commit(member, 0, record=record)
        reference = saved["result"]["record"]
        self.commit(member, 1, withdraw=[reference])
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
                           self.choose("memories.commit", {"expected_head": 2,
                               "selection": [{"mode": "exact", **reference, "requirement": "optional"}]},
                               "select-held"), self.final("The original selection operation completed.")))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                objective="Maintain the local memory selection.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        payload = json.dumps(self.model_requests[-1]["input_items"])
        self.assertNotIn(reference["revision"], payload)
        self.assertNotIn("select-held", payload)
        self.assertIn("original_operation_status", payload)
        catalog = self.memory(self.core.workspace(member), "catalog", {})["result"]
        self.assertEqual(catalog["head"], 3)
        self.assertEqual(catalog["selection"][0]["revision"], reference["revision"])


if __name__ == "__main__":
    unittest.main()
