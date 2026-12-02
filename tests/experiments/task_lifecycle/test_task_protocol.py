"""Actual-shell controls for the bounded authored guest relay, not Habitat evidence."""

from contextlib import contextmanager
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest

from reef.capabilities.contracts import CommandSpec, Field, Outcome
from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_protocol import GuestSession, guest_init


BOOT = "233cba9d-0c64-47b9-82ad-c75b42d8e2b6"


class Shell:
    boot = BOOT

    def __init__(self, process, transform=None):
        self.process, self.transform = process, transform
        self.rows = queue.Queue()
        self.reader = threading.Thread(target=self.read_rows, daemon=True)
        self.reader.start()

    def read_rows(self):
        for row in iter(self.process.stdout.readline, b""):
            self.rows.put(row.decode("ascii").rstrip("\r\n"))
        self.rows.put("")

    def send(self, line):
        self.process.stdin.write((line + "\n").encode("ascii"))
        self.process.stdin.flush()

    def line(self, prefix, timeout):
        row = self.rows.get(timeout=min(timeout, 5))
        if self.transform is not None:
            row = self.transform(row)
        if not row.startswith(prefix):
            raise ValueError("Unexpected guest frame: " + row)
        return row


class LargeAdapter:
    name, version = "memory", 1
    commands = {"read": CommandSpec("Return bounded synthetic bytes.", {}, result_fields={"text": Field(str)})}

    def __init__(self, context):
        self.context, self.calls = context, 0

    def execute(self, action, arguments, operation):
        self.calls += 1
        return Outcome("known", {"text": "synthetic " * 3000})

    def lookup(self, operation):
        return Outcome("unknown", reason="operation_not_found")


class TaskProtocolTests(unittest.TestCase):
    @contextmanager
    def guest(self, transform=None):
        busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        shell = busybox or shutil.which("bash") or shutil.which("sh")
        if not shell:
            self.skipTest("Requires an existing shell; no software is installed")
        with tempfile.TemporaryDirectory(prefix="reef-task-relay-") as scratch:
            Path(scratch, "guest.sh").write_bytes(guest_init())
            setup = '. ./guest.sh; bb() { command "$@"; }; boot=$1; release=fixture; session'
            if busybox:
                setup = '. ./guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; boot=$1; release=fixture; session'
            argv = [shell, "sh"] if busybox else [shell]
            proc = subprocess.Popen([*argv, "-c", setup, "fixture", BOOT], cwd=scratch,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            guest = Shell(proc, transform)
            try:
                self.assertEqual(guest.line("G4 READY ", 5), f"G4 READY {BOOT} fixture")
                guest.send("CHALLENGE " + "ab" * 16)
                self.assertEqual(guest.line("G4 CHALLENGE ", 5), f"G4 CHALLENGE {'ab' * 16} {BOOT}")
                yield guest
            finally:
                proc.stdin.close()
                if proc.poll() is None:
                    try:
                        proc.wait(3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                proc.wait(5)
                guest.reader.join(5)
                self.assertFalse(guest.reader.is_alive(), "The task-created shell reader did not exit")
                for stream in (proc.stdout, proc.stderr):
                    stream.close()

    def session(self, guest, adapter_type=LargeAdapter, **kwargs):
        context = Context("B", "relay-test", BOOT)
        adapter = adapter_type(context)
        backend = Session(context, [adapter], authorize=lambda *args: True)
        events = []
        return GuestSession(guest, backend, events.append, **kwargs), adapter, events

    def finish(self, proxy, guest, state="completed"):
        proxy.finish(state)
        guest.send("CLOSE " + BOOT)
        self.assertEqual(guest.line("G4 POWEROFF ", 5), "G4 POWEROFF " + BOOT)
        self.assertEqual(guest.process.wait(5), 0)

    def test_real_shell_chunks_response_and_reaches_session_only_after_exact_guest_request(self):
        with self.guest() as guest:
            proxy, adapter, events = self.session(guest)
            self.assertEqual(proxy.describe()[0]["name"], "memory")
            observed = proxy.execute("memory", {"version": 1, "action": "read", "arguments": {}})
            self.assertEqual(observed["result"]["text"], "synthetic " * 3000)
            self.assertEqual(adapter.calls, 1)
            self.assertTrue(all(len(row["line"]) <= 1024 for row in events if row["event"] == "frame"))
            self.finish(proxy, guest)

    def test_guest_correlation_and_payload_tampering_cannot_dispatch(self):
        transforms = (
            lambda row: row.replace("G4 RPC ", "G4 RPC 00", 1) if row.startswith("G4 RPC ") else row,
            lambda row: row + "A" if row.startswith("G4 DATA ") else row,
            lambda row: row.replace("G4 END ", "G4 END 00", 1) if row.startswith("G4 END ") else row)
        for transform in transforms:
            with self.subTest(transform=transform), self.guest(transform) as guest:
                proxy, adapter, _ = self.session(guest)
                with self.assertRaises(ValueError):
                    proxy.execute("memory", {"version": 1, "action": "read", "arguments": {}})
                self.assertEqual(adapter.calls, 0)
                with self.assertRaises(ValueError):
                    proxy.execute("memory", {"version": 1, "action": "read", "arguments": {}})
                self.assertEqual(adapter.calls, 0)

    def test_lost_response_observation_never_reexecutes_the_effect(self):
        def transform(row):
            return row + "0" if row.startswith("G4 RECEIVED ") else row
        with self.guest(transform) as guest:
            proxy, adapter, _ = self.session(guest)
            with self.assertRaises(ValueError):
                proxy.execute("memory", {"version": 1, "action": "read", "arguments": {}})
            self.assertEqual(adapter.calls, 1)
            with self.assertRaises(ValueError):
                proxy.execute("memory", {"version": 1, "action": "read", "arguments": {}})
            self.assertEqual(adapter.calls, 1)

    def test_bound_guest_boot_and_finish_state_are_required(self):
        with self.guest() as guest:
            proxy, _, _ = self.session(guest)
            guest.boot = "3015fe9a-cedb-4191-aecb-776a5a9c6a69"
            with self.assertRaises(ValueError):
                GuestSession(guest, proxy.backend, lambda row: None)
            guest.boot = BOOT
            with self.assertRaises(ValueError):
                proxy.finish("completed; arbitrary-shell")
            self.finish(proxy, guest, "unknown")

    def test_cognition_reply_is_withheld_after_durable_outcome_and_lookup_never_resends(self):
        from experiments.task_lifecycle.task_cognition import CognitionAdapter, CognitionBackend, draft_grant
        with tempfile.TemporaryDirectory(prefix="reef-task-relay-cognition-") as scratch, self.guest() as guest:
            context = Context("B", "relay-test", BOOT)
            args = {"task_id": "a1" * 16, "fixture_sha256": "b2" * 32,
                    "source_sha256": "c3" * 32, "rule_sha256": "d4" * 32,
                    "projection": {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}}
            grant = draft_grant(context.scope, **args, grant_id="e5" * 16,
                                not_before=100, expires_at=200, retain_until=300)
            grant.update(authorized=True, approval_ref="local-substituted-relay-test")
            folder = CognitionBackend.provision(Path(scratch), grant)
            submissions = []
            def sender(body, grant, record):
                submissions.append(body)
                return {"id": "substituted-response", "model": "deepseek-flash",
                        "choices": [{"finish_reason": "stop", "message": {
                            "role": "assistant", "content": '{"operation":"compare"}'}}],
                        "usage": {"prompt_tokens": 80, "completion_tokens": 7, "total_tokens": 87}}
            backend = CognitionBackend(folder, sender=sender, authorize=lambda *args: True, now=lambda: 150)
            session = Session(context, [CognitionAdapter(context, backend)], authorize=lambda *args: True)
            events = []
            proxy = GuestSession(guest, session, events.append, lose_cognition_reply=True)
            lost = proxy.execute("cognition", {"version": 1, "action": "submit",
                                               "operation_id": "f6" * 16, "arguments": args})
            self.assertEqual(lost["status"], "unknown")
            self.assertEqual(lost["reason"], "guest_cognition_reply_withheld")
            recovered = proxy.lookup(lost["operation"])
            self.assertEqual(recovered["status"], "known")
            self.assertEqual(recovered["result"]["candidate"], '{"operation":"compare"}')
            self.assertEqual(len(submissions), 1)
            kinds = [row["event"] for row in events]
            self.assertLess(kinds.index("backend-response"), kinds.index("guest-reply-withheld"))
            self.assertLess(kinds.index("guest-reply-withheld"), kinds.index("guest-response"))
            self.finish(proxy, guest, "recoverable")


if __name__ == "__main__":
    unittest.main()
