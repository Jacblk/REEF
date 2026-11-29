"""Independent process interruption checks through the members Session."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

from prototypes.capabilities import Context, Session
from prototypes.capabilities.members import MembersAdapter
from prototypes.members.registry import MemberRegistry
from prototypes.members.runtime import LocalRuntime


ROOT = Path(__file__).resolve().parents[2]
HARNESS = Path(__file__).with_name("_recovery_harness.py")


class ObservedRuntime(LocalRuntime):
    """Observe start requests while retaining the real process implementation."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.starts = []

    def start(self, member_id, activation_id, **kwargs):
        self.starts.append((member_id, activation_id))
        return super().start(member_id, activation_id, **kwargs)


class MemberRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-members-recovery-")
        self.addCleanup(self.scratch.cleanup)
        self.folder = Path(self.scratch.name)
        self.root = self.folder / "registry"
        MemberRegistry.provision(self.root, max_members=1, capacity_bytes=1048576)
        self.context = Context("operator", "members-local", str(uuid4()))
        self.runtime = ObservedRuntime(self.root / "private")
        self.session = self.open_session()
        self.arguments = {"name": "Fern", "initial_note": "Private recovery test material.",
                          "storage_bytes": 1048576, "retention_seconds": 3600}
        self.processes = []
        self.workers = []
        self.addCleanup(self.clean_processes)

    def clean_processes(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
        # Workers are intentionally independent of a failed coordinator. Their
        # bounded profile exits itself; wait before deleting their private files.
        deadline = time.monotonic() + 8
        for member_id, activation_id in self.workers:
            while time.monotonic() < deadline:
                observation = self.runtime.observe(member_id, activation_id)
                if observation["state"] != "running":
                    break
                time.sleep(.02)

    def open_session(self):
        context = Context(self.context.principal, self.context.scope, str(uuid4()))
        authorize = lambda *args: True
        registry = MemberRegistry(self.root, authorize=authorize, runtime=self.runtime)
        return Session(context, [MembersAdapter(context, registry)], authorize=authorize)

    def command(self, action, arguments, operation=None):
        return {"version": 1, "action": action, "arguments": arguments,
                "operation_id": operation or uuid4().hex}

    def reference(self, command):
        return {"principal": self.context.principal, "scope": self.context.scope,
                "capability": "members", "version": 1, "operation_id": command["operation_id"]}

    def create(self):
        command = self.command("create", self.arguments)
        reply = self.session.execute("members", command)
        self.assertEqual(reply["status"], "known", reply)
        return reply["result"]["member"]

    def kill_at(self, command, event, *, delay=0):
        request = self.folder / (uuid4().hex + ".request.json")
        barrier = self.folder / (uuid4().hex + ".barrier.json")
        request.write_text(json.dumps({"context": {
            "principal": self.context.principal, "scope": self.context.scope,
            "guest_boot": str(uuid4())}, "command": command}), encoding="utf-8")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen([sys.executable, "-I", "-B", str(HARNESS),
            "--root", str(self.root), "--request", str(request), "--barrier", str(barrier),
            "--hold", event, "--worker-delay", str(delay)], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, creationflags=flags)
        self.processes.append(process)
        deadline = time.monotonic() + 10
        observed = None
        while time.monotonic() < deadline:
            if barrier.exists():
                try:
                    observed = json.loads(barrier.read_text(encoding="utf-8"))
                    break
                except json.JSONDecodeError:
                    pass
            if process.poll() is not None:
                stdout, stderr = process.communicate(timeout=5)
                self.fail(f"Coordinator exited before {event}: {stdout} {stderr}")
            time.sleep(.01)
        self.assertIsNotNone(observed, f"Coordinator did not reach {event}")
        self.assertEqual(observed["coordinator_pid"], process.pid)
        self.assertEqual(observed["event"], event)
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
        self.assertNotEqual(process.returncode, 0, stdout + stderr)
        member = observed["observation"].get("result", {}).get("member", {})
        if "activation_id" in member:
            self.workers.append((member["member_id"], member["activation_id"]))
        return observed

    def read(self, session, member_id):
        return session.execute("members", {"version": 1, "action": "read",
            "arguments": {"member_id": member_id}})

    def wait_completed(self, session, command):
        deadline = time.monotonic() + 8
        reply = None
        while time.monotonic() < deadline:
            reply = session.lookup(self.reference(command))
            if reply.get("result", {}).get("member", {}).get("activity_state") == "completed":
                return reply
            time.sleep(.02)
        self.fail(f"Original activity did not complete: {reply}")

    def interrupted_creation(self, event, expected_identity):
        command = self.command("create", self.arguments)
        barrier = self.kill_at(command, event)
        recorded = barrier["observation"]
        self.assertEqual(recorded["status"], "known", recorded)
        member = recorded["result"]["member"]
        self.assertEqual(member["identity_state"], expected_identity)
        self.assertEqual(member["activity_state"], "not_started")
        fresh = self.open_session()
        self.assertEqual(fresh.lookup(self.reference(command))["result"], recorded["result"])
        self.assertEqual(self.read(fresh, member["member_id"])["result"]["member"], member)
        resumed = fresh.execute("members", command)
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["member"]["member_id"], member["member_id"])
        self.assertEqual(resumed["result"]["member"]["identity_state"], "registered")
        self.assertEqual(resumed["result"]["operation_state"], "completed")
        self.assertEqual(self.open_session().lookup(self.reference(command))["result"], resumed["result"])
        self.assertEqual(fresh.execute("members", command)["result"], resumed["result"])
        extra = fresh.execute("members", self.command("create", self.arguments))
        self.assertEqual(extra["status"], "rejected", extra)
        self.assertEqual(extra["reason"], "capacity_unavailable")
        self.assertEqual([path.name for path in (self.root / "private").iterdir()], [member["member_id"]])
        self.assertEqual(self.runtime.starts, [])

    def test_creation_resumes_original_reservation_after_process_loss(self):
        self.interrupted_creation("create_reserved", "preparing")

    def test_creation_recovers_prepared_private_state_without_duplicate_member(self):
        self.interrupted_creation("create_prepared", "preparing")

    def test_committed_birth_survives_lost_coordinator_and_reply(self):
        self.interrupted_creation("create_committed", "registered")

    def test_reserved_activation_can_resume_the_same_original_operation(self):
        member = self.create()
        command = self.command("activate", {"member_id": member["member_id"]})
        barrier = self.kill_at(command, "activate_reserved")
        original = barrier["observation"]
        self.assertEqual(original["status"], "known", original)
        self.assertEqual(original["result"]["member"]["activity_state"], "pending")
        activation = original["result"]["member"]["activation_id"]
        fresh = self.open_session()
        self.assertEqual(fresh.lookup(self.reference(command))["result"], original["result"])
        self.assertEqual(self.runtime.starts, [])
        resumed = fresh.execute("members", command)
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["member"]["activation_id"], activation)
        completed = self.wait_completed(fresh, command)
        self.assertEqual(completed["result"]["member"]["activation_id"], activation)
        self.assertEqual(self.runtime.starts, [(member["member_id"], activation)])
        self.assertEqual(fresh.execute("members", command)["result"], completed["result"])
        self.assertEqual(self.runtime.starts, [(member["member_id"], activation)])

    def test_uncertain_dispatch_never_launches_a_replacement(self):
        member = self.create()
        command = self.command("activate", {"member_id": member["member_id"]})
        self.kill_at(command, "activate_dispatch_intent")
        fresh = self.open_session()
        original = fresh.lookup(self.reference(command))
        self.assertEqual(original["status"], "known", original)
        self.assertEqual(original["result"]["member"]["activity_state"], "unknown")
        self.assertEqual(self.read(fresh, member["member_id"])["result"]["member"]["activity_state"], "unknown")
        replay = fresh.execute("members", command)
        self.assertEqual(replay["result"]["member"], original["result"]["member"])
        replacement = fresh.execute("members", self.command("activate", command["arguments"]))
        self.assertEqual(replacement["status"], "rejected", replacement)
        self.assertEqual(self.runtime.starts, [])

    def test_surviving_worker_is_recovered_without_a_second_start(self):
        member = self.create()
        command = self.command("activate", {"member_id": member["member_id"]})
        barrier = self.kill_at(command, "activate_dispatched", delay=3)
        original = barrier["observation"]
        self.assertEqual(original["status"], "known", original)
        self.assertEqual(original["result"]["member"]["activity_state"], "running")
        activation = original["result"]["member"]["activation_id"]
        runtime_before = barrier["runtime"]
        self.assertEqual(runtime_before["state"], "running")
        fresh = self.open_session()
        self.assertEqual(fresh.execute("members", command)["result"], original["result"])
        observed = self.runtime.observe(member["member_id"], activation)
        self.assertEqual(observed["state"], "running")
        self.assertEqual(observed["process"], runtime_before["process"])
        completed = self.wait_completed(fresh, command)
        self.assertEqual(completed["result"]["member"]["activation_id"], activation)
        self.assertEqual(self.open_session().lookup(self.reference(command))["result"], completed["result"])
        self.assertEqual(fresh.execute("members", command)["result"], completed["result"])
        self.assertEqual(self.runtime.starts, [])

    def test_missing_original_worker_remains_unknown_without_replacement(self):
        member = self.create()
        command = self.command("activate", {"member_id": member["member_id"]})
        barrier = self.kill_at(command, "activate_dispatched", delay=5)
        original = barrier["observation"]["result"]["member"]
        activation = original["activation_id"]
        worker = self.runtime.observe(member["member_id"], activation)
        self.assertEqual(worker["state"], "running")
        self.assertEqual(worker["process"], barrier["runtime"]["process"])
        os.kill(worker["process"]["pid"], signal.SIGTERM)
        fresh = self.open_session()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            observation = fresh.lookup(self.reference(command))
            if observation.get("result", {}).get("member", {}).get("activity_state") == "unknown":
                break
            time.sleep(.01)
        self.assertEqual(observation["result"]["member"]["activity_state"], "unknown", observation)
        self.assertEqual(fresh.execute("members", command)["result"], observation["result"])
        replacement = fresh.execute("members", self.command("activate", command["arguments"]))
        self.assertEqual(replacement["status"], "rejected", replacement)
        self.assertEqual(self.runtime.starts, [])


if __name__ == "__main__":
    unittest.main()
