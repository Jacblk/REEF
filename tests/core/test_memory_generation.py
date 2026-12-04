"""Generation changes and captured memory writers share one admission order."""

from queue import Queue
import threading
import unittest
from uuid import uuid4

from tests.core import test_memory_versions as versions
from tests.core import test_runtime as fixtures


class MemoryGenerationTests(unittest.TestCase):
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    allow_source = fixtures.CoreRuntimeTests.allow_source
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    memory = staticmethod(versions.MemoryRevisionTests.memory)
    record = staticmethod(versions.MemoryRevisionTests.record)

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        fixtures.CoreRuntimeTests.enable_memories(self)

    def completed(self, member):
        self.steps.append(self.final("Completed the original generation."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Complete ordinary work before rebinding.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)

    def check_writer_before_binding(self, generation):
        member = self.member()
        record = self.record("A write admitted before the next generation takes ownership.")
        self.allow_source(member, record["source"])
        if generation:
            self.completed(member)
        release_writer, writer_ready, binding_done = threading.Event(), threading.Event(), threading.Event()
        progress, outcomes, errors = Queue(), {}, []

        def checkpoint(event):
            if event == "memory_before_commit":
                writer_ready.set()
                if not release_writer.wait(5):
                    raise TimeoutError("The test did not release the admitted memory writer")

        self.core.memories.checkpoint = checkpoint
        maintenance = self.core.memory_maintenance(member)
        other = self.reopen()
        authority = other.memories.authorize

        def authorize(*arguments):
            if arguments[2] == "admission":
                progress.put("binding_admission")
            return authority(*arguments)

        other.memories.authorize = authorize

        def write():
            try:
                outcomes["write"] = self.memory(maintenance, "commit", {"expected_head": 0,
                    "record": record, "adopt": True, "initial": "optional"}, uuid4().hex)
            except BaseException as error:
                errors.append(error)

        def bind():
            try:
                if generation:
                    outcomes["binding"] = other.rebind_model(member, "reef-core", generation, uuid4().hex)
                else:
                    outcomes["binding"] = other.brain(member, "run", operation_id=uuid4().hex,
                        objective="Start after the admitted generation-zero memory write.", wait_seconds=10)
            except BaseException as error:
                errors.append(error)
            finally:
                binding_done.set()
                progress.put("binding_finished")

        writer, binder = threading.Thread(target=write), threading.Thread(target=bind)
        if not generation:
            self.steps.append(self.final("Completed with the admitted initial memory."))
        writer.start()
        try:
            self.assertTrue(writer_ready.wait(3), "The original writer must own its transaction")
            binder.start()
            self.assertEqual(progress.get(timeout=3), "binding_admission")
            self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], generation)
            self.assertFalse(binding_done.wait(.1), "Binding cannot finish while the old writer owns admission")
        finally:
            release_writer.set()
            writer.join(5)
            if binder.ident is not None:
                binder.join(5)
            self.assertFalse(writer.is_alive() or binder.is_alive(), "Ordered operations did not settle")
        self.assertEqual(errors, [])
        self.assertEqual(outcomes["write"]["status"], "known", outcomes)
        self.assertEqual(outcomes["binding"]["status"], "known", outcomes)
        self.assertEqual(other.brain(member, "read")["result"]["brain"]["generation"], generation + 1)
        current = other.memory_maintenance(member)
        catalog = self.memory(current, "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["current"]), (1, outcomes["write"]["result"]["record"]))
        self.assertEqual(current.lookup(outcomes["write"]["operation"]), outcomes["write"])
        rejected = self.memory(maintenance, "commit", {"expected_head": 1, "selection": []}, uuid4().hex)
        self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "not_authorized"))

    def test_admitted_memory_write_finishes_before_normal_rebind(self):
        self.check_writer_before_binding(1)

    def test_admitted_memory_write_finishes_before_initial_binding(self):
        self.check_writer_before_binding(0)

    def test_normal_rebind_admitted_first_rejects_waiting_old_generation_writer(self):
        member = self.member()
        self.completed(member)
        maintenance = self.core.memory_maintenance(member)
        other = self.reopen()
        authority = other.memories.authorize
        release_binding, writer_started, writer_done = threading.Event(), threading.Event(), threading.Event()
        progress, outcomes, errors, checks = Queue(), {}, [], []

        def authorize(*arguments):
            if arguments[2] == "admission":
                checks.append(arguments)
                if len(checks) == 2:
                    progress.put("binding_admitted")
                    if not release_binding.wait(5):
                        raise TimeoutError("The test did not release the admitted binding")
            return authority(*arguments)

        other.memories.authorize = authorize

        def bind():
            try:
                outcomes["binding"] = other.rebind_model(member, "reef-core", 1, uuid4().hex)
            except BaseException as error:
                errors.append(error)
            finally:
                progress.put("binding_finished")

        def write():
            writer_started.set()
            try:
                outcomes["write"] = self.memory(maintenance, "commit", {"expected_head": 0,
                    "record": self.record("A stale writer must not change the new generation.")}, uuid4().hex)
            except BaseException as error:
                errors.append(error)
            finally:
                writer_done.set()

        binder, writer = threading.Thread(target=bind), threading.Thread(target=write)
        binder.start()
        try:
            self.assertEqual(progress.get(timeout=3), "binding_admitted")
            writer.start()
            self.assertTrue(writer_started.wait(2))
            self.assertFalse(writer_done.wait(.1), "An old writer cannot pass the admitted binding")
        finally:
            release_binding.set()
            binder.join(5)
            if writer.ident is not None:
                writer.join(5)
            self.assertFalse(writer.is_alive() or binder.is_alive(), "Ordered operations did not settle")
        self.assertEqual(errors, [])
        self.assertEqual(outcomes["binding"]["status"], "known", outcomes)
        self.assertEqual((outcomes["write"]["status"], outcomes["write"]["reason"]),
                         ("rejected", "not_authorized"))
        self.assertEqual(other.brain(member, "read")["result"]["brain"]["generation"], 2)
        self.assertEqual(self.memory(other.memory_maintenance(member), "catalog", {})["result"]["head"], 0)


if __name__ == "__main__":
    unittest.main()
