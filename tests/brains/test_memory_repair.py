"""Held-turn repair ordering through real manager and Harness journals."""

from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from reef.brains import BrainConnection, BrainManager, BrainsAdapter, ModelStepError, ProtocolRegistry, ReefAgentBackend
from reef.capabilities import Context, Session
from reef.members import MemberRegistry
from tests.brains.test_harness import final
from tests.brains.test_memory_context import GuardedModel, MemoryContext


class MemoryRepairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-repair-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.allowed = True
        self.authorize = lambda *args: self.allowed
        MemberRegistry.provision(self.root / "members")
        self.members = MemberRegistry(self.root / "members", authorize=self.authorize)
        self.context = Context("operator", "memory-repair", str(uuid4()))
        created = self.members.execute(self.context, "create", {
            "name": "Held member", "initial_note": "Synthetic repair fixture",
            "storage_bytes": 1048576, "retention_seconds": 3600}, uuid4().hex)
        self.member = created.result["member"]["member_id"]
        member_context = Context(self.member, self.context.scope, self.context.guest_boot)
        self.tools = Session(member_context, [], authorize=self.authorize)
        BrainManager.provision(self.root / "brains")
        ReefAgentBackend.provision(self.root / "harness")
        self.memory = MemoryContext()
        self.memory.allowed = False
        self.model = GuardedModel(final("The original task is complete."))
        self.now = 1.0
        self.backend = ReefAgentBackend(self.root / "harness", model=self.model,
            sessions=lambda call: self.tools, memory_context=self.memory, clock=lambda: self.now)
        self.protocols = ProtocolRegistry()
        self.protocols.register("reef_agent", "1", "reef_loop", self.backend)
        self.first = BrainConnection("first", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="first-model",
            capabilities=("resume", "interrupt", "usage"))
        self.second = replace(self.first, connection_id="second", model="second-model",
                              options={"max_elapsed_seconds": 86400, "max_model_steps": 1000,
                                       "max_total_tokens": 10000000})
        self.third = replace(self.first, connection_id="third", model="third-model")
        self.managers = []
        self.addCleanup(self.close)
        self.session = self.reopen()
        self.session.execute("brains", self.command("bind", connection_id="first", revision=1,
                                                     expected_generation=0))
        opened = self.session.execute("brains", self.command("open", generation=1))
        self.wait(self.session, opened["operation"], "ready")

    def close(self):
        for manager in self.managers:
            manager.close()

    def reopen(self, **options):
        manager = BrainManager(self.root / "brains", members=self.members,
            connections=[self.first, self.second, self.third], protocols=self.protocols,
            authorize=self.authorize, **options)
        self.managers.append(manager)
        return Session(self.context, [BrainsAdapter(self.context, manager)], authorize=self.authorize)

    def command(self, action, *, operation_id=None, **arguments):
        command = {"version": 1, "action": action, "arguments": {"member_id": self.member, **arguments}}
        if action not in {"read", "events"}:
            command["operation_id"] = operation_id or uuid4().hex
        return command

    def wait(self, session, reference, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = session.lookup(reference)
            if result.get("result", {}).get("operation_state") == expected:
                return result
            time.sleep(.005)
        self.fail("Expected " + expected + ": " + repr(result))

    def hold(self):
        command = self.command("submit", generation=1, prompt="Continue this exact original objective.")
        submitted = self.session.execute("brains", command)
        return command, self.wait(self.session, submitted["operation"], "held")

    def repair(self, connection_id, *, operation_id=None):
        return self.command("repair", operation_id=operation_id, expected_generation=1,
                            connection_id=connection_id, revision=1)

    def read(self, session=None):
        return (session or self.session).execute("brains", self.command("read"))["result"]["brain"]

    def test_multiple_repairs_before_resume_keep_one_original_task(self):
        command, held = self.hold()
        original_call = self.memory.preparations[-1]
        journal = self.backend.inspect(original_call)
        first_repair = self.session.execute("brains", self.repair("second"))
        self.assertEqual(first_repair["status"], "known", first_repair)
        second_repair = self.session.execute("brains", self.repair("third"))
        self.assertEqual(second_repair["status"], "known", second_repair)
        self.assertEqual(self.read()["connection"]["connection_id"], "third")
        self.assertEqual(self.session.execute("brains", command), held)
        self.assertEqual(self.model.requests, [])
        self.memory.allowed = True
        resumed = self.session.execute("brains", self.command("resume", generation=1))
        self.wait(self.session, resumed["operation"], "completed")
        self.assertEqual(self.model.requests[-1]["model"], "third-model")
        self.assertEqual(self.model.requests[-1]["input_items"][-1]["content"], command["arguments"]["prompt"])
        finished = self.backend.inspect(original_call)
        self.assertEqual(finished["created"], journal["created"])
        self.assertEqual(finished["model_steps"], 1)
        self.assertEqual(self.session.lookup(held["operation"])["result"]["operation_state"], "completed")

    def test_uncommitted_preparation_can_be_retried_after_a_different_repair(self):
        command, held = self.hold()
        original_call = self.memory.preparations[-1]

        def stop_before_binding(event):
            if event == "repair_prepared":
                raise RuntimeError("Stopped after Harness preparation but before manager commit")

        interrupted = self.reopen(checkpoint=stop_before_binding)
        original_repair = self.repair("second")
        self.assertEqual(interrupted.execute("brains", original_repair)["status"], "unknown")
        self.managers[-1].close()
        fresh = self.reopen()
        self.assertEqual(self.read(fresh)["connection"]["connection_id"], "first")
        self.assertEqual(self.read(fresh)["state"], "held")
        self.assertEqual(fresh.lookup(held["operation"]), held)
        self.assertEqual(fresh.execute("brains", command), held)
        different = fresh.execute("brains", self.repair("third"))
        self.assertEqual(different["status"], "known", different)
        still_held = fresh.execute("brains", self.command("resume", generation=1))
        self.wait(fresh, still_held["operation"], "held")
        retried = fresh.execute("brains", original_repair)
        self.assertEqual(retried["status"], "known", retried)
        self.assertEqual(self.read(fresh)["connection"]["connection_id"], "second")
        self.assertEqual(self.read(fresh)["state"], "held")
        self.assertEqual(self.model.requests, [])
        self.memory.allowed = True
        resumed = fresh.execute("brains", self.command("resume", generation=1))
        self.wait(fresh, resumed["operation"], "completed")
        self.assertEqual(self.model.requests[-1]["model"], "second-model")
        self.assertEqual(self.backend.inspect(original_call)["model_steps"], 1)

    def test_uncertain_model_effect_cannot_be_repaired_into_a_hold(self):
        def lose_model_result(request):
            self.memory.allowed = False
            raise ModelStepError("fixture_response_lost", uncertain=True)

        self.memory.allowed = True
        self.model.steps = [lose_model_result]
        submitted = self.session.execute("brains", self.command("submit", generation=1,
                                                                 prompt="A single uncertain request"))
        unknown = self.wait(self.session, submitted["operation"], "unknown")
        self.assertEqual(self.session.execute("brains", self.repair("second"))["reason"],
                         "repair_requires_settled_hold")
        resumed = self.session.execute("brains", self.command("resume", generation=1))
        self.wait(self.session, resumed["operation"], "unknown")
        self.assertEqual(self.read()["state"], "unknown")
        self.assertEqual(self.read()["connection"]["connection_id"], "first")
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(self.session.lookup(unknown["operation"])["result"]["operation_state"], "unknown")

    def test_repair_to_a_larger_task_budget_does_not_replenish_elapsed_allowance(self):
        _, held = self.hold()
        original_call = self.memory.preparations[-1]
        repaired = self.session.execute("brains", self.repair("second"))
        self.assertEqual(repaired["status"], "known", repaired)
        self.now = 182.0
        self.memory.allowed = True
        resumed = self.session.execute("brains", self.command("resume", generation=1))
        failed = self.wait(self.session, resumed["operation"], "failed")
        self.assertEqual(failed["result"]["brain"]["reason"], "elapsed_budget_exceeded")
        self.assertEqual(self.model.requests, [])
        journal = self.backend.inspect(original_call)
        self.assertEqual(journal["created"], 1.0)
        self.assertEqual(journal["settings"]["max_elapsed_seconds"], 180)
        self.assertEqual(journal["settings"]["max_model_steps"], 12)
        self.assertEqual(journal["settings"]["max_total_tokens"], 32768)
        self.assertEqual(self.session.lookup(held["operation"])["result"]["operation_state"], "failed")

    def test_interrupted_following_repair_cannot_hide_the_committed_unresumed_route(self):
        _, held = self.hold()
        original_call = self.memory.preparations[-1]
        committed = self.session.execute("brains", self.repair("second"))
        self.assertEqual(committed["status"], "known", committed)

        def stop_before_binding(event):
            if event == "repair_prepared":
                raise RuntimeError("A later repair never committed its binding")

        interrupted = self.reopen(checkpoint=stop_before_binding)
        self.assertEqual(interrupted.execute("brains", self.repair("third"))["status"], "unknown")
        self.managers[-1].close()
        fresh = self.reopen()
        self.assertEqual(self.read(fresh)["state"], "held")
        self.assertEqual(self.read(fresh)["connection"]["connection_id"], "second")
        self.assertEqual(fresh.lookup(held["operation"]), held)
        self.memory.allowed = True
        resumed = fresh.execute("brains", self.command("resume", generation=1))
        self.wait(fresh, resumed["operation"], "completed")
        self.assertEqual(self.model.requests[-1]["model"], "second-model")
        self.assertEqual(self.backend.inspect(original_call)["model_steps"], 1)


if __name__ == "__main__":
    unittest.main()
