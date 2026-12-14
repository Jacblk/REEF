"""Offline source/DeepSeek switching preserves memory across fresh generations.

The source route is synthetic and supports output caps; it does not establish
real ChatGPT compatibility with the hard memory-admission budget.
"""

import json
import time
import unittest
from uuid import uuid4

from reef.brains import ContextCompactionPolicy
from tests.core import test_memory_admission as admission
from tests.core import test_memory_versions as versions
from tests.core import test_runtime as fixtures


class MemorySwitchingTests(unittest.TestCase):
    setUp = admission.MemoryAdmissionTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    allow_source = fixtures.CoreRuntimeTests.allow_source
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    memory = staticmethod(versions.MemoryRevisionTests.memory)
    memory_blocks = staticmethod(versions.MemoryRevisionTests.memory_blocks)
    commit = versions.MemoryRevisionTests.commit

    @staticmethod
    def record(body="The member explicitly values reproducible observations."):
        return {"record_id": "7" * 32, "kind": "self_description", "body": body,
                "source": {"source_id": "synthetic:provider-continuity", "revision": "v1",
                           "content_sha256": "b" * 64}}

    def register_target(self):
        self.core.register_deepseek()
        self.core.model_access("deepseek-flash").set_key("synthetic-switching-credential")
        return [self.core.memory_recipient("reef-core"), self.core.memory_recipient("deepseek-flash")]

    def run_turn(self, member, objective, *, operation_id=None):
        return self.core.brain(member, "run", operation_id=operation_id or uuid4().hex,
                               objective=objective, wait_seconds=10)

    def switch(self, member, generation, connection_id="deepseek-flash"):
        result = self.core.rebind_model(member, connection_id, generation, uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual((result["result"]["brain"]["generation"],
                          result["result"]["brain"]["state"]), (generation + 1, "bound"))
        return result

    def test_completed_turn_switches_provider_with_selected_and_on_demand_memory(self):
        recipients = self.register_target()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"], recipients=recipients)
        selected = self.commit(member, 0, record=record, adopt=True, initial="required")
        experience = {**record, "record_id": "8" * 32, "kind": "experience",
                      "body": "An unselected retained observation retrieved on demand."}
        retained = self.commit(member, 1, record=experience, initial="none")
        first_output = self.final("A completed reply belonging only to the first provider.")
        first_output["output"].insert(0, {"type": "reasoning", "id": "old-private-reasoning",
            "encrypted_content": "old-provider-private-encrypted-state", "summary": []})
        self.steps.append(first_output)
        first = self.run_turn(member, "Old dialogue belongs only to the completed first generation.")
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        original_brain = first["result"]["brain"]
        original_member = self.core.execute("members", "read", {"member_id": member})["result"]["member"]
        original_habitat = self.core.execute("habitats", "read", {"member_id": member})["result"]["habitat"]
        original_catalog = self.memory(self.core.memory_maintenance(member), "catalog", {})["result"]
        old_workspace = self.core.workspace(member)
        old_maintenance = self.core.memory_maintenance(member)
        self.core = self.reopen()
        switched = self.switch(member, original_brain["generation"])
        self.assertIsNone(switched["result"]["brain"]["session_id"])
        self.assertEqual(len(self.wire_requests), 1)
        for old_session in (old_workspace, old_maintenance):
            rejected = self.memory(old_session, "commit", {"expected_head": 2, "selection": []}, uuid4().hex)
            self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "not_authorized"))
            self.assertEqual(old_session.lookup(selected["operation"]), selected)
        self.core = self.reopen()
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect-memory"),
            self.choose("memories.read", retained["result"]["record"], "read-retained"),
            self.final("Continued from member-owned selected and requested memory.")))
        second = self.run_turn(member, "Continue with selected memory and retrieve the retained observation.")
        self.assertEqual(second["result"]["operation_state"], "completed", second)
        self.assertEqual(second["result"]["brain"]["generation"], original_brain["generation"] + 1)
        self.assertNotEqual(second["result"]["brain"]["session_id"], original_brain["session_id"])
        new_requests = self.wire_requests[1:]
        self.assertEqual(len(new_requests), 3)
        self.assertTrue(all(request["model"] == "deepseek-flash" for request in new_requests))
        self.assertEqual([block["record"]["body"] for block in self.memory_blocks(new_requests[0]["input"])],
                         [record["body"]])
        self.assertNotIn(experience["body"], json.dumps(new_requests[0]["input"]))
        observation = json.loads(next(item["output"] for item in new_requests[-1]["input"]
            if item.get("type") == "function_call_output" and item.get("call_id") == "read-retained"))
        self.assertEqual(observation["status"], "known", observation)
        self.assertEqual(observation["result"]["record"]["body"], experience["body"])
        self.assertEqual(observation["result"]["record"]["member_id"], member)
        self.assertEqual(observation["result"]["record"]["revision"], retained["result"]["record"]["revision"])
        serialized = json.dumps(new_requests)
        for old_value in ("old-provider-private-encrypted-state", "old-private-reasoning",
                          "Old dialogue belongs only", "A completed reply belonging only", "response_1"):
            self.assertNotIn(old_value, serialized)
        self.assertTrue(all("previous_response_id" not in request for request in new_requests))
        maintenance = self.core.memory_maintenance(member)
        self.assertEqual(self.memory(maintenance, "catalog", {})["result"], original_catalog)
        self.assertEqual(maintenance.lookup(selected["operation"]), selected)
        self.assertEqual(maintenance.lookup(retained["operation"]), retained)
        self.assertEqual(self.core.execute("members", "read", {"member_id": member})["result"]["member"],
                         original_member)
        self.assertEqual(self.core.execute("habitats", "read", {"member_id": member})["result"]["habitat"],
                         original_habitat)
        self.assertEqual(len(self.images), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_switch_uses_current_adoption_and_never_adopts_a_draft(self):
        recipients = self.register_target()
        member = self.member()
        first_record = self.record("Explicitly adopted self-description version one.")
        self.allow_source(member, first_record["source"], recipients=recipients)
        first = self.commit(member, 0, record=first_record, adopt=True, initial="required")
        self.steps.append(self.final("Completed before saving another draft."))
        initial = self.run_turn(member, "Complete the initial model turn.")
        self.assertEqual(initial["result"]["operation_state"], "completed", initial)
        draft_record = self.record("A saved self-description draft awaiting explicit adoption.")
        draft = self.commit(member, 1, record=draft_record, initial="none")
        self.switch(member, 1)
        self.core = self.reopen()
        self.steps.append(self.final("Continued with the original adopted version."))
        before_adoption = self.run_turn(member, "Use only the current adopted self-description.")
        self.assertEqual(before_adoption["result"]["operation_state"], "completed", before_adoption)
        blocks = self.memory_blocks(self.wire_requests[-1]["input"])
        self.assertEqual([block["record"]["revision"] for block in blocks], [first["result"]["record"]["revision"]])
        self.assertEqual([block["record"]["body"] for block in blocks], [first_record["body"]])
        self.assertNotIn(draft_record["body"], json.dumps(self.wire_requests[-1]))
        self.commit(member, 2, current=draft["result"]["record"])
        self.switch(member, 2, "reef-core")
        self.core = self.reopen()
        self.steps.append(self.final("Continued with the explicitly adopted next version."))
        after_adoption = self.run_turn(member, "Continue after explicit adoption and another model switch.")
        self.assertEqual(after_adoption["result"]["operation_state"], "completed", after_adoption)
        blocks = self.memory_blocks(self.wire_requests[-1]["input"])
        self.assertEqual([block["record"]["revision"] for block in blocks], [draft["result"]["record"]["revision"]])
        self.assertEqual([block["record"]["body"] for block in blocks], [draft_record["body"]])
        self.assertNotIn(first_record["body"], json.dumps(self.wire_requests[-1]))
        maintenance = self.core.memory_maintenance(member)
        self.assertEqual(maintenance.lookup(first["operation"]), first)
        self.assertEqual(self.memory(maintenance, "catalog", {})["result"]["head"], 3)

    def test_required_memory_without_target_grant_holds_until_independent_repair(self):
        recipients = self.register_target()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"], recipients=recipients[:1])
        saved = self.commit(member, 0, record=record, adopt=True, initial="required")
        self.steps.append(self.final("Completed on the admitted original recipient."))
        first = self.run_turn(member, "Complete the authorized first provider turn.")
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        self.switch(member, 1)
        self.core = self.reopen()
        operation_id = uuid4().hex
        objective = "Continue this exact task when its target recipient is authorized."
        held = self.run_turn(member, objective, operation_id=operation_id)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual(held["result"]["brain"]["reason"], "required_memory_unavailable")
        self.assertEqual(len(self.wire_requests), 1)
        self.assertEqual(self.core.memory_maintenance(member).lookup(saved["operation"]), saved)
        self.allow_source(member, record["source"], recipients=recipients)
        self.core = self.reopen()
        self.assertEqual(self.run_turn(member, objective, operation_id=operation_id), held)
        self.assertEqual(len(self.wire_requests), 1)
        self.steps.append(self.final("Completed after explicit recipient repair and resume."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual((resumed["result"]["brain"]["generation"],
                          resumed["result"]["brain"]["turn_id"]), (2, operation_id))
        self.assertEqual(self.wire_requests[-1]["model"], "deepseek-flash")
        self.assertIn(objective, json.dumps(self.wire_requests[-1]["input"]))
        self.assertEqual([block["record"]["body"] for block in self.memory_blocks(self.wire_requests[-1]["input"])],
                         [record["body"]])
        self.assertEqual(self.core.brain(member, "lookup", operation_id=operation_id)
                         ["result"]["operation_state"], "completed")

    def held_direct_turn_across_purge(self):
        recipients = self.register_target()
        member = self.member()
        record = self.record()
        self.allow_source(member, record["source"], recipients=recipients[:1])
        self.commit(member, 0, record=record, adopt=True, initial="required")
        self.steps.append(self.final("Finished the unrelated subscription activity."))
        deleted = self.core.resource_operation_id()
        first = self.run_turn(member, "Earlier work.", operation_id=deleted)
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        self.switch(member, 1)
        original = self.core.resource_operation_id()
        held = self.run_turn(member, "Continue this exact direct task.", operation_id=original)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual(held["result"]["brain"]["reason"], "required_memory_unavailable")
        actor = {"kind": "human"}
        preview = self.core.delete_resource_history([deleted], actor=actor)
        result = self.core.delete_resource_history([deleted], actor=actor,
            confirmation=preview["result"]["confirmation"])
        self.assertEqual(result["result"]["deleted"], 1)
        self.core = self.reopen()
        self.allow_source(member, record["source"], recipients=recipients)
        return member, original, deleted

    def test_explicit_direct_resume_keeps_held_identity_after_unrelated_purge(self):
        member, original, deleted = self.held_direct_turn_across_purge()
        stale = self.core.brain(member, "resume", operation_id=self.core.resource_operation_id(),
                                target_operation_id=deleted)
        self.assertEqual(stale["reason"], "target_activity_changed")
        self.steps.append(self.final("Completed the original direct turn."))
        resumed = self.core.brain(member, "resume", operation_id=self.core.resource_operation_id(),
                                  target_operation_id=original)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(resumed["result"]["brain"]["turn_id"], original)
        self.assertEqual(self.wire_requests[-1]["model"], "deepseek-flash")
        self.assertIn("Continue this exact direct task.", json.dumps(self.wire_requests[-1]))
        supply = self.core.resource_snapshot()["supply"]
        self.assertEqual(self.core.configure_resources(supply, deleted)["reason"], "operation_retired")
        self.assertEqual(self.run_turn(member, "Earlier work.", operation_id=deleted)["reason"],
                         "operation_retired")
        self.assertEqual(len(self.wire_requests), 2)

    def test_repaired_direct_turn_requires_original_target_and_current_account_after_purge(self):
        member, original, deleted = self.held_direct_turn_across_purge()
        repaired = self.core.repair_memory_model(member, "reef-core", 2, uuid4().hex)
        self.assertEqual(repaired["status"], "known", repaired)
        stale = self.core.brain(member, "resume", operation_id=self.core.resource_operation_id(),
                                target_operation_id=deleted)
        self.assertEqual(stale["reason"], "target_activity_changed")
        evidence = self.core.resource_snapshot(member)["observations"][0]
        observation = {key: evidence[key] for key in ("source", "observed_at_ns", "valid_for_seconds",
            "authorization", "availability", "included_only", "experiment")}
        self.core.observe_resources(evidence["route_id"], dict(observation, availability="limited"),
                                    self.core.resource_operation_id())
        refused = self.core.brain(member, "resume", operation_id=self.core.resource_operation_id(),
                                  target_operation_id=original)
        self.assertEqual(refused["reason"], "no_allowance", refused)
        self.assertEqual(len(self.wire_requests), 1)
        stale = self.core.observe_resources(evidence["route_id"], observation, self.core.resource_operation_id())
        self.assertEqual(stale["reason"], "observation_stale", stale)
        renewed = self.core.observe_resources(evidence["route_id"], dict(observation, observed_at_ns=time.time_ns()),
                                              self.core.resource_operation_id())
        self.assertEqual(renewed["status"], "known", renewed)
        self.steps.append(self.final("Completed the repaired original turn."))
        resumed = self.core.brain(member, "resume", operation_id=self.core.resource_operation_id(),
                                  target_operation_id=original)
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(resumed["result"]["brain"]["turn_id"], original)
        self.assertEqual(self.wire_requests[-1]["model"], "fixture-model")
        self.assertEqual(len(self.wire_requests), 2)
        activity = self.core.resource_snapshot(member)["activities"][0]
        self.assertEqual((activity["operation_id"], activity["state"]), (original, "ended"))

    def test_direct_run_cannot_use_a_resource_configuration_receipt(self):
        self.register_target()
        member = self.member()
        self.core.bind_model(member, "deepseek-flash")
        command = self.core.resource_operation_id()
        supply = self.core.resource_snapshot()["supply"]
        self.assertEqual(self.core.configure_resources(supply, command)["status"], "known")
        self.steps.append(self.final("Must not dispatch."))
        result = self.run_turn(member, "Reused command ID.", operation_id=command)
        self.assertEqual(result["reason"], "operation_conflict", result)
        self.assertEqual(self.wire_requests, [])

    def test_smaller_target_window_holds_and_model_repair_keeps_the_new_original_turn(self):
        recipients = self.register_target()
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=32000),
            context_window_overrides={"fixture-model": 32000, "deepseek-flash": 4096})
        member = self.member()
        record = self.record("Required verbatim observation: " + "r" * 3900)
        self.allow_source(member, record["source"], recipients=recipients)
        saved = self.commit(member, 0, record=record, adopt=True, initial="required")
        self.steps.append(self.final("Completed with sufficient input capacity."))
        first = self.run_turn(member, "Complete before switching to the smaller configured window.")
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        self.switch(member, 1)
        self.core = self.reopen()
        operation_id = uuid4().hex
        objective = "Preserve this original task while repairing the smaller input window."
        held = self.run_turn(member, objective, operation_id=operation_id)
        self.assertEqual(held["result"]["operation_state"], "held", held)
        self.assertEqual(held["result"]["brain"]["reason"], "required_memory_overflow")
        self.assertEqual(len(self.wire_requests), 1)
        repair_id = uuid4().hex
        repaired = self.core.repair_memory_model(member, "reef-core", 2, repair_id)
        self.assertEqual(repaired["status"], "known", repaired)
        self.assertEqual((repaired["result"]["brain"]["generation"],
                          repaired["result"]["brain"]["turn_id"],
                          repaired["result"]["brain"]["state"]), (2, operation_id, "held"))
        self.core = self.reopen()
        self.assertEqual(self.core.repair_memory_model(member, "reef-core", 2, repair_id), repaired)
        self.assertEqual(len(self.wire_requests), 1)
        self.steps.append(self.final("Completed the same new-generation task after capacity repair."))
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual((resumed["result"]["brain"]["generation"],
                          resumed["result"]["brain"]["turn_id"]), (2, operation_id))
        self.assertEqual(self.wire_requests[-1]["model"], "fixture-model")
        self.assertIn(objective, json.dumps(self.wire_requests[-1]["input"]))
        self.assertEqual([block["record"]["body"] for block in self.memory_blocks(self.wire_requests[-1]["input"])],
                         [record["body"]])
        self.assertEqual(self.core.memory_maintenance(member).lookup(saved["operation"]), saved)

    def test_missing_source_judgment_stays_retained_without_old_context_on_new_provider(self):
        recipients = self.register_target()
        member = self.member()
        record = self.record("A judgment whose supporting material later becomes unreadable.")
        self.allow_source(member, record["source"], recipients=recipients)
        saved = self.commit(member, 0, record=record, adopt=True, initial="optional")
        self.steps.append(self.final("Earlier conclusion derived from the now-unreadable judgment."))
        first = self.run_turn(member, "Use the available source before its later loss.")
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        self.assertIn(record["body"], json.dumps(self.wire_requests[0]["input"]))
        self.allow_source(member, record["source"], recipients=recipients, readable=False)
        self.switch(member, 1)
        self.core = self.reopen()
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect-memory"),
            self.choose("memories.read", saved["result"]["record"], "read-unavailable"),
            self.final("Continued with the unavailable judgment withheld.")))
        second = self.run_turn(member, "Continue without unsupported judgments.")
        self.assertEqual(second["result"]["operation_state"], "completed", second)
        for request in self.wire_requests[1:]:
            serialized = json.dumps(request)
            self.assertNotIn(record["body"], serialized)
            self.assertNotIn(record["source"]["source_id"], serialized)
            self.assertNotIn("Earlier conclusion derived", serialized)
        observation = json.loads(next(item["output"] for item in self.wire_requests[-1]["input"]
            if item.get("type") == "function_call_output" and item.get("call_id") == "read-unavailable"))
        self.assertEqual(observation["status"], "rejected", observation)
        maintenance = self.core.memory_maintenance(member)
        catalog = self.memory(maintenance, "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["current"]), (1, saved["result"]["record"]))
        self.assertEqual(maintenance.lookup(saved["operation"]), saved)
        self.allow_source(member, record["source"], recipients=recipients)
        retained = self.memory(maintenance, "read", saved["result"]["record"])
        self.assertEqual(retained["status"], "known", retained)
        self.assertEqual(retained["result"]["record"]["body"], record["body"])
        self.assertEqual(self.memory(maintenance, "catalog", {})["result"]["head"], 1)
        self.assertEqual(len(self.wire_requests), 4)


if __name__ == "__main__":
    unittest.main()
