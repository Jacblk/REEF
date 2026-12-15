"""Real process exits around public memory commits and normal model binding."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

from reef.brains import BrainConnection, BrainManager, BrainsAdapter, ProtocolRegistry
from reef.capabilities import Session
from reef.core import Core
from tests.core._subscription_access import SyntheticSubscriptionAccess
from tests.core import test_memory_versions as versions
from tests.core import test_runtime as fixtures


EXIT_CODE = 73


def exit_worker(configuration):
    """Die without stack unwinding; the parent alone observes durable outcomes."""
    def forbid_external_io(*args, **kwargs):
        raise AssertionError("No guest, model or credential work belongs to this process")

    def models(root, **options):
        return SyntheticSubscriptionAccess(root, **options, oauth_factory=forbid_external_io,
                               model_factory=forbid_external_io)

    core = Core(configuration["root"], principal=configuration["principal"],
        host_boot=configuration["host_boot"], memory_disclosure=lambda *args: True,
        model_access_factory=models,
        channel_factory=forbid_external_io)

    def stop(boundary):
        Path(configuration["marker"]).write_text(boundary, encoding="ascii")
        os._exit(EXIT_CODE)

    action = configuration["action"]
    member, operation = configuration["member"], configuration["operation"]
    if action == "memory":
        def checkpoint(event):
            if event == configuration["boundary"]:
                stop(event)
        core.memories.checkpoint = checkpoint
        session = core.memory_maintenance(member)
        session.execute("memories", configuration["command"])
    elif action == "rebind_committed":
        outcome = core.rebind_model(member, "second", 1, operation)
        if outcome["status"] != "known":
            raise AssertionError(outcome)
        # No result is sent to the parent. Only its original-operation lookup
        # can distinguish a committed generation change from an absent one.
        stop("rebind_committed_before_caller_reply")
    elif action == "rebind_authorized":
        class UndispatchedProtocol:
            capabilities = ()

            def validate(self, connection):
                pass

        protocols = ProtocolRegistry()
        protocols.register("fixture", "1", "reef_loop", UndispatchedProtocol())
        connection = BrainConnection("second", 1, "fixture", "none", None,
            "fixture", "1", "reef_loop", "local")
        checks = 0

        def authorize(context, capability, requested_action, arguments, operation_id):
            nonlocal checks
            if requested_action == "bind":
                checks += 1
                if checks == 2:
                    # The public manager policy is checked again inside its
                    # writer transaction, immediately before binding mutation.
                    stop("rebind_final_authorization_before_mutation")
            return True

        manager = BrainManager(Path(configuration["root"]) / "brains", members=core.members,
            connections=[connection], protocols=protocols, authorize=authorize)
        try:
            session = Session(core.context, [BrainsAdapter(core.context, manager)],
                              authorize=lambda *args: True)
            session.execute("brains", {"version": 1, "action": "bind", "operation_id": operation,
                "arguments": {"member_id": member, "connection_id": "second", "revision": 1,
                              "expected_generation": 1}})
        finally:
            manager.close()
    raise AssertionError("The requested process-exit boundary was not reached")


class MemoryProcessTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    enable_memories = fixtures.CoreRuntimeTests.enable_memories
    allow_source = fixtures.CoreRuntimeTests.allow_source
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    memory = staticmethod(versions.MemoryRevisionTests.memory)
    memory_blocks = staticmethod(versions.MemoryRevisionTests.memory_blocks)

    @staticmethod
    def record(body="The first explicitly adopted judgment."):
        return {"record_id": "7" * 32, "kind": "self_description", "body": body,
            "source": {"source_id": "synthetic:process-exit", "revision": "v1",
                       "content_sha256": "a" * 64}}

    def crash(self, member, operation, action, boundary, **extra):
        marker = self.folder / (operation + "-exit.txt")
        configuration = {"root": str(self.root), "principal": self.principal,
            "host_boot": self.host_boot, "member": member, "operation": operation,
            "action": action, "boundary": boundary, "marker": str(marker), **extra}
        completed = subprocess.run([sys.executable, "-B", "-m", __name__, "--exit-worker"],
            cwd=Path(__file__).resolve().parents[2], input=json.dumps(configuration),
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(completed.returncode, EXIT_CODE, completed.stdout + completed.stderr)
        self.assertEqual(marker.read_text(encoding="ascii"), boundary)
        self.assertEqual(completed.stdout, "")
        self.core = self.reopen()

    def original_memory(self, member, operation):
        return {"principal": member, "scope": self.core.context.scope,
                "capability": "memories", "version": 1, "operation_id": operation}

    def commit_command(self, operation, **changes):
        return {"version": 1, "action": "commit", "operation_id": operation,
            "arguments": {"expected_head": 0, "record": self.record(),
                          "adopt": True, "initial": "required", **changes}}

    def test_process_exit_before_memory_commit_rolls_back_content_head_and_receipt(self):
        self.enable_memories()
        member = self.member(start=False)
        self.allow_source(member, self.record()["source"])
        operation = uuid4().hex
        command = self.commit_command(operation)
        self.crash(member, operation, "memory", "memory_before_commit", command=command)
        session = self.core.memory_maintenance(member)
        catalog = self.memory(session, "catalog", {})["result"]
        self.assertEqual((catalog["head"], catalog["records"], catalog["current"], catalog["selection"]),
                         (0, [], None, []))
        reference = self.original_memory(member, operation)
        absent = session.lookup(reference)
        self.assertEqual(absent["status"], "unknown", absent)
        self.assertFalse(session.operation_complete(reference, absent))
        recovered = session.execute("memories", command)
        self.assertEqual(recovered["status"], "known", recovered)
        self.assertEqual(recovered["result"]["committed_head"], 1)
        self.assertEqual(session.execute("memories", command), recovered)
        catalog = self.memory(session, "catalog", {})["result"]
        self.assertEqual((catalog["head"], len(catalog["records"])), (1, 1))
        self.assertEqual(catalog["current"], recovered["result"]["record"])
        self.assertEqual((self.model_requests, self.credential_binds, self.channels), ([], [], []))

    def test_committed_memory_reply_lost_to_process_exit_does_not_rewind_later_adoption(self):
        self.enable_memories()
        member = self.member()
        self.allow_source(member, self.record()["source"])
        operation = uuid4().hex
        command = self.commit_command(operation)
        self.crash(member, operation, "memory", "memory_committed", command=command)
        session = self.core.memory_maintenance(member)
        first = session.lookup(self.original_memory(member, operation))
        self.assertEqual(first["status"], "known", first)
        self.assertEqual(first["result"]["committed_head"], 1)
        self.assertTrue(session.operation_complete(first["operation"], first))
        next_record = self.record("The second explicitly adopted judgment survives old-receipt replay.")
        saved = self.memory(session, "commit", {"expected_head": 1, "record": next_record}, uuid4().hex)
        self.assertEqual(saved["status"], "known", saved)
        self.assertEqual(self.memory(session, "catalog", {})["result"]["current"], first["result"]["record"])
        adopted = self.memory(session, "commit", {"expected_head": 2,
            "current": saved["result"]["record"]}, uuid4().hex)
        self.assertEqual(adopted["status"], "known", adopted)
        self.core = self.reopen()
        session = self.core.memory_maintenance(member)
        self.assertEqual(session.execute("memories", command), first)
        self.assertEqual(session.lookup(first["operation"]), first)
        catalog = self.memory(session, "catalog", {})["result"]
        self.assertEqual((catalog["head"], len(catalog["records"])), (3, 2))
        self.assertEqual(catalog["current"], saved["result"]["record"])
        self.assertEqual(self.memory(session, "read", first["result"]["record"])
                         ["result"]["record"]["body"], self.record()["body"])
        conflict = session.execute("memories", self.commit_command(operation, record=next_record))
        self.assertEqual((conflict["status"], conflict["reason"]), ("rejected", "operation_conflict"))
        self.steps.append(self.final("Continued with the currently adopted judgment."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Use the current member-owned memory.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        blocks = self.memory_blocks(self.model_requests[-1]["input_items"])
        self.assertEqual([block["record"]["body"] for block in blocks], [next_record["body"]])
        self.assertNotIn(self.record()["body"], json.dumps(self.model_requests[-1]["input_items"]))
        self.assertEqual(self.memory(session, "catalog", {})["result"]["head"], 3)

    def completed_member(self):
        self.enable_memories()
        self.core.register_openai("second", model="fixture-second", reasoning_effort="none")
        self.core.register_openai("third", model="fixture-third", reasoning_effort="none")
        member = self.member()
        self.allow_source(member, self.record()["source"], recipients=[
            self.core.memory_recipient(name) for name in ("reef-core", "second", "third")])
        memory = self.core.memory_maintenance(member).execute("memories", self.commit_command(uuid4().hex))
        self.assertEqual(memory["status"], "known", memory)
        self.steps.append(self.final("Completed before the crashed normal rebind."))
        turn = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Complete this generation normally.", wait_seconds=10)
        self.assertEqual(turn["result"]["operation_state"], "completed", turn)
        return member, memory, turn

    def test_process_exit_at_final_rebind_authorization_preserves_original_generation(self):
        member, memory, turn = self.completed_member()
        operation = uuid4().hex
        self.crash(member, operation, "rebind_authorized", "rebind_final_authorization_before_mutation")
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"], turn["result"]["brain"])
        absent = self.core.brain(member, "lookup", operation_id=operation)
        self.assertEqual(absent["status"], "unknown", absent)
        changed = self.core.rebind_model(member, "second", 1, operation)
        self.assertEqual(changed["status"], "known", changed)
        self.assertEqual(changed["result"]["brain"]["generation"], 2)
        self.assertEqual(self.core.rebind_model(member, "second", 1, operation), changed)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], 2)
        self.assertEqual(self.core.memory_maintenance(member).lookup(memory["operation"]), memory)
        self.assertEqual(len(self.model_requests), 1)

    def test_rebind_reply_lost_to_process_exit_replays_without_undoing_a_later_generation(self):
        member, memory, turn = self.completed_member()
        identity = self.core.execute("members", "read", {"member_id": member})
        habitat = self.core.execute("habitats", "read", {"member_id": member})
        operation = uuid4().hex
        self.crash(member, operation, "rebind_committed", "rebind_committed_before_caller_reply")
        recovered = self.core.brain(member, "lookup", operation_id=operation)
        self.assertEqual(recovered["status"], "known", recovered)
        self.assertEqual((recovered["result"]["brain"]["generation"],
                          recovered["result"]["brain"]["state"]), (2, "bound"))
        latest = self.core.rebind_model(member, "third", 2, uuid4().hex)
        self.assertEqual(latest["status"], "known", latest)
        self.assertEqual(latest["result"]["brain"]["generation"], 3)
        self.assertEqual(self.core.rebind_model(member, "second", 1, operation), recovered)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"], latest["result"]["brain"])
        self.assertEqual(self.core.brain(member, "lookup", operation_id=turn["operation"]["operation_id"]), turn)
        self.assertEqual(self.core.execute("members", "read", {"member_id": member}), identity)
        self.assertEqual(self.core.execute("habitats", "read", {"member_id": member}), habitat)
        self.assertEqual(self.core.memory_maintenance(member).lookup(memory["operation"]), memory)
        self.steps.append(self.final("Continued in the newest generation after receipt recovery."))
        continued = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Continue after recovering the rebind receipt.", wait_seconds=10)
        self.assertEqual(continued["result"]["operation_state"], "completed", continued)
        self.assertEqual(continued["result"]["brain"]["generation"], 3)
        self.assertEqual(self.model_requests[-1]["model"], "fixture-third")
        self.assertEqual([block["record"]["body"] for block in
            self.memory_blocks(self.model_requests[-1]["input_items"])], [self.record()["body"]])
        self.assertNotIn("Complete this generation normally.", json.dumps(self.model_requests[-1]["input_items"]))
        self.assertEqual(len(self.model_requests), 2)


if __name__ == "__main__":
    if sys.argv[1:] == ["--exit-worker"]:
        exit_worker(json.load(sys.stdin))
    else:
        unittest.main()
