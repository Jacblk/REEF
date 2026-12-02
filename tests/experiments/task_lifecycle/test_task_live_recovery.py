"""Native recovery adapter controls with substituted Habitat boundaries."""

from contextlib import closing
import gc
import hashlib
import json
from multiprocessing.connection import Listener
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.capabilities.contracts import Outcome
from experiments.task_lifecycle.task_cognition import CognitionBackend
from experiments.task_lifecycle.task_evidence import Evidence
from experiments.task_lifecycle.task_live_recovery import LiveConnectorService, LiveSupervisor, build_manifest
from experiments.task_lifecycle.task_live_fault import FAULTS, LiveFaultDriver
from experiments.task_lifecycle.task_messaging import MessagingAdapter
from experiments.task_lifecycle.task_recovery import ConnectorClient, RecoveryUnknown, Supervisor, connect, connector_address, validate_manifest
from experiments.task_lifecycle.task_workflow import digest
from tests.experiments.task_lifecycle.test_task_recovery import provision


class FakeGuest:
    def __init__(self):
        self.boot = None
        self.unit = None
        self.unit_id = None
        self.pid = None
        self.alive = False
        self.release_calls = 0
        self.close_calls = 0

    def log(self, *args, **kwargs):
        pass

    def query(self, command):
        return {"query-uuid": {"UUID": self.instance}, "query-name": {"name": self.unit.removesuffix(".service")},
                "query-status": {"running": True}, "query-kvm": {"enabled": True, "present": True},
                "query-block": []}[command]

    def start(self, grant, visit):
        self.instance = str(uuid4())
        self.boot = str(uuid4())
        self.unit_id = uuid4().hex
        self.pid = 4242
        self.alive = True

    def release(self):
        self.release_calls += 1
        self.alive = False

    def close(self):
        self.close_calls += 1


class FakeGuestSession:
    def __init__(self, guest, remote, trace):
        self.guest = guest

    def run_controller(self, source_sha256):
        return {"state": "recoverable", "next_opportunity": uuid4().hex, "reason": None}


class FakeEndpoint:
    def __init__(self, path, store, contexts, **kwargs):
        self.path = path
        self.store = store
        self.contexts = contexts
        self.authorize = kwargs["authorize"]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def bind_context(self, context):
        pass


class FakeAEndpoint:
    def __init__(self, manifest):
        self.manifest = manifest
        self.acknowledgements = 0

    def execute(self, context, action, arguments, operation_id):
        if action == "inbox":
            result = {"operation": "compare", "value": -1}
            payload = {"task_id": self.manifest["task_id"],
                       "fixture_sha256": self.manifest["fixture_sha256"],
                       "result": result, "result_digest": digest(result)}
            return Outcome("known", {"items": [{"kind": "result", "sender": "B", "recipient": "A",
                "scope": context.scope, "task_id": self.manifest["task_id"],
                "operation_id": self.manifest["operations"]["result"],
                "payload": payload, "payload_sha256": digest(payload)}]})
        assert action == "send_acknowledgement"
        self.acknowledgements += 1
        return Outcome("known", {"receipt": {"operation_id": operation_id}})


class LiveRecoveryAdapterTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-live-recovery-controls-")
        self.addCleanup(self.scratch.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(self.scratch.name) / "run"
        self.root.mkdir()
        provision(self.root)

    def test_integrated_fault_order_matches_guest_controller_boundaries(self):
        self.assertEqual(FAULTS, (
            "before-dispatch:cognition", "after-dispatch:cognition", "after-outcome:1", "after-claim:2",
            "after-dispatch:result", "after-outcome:2", "after-release-record:2", "after-dispatch:ack",
            "after-dispatch:completion", "after-summary-record"))

    def test_negative_control_file_binds_one_start_to_the_current_run(self):
        from experiments.task_lifecycle.task_live_recovery import read_negative_control

        manifest = json.loads((self.root / "run.json").read_bytes())
        path = self.root / "negative-control.json"
        self.assertIsNone(read_negative_control(self.root))
        control = {"format": "reef-native-negative-control-v1", "run_id": manifest["run_id"],
                   "manifest_sha256": hashlib.sha256((self.root / "run.json").read_bytes()).hexdigest(),
                   "scenario": "F2U", "max_guest_starts": 1,
                   "authorization_ref": "native-negative-validation-2026-11-28"}
        path.write_text(json.dumps(control), encoding="ascii")
        real_lstat = Path.lstat
        native_info = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_nlink=1)

        def metadata(item):
            return native_info if item == path else real_lstat(item)

        with patch.object(Path, "lstat", metadata):
            self.assertEqual(read_negative_control(self.root), control)
            for changed in ({"run_id": uuid4().hex}, {"manifest_sha256": "0" * 64},
                            {"scenario": "unreviewed"}, {"max_guest_starts": 2},
                            {"max_guest_starts": True}, {"authorization_ref": "historical"}, {"extra": 1}):
                with self.subTest(changed=changed):
                    path.write_text(json.dumps({**control, **changed}), encoding="ascii")
                    with self.assertRaisesRegex(ValueError, "Negative control binding differs"):
                        read_negative_control(self.root)
            path.write_text(json.dumps(control), encoding="ascii")
            for field, value in (("st_mode", stat.S_IFREG | 0o644), ("st_uid", 1000), ("st_nlink", 2)):
                original = getattr(native_info, field)
                setattr(native_info, field, value)
                with self.subTest(field=field):
                    with self.assertRaisesRegex(ValueError, "Negative control file must be private"):
                        read_negative_control(self.root)
                setattr(native_info, field, original)

    def test_provider_send_fault_preserves_original_unknown_without_retry(self):
        from experiments.task_lifecycle.task_cognition import SUBMIT_FIELDS
        from experiments.task_lifecycle.task_live_recovery import RecoverySender
        from experiments.task_lifecycle.task_recovery import SubstitutedSender

        manifest = json.loads((self.root / "run.json").read_text())
        folder = self.root / "grants" / manifest["provider_grant"]["grant_id"]
        operation = manifest["operations"]["cognition"]
        context = Context("B", manifest["scope"], str(uuid4()))

        class InterruptedSend(BaseException):
            pass

        def interrupt(point, **values):
            self.assertEqual(point, "after-provider-send:cognition")
            self.assertEqual(values, {"operation": operation, "visit": 1})
            self.assertTrue((folder / "send-return.json").is_file())
            self.assertFalse((folder / "outcome.json").exists())
            raise InterruptedSend()

        backend = CognitionBackend(folder, sender=RecoverySender(
            SubstitutedSender(self.root, manifest), folder, interrupt), authorize=lambda *args: True)
        arguments = {key: manifest["provider_grant"][key] for key in SUBMIT_FIELDS}
        with self.assertRaises(InterruptedSend):
            backend.submit(context, arguments, operation)
        for outcome in (backend.lookup(context, operation), backend.submit(context, arguments, operation)):
            self.assertEqual(outcome.status, "unknown")
            self.assertEqual(outcome.reason, "reserved_without_verified_outcome")
        self.assertEqual(len((self.root / "provider-calls.jsonl").read_bytes().splitlines()), 1)

    def test_containment_observation_preserves_unreleased_guest_evidence(self):
        from experiments.task_lifecycle.task_recovery import canonical, process_start

        process = subprocess.Popen([sys.executable, "-I", "-B", "-c", "import time; time.sleep(30)"])
        self.addCleanup(lambda: process.poll() is None and (process.kill(), process.wait(timeout=5)))
        original = {"visit": 1, "pid": process.pid, "process_start": process_start(process.pid),
                    "guest_boot": str(uuid4()), "unit": "original.service", "invocation": uuid4().hex}
        manifest = json.loads((self.root / "run.json").read_text())
        service = LiveConnectorService.__new__(LiveConnectorService)
        service.root, service.manifest = self.root, manifest
        service.original_handles = {1: original}
        service.execution, service.observation_closed = {}, False
        service.watch = SimpleNamespace(__exit__=lambda *args: service.execution.update(verdict="pass"))
        service.responses = {}
        client = ConnectorClient(self.root)
        service.key = client.key
        address, family = connector_address(self.root, manifest)
        service.listener = Listener(address, family=family)
        self.addCleanup(service.listener.close)
        with closing(connect(self.root / "connector.sqlite")) as database:
            database.execute("INSERT INTO guests(visit,launch_operation,guest_boot,unit,invocation,pid,process_start,state,started_ns) "
                             "VALUES(?,?,?,?,?,?,?,'running',?)", (1, manifest["operations"]["bootstrap"],
                             original["guest_boot"], original["unit"], original["invocation"], process.pid,
                             "identity-mismatch", time.time_ns()))
            before = dict(database.execute("SELECT * FROM guests WHERE visit=1").fetchone())
        accept = service.listener.accept

        def request(method):
            accepted = False

            def accept_once():
                nonlocal accepted
                if accepted:
                    raise OSError("request finished")
                accepted = True
                return accept()

            def serve():
                try:
                    service.serve()
                except OSError:
                    pass

            service.listener.accept = accept_once
            worker = threading.Thread(target=serve)
            worker.start()
            try:
                return client.call(method, {})
            finally:
                worker.join(3)
                self.assertFalse(worker.is_alive())

        with self.assertRaisesRegex(RecoveryUnknown, "Original guest process is still present"):
            request("execution-report-contained")
        process.kill()
        process.wait(timeout=5)
        report = request("execution-report-contained")
        self.assertEqual(report["containment"]["reason"], "negative-control-containment")
        self.assertEqual(report["containment"]["guests"], [{**original, "process_absent": True}])
        self.assertEqual(request("execution-report-contained"), report)
        with self.assertRaisesRegex(RecoveryUnknown, "Guest execution is not fully released"):
            request("execution-report")
        with closing(connect(self.root / "connector.sqlite")) as database:
            self.assertEqual(canonical(dict(database.execute("SELECT * FROM guests WHERE visit=1").fetchone())),
                             canonical(before))

    def test_documented_direct_script_entry_reaches_run_loading(self):
        script = Path(__file__).resolve().parents[3] / "experiments/task_lifecycle/task_recovery.py"
        live_run = Path(self.scratch.name) / "live-run"
        live_run.mkdir()
        (live_run / "run.json").write_text('{"format":"reef-integrated-task-run-v1"}\n')
        for mode in ("connector", "supervise"):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, "-I", "-B", str(script), mode,
                                         "--run-dir", str(live_run)], capture_output=True, text=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("validate_manifest", result.stderr)
                self.assertNotIn("ImportError", result.stderr)

    def test_failed_native_handshake_retains_the_started_process_identity(self):
        guest = FakeGuest()
        guest.start = lambda grant, visit: (_ for _ in ()).throw(RuntimeError("handshake lost"))
        guest.pid = 4242
        manifest = json.loads((self.root / "run.json").read_text())
        service = LiveConnectorService.__new__(LiveConnectorService)
        service.root = self.root
        service.runtime = self.root
        service.manifest = manifest
        service.shells = {}
        service.original_handles = {}
        service.observation_closed = False
        service.negative_control = None
        service.guest_threads = {}
        service.habitat = lambda *args: guest
        service.grant_root = self.root
        service.watch = None
        service.accounts = {"B": SimpleNamespace(pw_uid=981, pw_gid=981)}
        service.one = SimpleNamespace(base=SimpleNamespace(Events=lambda folder: None))
        proof = Path(self.scratch.name) / "proof"
        proof.mkdir()
        real_path = Path

        def proof_path(value):
            prefix = "/var/lib/reef-recovery-proof-" + manifest["run_id"]
            if str(value).startswith(prefix):
                return proof / str(value)[len(prefix):].lstrip("/")
            return real_path(value)

        launch = {"visit": 1, "launch_operation": manifest["operations"]["bootstrap"],
                  "guest_boot": str(uuid4()), "unit": "original-b.service", "invocation": uuid4().hex}
        with patch("experiments.task_lifecycle.task_live_recovery.Path", proof_path), \
                patch("experiments.task_lifecycle.task_live_recovery.BootstrapGrant", lambda *args: object()), \
                patch("experiments.task_lifecycle.task_live_recovery.process_start", lambda pid: "4242"):
            with self.assertRaisesRegex(RuntimeError, "handshake lost"):
                service._start(launch)
        with closing(connect(self.root / "connector.sqlite")) as database:
            row = database.execute("SELECT * FROM guests WHERE visit=1").fetchone()
            self.assertEqual(row["pid"], 4242)
            self.assertEqual(row["process_start"], "4242")
            self.assertEqual(row["guest_boot"], launch["guest_boot"])
            self.assertEqual(row["invocation"], launch["invocation"])
            self.assertEqual(row["state"], "unknown")
            self.assertEqual(database.execute("SELECT COUNT(*) FROM guests").fetchone()[0], 1)

    def test_surviving_connector_releases_the_guest_it_started(self):
        self.native_connector_lifecycle()

    def test_negative_connector_refuses_a_second_launch_before_recording_or_starting_it(self):
        self.native_connector_lifecycle({"max_guest_starts": 1})

    def native_connector_lifecycle(self, negative_control=None):
        guest = FakeGuest()
        manifest = json.loads((self.root / "run.json").read_text())
        service = LiveConnectorService.__new__(LiveConnectorService)
        service.root = self.root
        service.runtime = self.root
        service.manifest = manifest
        service.client = ConnectorClient(self.root)
        service.address, service.family = connector_address(self.root, manifest)
        service.key = service.client.key
        service.condition = threading.Condition()
        service.responses = {}
        service.guest_threads = {}
        service.shells = {}
        service.original_handles = {}
        service.negative_control = negative_control
        service.started_ns = time.time_ns()
        service.listener = Listener(service.address, family=service.family)
        service.habitat = lambda *args: guest
        service.execution = {"verdict": "incomplete"}
        service.observation_closed = False
        service.watch = SimpleNamespace(checkpoint=lambda label: None,
            __exit__=lambda *args: service.execution.update(verdict="pass"))
        service.grant_root = self.root
        service.accounts = {"B": SimpleNamespace(pw_uid=981, pw_gid=981), "core": SimpleNamespace(pw_uid=994)}
        properties = [
            {"Result": "success", "SubState": "exited", "MainPID": "0", "ExecMainStatus": "0",
             "InvocationID": guest.unit_id},
            {"LoadState": "not-found"},
        ]

        def management_read(account, unit):
            current = properties.pop(0)
            if current.get("InvocationID") is None:
                current["InvocationID"] = guest.unit_id
            return {"properties": current, "cgroup_present": False}

        service.one = SimpleNamespace(
            management_read=management_read,
            idle=SimpleNamespace(h32=SimpleNamespace(require_absent=lambda unit: None)),
            base=SimpleNamespace(Events=lambda folder: None),
        )
        proof = Path(self.scratch.name) / "proof"
        proof.mkdir()
        real_path = Path

        def proof_path(value):
            prefix = "/var/lib/reef-recovery-proof-" + manifest["run_id"]
            if str(value).startswith(prefix):
                return proof / str(value)[len(prefix):].lstrip("/")
            return real_path(value)

        def serve():
            try:
                service.serve()
            except OSError:
                pass

        accept = service.listener.accept

        def request(method, params):
            accepted = False

            def accept_once():
                nonlocal accepted
                if accepted:
                    raise OSError("test request complete")
                accepted = True
                return accept()

            service.listener.accept = accept_once
            server = threading.Thread(target=serve)
            server.start()
            try:
                return client.call(method, params)
            finally:
                server.join(3)
                self.assertFalse(server.is_alive())

        client = ConnectorClient(self.root)
        self.addCleanup(service.listener.close)
        with patch("experiments.task_lifecycle.task_live_recovery.Path", proof_path), \
                patch("experiments.task_lifecycle.task_live_recovery.BootstrapGrant", lambda *args: object()), \
                patch("experiments.task_lifecycle.task_live_recovery.GuestSession", FakeGuestSession), \
                patch("experiments.task_lifecycle.task_live_recovery.process_start", lambda pid: "4242"), \
                patch("experiments.task_lifecycle.task_live_recovery.process_alive", lambda pid, start: guest.alive):
            launch = {"visit": 1, "launch_operation": manifest["operations"]["bootstrap"],
                      "guest_boot": str(uuid4()), "unit": "original-b.service", "invocation": uuid4().hex}
            started = request("start", launch)
            self.assertEqual(started["guest_boot"], guest.boot)
            deadline = time.monotonic() + 3
            while request("status", {"visit": 1})["state"] != "outcome" and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(request("status", {"visit": 1})["state"], "outcome")
            if negative_control is not None:
                replay = request("start", launch)
                self.assertEqual(replay["pid"], started["pid"])
                replacement = {**launch, "visit": 2, "launch_operation": uuid4().hex,
                               "guest_boot": str(uuid4()), "unit": "replacement-b.service", "invocation": uuid4().hex}
                with self.assertRaisesRegex(RecoveryUnknown, "Negative control permits only one original guest start"):
                    request("start", replacement)
                with closing(connect(self.root / "connector.sqlite")) as database:
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM guests").fetchone()[0], 1)
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM events WHERE kind='guest-started'").fetchone()[0], 1)
                    refused = json.loads(database.execute(
                        "SELECT data FROM events WHERE kind='negative-launch-refused'").fetchone()[0])
                    self.assertEqual(refused["request"], replacement)
                    self.assertEqual(refused["existing_guests"], 1)
            released = request("release", {"visit": 1, "guest_boot": guest.boot})
            self.assertEqual(released["state"], "released")
            self.assertEqual(released["release"]["guest_boot"], guest.boot)
            self.assertEqual((guest.release_calls, guest.close_calls), (1, 1))
            with closing(connect(self.root / "connector.sqlite")) as database:
                self.assertEqual(database.execute("SELECT state FROM guests WHERE visit=1").fetchone()[0],
                                 "released")
            report = request("execution-report", {})
            self.assertEqual(report["verdict"], "pass")
            self.assertEqual(request("execution-report", {}), report)

    def test_a_acknowledgement_uses_wal_and_replays_without_another_send(self):
        manifest = json.loads((self.root / "run.json").read_text())
        endpoint = FakeAEndpoint(manifest)
        context = Context("A", manifest["scope"], str(uuid4()))
        session = Session(context, [MessagingAdapter(context, endpoint)], authorize=lambda *args: True)
        supervisor = LiveSupervisor.__new__(LiveSupervisor)
        supervisor.root = self.root
        supervisor.manifest = manifest
        supervisor.hold = None
        supervisor.id = uuid4().hex
        with patch.object(LiveSupervisor, "_session", lambda self, *args: session):
            supervisor._a_acknowledge()
            supervisor._a_acknowledge()
        self.assertEqual(endpoint.acknowledgements, 1)
        with closing(connect(self.root / "supervisor.sqlite")) as database:
            row = database.execute(
                "SELECT response FROM dispatches WHERE correlation='A:acknowledge:send'").fetchone()
            self.assertIsNotNone(row[0])

    def test_fault_wait_accepts_the_current_supervisor_gate(self):
        driver = LiveFaultDriver.__new__(LiveFaultDriver)
        driver.root = Path(self.scratch.name)
        driver.current = {"pid": 123, "unit": "current.service"}
        hold = {"pid": 123, "process_start": "456", "point": "before-dispatch:cognition",
                "supervisor_id": "ab" * 16, "values": {}}
        (driver.root / "holds.jsonl").write_text(json.dumps(hold) + "\n")
        with patch("experiments.task_lifecycle.task_live_fault.properties",
                   lambda unit: {"MainPID": "123", "ActiveState": "active"}), \
                patch("experiments.task_lifecycle.task_live_fault.time.monotonic", side_effect=[0, 0, 61]):
            observed = driver.wait_hold("current.service", "before-dispatch:cognition")
        self.assertEqual(observed, (hold, {"pid": 123, "unit": "current.service",
                                          "MainPID": "123", "ActiveState": "active"}))

    def test_detached_root_service_uses_kernel_identity_not_empty_systemd_names(self):
        driver = LiveFaultDriver.__new__(LiveFaultDriver)
        driver.source = self.root
        driver.root = self.root
        driver.credential_file = self.root / "credential"
        driver.connector_unit = "reef-recovery-connector-test.service"
        observed = {"ActiveState": "active", "MainPID": "67023", "Transient": "yes", "User": "", "Group": "",
                    "NoNewPrivileges": "yes", "CapabilityBoundingSet": "cap_setuid cap_setgid cap_sys_admin"}
        proc = Path(self.scratch.name) / "proc"
        (proc / "67023").mkdir(parents=True)
        status = proc / "67023" / "status"
        status.write_text("Name:\tpython3\nUid:\t0\t0\t0\t0\nGid:\t0\t0\t0\t0\nNoNewPrivs:\t1\n")
        real_path = Path

        def native_path(value):
            return proc if str(value) == "/proc" else real_path(value)

        with patch("experiments.task_lifecycle.task_live_fault.command", lambda args: ""), \
                patch("experiments.task_lifecycle.task_live_fault.properties", lambda unit: observed), \
                patch("experiments.task_lifecycle.task_live_fault.process_start", lambda pid: "12345"), \
                patch("experiments.task_lifecycle.task_live_fault.Path", native_path):
            row = driver.start(driver.connector_unit)
        self.assertEqual(row["pid"], 67023)
        self.assertEqual(row["credentials"]["Uid"], "0 0 0 0")
        self.assertEqual(row["credentials"]["Gid"], "0 0 0 0")
        self.assertEqual(row["credentials"]["NoNewPrivs"], "1")

    def test_message_endpoint_preserves_operation_scoping_under_revocation(self):
        manifest = json.loads((self.root / "run.json").read_text())
        manifest["memory_binding"] = {**manifest["memory_binding"], "owner_uid": 981, "owner_gid": 981}
        grant = manifest["provider_grant"]
        native_grants = Path(self.scratch.name) / "native-grants"
        native_grants.mkdir(mode=0o700)
        CognitionBackend.provision(native_grants, grant)
        shutil.rmtree(self.root / "grants")
        accounts = {name: SimpleNamespace(pw_uid=uid, pw_gid=uid)
                    for name, uid in (("A", 982), ("B", 981), ("core", 994))}
        native = SimpleNamespace(ENTRY=self.root, B=self.root)

        def base_init(instance, root, hold=None):
            instance.root = Path(root)
            instance.manifest = manifest
            instance.hold = hold
            instance.revoked = set()

        def revoked_authority(instance, source=False):
            instance.revoked = {manifest["bootstrap"]["grant_id"]}
            return True

        with patch.object(Supervisor, "__init__", base_init), \
                patch("experiments.task_lifecycle.task_live_recovery._native_binding",
                      lambda value: (native, None, accounts, {})), \
                patch("experiments.task_lifecycle.task_live_recovery.ScopedMessageEndpoint", FakeEndpoint), \
                patch("experiments.task_lifecycle.task_live_recovery.ReadEntry", lambda *args: object()), \
                patch("experiments.task_lifecycle.task_live_recovery.GRANT_ROOT", native_grants), \
                patch("experiments.task_lifecycle.task_live_recovery.secure_root",
                      lambda path: Path(path).resolve(strict=True)), \
                patch.object(LiveSupervisor, "_authority", revoked_authority):
            supervisor = LiveSupervisor(self.root)
            allowed = supervisor.endpoint.authorize("A", "send_request",
                {"task_id": manifest["task_id"], "fixture_sha256": manifest["fixture_sha256"], "non_binding": True},
                manifest["operations"]["request"])
        self.assertFalse(allowed)

    def test_live_provider_send_rechecks_the_original_visit_deadline(self):
        manifest = json.loads((self.root / "run.json").read_text())
        manifest["entry_files"] = {}
        manifest["head_file_sha256"] = "00" * 32
        boot = str(uuid4())
        supervisor = LiveSupervisor.__new__(LiveSupervisor)
        supervisor.manifest = manifest
        supervisor.revoked = set()
        supervisor.one = SimpleNamespace(check_entry=lambda: manifest["entry_files"], B=self.root)
        supervisor._authority = lambda source=False: True
        supervisor._visit_rows = lambda: [{"visit": 1, "guest_boot": boot}]

        def expired(visit):
            raise RecoveryUnknown("original_visit_deadline_exceeded")

        supervisor._check_visit_deadline = expired
        context = Context("B", manifest["scope"], boot)
        with patch("experiments.task_lifecycle.task_live_recovery.file_sha",
                   lambda path: manifest["head_file_sha256"]):
            with self.assertRaisesRegex(RecoveryUnknown, "original_visit_deadline_exceeded"):
                supervisor._provider_authority(context, manifest["provider_grant"], "send")

    def test_live_audit_requires_original_a_request_wal(self):
        from verification.task_lifecycle.verify_live_recovery import original_a_dispatches

        manifest = json.loads((self.root / "run.json").read_text())

        def row(correlation, action, operation):
            return {"correlation": correlation, "principal": "A",
                    "request": json.dumps({"capability": "messaging", "command": {
                        "action": action, "operation_id": operation}}),
                    "response": json.dumps({"status": "known"})}

        request = row("A:request", "send_request", manifest["operations"]["request"])
        acknowledgement = row("A:acknowledge:send", "send_acknowledgement",
                              manifest["operations"]["acknowledgement"])
        with self.assertRaisesRegex(Exception, "Original request or acknowledgement dispatch is missing"):
            original_a_dispatches(manifest, [acknowledgement])
        original_a_dispatches(manifest, [request, acknowledgement])

    def test_native_worker_audit_reads_unified_a_messaging_operations(self):
        from verification.task_lifecycle.verify_live_recovery import native_workers

        root = Path(self.scratch.name) / "worker-proof"
        (root / "observations").mkdir(parents=True)
        run = {"identities": {"A": {"uid": 982, "gid": 982}, "B": {"uid": 981, "gid": 981},
                              "core": {"uid": 994, "gid": 979}},
               "operations": {"request": "aa" * 16, "acknowledgement": "bb" * 16}}

        def record(role, mode, reply=None, **request):
            identity = run["identities"][role]
            return {"role": role, "requested_uid": identity["uid"], "requested_gid": identity["gid"],
                    "observed_identity": {"uid": identity["uid"], "gid": identity["gid"], "groups": []},
                    "returncode": 0, "stderr": "", "request": {"mode": mode, **request},
                    "reply": reply or {"status": "known"}}

        records = []
        for action in ("send_request", "send_acknowledgement"):
            operation = run["operations"]["request" if action == "send_request" else "acknowledgement"]
            records.append(record("A", "messaging", request={"method": "execute", "command": {
                "version": 1, "action": action, "operation_id": operation, "arguments": {}}}))
        records.extend([record("B", "memory"), record("B", "messaging")])
        (root / "observations/workers.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in records))
        (root / "observations/message-transport.jsonl").write_text(
            json.dumps({"peer": {"uid": 982, "gid": 982}}) + "\n")
        (root / "observations/entry-workers.jsonl").write_text(json.dumps({
            "observed_identity": {"uid": 981, "gid": 981, "groups": []}, "returncode": 0, "stderr": ""}) + "\n")
        native_workers(root, run)

    def test_expired_live_manifest_is_read_only_within_retention(self):
        from experiments.legacy.g4_cognition.trial_windows import live_boot

        original = json.loads((self.root / "run.json").read_text())
        boot = live_boot() or str(uuid4())
        observed = {"reef_boot": boot, "hostname": "reef-core-01", "bios_uuid": str(uuid4()),
            "identities": {"A": {"name": "reef-g2c-a", "uid": 982, "gid": 982},
                           "B": {"name": "reef-g2c-b", "uid": 981, "gid": 981},
                           "core": {"name": "reef-g2c-core", "uid": 994, "gid": 979}, "kvm_gid": 992},
            "source_files": original["source_files"], "source_sha256": original["source_sha256"],
            "entry_files": {"persistent_store.py": "04" * 32}, "enrolled_inventory_sha256": "01" * 32,
            "head_file_sha256": "02" * 32,
            "rule_ref": original["rule_ref"],
            "head": {"generation": 7, "sha256": original["rule_ref"]["head_sha256"]},
            "images": {**{name: "03" * 32 for name in ("kernel_sha256", "stock_initramfs_sha256",
                                                        "qemu_sha256", "image_sha256")},
                       "controller_sha256": original["controller_sha256"]}}
        with patch("experiments.task_lifecycle.task_live_recovery.inspect_native", lambda: observed), \
                patch("experiments.task_lifecycle.task_recovery.outer_boot_matches", lambda value: True):
            manifest = build_manifest(uuid4().hex, uuid4().hex, uuid4().hex, uuid4().hex)
        expired_ns = time.time_ns() - 1
        manifest["expires_ns"] = expired_ns
        manifest["provider_grant"]["expires_at"] = expired_ns // 10**9
        manifest["provider_grant"]["pricing_expires_at"] = expired_ns // 10**9
        manifest["bootstrap"]["expires_ns"] = expired_ns
        with patch("experiments.task_lifecycle.task_recovery.outer_boot_matches", lambda value: True):
            with self.assertRaisesRegex(ValueError, "Fresh run authorization is absent or expired"):
                validate_manifest(manifest)
            self.assertEqual(validate_manifest(manifest, require_current=False), manifest)
        client = ConnectorClient(self.root, historical=True)
        with self.assertRaisesRegex(RecoveryUnknown, "historical_read_only"):
            client.call("start", {})
        with self.assertRaisesRegex(RecoveryUnknown, "historical_read_only"):
            client.call("release", {})

    def test_capture_resume_compares_existing_evidence_without_overwriting(self):
        manifest = json.loads((self.root / "run.json").read_text())
        driver = LiveFaultDriver.__new__(LiveFaultDriver)
        driver.root = self.root
        driver.proof = Path(self.scratch.name) / "proof"
        driver.evidence = Evidence(driver.proof)
        driver.manifest = manifest
        driver.grant = self.root / "grants" / manifest["provider_grant"]["grant_id"]
        for name in ("summary.json", "connector-ready.json", "holds.jsonl", "quiet-observation.json"):
            (self.root / name).write_text('{"observation":"original"}\n')
        (driver.proof / "quiet-observation.json").write_text('{"observation":"original"}\n')
        for name in ("workers.jsonl", "entry-workers.jsonl", "message-transport.jsonl"):
            (driver.proof / name).write_text("")
        bootstrap_root = Path(self.scratch.name) / "bootstrap-root"
        bootstrap_root.mkdir()
        bootstrap = bootstrap_root / ("bootstrap-" + manifest["bootstrap"]["grant_id"] + ".json")
        bootstrap.write_text("{}\n")
        real_path = Path

        def grant_path(value):
            return bootstrap_root if str(value) == "/var/lib/reef-task-grants" else real_path(value)

        with patch("experiments.task_lifecycle.task_live_fault.Path", grant_path):
            driver.capture_stores()
            (self.root / "quiet-observation.json").unlink()
            driver.capture_stores()
        self.assertEqual((driver.proof / "quiet-observation.json").read_text(),
                         '{"observation":"original"}\n')
        self.assertTrue((driver.proof / "supervisor.sqlite").is_file())
        self.assertTrue((driver.proof / "cognition/grant.json").is_file())

    def test_live_summary_counts_the_durable_native_send_intent(self):
        manifest = json.loads((self.root / "run.json").read_text())
        native_grants = Path(self.scratch.name) / "native-grants"
        native_grants.mkdir()
        grant = native_grants / manifest["provider_grant"]["grant_id"]
        grant.mkdir()
        (grant / "send-enter.json").write_text("{}\n")
        supervisor = LiveSupervisor.__new__(LiveSupervisor)
        supervisor.root = self.root
        supervisor.manifest = manifest
        supervisor.grant_root = native_grants
        supervisor.hold = None
        supervisor.id = uuid4().hex
        result = supervisor._summary("unknown", "test-boundary")
        self.assertEqual(result["provider_submissions"], 1)
        self.assertFalse((self.root / "provider-calls.jsonl").exists())

    def test_revoked_bootstrap_blocks_live_session_effects(self):
        manifest = json.loads((self.root / "run.json").read_text())
        manifest["memory_binding"] = {**manifest["memory_binding"], "owner_uid": 981, "owner_gid": 981}
        grant = manifest["provider_grant"]
        native_grants = Path(self.scratch.name) / "native-grants"
        native_grants.mkdir(mode=0o700)
        CognitionBackend.provision(native_grants, grant)
        shutil.rmtree(self.root / "grants")
        accounts = {name: SimpleNamespace(pw_uid=uid, pw_gid=uid)
                    for name, uid in (("A", 982), ("B", 981), ("core", 994))}
        native = SimpleNamespace(ENTRY=self.root, B=self.root)

        def base_init(instance, root, hold=None):
            instance.root = Path(root)
            instance.manifest = manifest
            instance.hold = hold
            instance.revoked = set()

        def revoked_authority(instance, source=False):
            instance.revoked = {manifest["bootstrap"]["grant_id"]}
            return True

        with patch.object(Supervisor, "__init__", base_init), \
                patch("experiments.task_lifecycle.task_live_recovery._native_binding",
                      lambda value: (native, None, accounts, {})), \
                patch("experiments.task_lifecycle.task_live_recovery.ScopedMessageEndpoint", FakeEndpoint), \
                patch("experiments.task_lifecycle.task_live_recovery.ReadEntry", lambda *args: object()), \
                patch("experiments.task_lifecycle.task_live_recovery.GRANT_ROOT", native_grants), \
                patch("experiments.task_lifecycle.task_live_recovery.secure_root",
                      lambda path: Path(path).resolve(strict=True)), \
                patch.object(LiveSupervisor, "_authority", revoked_authority):
            supervisor = LiveSupervisor(self.root)
            command = {"version": 1, "action": "submit", "operation_id": manifest["operations"]["cognition"],
                       "arguments": {key: grant[key] for key in
                                     ("task_id", "fixture_sha256", "source_sha256", "rule_sha256", "projection")}}
            reply = supervisor._session("B", str(uuid4())).execute("cognition", command)
        self.assertEqual(reply["status"], "rejected")
        self.assertEqual(reply["reason"], "not_authorized")
        self.assertFalse((native_grants / grant["grant_id"] / "reservation.json").exists())

    def test_live_session_lookup_uses_the_provisioned_native_grant(self):
        manifest = json.loads((self.root / "run.json").read_text())
        manifest["memory_binding"] = {**manifest["memory_binding"], "owner_uid": 981, "owner_gid": 981}
        grant = manifest["provider_grant"]
        native_grants = Path(self.scratch.name) / "native-grants"
        native_grants.mkdir(mode=0o700)
        CognitionBackend.provision(native_grants, grant)
        shutil.rmtree(self.root / "grants")
        accounts = {name: SimpleNamespace(pw_uid=uid, pw_gid=uid)
                    for name, uid in (("A", 982), ("B", 981), ("core", 994))}
        native = SimpleNamespace(ENTRY=self.root, B=self.root)

        def base_init(instance, root, hold=None):
            instance.root = Path(root)
            instance.manifest = manifest
            instance.hold = hold
            instance.revoked = set()

        reference = {"principal": "B", "scope": manifest["scope"], "capability": "cognition",
                     "version": 1, "operation_id": manifest["operations"]["cognition"]}
        with patch.object(Supervisor, "__init__", base_init), \
                patch("experiments.task_lifecycle.task_live_recovery._native_binding",
                      lambda value: (native, None, accounts, {})), \
                patch("experiments.task_lifecycle.task_live_recovery.ScopedMessageEndpoint", FakeEndpoint), \
                patch("experiments.task_lifecycle.task_live_recovery.ReadEntry", lambda *args: object()), \
                patch("experiments.task_lifecycle.task_live_recovery.GRANT_ROOT", native_grants), \
                patch("experiments.task_lifecycle.task_live_recovery.secure_root",
                      lambda path: Path(path).resolve(strict=True)), \
                patch.object(LiveSupervisor, "_authority", lambda self, source=False: True):
            supervisor = LiveSupervisor(self.root)
            reply = supervisor._session("B", str(uuid4())).lookup(reference)
        self.assertEqual(reply["status"], "unknown")
        self.assertEqual(reply["reason"], "operation_not_found")
        self.assertEqual(sorted(path.name for path in (native_grants / grant["grant_id"]).iterdir()),
                         ["grant.json"])


if __name__ == "__main__":
    unittest.main()
