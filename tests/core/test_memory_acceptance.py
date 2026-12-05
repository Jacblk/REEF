"""Memory lifecycle through a synthetic source and offline DeepSeek serializer.

This proves local memory semantics, not real ChatGPT output-cap support.
"""

import json
import unittest
from uuid import uuid4

from reef.brains import ContextCompactionPolicy
from tests.core import test_memory_admission as admission
from tests.core import test_memory_switching as switching
from tests.core import test_memory_versions as versions
from tests.core import test_runtime as fixtures


class MemoryAcceptanceTests(unittest.TestCase):
    setUp = admission.MemoryAdmissionTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    allow_source = fixtures.CoreRuntimeTests.allow_source
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    memory = staticmethod(versions.MemoryRevisionTests.memory)
    memory_blocks = staticmethod(versions.MemoryRevisionTests.memory_blocks)
    commit = versions.MemoryRevisionTests.commit
    record = staticmethod(switching.MemorySwitchingTests.record)
    register_target = switching.MemorySwitchingTests.register_target
    run_turn = switching.MemorySwitchingTests.run_turn
    switch = switching.MemorySwitchingTests.switch

    def test_complete_flow_repairs_invalidated_compaction_without_reviving_old_context(self):
        recipients = self.register_target()
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=32000,
            auto_compact_token_limit=4000, retained_history_tokens=1000))
        member = self.member()
        record = self.record("The original adopted judgment depends on source version one.")
        experience = {**record, "record_id": "8" * 32, "kind": "experience",
                      "body": "A retained observation retrieved only when the new provider asks."}
        self.allow_source(member, record["source"], recipients=recipients)
        saved = self.commit(member, 0, record=record, initial="none")
        catalog = self.memory(self.core.memory_maintenance(member), "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["current"], catalog["selection"]), (1, None, []))
        adopted = self.commit(member, 1, current=saved["result"]["record"])
        selected = self.commit(member, 2, selection=[{"mode": "current", "requirement": "required"}])
        retained = self.commit(member, 3, record=experience, initial="none")
        first_output = self.final("A completed reply confined to the first provider.")
        first_output["output"].insert(0, {"type": "reasoning", "id": "first-private-reasoning",
            "encrypted_content": "first-provider-private-state", "summary": []})
        self.steps.append(first_output)
        first = self.run_turn(member, "Finish the first generation before normal switching.")
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        first_brain = first["result"]["brain"]
        identity = self.core.execute("members", "read", {"member_id": member})["result"]["member"]
        habitat = self.core.execute("habitats", "read", {"member_id": member})["result"]["habitat"]
        self.core = self.reopen()
        self.switch(member, first_brain["generation"])
        self.core = self.reopen()
        self.assertEqual(len(self.wire_requests), 1)

        def derive(request):
            observation = json.loads(next(item["output"] for item in request["input_items"]
                if item.get("type") == "function_call_output" and item.get("call_id") == "read-retained"))
            self.assertEqual(observation["status"], "known", observation)
            self.assertEqual(observation["result"]["record"]["body"], experience["body"])
            self.assertEqual(observation["result"]["record"]["revision"], retained["result"]["record"]["revision"])
            result = self.choose("memories.catalog", {}, "directory-before-compaction")(request)
            result["output"].extend(self.final("Derived from the old observation: " + "x" * 18000)["output"])
            result["usage"] = {"input_tokens": 20, "output_tokens": 4000}
            return result

        def summarize(request):
            self.assertEqual(request["tools"], [])
            self.assertIn("Derived from the old observation", json.dumps(request["input_items"]))
            return self.final("A saved summary derived from the old supporting material.")

        def invalidate(request):
            if not request["tools"]:
                self.after_model = lambda request: None
                self.allow_source(member, record["source"], recipients=recipients, readable=False)

        self.after_model = invalidate
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect-memory"),
            self.choose("memories.read", retained["result"]["record"], "read-retained"), derive, summarize))
        original = uuid4().hex
        objective = "Read retained evidence, compact progress and finish this same task after repair."
        held = self.run_turn(member, objective, operation_id=original)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        held_brain = held["result"]["brain"]
        self.assertEqual((held_brain["reason"], held_brain["generation"], held_brain["turn_id"]),
                         ("required_memory_unavailable", 2, original))
        self.assertNotEqual(held_brain["session_id"], first_brain["session_id"])
        self.assertEqual(held_brain["usage"], {"input_tokens": 32, "output_tokens": 4006})
        self.assertEqual(len(self.wire_requests), 5)
        self.assertEqual(sum(not request.get("tools") for request in self.wire_requests), 1)
        self.assertEqual([block["record"]["body"] for block in self.memory_blocks(self.wire_requests[1]["input"])],
                         [record["body"]])
        self.assertNotIn(experience["body"], json.dumps(self.wire_requests[1]["input"]))
        self.assertTrue(all(request["model"] == "deepseek-flash" for request in self.wire_requests[1:]))
        self.assertTrue(any(check["manifest"]["purpose"] == "compaction" for check in self.disclosures))

        self.core = self.reopen()
        maintenance = self.core.memory_maintenance(member)
        catalog = self.memory(maintenance, "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["current"]), (4, saved["result"]["record"]))
        unavailable = self.memory(maintenance, "read", saved["result"]["record"])
        self.assertEqual(unavailable["status"], "rejected", unavailable)
        for receipt in (saved, adopted, selected, retained):
            self.assertEqual(maintenance.lookup(receipt["operation"]), receipt)
        replacement = {**record, "body": "The explicitly adopted replacement has separately verified support.",
            "source": {"source_id": "synthetic:replacement-support", "revision": "v2",
                       "content_sha256": "a" * 64}}
        self.allow_source(member, replacement["source"], recipients=recipients)
        repaired = self.memory(maintenance, "commit", {"expected_head": 4, "record": replacement,
                               "adopt": True}, uuid4().hex)
        self.assertEqual(repaired["status"], "known", repaired)
        self.core = self.reopen()
        after_repair = self.core.brain(member, "read")["result"]["brain"]
        self.assertEqual((after_repair["state"], after_repair["turn_id"], after_repair["usage"]),
                         ("held", original, held_brain["usage"]))
        self.assertEqual(self.run_turn(member, objective, operation_id=original)["result"]["operation_state"], "held")
        self.assertEqual(len(self.wire_requests), 5, "Repair and original submit replay cannot resume inference")
        self.steps.append(self.final("Completed the original task from the admitted replacement."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        brain = resumed["result"]["brain"]
        self.assertEqual((brain["generation"], brain["session_id"], brain["turn_id"]),
                         (2, held_brain["session_id"], original))
        self.assertEqual(brain["usage"], {"input_tokens": 36, "output_tokens": 4008})
        self.assertEqual(len(self.wire_requests), 6)
        last = json.dumps(self.wire_requests[-1])
        self.assertIn(objective, last)
        self.assertEqual([block["record"]["body"] for block in self.memory_blocks(self.wire_requests[-1]["input"])],
                         [replacement["body"]])
        for old_content in (record["body"], experience["body"], "Derived from the old observation",
                            "A saved summary derived", record["source"]["source_id"]):
            self.assertNotIn(old_content, last)
        serialized = json.dumps(self.wire_requests[1:])
        for old_content in ("first-provider-private-state", "first-private-reasoning",
                            "A completed reply confined", "Finish the first generation", "response_1"):
            self.assertNotIn(old_content, serialized)
        self.assertTrue(all("previous_response_id" not in request for request in self.wire_requests[1:]))
        maintenance = self.core.memory_maintenance(member)
        current = self.memory(maintenance, "catalog", {})["result"]
        self.assertEqual((current["head"], current["current"]), (5, repaired["result"]["record"]))
        self.assertEqual(maintenance.lookup(saved["operation"]), saved)
        self.assertEqual(maintenance.lookup(repaired["operation"]), repaired)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=original)["result"]["operation_state"],
                         "completed")
        self.assertEqual(self.core.execute("members", "read", {"member_id": member})["result"]["member"], identity)
        self.assertEqual(self.core.execute("habitats", "read", {"member_id": member})["result"]["habitat"], habitat)
        self.assertEqual((len(self.images), len(self.driver.launches)), (1, 1))
        self.assertEqual(len(self.steps), 0)


if __name__ == "__main__":
    unittest.main()
