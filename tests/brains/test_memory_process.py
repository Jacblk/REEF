"""Real process exits compose memory invalidation, effects and held repair."""

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from reef.brains import BrainManager, ReefAgentBackend
from reef.members import MemberRegistry
from tests.brains import _memory_process_fixture as fixtures


class MemoryProcessRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-process-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def child_exit(self, root, scenario, phase):
        result = subprocess.run([sys.executable, "-B", "-m", "tests.brains._memory_process_fixture",
            str(root), scenario, phase], cwd=Path(__file__).resolve().parents[2],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, fixtures.EXIT_CODE, result.stdout + result.stderr)
        self.assertEqual(fixtures.records(root, "exits.jsonl"), [{"phase": phase}])

    def case_root(self, phase):
        root = self.root / phase
        root.mkdir()
        ReefAgentBackend.provision(root / "harness")
        return root

    @staticmethod
    def revoke(root):
        (root / "memory.json").write_text(json.dumps(
            {"allowed": False, "withdrawn": True, "epoch": 2}), encoding="utf-8")

    def test_saved_summary_exit_revalidates_before_and_after_installation(self):
        for phase in ("compaction_response_saved", "compaction_applied"):
            with self.subTest(phase=phase):
                root = self.case_root(phase)
                self.child_exit(root, "compact", phase)
                self.revoke(root)
                backend, call, session, memory = fixtures.fixture(root, compact=True)
                before = backend.inspect(call)
                operation = before["calls"][0]["reference"]
                receipt = session.lookup(operation)
                self.assertEqual(receipt["status"], "known")
                self.assertEqual(len(fixtures.records(root, "effects.jsonl")), 1)
                self.assertEqual(len(fixtures.records(root, "models.jsonl")), 2)
                self.assertEqual(before["usage"], {"input_tokens": 24, "output_tokens": 4502})
                held = backend.resume(replace(call, operation_id="c" * 32), lambda event: None, lambda *args: True)
                self.assertEqual((held.state, held.reason), ("held", "memory_disclosure_denied"))
                self.assertEqual(len(fixtures.records(root, "models.jsonl")), 2)
                memory.allowed = True
                self.assertEqual(backend.submit(call, fixtures.OBJECTIVE, lambda event: None,
                    lambda *args: True).state, "held")
                result = backend.resume(replace(call, operation_id="d" * 32), lambda event: None, lambda *args: True)
                self.assertEqual(result.state, "completed")
                sent = fixtures.records(root, "models.jsonl")
                self.assertEqual([item["summary"] for item in sent], [False, True, False])
                self.assertEqual(sent[1]["tools"], [])
                payload = json.dumps(sent[-1]["input_items"])
                self.assertNotIn("cedar", payload.lower())
                self.assertNotIn("x" * 18000, payload)
                self.assertIn("original_operation_status", payload)
                self.assertIn(fixtures.OBJECTIVE, payload)
                after = backend.inspect(call)
                self.assertEqual(after["created"], before["created"])
                self.assertEqual(after["usage"], {"input_tokens": 28, "output_tokens": 4504})
                self.assertEqual(after["calls"], before["calls"])
                self.assertIn("Cedar-derived saved summary", json.dumps(after))
                self.assertEqual(session.lookup(operation), receipt)
                self.assertEqual(len(fixtures.records(root, "effects.jsonl")), 1)

    def test_uncertain_summary_exit_stays_unknown_after_memory_revocation(self):
        root = self.case_root("compaction_intent")
        self.child_exit(root, "compact", "compaction_intent")
        self.revoke(root)
        backend, call, _, memory = fixtures.fixture(root, compact=True)
        before = backend.inspect(call)
        effects = fixtures.records(root, "effects.jsonl")
        self.assertEqual(len(effects), 1)
        self.assertEqual(len(fixtures.records(root, "models.jsonl")), 1)
        for operation in ("c" * 32, "d" * 32):
            result = backend.resume(replace(call, operation_id=operation), lambda event: None, lambda *args: True)
            self.assertEqual((result.state, result.reason), ("unknown", "compaction_outcome_unknown"))
            self.assertEqual(backend.inspect(call)["compactions"], before["compactions"])
            self.assertEqual(backend.inspect(call)["calls"], before["calls"])
            self.assertEqual(len(fixtures.records(root, "models.jsonl")), 1)
            self.assertEqual(fixtures.records(root, "effects.jsonl"), effects)
            memory.allowed = True

    def test_pending_tool_exit_reconciles_before_hold_without_replacement(self):
        for phase in ("tool_intent", "tool_returned"):
            with self.subTest(phase=phase):
                root = self.case_root(phase)
                self.child_exit(root, "tool", phase)
                self.revoke(root)
                backend, call, session, memory = fixtures.fixture(root)
                before = backend.inspect(call)
                operation = before["calls"][0]["reference"]
                effects = fixtures.records(root, "effects.jsonl")
                self.assertEqual(len(effects), int(phase == "tool_returned"))
                result = backend.resume(replace(call, operation_id="c" * 32), lambda event: None, lambda *args: True)
                expected = "unknown" if phase == "tool_intent" else "held"
                self.assertEqual(result.state, expected)
                self.assertEqual(len(fixtures.records(root, "models.jsonl")), 1)
                recovered = backend.inspect(call)
                self.assertEqual((recovered["model_steps"], recovered["tool_calls"]), (1, 1))
                self.assertEqual([item["reference"] for item in recovered["calls"]], [operation])
                self.assertEqual(fixtures.records(root, "effects.jsonl"), effects)
                memory.allowed = True
                result = backend.resume(replace(call, operation_id="d" * 32), lambda event: None, lambda *args: True)
                if phase == "tool_intent":
                    self.assertEqual(result.state, "unknown")
                    self.assertEqual(session.lookup(operation)["status"], "unknown")
                    self.assertEqual(len(fixtures.records(root, "models.jsonl")), 1)
                else:
                    self.assertEqual(result.state, "completed")
                    self.assertEqual(session.lookup(operation)["result"], {"value": "original marker"})
                    payload = json.dumps(fixtures.records(root, "models.jsonl")[-1]["input_items"])
                    self.assertNotIn("cedar", payload.lower())
                    self.assertIn("original_operation_status", payload)
                self.assertEqual(fixtures.records(root, "effects.jsonl"), effects)
                self.assertEqual(len(backend.inspect(call)["calls"]), 1)

    def held_member(self, root):
        MemberRegistry.provision(root / "members")
        registry = MemberRegistry(root / "members", authorize=lambda *args: True)
        created = registry.execute(fixtures.CONTEXT, "create", {"name": "Recovery member",
            "initial_note": "Synthetic combined-failure fixture", "storage_bytes": 1048576,
            "retention_seconds": 3600}, "1" * 32)
        member = created.result["member"]["member_id"]
        (root / "member.txt").write_text(member, encoding="utf-8")
        BrainManager.provision(root / "brains")
        manager, session, backend, memory, _ = fixtures.manager_fixture(root, hold_after_effect=True)
        try:
            bound = session.execute("brains", fixtures.command(member, "bind", "2" * 32,
                connection_id="first", revision=1, expected_generation=0))
            self.assertEqual(bound["status"], "known")
            opened = session.execute("brains", fixtures.command(member, "open", "3" * 32, generation=1))
            fixtures.wait(session, opened["operation"], "ready")
            submitted = session.execute("brains", fixtures.command(member, "submit", fixtures.ORIGINAL,
                generation=1, prompt=fixtures.OBJECTIVE))
            held = fixtures.wait(session, submitted["operation"], "held")
            call = memory.preparations[-1]
            journal = backend.inspect(call)
            self.assertEqual((journal["model_steps"], journal["tool_calls"]), (1, 1))
            self.assertEqual(journal["usage"], {"input_tokens": 4, "output_tokens": 2})
            return held, call, journal
        finally:
            manager.close()

    def test_repair_exit_preserves_original_receipts_hold_and_consumed_budget(self):
        for phase in ("memory_repair_prepared", "repair_prepared", "repair_committed"):
            with self.subTest(phase=phase):
                root = self.case_root(phase)
                held, call, before = self.held_member(root)
                self.child_exit(root, "repair", phase)
                manager, session, backend, memory, member = fixtures.manager_fixture(root)
                try:
                    brain = session.execute("brains", fixtures.command(member, "read"))["result"]["brain"]
                    self.assertEqual((brain["state"], brain["generation"], brain["turn_id"]),
                                     ("held", 1, fixtures.ORIGINAL))
                    self.assertEqual(brain["connection"]["connection_id"],
                                     "second" if phase == "repair_committed" else "first")
                    observed = manager.lookup(fixtures.CONTEXT, fixtures.REPAIR)
                    self.assertEqual(observed.status, "known" if phase == "repair_committed" else "unknown")
                    self.assertEqual(session.lookup(held["operation"]), held)
                    repaired = session.execute("brains", fixtures.repair_command(member))
                    self.assertEqual(repaired["status"], "known", repaired)
                    self.assertEqual(session.execute("brains", fixtures.repair_command(member)), repaired)
                    if phase == "repair_committed":
                        self.assertEqual(repaired["result"], observed.result)
                    prepared = backend.inspect(call)
                    self.assertEqual(len(prepared["repairs"]), 1)
                    for key in ("created", "settings", "usage", "model_steps", "tool_calls", "input_budget"):
                        self.assertEqual(prepared[key], before[key], key)
                    self.assertEqual(len(fixtures.records(root, "models.jsonl")), 1)
                    memory.allowed = True
                    self.assertEqual(session.lookup(held["operation"]), held)
                    resumed = session.execute("brains", fixtures.command(member, "resume", "c" * 32, generation=1))
                    fixtures.wait(session, resumed["operation"], "completed")
                    after = backend.inspect(call)
                    self.assertEqual(after["created"], before["created"])
                    self.assertEqual(after["settings"], before["settings"])
                    self.assertEqual(after["usage"], {"input_tokens": 8, "output_tokens": 4})
                    self.assertEqual((after["model_steps"], after["tool_calls"]), (2, 1))
                    self.assertEqual(fixtures.records(root, "models.jsonl")[-1]["model"], "second-model")
                    self.assertEqual(len(fixtures.records(root, "effects.jsonl")), 1)
                    self.assertEqual(session.lookup(held["operation"])["result"]["operation_state"], "completed")
                finally:
                    manager.close()

    def test_committed_repair_exit_does_not_replenish_elapsed_budget(self):
        root = self.case_root("elapsed")
        held, call, before = self.held_member(root)
        self.child_exit(root, "repair", "repair_committed")
        manager, session, backend, memory, member = fixtures.manager_fixture(root, now=182.0)
        try:
            memory.allowed = True
            resumed = session.execute("brains", fixtures.command(member, "resume", "c" * 32, generation=1))
            result = fixtures.wait(session, resumed["operation"], "failed")
            self.assertEqual(result["result"]["brain"]["reason"], "elapsed_budget_exceeded")
            after = backend.inspect(call)
            for key in ("created", "settings", "usage", "model_steps", "tool_calls"):
                self.assertEqual(after[key], before[key], key)
            self.assertEqual(len(fixtures.records(root, "models.jsonl")), 1)
            self.assertEqual(len(fixtures.records(root, "effects.jsonl")), 1)
            self.assertEqual(session.lookup(held["operation"])["result"]["operation_state"], "failed")
        finally:
            manager.close()


if __name__ == "__main__":
    unittest.main()
