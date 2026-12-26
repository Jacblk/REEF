"""Native identity-worker controls are distinct from portable response checks."""

from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_endpoint import IdentityMemoryAdapter, IdentityWorker, ScopedMessageEndpoint, worker_outcome
from experiments.task_lifecycle.task_memory import TaskLedger, digest
from experiments.task_lifecycle.task_messaging import MessageStore


SOURCE = Path(__file__).resolve().parents[3]
SCOPE = "a" * 32 + ":11111111-1111-4111-8111-111111111111"
BOOT = "22222222-2222-4222-8222-222222222222"
TASK = "b" * 32
FIXTURE = {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}


class WorkerObservationTests(unittest.TestCase):
    def test_crash_timeout_and_identity_mismatch_are_not_explicit_permission_denials(self):
        denial = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
        good = {"requested_uid": 1001, "requested_gid": 1001, "returncode": 0,
                "observed_identity": {"uid": 1001, "gid": 1001, "groups": [], "pid": 100}, "reply": denial}
        self.assertEqual(worker_outcome(good).status, "rejected")
        for changed in ({"returncode": 1}, {"timed_out": True},
                        {"observed_identity": {"uid": 0, "gid": 0, "groups": [], "pid": 100}},
                        {"observed_identity": {"uid": 1001, "gid": 1001, "groups": [1001], "pid": 100}}):
            with self.subTest(changed=changed):
                self.assertEqual(worker_outcome({**good, **changed}).status, "unknown")


@unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                     "Requires Linux root and actual unprivileged UID/GID workers")
class NativeEndpointTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="reef-task-endpoint-")))
        self.root.chmod(0o711)
        self.source = self.root / "source"
        for package in ("reef", "experiments"):
            shutil.copytree(SOURCE / package, self.source / package,
                            ignore=shutil.ignore_patterns("__pycache__"))
        for path in (self.source, *self.source.rglob("*")):
            path.chmod(0o755 if path.is_dir() else 0o444)
        self.uids = {"A": 64001, "B": 64002, "Core": 64003}
        self.binding = {"task_id": TASK, "scope": SCOPE, "principal": "B",
            "source_sha256": "c" * 64, "fixture_sha256": digest(FIXTURE), "fixture": FIXTURE,
            "rule_ref": {"generation": 7, "head_sha256": "d" * 64,
                         "rule_version": "bounded-rest-deferral-v2", "rule_sha256": "e" * 64},
            "request_ref": {"principal": "A", "scope": SCOPE, "capability": "messaging",
                            "version": 1, "operation_id": "f" * 32},
            "owner_uid": self.uids["B"], "owner_gid": self.uids["B"]}
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        os.chown(self.private, self.uids["B"], self.uids["B"])
        self.database = self.private / "task.sqlite"
        TaskLedger.create(self.database, self.binding)

    def worker(self, principal):
        return IdentityWorker(self.uids[principal], self.uids[principal], source_root=self.source)

    def test_b_memory_is_read_by_b_worker_and_a_core_denials_have_normal_exits(self):
        context = Context("B", SCOPE, BOOT)
        for principal in ("B", "A", "Core"):
            with self.subTest(principal=principal):
                worker = self.worker(principal)
                adapter = IdentityMemoryAdapter(context, worker, self.database, self.binding)
                session = Session(context, [adapter], authorize=lambda *args: True)
                response = session.execute("memory", {"version": 1, "action": "discover", "arguments": {}})
                observation = worker.observations[-1]
                self.assertNotIn("binding", observation["request"])
                self.assertNotIn("fixture", observation["request"]["anchor"])
                self.assertEqual(observation["request"]["anchor"]["binding_sha256"], digest(self.binding))
                self.assertEqual(observation["returncode"], 0)
                self.assertEqual(observation["observed_identity"]["uid"], self.uids[principal])
                self.assertEqual(observation["observed_identity"]["gid"], self.uids[principal])
                self.assertEqual(observation["observed_identity"]["groups"], [])
                if principal == "B":
                    self.assertEqual(response["status"], "known")
                    self.assertEqual(response["result"]["task_id"], TASK)
                else:
                    self.assertEqual(response, {"status": "rejected", "reason": "not_authorized",
                                                "operation": None, "result": None})

    def test_actual_a_worker_request_and_ack_use_kernel_authenticated_message_routes(self):
        now = time.time_ns()
        store = MessageStore.provision(self.root / "messages.sqlite", scope=SCOPE, task_id=TASK,
            identities={key: self.uids[key] for key in ("A", "B")}, fixture_sha256=digest(FIXTURE),
            expires_at_ns=now + 60_000_000_000, retention_until_ns=now + 120_000_000_000)
        contexts = {principal: Context(principal, SCOPE, BOOT) for principal in ("A", "B")}
        socket_path = self.root / "messages.sock"
        with ScopedMessageEndpoint(socket_path, store, contexts, authorize=lambda *args: True) as endpoint:
            a = self.worker("A")
            requested = a.a_worker(socket_path, contexts["A"], TASK, digest(FIXTURE), "request")
            self.assertEqual(requested["status"], "known")
            b = self.worker("B")
            inbox = b.messaging(socket_path, contexts["B"], {"method": "execute", "command": {
                "version": 1, "action": "inbox", "arguments": {"kind": "request"}}})
            self.assertEqual(inbox["result"]["items"][0]["sender"], "A")
            result = {"operation": "sum", "value": 46}
            delivered = b.messaging(socket_path, contexts["B"], {"method": "execute", "command": {
                "version": 1, "action": "send_result", "operation_id": "9" * 32,
                "arguments": {"task_id": TASK, "fixture_sha256": digest(FIXTURE),
                              "result": result, "result_digest": digest(result)}}})
            self.assertEqual(delivered["status"], "known")
            acknowledged = a.a_worker(socket_path, contexts["A"], TASK, digest(FIXTURE), "acknowledge")
            self.assertEqual(acknowledged["status"], "known")
            self.assertEqual(acknowledged["result"]["receipt"]["payload"]["result_operation"], "9" * 32)
            core = self.worker("Core")
            denied = core.messaging(socket_path, contexts["B"], {"method": "execute", "command": {
                "version": 1, "action": "inbox", "arguments": {"kind": "request"}}})
            self.assertEqual(denied["status"], "rejected")
            self.assertEqual(denied["reason"], "identity_denied")
            self.assertEqual(core.observations[-1]["returncode"], 0)
            self.assertEqual(core.observations[-1]["observed_identity"]["groups"], [])
            foreign = b.messaging(socket_path, contexts["B"], {
                "method": "lookup", "operation": requested["operation"]})
            self.assertEqual(foreign["reason"], "invalid_operation_reference")
            self.assertEqual({record["peer"]["uid"] for record in endpoint.observations},
                             {self.uids["A"], self.uids["B"], self.uids["Core"]})
        self.assertFalse(socket_path.exists())

    def test_stale_socket_recovery_requires_no_active_listener(self):
        now = time.time_ns()
        store = MessageStore.provision(self.root / "messages.sqlite", scope=SCOPE, task_id=TASK,
            identities={key: self.uids[key] for key in ("A", "B")}, fixture_sha256=digest(FIXTURE),
            expires_at_ns=now + 60_000_000_000, retention_until_ns=now + 120_000_000_000)
        contexts = {principal: Context(principal, SCOPE, BOOT) for principal in ("A", "B")}
        socket_path = self.root / "messages.sock"
        original = ScopedMessageEndpoint(socket_path, store, contexts, authorize=lambda *args: True)
        original.__enter__()
        with self.assertRaisesRegex(ValueError, "still active"):
            ScopedMessageEndpoint(socket_path, store, contexts, authorize=lambda *args: True,
                                  recover_stale=True).__enter__()
        original.listener.close()
        # An in-flight accept can retain the listener after another thread
        # closes its descriptor. Leave the original socket path for recovery.
        original.thread.join()
        self.assertEqual(socket_path.lstat().st_ino, original.socket_inode)
        recovered = ScopedMessageEndpoint(socket_path, store, contexts, authorize=lambda *args: True,
                                          recover_stale=True)
        recovered.__enter__()
        recovered.__exit__()
        self.assertFalse(socket_path.exists())

    def test_crashed_and_timed_out_native_workers_remain_unknown(self):
        for label, program, timeout in (("crash", "raise SystemExit(7)\n", 8),
                                        ("timeout", "import time\ntime.sleep(2)\n", 0.1)):
            with self.subTest(label=label):
                source = self.root / label
                script = source / "experiments" / "task_lifecycle" / "task_endpoint.py"
                script.parent.mkdir(parents=True)
                for directory in (source, source / "experiments", script.parent):
                    directory.chmod(0o755)
                script.write_text(program, encoding="utf-8")
                script.chmod(0o444)
                worker = IdentityWorker(self.uids["A"], self.uids["A"], source_root=source, timeout=timeout)
                observation = worker.run({"mode": "negative-control"})
                self.assertEqual(worker_outcome(observation).status, "unknown")
                if label == "crash":
                    self.assertEqual(observation["returncode"], 7)
                else:
                    self.assertTrue(observation["timed_out"])


if __name__ == "__main__":
    unittest.main()
