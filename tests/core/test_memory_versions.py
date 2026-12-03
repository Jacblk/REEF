"""Revision and context consistency through the public Core/Harness path."""

import json
import unittest
from uuid import uuid4

from tests.core import test_runtime as fixtures


class MemoryRevisionTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    allow_source = fixtures.CoreRuntimeTests.allow_source
    enable_memories = fixtures.CoreRuntimeTests.enable_memories
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def member(self):
        member = fixtures.CoreRuntimeTests.member(self)
        self.allow_source(member, self.record("Source registration")["source"])
        return member

    @staticmethod
    def record(body):
        return {"record_id": "4" * 32, "kind": "self_description", "body": body,
                "source": {"source_id": "synthetic:revision-fixture", "revision": "v1",
                           "content_sha256": "d" * 64}}

    @staticmethod
    def memory(session, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return session.execute("memories", command)

    def commit(self, member, head, **changes):
        outcome = self.memory(self.core.workspace(member), "commit",
                              {"expected_head": head, **changes}, uuid4().hex)
        self.assertEqual(outcome["status"], "known", outcome)
        return outcome

    def run_turn(self, member, objective):
        self.steps.append(self.final("Completed the fixture turn."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective=objective, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        return self.model_requests[-1]["input_items"]

    @staticmethod
    def memory_blocks(inputs):
        blocks = []
        for item in inputs:
            if item.get("role") == "user" and isinstance(item.get("content"), str):
                try:
                    block = json.loads(item["content"])
                except ValueError:
                    continue
                if isinstance(block, dict) and block.get("type") == "member_memory":
                    blocks.append(block)
        return blocks

    def test_current_selection_follows_adoption_while_history_stays_exact(self):
        self.enable_memories()
        member = self.member()
        first = self.commit(member, 0, record=self.record("Synthetic adopted version one."),
                            adopt=True, initial="required")
        old_ref = first["result"]["record"]
        self.commit(member, 1, selection=[{"mode": "current", "requirement": "required"},
                                         {"mode": "exact", **old_ref, "requirement": "optional"}])
        self.run_turn(member, "Use the adopted and historical records.")
        draft = self.commit(member, 2, record=self.record("Synthetic draft version two."),
                            adopt=False, initial="none")
        new_ref = draft["result"]["record"]
        before = self.memory_blocks(self.run_turn(member, "A draft is not adopted."))
        self.assertEqual([item["record"]["revision"] for item in before], [old_ref["revision"]] * 2)
        self.commit(member, 3, current=new_ref)
        self.core = self.reopen()
        after = self.memory_blocks(self.run_turn(member, "Use the explicitly adopted revision."))
        self.assertEqual([item["record"]["revision"] for item in after],
                         [new_ref["revision"], old_ref["revision"]])
        self.assertEqual([item["mode"] for item in after], ["current", "exact"])
        self.commit(member, 4, withdraw=[old_ref])
        withdrawn = self.run_turn(member, "Continue without the withdrawn historical revision.")
        self.assertNotIn("Synthetic adopted version one.", json.dumps(withdrawn))
        self.assertIn("Synthetic draft version two.", json.dumps(withdrawn))
        denied = self.memory(self.core.workspace(member), "read", old_ref)
        self.assertNotEqual(denied["status"], "known", denied)
        replay = self.core.workspace(member).lookup(first["operation"])
        self.assertEqual(replay, first)
        current = self.memory(self.core.workspace(member), "catalog", {})["result"]
        self.assertEqual(current["head"], 5)
        self.assertEqual(current["current"], new_ref)

    def test_stale_workspace_generation_cannot_commit_but_can_recover_receipt(self):
        self.enable_memories()
        member = self.member()
        stale = self.core.workspace(member)
        first = self.commit(member, 0, record=self.record("Generation-zero draft."))
        self.run_turn(member, "Bind the first generation.")
        rejected = self.memory(stale, "commit", {"expected_head": 1,
                               "record": self.record("Stale generation overwrite.")}, uuid4().hex)
        self.assertEqual(rejected["status"], "rejected", rejected)
        self.assertEqual(stale.lookup(first["operation"]), first)
        catalog = self.memory(self.core.workspace(member), "catalog", {})["result"]
        self.assertEqual(catalog["head"], 1)
        self.commit(member, 1, current=first["result"]["record"])

    def test_withdrawal_filters_initial_and_tool_derived_segments_before_next_send(self):
        self.check_withdrawal("optional")

    def test_withdrawal_filters_on_demand_tool_reads_without_initial_selection(self):
        self.check_withdrawal("none")

    def check_withdrawal(self, selected):
        self.enable_memories()
        member = self.member()
        first = self.commit(member, 0, record=self.record("Original source alpha."),
                            adopt=True, initial=selected)
        reference = first["result"]["record"]

        def derived(request):
            self.assertIn("Original source alpha.", json.dumps(request["input_items"]))
            result = self.choose("memories.catalog", {}, "stale-selection")(request)
            result["output"].extend(self.final("Independent-looking derived beta.")["output"])
            return result

        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
                           self.choose("memories.read", reference, "read-source"), derived,
                           self.final("Continued with eligible context.")))

        def withdraw(request):
            if len(self.model_requests) == 3:
                self.commit(member, 1, withdraw=[reference])

        self.after_model = withdraw
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Use authorized evidence.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        payload = self.model_requests[-1]["input_items"]
        self.assertNotIn("Original source alpha.", json.dumps(payload))
        self.assertNotIn("Independent-looking derived beta.", json.dumps(payload))
        self.assertFalse(any(item.get("call_id") in {"read-source", "stale-selection"} for item in payload))
        self.assertEqual(len(self.model_requests), 4)

    def test_catalog_state_and_derived_claim_expire_on_adoption_without_withdrawal(self):
        self.enable_memories()
        member = self.member()
        first = self.commit(member, 0, record=self.record("Historical self description."), adopt=True)
        second = self.commit(member, 1, record=self.record("New self description draft."))

        def derived(request):
            receipt = next(json.loads(item["output"]) for item in request["input_items"]
                           if item.get("call_id") == "observe-current" and "output" in item)
            self.assertEqual(receipt["result"]["current"], first["result"]["record"])
            result = self.choose("memories.read", first["result"]["record"], "stale-choice")(request)
            result["output"].extend(self.final("The observed directory is still current.")["output"])
            return result

        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
                           self.choose("memories.catalog", {}, "observe-current"), derived,
                           self.final("Refresh the directory before relying on it.")))
        self.after_model = lambda request: self.commit(member, 2, current=second["result"]["record"]) \
            if len(self.model_requests) == 3 else None
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Observe current adoption.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        payload = self.model_requests[-1]["input_items"]
        self.assertNotIn("The observed directory is still current.", json.dumps(payload))
        self.assertFalse(any(item.get("call_id") in {"observe-current", "stale-choice"} for item in payload))
        self.assertEqual(self.memory(self.core.workspace(member), "read", first["result"]["record"])["status"],
                         "known")

    def test_saved_compaction_summary_is_invalidated_by_memory_withdrawal(self):
        from reef.brains import ContextCompactionPolicy
        self.enable_memories()
        member = self.member()
        first = self.commit(member, 0, record=self.record("Original source alpha."),
                            adopt=True, initial="optional")
        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=4000, retained_history_tokens=1000))

        def large_observation(request):
            self.assertIn("Original source alpha.", json.dumps(request["input_items"]))
            result = self.choose("memories.catalog", {}, "directory")(request)
            result["output"].extend(self.final("Derived beta: " + "x" * 18000)["output"])
            result["usage"] = {"input_tokens": 20, "output_tokens": 4500}
            return result

        def summarize(request):
            self.assertEqual(request["tools"], [])
            self.assertIn("Derived beta", json.dumps(request["input_items"]))
            return self.final("Saved summary gamma.")

        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
                           large_observation, summarize, self.final("Continue with valid context.")))

        def withdraw(request):
            if not request["tools"]:
                self.commit(member, 1, withdraw=[first["result"]["record"]])

        self.after_model = withdraw
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Compact retained progress.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 4)
        payload = json.dumps(self.model_requests[-1]["input_items"])
        for content in ("Original source alpha.", "Derived beta", "Saved summary gamma."):
            self.assertNotIn(content, payload)
        self.assertTrue(any(check["manifest"]["purpose"] == "compaction" for check in self.disclosures))


if __name__ == "__main__":
    unittest.main()
