"""Recoverable memory preparation through public Core maintenance and resume."""

import json
import unittest
from uuid import uuid4

from reef.brains import ContextCompactionPolicy
from tests.core import test_runtime as fixtures
from tests.core import test_memory_versions as versions


class MemoryHoldTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    enable_memories = fixtures.CoreRuntimeTests.enable_memories
    allow_source = fixtures.CoreRuntimeTests.allow_source
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    memory = staticmethod(versions.MemoryRevisionTests.memory)
    commit = versions.MemoryRevisionTests.commit

    @staticmethod
    def record(body="A retained judgment awaiting its original support."):
        return {"record_id": "6" * 32, "kind": "self_description", "body": body,
                "source": {"source_id": "synthetic:recoverable-hold", "revision": "v1",
                           "content_sha256": "c" * 64}}

    def test_required_source_hold_survives_restart_until_explicit_resume(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        saved = self.commit(member, 0, record=record, adopt=True, initial="required")
        original = uuid4().hex
        objective = "Finish the original task after recovering its required evidence."
        held = self.core.brain(member, "run", operation_id=original,
                               objective=objective, wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual(held["result"]["brain"]["reason"], "required_memory_unavailable")
        self.assertEqual((self.model_requests, self.credential_binds), ([], []))
        generation = held["result"]["brain"]["generation"]
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["state"], "held")
        self.allow_source(member, record["source"])
        replay = self.core.brain(member, "run", operation_id=original,
                                 objective=objective, wait_seconds=10)
        self.assertEqual(replay["result"]["operation_state"], "held", replay)
        self.assertEqual(self.model_requests, [])
        self.steps.append(self.final("The original task is complete."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(resumed["result"]["brain"]["generation"], generation)
        self.assertEqual(len(self.model_requests), 1)
        payload = json.dumps(self.model_requests[0]["input_items"])
        self.assertIn(objective, payload)
        self.assertIn(record["body"], payload)
        original_result = self.core.brain(member, "lookup", operation_id=original)
        self.assertEqual(original_result["result"]["operation_state"], "completed")
        self.assertEqual(self.core.workspace(member).lookup(saved["operation"]), saved)

    def test_independent_maintenance_changes_selection_without_resuming_held_task(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        saved = self.commit(member, 0, record=record, adopt=True, initial="required")
        original = uuid4().hex
        held = self.core.brain(member, "run", operation_id=original,
                               objective="Complete this same task after selection repair.", wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        channels = len(self.channels)
        maintenance = self.core.memory_maintenance(member)
        self.assertEqual([entry["name"] for entry in maintenance.describe()], ["memories"])
        repaired = self.memory(maintenance, "commit", {"expected_head": 1, "selection": []}, uuid4().hex)
        self.assertEqual(repaired["status"], "known", repaired)
        catalog = self.memory(maintenance, "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["selection"], catalog["current"]),
                         (2, [], saved["result"]["record"]))
        self.assertEqual(maintenance.lookup(saved["operation"]), saved)
        self.assertEqual(len(self.channels), channels)
        self.assertEqual((self.model_requests, self.credential_binds), ([], []))
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "lookup", operation_id=original)
                         ["result"]["operation_state"], "held")
        self.steps.append(self.final("Completed after explicit selection repair."))
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertNotIn(record["body"], json.dumps(self.model_requests[-1]["input_items"]))
        self.assertEqual(self.core.memory_maintenance(member).lookup(repaired["operation"]), repaired)

    def test_maintenance_adopts_admitted_revision_and_resumes_with_its_verbatim_body(self):
        self.enable_memories()
        member = self.member()
        original = self.record()
        first = self.commit(member, 0, record=original, adopt=True, initial="required")
        held = self.core.brain(member, "run", operation_id=uuid4().hex,
                               objective="Continue with explicitly adopted eligible evidence.", wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        replacement = {**original, "body": "Explicitly adopted replacement: preserve this exact judgment.",
                       "source": {**original["source"], "revision": "v2", "content_sha256": "b" * 64}}
        self.allow_source(member, replacement["source"])
        maintenance = self.core.memory_maintenance(member)
        retained = self.memory(maintenance, "commit", {"expected_head": 1,
                               "record": replacement}, uuid4().hex)
        self.assertEqual(retained["status"], "known", retained)
        self.assertEqual(self.memory(maintenance, "catalog", {})["result"]["current"],
                         first["result"]["record"])
        repaired = self.memory(maintenance, "commit", {"expected_head": 2,
                               "current": retained["result"]["record"]}, uuid4().hex)
        self.assertEqual(repaired["status"], "known", repaired)
        self.assertEqual(self.model_requests, [])
        self.core = self.reopen()
        self.steps.append(self.final("Used the explicitly adopted replacement."))
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        blocks = versions.MemoryRevisionTests.memory_blocks(self.model_requests[-1]["input_items"])
        self.assertEqual([block["record"]["body"] for block in blocks], [replacement["body"]])
        self.assertEqual(blocks[0]["record"]["revision"], retained["result"]["record"]["revision"])
        self.assertEqual(self.core.memory_maintenance(member).lookup(first["operation"]), first)

    def test_maintenance_needs_no_guest_and_rechecks_operator_authority(self):
        self.enable_memories()
        member = self.member(start=False)
        maintenance = self.core.memory_maintenance(member)
        saved = self.memory(maintenance, "commit", {"expected_head": 0,
                            "record": self.record(), "initial": "none"}, uuid4().hex)
        self.assertEqual(saved["status"], "known", saved)
        self.assertEqual((self.images, self.channels, self.model_requests, self.credential_binds),
                         ([], [], [], []))
        fixtures.CoreRuntimeTests.revoke(self)
        denied = self.memory(maintenance, "commit", {"expected_head": 1, "selection": []}, uuid4().hex)
        self.assertEqual((denied["status"], denied["reason"]), ("rejected", "not_authorized"))
        self.assertEqual(maintenance.lookup(saved["operation"])["status"], "rejected")
        with self.assertRaises(PermissionError):
            self.core.memory_maintenance(member)

    def test_lost_maintenance_reply_keeps_hold_and_recovers_original_repair_receipt(self):
        self.enable_memories()
        member = self.member()
        self.commit(member, 0, record=self.record(), adopt=True, initial="required")
        original = uuid4().hex
        held = self.core.brain(member, "run", operation_id=original,
                               objective="Complete after recovering the original repair.", wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        committed = []

        def lose_reply(event):
            if event == "memory_committed":
                committed.append(event)
                raise TimeoutError("Injected loss of the committed maintenance reply")

        self.core.memories.checkpoint = lose_reply
        operation_id = uuid4().hex
        arguments = {"expected_head": 1, "selection": []}
        uncertain = self.memory(self.core.memory_maintenance(member), "commit", arguments, operation_id)
        self.assertEqual(uncertain["status"], "unknown", uncertain)
        self.assertEqual(committed, ["memory_committed"])
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "lookup", operation_id=original)
                         ["result"]["operation_state"], "held")
        maintenance = self.core.memory_maintenance(member)
        recovered = maintenance.lookup(uncertain["operation"])
        self.assertEqual(recovered["status"], "known", recovered)
        self.assertEqual(self.memory(maintenance, "commit", arguments, operation_id), recovered)
        self.assertEqual(self.memory(maintenance, "catalog", {})["result"]["head"], 2)
        self.assertEqual((self.model_requests, self.credential_binds), ([], []))
        self.steps.append(self.final("Completed after recovering the repair receipt."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)

    def test_configured_larger_model_repairs_capacity_without_replacing_original_task(self):
        self.enable_memories()
        self.core.register_openai("roomy", model="fixture-roomy", reasoning_effort="none")
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=20000),
            context_window_overrides={"fixture-model": 4096, "fixture-roomy": 20000})
        member = self.member()
        record = self.record("Required original evidence: " + "x" * 3900)
        self.allow_source(member, record["source"], recipients=[self.core.memory_recipient("reef-core"),
                          self.core.memory_recipient("roomy")])
        self.commit(member, 0, record=record, adopt=True, initial="required")
        original, repair = uuid4().hex, uuid4().hex
        objective = "Keep the same task when the selected model needs more input capacity."
        held = self.core.brain(member, "run", operation_id=original,
                               objective=objective, wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual((self.model_requests, self.credential_binds), ([], []))
        generation = held["result"]["brain"]["generation"]
        repaired = self.core.repair_memory_model(member, "roomy", generation, repair)
        self.assertEqual(repaired["status"], "known", repaired)
        self.assertEqual((repaired["result"]["brain"]["state"],
                          repaired["result"]["brain"]["generation"],
                          repaired["result"]["brain"]["turn_id"]), ("held", generation, original))
        self.assertEqual(self.model_requests, [])
        self.core = self.reopen()
        self.assertEqual(self.core.repair_memory_model(member, "roomy", generation, repair), repaired)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["state"], "held")
        self.steps.append(self.final("Finished the original task with adequate capacity."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(resumed["result"]["brain"]["generation"], generation)
        request = self.model_requests[-1]
        self.assertEqual(request["model"], "fixture-roomy")
        self.assertIn(objective, json.dumps(request["input_items"]))
        blocks = versions.MemoryRevisionTests.memory_blocks(request["input_items"])
        self.assertEqual([block["record"]["body"] for block in blocks], [record["body"]])
        self.assertEqual(self.core.brain(member, "lookup", operation_id=original)
                         ["result"]["operation_state"], "completed")

    def test_two_model_repairs_before_resume_keep_one_original_turn(self):
        self.enable_memories()
        self.core.register_openai("second", model="fixture-second", reasoning_effort="none")
        self.core.register_openai("third", model="fixture-third", reasoning_effort="none")
        member = self.member()
        record = self.record()
        self.commit(member, 0, record=record, adopt=True, initial="required")
        original = uuid4().hex
        held = self.core.brain(member, "run", operation_id=original,
                               objective="Finish one task after two authorized route repairs.", wait_seconds=10)
        generation = held["result"]["brain"]["generation"]
        first_id, second_id = uuid4().hex, uuid4().hex
        first = self.core.repair_memory_model(member, "second", generation, first_id)
        self.assertEqual(first["status"], "known", first)
        self.core = self.reopen()
        second = self.core.repair_memory_model(member, "third", generation, second_id)
        self.assertEqual(second["status"], "known", second)
        current = self.core.brain(member, "read")["result"]["brain"]
        self.assertEqual((current["state"], current["generation"], current["turn_id"],
                          current["connection"]["connection_id"]), ("held", generation, original, "third"))
        self.assertEqual(self.core.repair_memory_model(member, "second", generation, first_id), first)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["connection"]["connection_id"],
                         "third")
        self.assertEqual((self.model_requests, self.credential_binds), ([], []))
        self.allow_source(member, record["source"], recipients=[self.core.memory_recipient("third")])
        self.steps.append(self.final("Completed the original turn on the third model."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(self.model_requests[-1]["model"], "fixture-third")

    def test_model_repair_preserves_consumed_tokens_without_a_profile_token_ceiling(self):
        self.enable_memories()
        self.core.register_openai("repair-target", model="fixture-target", reasoning_effort="none")
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"])
        self.commit(member, 0, record=record, adopt=True, initial="required")

        def first_step(request):
            result = self.choose("tools.discover", {}, "before-hold")(request)
            result["usage"] = {"input_tokens": 32600, "output_tokens": 2}
            return result

        def next_step(request):
            result = self.choose("tools.discover", {}, "after-repair")(request)
            result["usage"] = {"input_tokens": 100, "output_tokens": 100}
            return result

        self.steps.extend((first_step, next_step, self.final("Continued past the former token ceiling.")))
        self.after_model = lambda request: self.allow_source(member, record["source"], readable=False) \
            if len(self.model_requests) == 1 else None
        held = self.core.brain(member, "run", operation_id=uuid4().hex,
                               objective="Retain cumulative work across a model repair.", wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual(held["result"]["brain"]["usage"], {"input_tokens": 32600, "output_tokens": 2})
        generation = held["result"]["brain"]["generation"]
        repaired = self.core.repair_memory_model(member, "repair-target", generation, uuid4().hex)
        self.assertEqual(repaired["status"], "known", repaired)
        self.allow_source(member, record["source"], recipients=[self.core.memory_recipient("repair-target")])
        self.core = self.reopen()
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        usage = result["result"]["brain"]["usage"]
        self.assertGreater(usage["input_tokens"] + usage["output_tokens"], 32768)
        self.assertNotEqual(result["result"]["brain"].get("reason"), "observed_token_budget_exceeded")
        self.assertEqual(len(self.model_requests), 3)

    def test_original_committed_effect_is_reconciled_before_required_source_hold(self):
        self.enable_memories()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"])
        saved = self.commit(member, 0, record=record, adopt=True, initial="required")
        committed = []

        def lose_reply(event):
            if event == "memory_committed":
                committed.append(event)
                raise TimeoutError("Injected reply loss after the original model-selected commit")

        self.core.memories.checkpoint = lose_reply
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
            self.choose("memories.commit", {"expected_head": 1,
                "current": saved["result"]["record"]}, "original-adoption"),
            self.final("Completed after reconciling the original effect and repairing selection.")))
        original = uuid4().hex
        uncertain = self.core.brain(member, "run", operation_id=original,
            objective="Recover the original effect before deferring further inference.", wait_seconds=10)
        self.assertEqual(uncertain["result"]["operation_state"], "unknown", uncertain)
        self.assertEqual(committed, ["memory_committed"])
        self.core = self.reopen()
        self.allow_source(member, record["source"], readable=False)
        held = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual(held["result"]["brain"]["reason"], "required_memory_unavailable")
        self.assertEqual(len(self.model_requests), 2)
        maintenance = self.core.memory_maintenance(member)
        self.assertEqual(self.memory(maintenance, "catalog", {})["result"]["head"], 2)
        repaired = self.memory(maintenance, "commit", {"expected_head": 2, "selection": []}, uuid4().hex)
        self.assertEqual(repaired["status"], "known", repaired)
        self.core = self.reopen()
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        payload = json.dumps(self.model_requests[-1]["input_items"])
        self.assertIn("original_operation_status", payload)
        self.assertNotIn(record["body"], payload)
        self.assertEqual(len(self.model_requests), 3)
        self.assertEqual(self.memory(self.core.memory_maintenance(member), "catalog", {})["result"]["head"], 3)


if __name__ == "__main__":
    unittest.main()
