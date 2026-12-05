"""Execution ownership and detached activities through public Core interfaces."""

import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from uuid import uuid4

from reef.brains import ContextCompactionPolicy, ModelStepError
from tests.core import test_runtime as fixtures


class ExecutionOwnerTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    revoke = fixtures.CoreRuntimeTests.revoke

    def test_owner_rejects_a_second_owner_and_competing_mutation_but_allows_reads(self):
        member_id = self.member(start=False)
        contender = self.reopen()
        with self.core.execution_owner():
            with self.assertRaises(PermissionError):
                with contender.execution_owner():
                    self.fail("A second execution owner was admitted")
            with self.assertRaises(PermissionError):
                contender.rename_member(member_id, "Competing edit", uuid4().hex)
            observed = contender.execute("members", "read", {"member_id": member_id})
            self.assertEqual(observed["result"]["member"]["name"], "Fern")
            changed = self.core.rename_member(member_id, "Owned edit", uuid4().hex)
            self.assertEqual(changed["status"], "known", changed)
        changed = contender.rename_member(member_id, "After release", uuid4().hex)
        self.assertEqual(changed["status"], "known", changed)

    def test_execution_and_configuration_entry_points_cannot_bypass_the_owner(self):
        member_id = self.member()
        contender = self.reopen()
        commands = (
            lambda: contender.execute("members", "rename", {"member_id": member_id,
                "name": "Rejected"}, uuid4().hex),
            lambda: contender.execute("habitats", "stop", {"member_id": member_id}, uuid4().hex),
            lambda: contender.brain(member_id, "run", objective="Rejected", operation_id=uuid4().hex),
            lambda: contender.configure_compaction(policy=None),
            lambda: contender.register_openai("other", model="fixture-model", reasoning_effort="high"),
            lambda: contender.expand_capacity(3, uuid4().hex),
            lambda: contender.create_member("Rejected", "Private", uuid4().hex),
            lambda: contender.rebind_model(member_id, "reef-core", 0, uuid4().hex),
        )
        with self.core.execution_owner():
            for index, command in enumerate(commands):
                with self.subTest(entry=index), self.assertRaises(PermissionError):
                    command()
        self.assertEqual(self.model_requests, [])

    def test_guarded_interfaces_keep_keyword_calling_and_delayed_session_authority(self):
        member_id = self.member()
        contender = self.reopen()
        session = contender.workspace(member_id, discover=False)
        with self.core.execution_owner():
            observed = contender.execute(capability="members", action="read",
                arguments={"member_id": member_id})
            self.assertEqual(observed["status"], "known", observed)
            self.assertEqual(contender.brain(member_id=member_id, action="read")["status"], "known")
            with self.assertRaises(PermissionError):
                session.execute("workspace", {"version": 1, "action": "write",
                    "arguments": {"path": "forbidden.txt", "content": "Not owned"},
                    "operation_id": uuid4().hex})
            self.assertFalse((self.services[member_id].workspace / "forbidden.txt").exists())

    def test_process_death_releases_ownership_without_deleting_the_guard_file(self):
        script = """
import sys
from reef.core import Core
core = Core(sys.argv[1], principal=sys.argv[2], host_boot=sys.argv[3])
with core.execution_owner():
    print('owned', flush=True)
    sys.stdin.read(1)
"""
        process = subprocess.Popen([sys.executable, "-B", "-c", script,
            str(self.root), self.principal, self.host_boot],
            cwd=Path(__file__).resolve().parents[2], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            self.assertEqual(process.stdout.readline().strip(), "owned")
            with self.assertRaises(PermissionError):
                with self.core.execution_owner():
                    self.fail("A different process still owns execution")
            process.terminate()
            process.communicate(timeout=5)
            with self.core.execution_owner():
                self.assertEqual(self.core.compaction_status(), {"enabled": False})
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_foreground_processes_share_claims_but_exclude_a_service_owner(self):
        member_id = self.member(start=False)
        script = """
import sys
from reef.core import Core
core = Core(sys.argv[1], principal=sys.argv[2], host_boot=sys.argv[3])
def checkpoint(event):
    if event == 'create_reserved':
        print('claimed', flush=True)
        sys.stdin.read(1)
core.members.checkpoint = checkpoint
core.execute('members', 'create', {'name': 'Second', 'initial_note': 'Fixture',
    'storage_bytes': 1048576, 'retention_seconds': 3600}, 'a' * 32)
"""
        process = subprocess.Popen([sys.executable, "-B", "-c", script,
            str(self.root), self.principal, self.host_boot],
            cwd=Path(__file__).resolve().parents[2], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            self.assertEqual(process.stdout.readline().strip(), "claimed")
            changed = self.core.rename_member(member_id, "Concurrent foreground", uuid4().hex)
            self.assertEqual(changed["status"], "known", changed)
            with self.assertRaises(PermissionError):
                with self.core.execution_owner():
                    self.fail("Service ownership bypassed an active foreground mutation")
            _, error = process.communicate("x", timeout=5)
            self.assertEqual(process.returncode, 0, error)
            with self.core.execution_owner():
                self.assertEqual(self.core.compaction_status(), {"enabled": False})
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_hardlinked_execution_guard_is_rejected(self):
        (self.root / "execution.lock").unlink(missing_ok=True)
        source = self.folder / "other-lock"
        source.write_bytes(b"unchanged")
        source.chmod(0o600)
        os.link(source, self.root / "execution.lock")
        with self.assertRaises(PermissionError):
            with self.core.execution_owner():
                self.fail("A hardlinked ownership guard was accepted")
        self.assertEqual(source.read_bytes(), b"unchanged")

    def test_symlinked_execution_guard_is_rejected(self):
        (self.root / "execution.lock").unlink(missing_ok=True)
        source = self.folder / "other-lock"
        source.write_bytes(b"unchanged")
        try:
            os.symlink(source, self.root / "execution.lock")
        except OSError:
            self.skipTest("Creating symlinks is unavailable")
        with self.assertRaises(PermissionError):
            with self.core.execution_owner():
                self.fail("A redirected ownership guard was accepted")
        self.assertEqual(source.read_bytes(), b"unchanged")

    @unittest.skipUnless(os.name == "posix", "POSIX permission enforcement")
    def test_execution_guard_is_private_and_rejects_a_nonprivate_existing_file(self):
        with self.core.execution_owner():
            path = self.root / "execution.lock"
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.chmod(0o644)
        with self.assertRaises(PermissionError):
            with self.core.execution_owner():
                self.fail("A shared ownership guard was accepted")

    def test_owned_background_turn_stays_running_for_readers_and_preserves_its_receipt(self):
        member_id, operation_id = self.member(), uuid4().hex
        entered, release = threading.Event(), threading.Event()
        results, errors = [], []

        def model(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            return self.final("Completed independently of the caller's wait")

        self.steps.append(model)

        def run():
            try:
                results.append(self.core.brain(member_id, "run", objective="Original objective",
                    operation_id=operation_id, wait_seconds=None))
            except BaseException as error:
                errors.append(error)

        with self.core.execution_owner():
            worker = threading.Thread(target=run)
            worker.start()
            try:
                self.assertTrue(entered.wait(2), errors)
                self.assertTrue(worker.is_alive())
                current = self.core.brain(member_id, "read")
                self.assertEqual(current["result"]["brain"]["state"], "running", current)
                original = self.core.brain(member_id, "lookup", operation_id=operation_id)
                self.assertEqual(original["result"]["operation_state"], "running", original)
                events = self.core.brain(member_id, "events")
                self.assertEqual(events["status"], "known", events)
            finally:
                release.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(results[0]["result"]["operation_state"], "completed", results)
            replay = self.core.brain(member_id, "run", objective="Original objective",
                operation_id=operation_id, wait_seconds=None)
            self.assertEqual(replay, results[0])
        self.assertEqual(len(self.model_requests), 1)

    def test_policy_change_does_not_queue_a_new_turn_behind_active_work(self):
        member_id = self.member()
        entered, release = threading.Event(), threading.Event()
        results, rejected, errors = [], [], []

        def model(request):
            entered.set()
            release.wait(5)
            return self.final("Original work")

        self.steps.append(model)

        def run():
            try:
                results.append(self.core.brain(member_id, "run", objective="Original",
                    operation_id=uuid4().hex, wait_seconds=None))
            except BaseException as error:
                errors.append(error)

        def compete():
            for action in ("run", "resume"):
                try:
                    result = self.core.brain(member_id, action, objective=(
                        "Must not wait for capacity" if action == "run" else None),
                        operation_id=uuid4().hex, wait_seconds=.1)
                    if result["status"] == "rejected":
                        rejected.append(action)
                except PermissionError:
                    rejected.append(action)

        with self.core.execution_owner():
            worker = threading.Thread(target=run)
            competitor = threading.Thread(target=compete)
            worker.start()
            try:
                self.assertTrue(entered.wait(2), errors)
                self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=32768))
                competitor.start()
                competitor.join(1)
                self.assertFalse(competitor.is_alive(), "A changed policy created an implicit queue")
                self.assertEqual(rejected, ["run", "resume"])
            finally:
                release.set()
                worker.join(3)
                if competitor.ident is not None:
                    competitor.join(3)
            self.assertEqual(errors, [])
            self.assertEqual(results[0]["result"]["operation_state"], "completed", results)

    def test_interrupt_acknowledges_the_request_without_claiming_the_inflight_model_cancelled(self):
        member_id, operation_id = self.member(), uuid4().hex
        entered, release = threading.Event(), threading.Event()
        results, controls, errors = [], [], []

        def model(request):
            entered.set()
            release.wait(5)
            raise ModelStepError("fixture_outcome_unknown", uncertain=True)

        self.steps.append(model)

        def invoke(action, receipt):
            try:
                receipt.append(self.core.brain(member_id, action, operation_id=(
                    operation_id if action == "run" else "f" * 32),
                    objective="Original objective" if action == "run" else None,
                    wait_seconds=None))
            except BaseException as error:
                errors.append(error)

        with self.core.execution_owner():
            worker = threading.Thread(target=invoke, args=("run", results))
            control = threading.Thread(target=invoke, args=("interrupt", controls))
            worker.start()
            try:
                self.assertTrue(entered.wait(2), errors)
                control.start()
                control.join(2)
                self.assertFalse(control.is_alive(), "An interrupt acknowledgment waited for the model")
                self.assertTrue(worker.is_alive())
                self.assertEqual(controls[0]["status"], "known", controls)
            finally:
                if control.is_alive():
                    self.revoke()
                release.set()
                worker.join(3)
                if control.ident is not None:
                    control.join(3)
            self.assertEqual(errors, [])
            original = self.core.brain(member_id, "lookup", operation_id=operation_id)
            self.assertEqual(original["result"]["operation_state"], "unknown", original)
            self.assertEqual(len(self.model_requests), 1)


if __name__ == "__main__":
    unittest.main()
