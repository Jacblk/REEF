"""Real coordinator termination, durable observations, and original-only replay."""

from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

from prototypes.capabilities import Context, Session
from prototypes.capabilities.members import MembersAdapter
from prototypes.members.registry import MemberRegistry
from ._recovery_harness import fixture_session
from .manager import BrainManager


class BrainProcessRecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-brains-kill-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        MemberRegistry.provision(self.root / "members")
        BrainManager.provision(self.root / "brains")
        context = Context("operator", "brain-recovery", str(uuid4()))
        authorize = lambda *args: True
        registry = MemberRegistry(self.root / "members", authorize=authorize)
        members = Session(context, [MembersAdapter(context, registry)], authorize=authorize)
        created = members.execute("members", {"version": 1, "action": "create", "operation_id": uuid4().hex,
            "arguments": {"name": "Recovery", "initial_note": "Private seed", "storage_bytes": 1048576,
                          "retention_seconds": 3600}})
        self.member_id = created["result"]["member"]["member_id"]
        session, manager = fixture_session(self.root)
        try:
            bound = session.execute("brains", self.command("bind", connection_id="fixture", revision=1,
                                                          expected_generation=0))
            self.assertEqual(bound["status"], "known", bound)
            opened = session.execute("brains", self.command("open", generation=1))
            self.wait_for(session, opened["operation"], "ready")
        finally:
            manager.close()

    def command(self, action, operation_id=None, **arguments):
        return {"version": 1, "action": action, "operation_id": operation_id or uuid4().hex,
                "arguments": {"member_id": self.member_id, **arguments}}

    def wait_for(self, session, reference, state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            observed = session.lookup(reference)
            if observed.get("result", {}).get("operation_state") == state:
                return observed
            time.sleep(0.01)
        self.fail(str(observed))

    def kill_at(self, phase):
        operation_id = uuid4().hex
        command = [sys.executable, "-B", "-m", "prototypes.brains._recovery_harness",
                   "--directory", str(self.root), "--member-id", self.member_id,
                   "--operation-id", operation_id, "--phase", phase]
        process = subprocess.Popen(command, cwd=Path(__file__).resolve().parents[2],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 8
            while not (self.root / "barrier.txt").exists() and time.monotonic() < deadline:
                if process.poll() is not None:
                    self.fail(str(process.communicate()))
                time.sleep(0.01)
            self.assertTrue((self.root / "barrier.txt").exists())
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
        return operation_id

    @staticmethod
    def reference(operation_id):
        return {"principal": "operator", "scope": "brain-recovery", "capability": "brains",
                "version": 1, "operation_id": operation_id}

    def test_reserved_request_replays_explicitly_after_process_death(self):
        operation_id = self.kill_at("reserved")
        session, manager = fixture_session(self.root)
        self.addCleanup(manager.close)
        self.assertEqual(session.lookup(self.reference(operation_id))["result"]["operation_state"], "queued")
        self.assertFalse((self.root / "effects.txt").exists())
        replay = session.execute("brains", self.command("submit", operation_id, generation=1, prompt="Record once"))
        self.wait_for(session, replay["operation"], "completed")
        self.assertEqual((self.root / "effects.txt").read_text().splitlines(), [operation_id])

    def test_dispatch_intent_loss_is_unknown_and_does_not_launch_replacement(self):
        operation_id = self.kill_at("dispatch_intent")
        session, manager = fixture_session(self.root)
        self.addCleanup(manager.close)
        for _ in range(2):
            observed = session.lookup(self.reference(operation_id))
            self.assertEqual(observed["result"]["operation_state"], "unknown")
            replay = session.execute("brains", self.command("submit", operation_id, generation=1, prompt="Record once"))
            self.assertEqual(replay["result"]["operation_state"], "unknown")
        self.assertFalse((self.root / "effects.txt").exists())
        self.assertEqual(session.execute("brains", self.command("submit", generation=1, prompt="Replacement"))
                         ["status"], "rejected")

    def test_lost_completion_preserves_output_without_resending_original(self):
        operation_id = self.kill_at("backend_returned")
        session, manager = fixture_session(self.root)
        self.addCleanup(manager.close)
        self.assertEqual(session.lookup(self.reference(operation_id))["result"]["operation_state"], "unknown")
        session.execute("brains", self.command("submit", operation_id, generation=1, prompt="Record once"))
        self.assertEqual((self.root / "effects.txt").read_text().splitlines(), [operation_id])
        observed = session.execute("brains", {"version": 1, "action": "events", "arguments": {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 10}})
        self.assertEqual(observed["result"]["events"][0]["text"], "Recorded once")


if __name__ == "__main__":
    unittest.main()
