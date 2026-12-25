"""Real independent-process supervisor recovery controls."""

import copy
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_cognition import CognitionBackend, draft_grant
from experiments.task_lifecycle.task_evidence import Evidence, source_inventory
from experiments.task_lifecycle.task_live import LIMITS
from experiments.task_lifecycle.task_memory import TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter
from experiments.task_lifecycle.task_workflow import digest, operation_id
from tests.experiments.task_lifecycle.test_task_controller import SyntheticRuleEntry, operation_catalogue
from tests.experiments.task_lifecycle.test_task_workflow import ScopedRuleEntry
from tests.experiments.task_lifecycle.test_rules import fixture
from experiments.legacy.g4_cognition.trial_windows import WindowStore, live_boot


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "experiments/task_lifecycle/task_recovery.py"


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def inventory(root):
    result = {}
    for path in Path(root).rglob("*"):
        if path.is_file():
            info = path.stat()
            result[path.relative_to(root).as_posix()] = {"bytes": info.st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid}
    return result


def provision(directory, choice=None):
    from experiments.task_lifecycle.task_recovery import create_journal, observe_outer_boot

    root = Path(directory)
    run, task_id = uuid4().hex, uuid4().hex
    reef_boot = live_boot() or str(uuid4())
    scope = run + ":" + reef_boot
    sources = source_inventory()
    role = root / "enrolled"
    fixture.create_entry(role)
    api = ScopedRuleEntry(role)
    api.publish(fixture.request_fixture(api.open()))
    view = api.open()
    if choice is not None:
        api = SyntheticRuleEntry(root / ("controller-" + choice + ".json"), choice)
        view = api.open()
    rule_ref = (api.reference() if choice is not None else
                {"generation": 7, "head_sha256": view["head_sha256"],
                 "rule_version": view["rule"]["rule_version"], "rule_sha256": view["rule"]["rule_sha256"]})
    binding = {"principal": "B", "scope": scope, "task_id": task_id,
        "fixture": {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]},
        "source_sha256": digest(sources),
        "rule_ref": rule_ref,
        "request_ref": {"principal": "A", "scope": scope, "capability": "messaging",
                        "version": 1, "operation_id": operation_id(task_id, "request")},
        "controller": {"version": 1, "operations": operation_catalogue(task_id)}}
    binding["fixture_sha256"] = digest(binding["fixture"])
    private = root / "private"
    private.mkdir(mode=0o700)
    TaskLedger.create(private / "task.sqlite", binding)
    now = time.time_ns()
    expires = now + LIMITS["wall_seconds"] * 10**9
    retain = now + LIMITS["retention_seconds"] * 10**9
    MessageStore.provision(root / "messages.sqlite", scope=scope, task_id=task_id,
        identities={"A": 1001, "B": 1002}, fixture_sha256=binding["fixture_sha256"],
        source_sha256=binding["source_sha256"], expires_at_ns=expires,
        retention_until_ns=retain, max_message_bytes=LIMITS["message_bytes"])
    args = {"task_id": task_id, "fixture_sha256": binding["fixture_sha256"],
            "source_sha256": binding["source_sha256"],
            "rule_sha256": binding["rule_ref"]["rule_sha256"], "projection": binding["fixture"]}
    grant = draft_grant(scope, **args, grant_id=uuid4().hex, not_before=now // 10**9 - 1,
                        expires_at=now // 10**9 + LIMITS["wall_seconds"],
                        retain_until=now // 10**9 + LIMITS["retention_seconds"])
    grant.update(authorized=True, approval_ref="local-substituted-supervisor-recovery")
    grants = root / "grants"
    grants.mkdir(mode=0o700)
    CognitionBackend.provision(grants, grant)
    windows = root / "windows"
    windows.mkdir(mode=0o700)
    WindowStore.create(windows, run, reef_boot)
    bootstrap = {"grant_id": uuid4().hex, "not_before_ns": now,
                 "expires_ns": expires, "approval_ref": "local-substituted-bootstrap"}
    manifest = {"format": "reef-supervisor-run-v1", "run_id": run, "task_id": task_id,
        "reef_boot": reef_boot, "outer_boot_observation": observe_outer_boot(reef_boot),
        "scope": scope, "source_files": sources,
        "stores": {"memory": "private/task.sqlite", "messaging": "messages.sqlite",
                   "wakeup": "windows/windows.sqlite", "grants": "grants",
                   "supervisor": "supervisor.sqlite", "connector": "connector.sqlite"},
        "source_sha256": binding["source_sha256"],
        "controller_sha256": __import__("hashlib").sha256(
            (ROOT / "experiments/task_lifecycle/task_guest.sh").read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
        "fixture": binding["fixture"], "fixture_sha256": binding["fixture_sha256"],
        "rule_ref": binding["rule_ref"], "memory_binding": binding,
        "operations": {"bootstrap": bootstrap["grant_id"], **{
            label: operation_id(task_id, label) for label in (
                "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}},
        "bootstrap": bootstrap, "provider_grant": grant, "limits": dict(LIMITS),
        "identities": {"A": 1001, "B": 1002}, "provider_mode": "substituted",
        "candidate": '{"operation":"compare"}', "not_before_ns": now,
        "expires_ns": expires, "retain_until_ns": retain}
    (root / "run.json").write_bytes(encoded(manifest) + b"\n")
    (root / "rule.json").write_bytes(encoded(view) + b"\n")
    (root / "installed").mkdir()
    (root / "installed/persistent_store.py").write_text(
        "# Synthetic installed entry for preservation only; not a live installation.\n", encoding="ascii")
    (root / "failed").mkdir()
    (root / "failed/history.jsonl").write_bytes(encoded({
        "state": "unknown", "reason": "retained-previous-failed-fixture"}) + b"\n")
    (root / "connector-auth.json").write_bytes(encoded({
        "format": "reef-supervisor-connector-auth-v1", "run_id": run,
        "key": secrets.token_hex(32)}) + b"\n")
    (root / "authority.json").write_bytes(encoded({
        "format": "reef-supervisor-authority-v1", "run_id": run,
        "manifest_sha256": __import__("hashlib").sha256((root / "run.json").read_bytes()).hexdigest(),
        "authorized": True, "revoked": []}) + b"\n")
    create_journal(root, manifest)
    return manifest


class RecoveryProcessTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-recovery-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name) / "run"
        self.root.mkdir(mode=0o700)
        self.manifest = provision(self.root)
        self.enrolled_before = inventory(self.root / "enrolled")
        self.installed_before = inventory(self.root / "installed")
        self.failed_before = inventory(self.root / "failed")
        self.grant_before = inventory(self.root / "grants" / self.manifest["provider_grant"]["grant_id"])["grant.json"]
        self.connector = None
        self.supervisors = []
        self.process_log = self.root / "harness-processes.jsonl"

    def use_choice(self, choice):
        self.root = Path(self.scratch.name) / (choice + "-run")
        self.root.mkdir(mode=0o700)
        self.manifest = provision(self.root, choice)
        self.enrolled_before = inventory(self.root / "enrolled")
        self.installed_before = inventory(self.root / "installed")
        self.failed_before = inventory(self.root / "failed")
        self.grant_before = inventory(self.root / "grants" / self.manifest["provider_grant"]["grant_id"])["grant.json"]
        self.process_log = self.root / "harness-processes.jsonl"

    def record(self, value):
        value = {**value, "recorded_ns": time.time_ns()}
        with self.process_log.open("ab") as stream:
            stream.write(encoded(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())

    def wait_file(self, path, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if Path(path).exists():
                return True
            if self.connector is not None and self.connector.poll() is not None:
                self.fail("Connector exited: " + self.connector.stderr.read())
            time.sleep(.02)
        return False

    def start_connector(self, broken_shell=False):
        environment = os.environ.copy()
        if broken_shell:
            environment["REEF_INDEX_BUSYBOX"] = sys.executable
        self.connector = subprocess.Popen(
            [sys.executable, "-I", "-B", str(SCRIPT), "connector", "--run-dir", str(self.root)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=environment)
        self.assertTrue(self.wait_file(self.root / "connector-ready.json"), "Connector did not become ready")

    def start_supervisor(self, hold=None):
        argv = [sys.executable, "-I", "-B", str(SCRIPT), "supervise", "--run-dir", str(self.root)]
        if hold is not None:
            argv += ["--hold-after", hold]
        return self._launch_supervisor(argv)

    def _launch_supervisor(self, argv):
        process = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.supervisors.append(process)
        return process

    def wait_hold(self, process, point):
        deadline = time.monotonic() + 30
        observed = None
        while time.monotonic() < deadline:
            if (self.root / "holds.jsonl").exists():
                rows = [json.loads(line) for line in (self.root / "holds.jsonl").read_bytes().splitlines()]
                observed = next((row for row in rows if row["pid"] == process.pid and row["point"] == point), None)
                if observed is not None:
                    break
            if process.poll() is not None:
                stdout, stderr = process.communicate(timeout=10)
                self.fail("Supervisor exited before fault gate: stdout=" + stdout + " stderr=" + stderr)
            time.sleep(.02)
        self.assertIsNotNone(observed, "Fault gate was not reached: " + point)
        return observed

    def kill_at(self, process, point):
        observed = self.wait_hold(process, point)
        process.kill()
        stdout, stderr = process.communicate(timeout=10)
        self.assertNotEqual(process.returncode, 0, stderr)
        self.record({"kind": "supervisor", "pid": process.pid, "point": point,
                     "hold": observed, "externally_killed": True,
                     "returncode": process.returncode, "stdout": stdout, "stderr": stderr})
        return observed

    def finish_supervisor(self, process, expected=0):
        stdout, stderr = process.communicate(timeout=60)
        self.record({"kind": "supervisor", "pid": process.pid, "point": None,
                     "externally_killed": False, "returncode": process.returncode,
                     "stdout": stdout, "stderr": stderr})
        self.assertEqual(process.returncode, expected, stderr)
        return json.loads(stdout)

    def capture(self, destination, scenario, expected_state="completed"):
        evidence = Evidence(destination)
        evidence.freeze(self.manifest["source_files"])
        evidence.write("enrolled-before.json", self.enrolled_before)
        evidence.write("enrolled-after.json", inventory(self.root / "enrolled"))
        evidence.write("installed-before.json", self.installed_before)
        evidence.write("installed-after.json", inventory(self.root / "installed"))
        evidence.write("failed-before.json", self.failed_before)
        evidence.write("failed-after.json", inventory(self.root / "failed"))
        evidence.write("grant-before.json", self.grant_before)
        evidence.write("grant-after.json", inventory(
            self.root / "grants" / self.manifest["provider_grant"]["grant_id"])["grant.json"])
        for name in ("run.json", "rule.json", "authority.json", "supervisor.sqlite", "connector.sqlite",
                     "messages.sqlite", "summary.json", "holds.jsonl", "harness-processes.jsonl",
                     "provider-calls.jsonl"):
            path = self.root / name
            if path.exists():
                evidence.copy(path, name)
        evidence.copy(self.root / "private/task.sqlite", "memory/task.sqlite")
        evidence.copy(self.root / "windows/windows.sqlite", "wakeup.sqlite")
        provider_folder = self.root / "grants" / self.manifest["provider_grant"]["grant_id"]
        for path in provider_folder.iterdir():
            if path.is_file():
                evidence.copy(path, "cognition/" + path.name)
        bootstrap = self.root / "grants" / ("bootstrap-" + self.manifest["bootstrap"]["grant_id"] + ".json")
        if bootstrap.exists():
            evidence.copy(bootstrap, "cognition/" + bootstrap.name)
        evidence.seal({"format": "reef-supervisor-recovery-proof-v1", "mode": "local-process",
            "provider_mode": "substituted", "scenario": scenario, "expected_state": expected_state,
            "run_id": self.manifest["run_id"], "task_id": self.manifest["task_id"],
            "scope": self.manifest["scope"], "reef_boot": self.manifest["reef_boot"],
            "source_sha256": self.manifest["source_sha256"],
            "controller_sha256": self.manifest["controller_sha256"],
            "fixture": self.manifest["fixture"], "fixture_sha256": self.manifest["fixture_sha256"],
            "rule_sha256": self.manifest["rule_ref"]["rule_sha256"],
            "operations": self.manifest["operations"], "limits": self.manifest["limits"]})

    def tearDown(self):
        for process in self.supervisors:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)
        if self.connector is not None:
            if self.connector.poll() is None:
                connector_db = self.root / "connector.sqlite"
                if connector_db.exists():
                    with closing(sqlite3.connect(connector_db)) as database:
                        pids = [row[0] for row in database.execute(
                            "SELECT pid FROM guests WHERE pid IS NOT NULL AND state!='released'")]
                    for pid in pids:
                        try:
                            os.kill(pid, signal.SIGTERM)
                        except OSError:
                            pass
                self.connector.kill()
            self.connector.communicate(timeout=10)

    def test_deferred_terminal_replay_has_no_new_effects(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.use_choice("defer")
        self.start_connector()
        first = self.start_supervisor()
        self.assertEqual(self.finish_supervisor(first)["task_state"], "deferred")
        replay = self.start_supervisor()
        self.assertEqual(self.finish_supervisor(replay)["task_state"], "deferred")
        proof = Path(self.scratch.name) / "proof-defer"
        self.capture(proof, "DEFER", expected_state="deferred")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 0)
        self.assertEqual(audited["observations"]["guest_starts"], 1)
        self.assertEqual(audited["observations"]["task_records"], 1)

    def test_declined_terminal_replay_has_no_new_effects(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.use_choice("decline")
        self.start_connector()
        first = self.start_supervisor()
        self.assertEqual(self.finish_supervisor(first)["task_state"], "declined")
        replay = self.start_supervisor()
        self.assertEqual(self.finish_supervisor(replay)["task_state"], "declined")
        proof = Path(self.scratch.name) / "proof-decline"
        self.capture(proof, "DECLINE", expected_state="declined")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 0)
        self.assertEqual(audited["observations"]["guest_starts"], 1)
        self.assertEqual(audited["observations"]["task_records"], 1)

    def test_outer_boot_observation_is_current_and_mutation_is_not_accepted(self):
        from experiments.task_lifecycle.task_recovery import outer_boot_matches

        self.assertTrue(outer_boot_matches(self.manifest))
        changed = copy.deepcopy(self.manifest)
        changed["outer_boot_observation"] = {"kind": "unverified"}
        self.assertFalse(outer_boot_matches(changed))

    def test_fixture_provider_grant_uses_real_finite_validity(self):
        grant = self.manifest["provider_grant"]
        now = time.time()
        self.assertLessEqual(grant["not_before"], now)
        self.assertGreater(grant["expires_at"], now)
        self.assertLessEqual(grant["expires_at"] - grant["not_before"], LIMITS["wall_seconds"] + 2)
        self.assertGreaterEqual(grant["retain_until"], self.manifest["retain_until_ns"] / 10**9 - 1)

    def test_connector_replay_requires_exact_response_bytes(self):
        from experiments.task_lifecycle.task_recovery import ConnectorClient, RecoveryUnknown

        self.start_connector()
        correlation = "ab" * 16
        request = {"method": "execute", "capability": "memory", "command": {
            "version": 1, "action": "read", "arguments": {"task_id": self.manifest["task_id"]}}}
        response = {"status": "known", "reason": None, "operation": None, "result": {"value": 1}}
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?)", (
                correlation, 1, str(uuid4()), encoded(request).decode(), "answered",
                encoded(response).decode(), time.time_ns(), time.time_ns()))
            database.commit()
        client = ConnectorClient(self.root)
        changed = copy.deepcopy(response)
        changed["result"]["value"] = 1.0
        with self.assertRaisesRegex(RecoveryUnknown, "Conflicting response replay"):
            client.answer(correlation, changed)
        self.assertEqual(client.answer(correlation, response), {"correlation": correlation, "replayed": True})

    def test_launch_without_ready_counts_the_started_process_and_stays_unknown(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector(broken_shell=True)
        process = self.start_supervisor()
        result = self.finish_supervisor(process, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual((result["guest_starts"], result["provider_submissions"], result["original_claims"]), (1, 0, 0))
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            guest = database.execute("SELECT pid,process_start,state,release FROM guests").fetchone()
            self.assertIsNotNone(guest[0])
            self.assertIsNotNone(guest[1])
            self.assertEqual(guest[2], "unknown")
            self.assertIsNone(guest[3])
        proof = Path(self.scratch.name) / "proof-launch-unknown"
        self.capture(proof, "LAUNCH_UNKNOWN", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["guest_starts"], 1)
        self.assertEqual(audited["observations"]["provider_submissions"], 0)

    def test_orphan_summary_cannot_replace_the_supervisor_journal(self):
        self.start_connector()
        (self.root / "summary.json").write_bytes(encoded({
            "format": "reef-supervisor-recovery-summary-v1", "run_id": self.manifest["run_id"],
            "task_id": self.manifest["task_id"], "reef_boot": self.manifest["reef_boot"],
            "task_state": "completed", "reason": None, "guest_starts": 3,
            "provider_submissions": 1, "original_claims": 2,
            "supervisor_id": "ab" * 16, "created_ns": time.time_ns()}) + b"\n")
        process = self.start_supervisor()
        result = self.finish_supervisor(process, expected=2)
        self.assertEqual(result["reason"], "summary_journal_missing")
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM summary").fetchone()[0], 0)
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM guests").fetchone()[0], 0)
        self.assertFalse((self.root / "provider-calls.jsonl").exists())

    def test_f1_intent_without_dispatch_recovers_in_a_new_process(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("before-dispatch:cognition")
        self.wait_hold(original, "before-dispatch:cognition")
        competitor = self.start_supervisor()
        stdout, stderr = competitor.communicate(timeout=10)
        self.assertNotEqual(competitor.returncode, 0)
        self.assertIn("supervisor_already_active", stderr)
        held = self.kill_at(original, "before-dispatch:cognition")
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            self.assertEqual(database.execute(
                "SELECT COUNT(*) FROM dispatches WHERE json_extract(request,'$.capability')='cognition'").fetchone()[0], 0)
        with closing(sqlite3.connect(self.root / "private/task.sqlite")) as database:
            self.assertEqual(database.execute(
                "SELECT COUNT(*) FROM events WHERE json_extract(request,'$.event')='intent'").fetchone()[0], 1)
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement)
        self.assertNotEqual(original.pid, replacement.pid)
        self.assertEqual((result["run_id"], result["task_id"], result["task_state"]),
                         (self.manifest["run_id"], self.manifest["task_id"], "completed"))
        proof = Path(self.scratch.name) / "proof-f1"
        self.capture(proof, "F1")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 1)
        self.assertEqual(audited["observations"]["guest_starts"], 3)
        self.assertEqual(audited["observations"]["original_claims"], 2)

    def test_f2_durable_provider_outcome_recovers_without_a_second_send(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-dispatch:cognition")
        held = self.kill_at(original, "after-dispatch:cognition")
        grant = self.root / "grants" / self.manifest["provider_grant"]["grant_id"]
        self.assertTrue((grant / "outcome.json").is_file())
        self.assertEqual(len((self.root / "provider-calls.jsonl").read_bytes().splitlines()), 1)
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            pending = database.execute("SELECT state FROM requests WHERE json_extract(request,'$.capability')='cognition'").fetchone()
            self.assertEqual(pending[0], "pending")
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement)
        self.assertNotEqual(original.pid, replacement.pid)
        self.assertEqual(result["task_state"], "completed")
        self.assertEqual(len((self.root / "provider-calls.jsonl").read_bytes().splitlines()), 1)
        proof = Path(self.scratch.name) / "proof-f2"
        self.capture(proof, "F2")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 1)
        self.assertEqual(audited["observations"]["external_kills"], 1)

    def test_f3_claim_launch_outcome_and_release_are_reconciled(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        first = self.start_supervisor("after-claim:2")
        self.kill_at(first, "after-claim:2")
        with closing(sqlite3.connect(self.root / "windows/windows.sqlite")) as database:
            row = database.execute("SELECT state,operation FROM windows WHERE purpose='visit-2'").fetchone()
            self.assertEqual(row[0], "claimed")
            self.assertEqual(row[1], self.manifest["operations"]["visit-2"])
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM guests").fetchone()[0], 1)
        second = self.start_supervisor("after-outcome:2")
        self.kill_at(second, "after-outcome:2")
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            guest = database.execute("SELECT state,outcome,release FROM guests WHERE visit=2").fetchone()
            self.assertEqual(guest[0], "outcome")
            self.assertIsNotNone(guest[1])
            self.assertIsNone(guest[2])
        third = self.start_supervisor("after-release-record:2")
        self.kill_at(third, "after-release-record:2")
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            self.assertEqual(database.execute("SELECT state FROM visits WHERE visit=2").fetchone()[0], "released")
        with closing(sqlite3.connect(self.root / "windows/windows.sqlite")) as database:
            self.assertEqual(database.execute("SELECT state FROM windows WHERE purpose='visit-2'").fetchone()[0], "claimed")
        fourth = self.start_supervisor()
        result = self.finish_supervisor(fourth)
        self.assertEqual(len({first.pid, second.pid, third.pid, fourth.pid}), 4)
        self.assertEqual((result["task_state"], result["guest_starts"], result["original_claims"]),
                         ("completed", 3, 2))
        proof = Path(self.scratch.name) / "proof-f3"
        self.capture(proof, "F3")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["external_kills"], 3)
        self.assertEqual(audited["observations"]["guest_starts"], 3)
        self.assertEqual(audited["observations"]["original_claims"], 2)

    def test_f4_result_ack_and_completion_receipts_recover_without_repetition(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        first = self.start_supervisor("after-dispatch:result")
        self.kill_at(first, "after-dispatch:result")
        with closing(sqlite3.connect(self.root / "messages.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM messages WHERE kind='result'").fetchone()[0], 1)
        second = self.start_supervisor("after-dispatch:ack")
        self.kill_at(second, "after-dispatch:ack")
        with closing(sqlite3.connect(self.root / "messages.sqlite")) as database:
            self.assertEqual(database.execute(
                "SELECT COUNT(*) FROM messages WHERE kind='acknowledgement'").fetchone()[0], 1)
        third = self.start_supervisor("after-dispatch:completion")
        self.kill_at(third, "after-dispatch:completion")
        with closing(sqlite3.connect(self.root / "private/task.sqlite")) as database:
            self.assertEqual(database.execute(
                "SELECT COUNT(*) FROM events WHERE json_extract(request,'$.event')='completion'").fetchone()[0], 1)
        fourth = self.start_supervisor("after-summary-record")
        self.kill_at(fourth, "after-summary-record")
        self.assertFalse((self.root / "summary.json").exists())
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM summary").fetchone()[0], 1)
        fifth = self.start_supervisor()
        result = self.finish_supervisor(fifth)
        self.assertEqual(result["task_state"], "completed")
        (self.root / "summary.json").write_bytes(b'{"run_id":')
        replay = self.start_supervisor()
        replayed = self.finish_supervisor(replay)
        self.assertEqual(replayed["task_state"], "completed")
        self.assertEqual(json.loads((self.root / "summary.json").read_bytes())["task_state"], "completed")
        self.assertEqual(len({first.pid, second.pid, third.pid, fourth.pid, fifth.pid, replay.pid}), 6)
        proof = Path(self.scratch.name) / "proof-f4"
        self.capture(proof, "F4")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["external_kills"], 4)
        self.assertEqual(audited["observations"]["messages"], 3)
        self.assertEqual(audited["observations"]["guest_starts"], 3)

    def test_f2u_provider_send_without_outcome_stays_unknown_without_retry(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-provider-send:cognition")
        self.kill_at(original, "after-provider-send:cognition")
        grant = self.root / "grants" / self.manifest["provider_grant"]["grant_id"]
        self.assertTrue((grant / "reservation.json").is_file())
        self.assertFalse((grant / "outcome.json").exists())
        second = self.start_supervisor("after-original-unresolved")
        self.kill_at(second, "after-original-unresolved")
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual(result["reason"], "original_outcome_unresolved")
        self.assertEqual((result["guest_starts"], result["provider_submissions"], result["original_claims"]), (1, 1, 0))
        self.assertEqual(len((self.root / "provider-calls.jsonl").read_bytes().splitlines()), 1)
        replay = self.start_supervisor()
        self.assertEqual(self.finish_supervisor(replay, expected=2)["reason"], "original_outcome_unresolved")
        with closing(sqlite3.connect(self.root / "windows/windows.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM windows").fetchone()[0], 0)
        with closing(sqlite3.connect(self.root / "private/task.sqlite")) as database:
            events = database.execute("SELECT json_extract(request,'$.event'),json_extract(request,'$.data.slot') "
                                      "FROM events ORDER BY version").fetchall()
            self.assertEqual(events, [("decision", None), ("intent", "cognition")])
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM guests").fetchone()[0], 1)
        proof = Path(self.scratch.name) / "proof-f2u"
        self.capture(proof, "F2U", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 1)
        self.assertEqual(audited["observations"]["guest_starts"], 1)
        self.assertEqual(audited["observations"]["original_claims"], 0)

    def test_active_guest_identity_mismatch_stops_without_parallel_start(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-outcome:2")
        self.kill_at(original, "after-outcome:2")
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("UPDATE guests SET process_start='identity-mismatch' WHERE visit=2")
            database.commit()
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual((result["guest_starts"], result["original_claims"]), (2, 1))
        proof = Path(self.scratch.name) / "proof-guest-unknown"
        self.capture(proof, "GUEST_UNKNOWN", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["guest_starts"], 2)
        self.assertEqual(audited["observations"]["original_claims"], 1)

    def test_pending_cognition_with_unmatched_guest_stops_before_provider_dispatch(self):
        self.start_connector()
        original = self.start_supervisor("before-dispatch:cognition")
        self.kill_at(original, "before-dispatch:cognition")
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("UPDATE guests SET process_start='identity-mismatch' WHERE visit=1")
            database.commit()
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertNotEqual(original.pid, replacement.pid)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual((result["guest_starts"], result["provider_submissions"], result["original_claims"]),
                         (1, 0, 0))
        self.assertFalse((self.root / "provider-calls.jsonl").exists())
        grant = self.root / "grants" / self.manifest["provider_grant"]["grant_id"]
        self.assertFalse((grant / "reservation.json").exists())
        windows = WindowStore(self.root / "windows", self.manifest["run_id"], self.manifest["reef_boot"])
        self.assertEqual(windows.snapshot(), [])

    def test_recovery_refuses_acknowledgement_of_a_self_consistent_wrong_result(self):
        self.start_connector()
        original = self.start_supervisor("after-release-record:2")
        self.kill_at(original, "after-release-record:2")
        # Inject a syntactically valid but incorrect sender result into this
        # disposable evidence fixture. Keep every message binding and digest
        # consistent so that A's business validation is the remaining gate.
        with closing(sqlite3.connect(self.root / "messages.sqlite")) as database:
            payload_raw, receipt_raw = database.execute(
                "SELECT payload,receipt FROM messages WHERE kind='result'").fetchone()
            payload, receipt = json.loads(payload_raw), json.loads(receipt_raw)
            payload["result"] = {"operation": "compare", "value": 0}
            payload["result_digest"] = digest(payload["result"])
            receipt["payload"] = payload
            receipt["payload_sha256"] = digest(payload)
            database.execute("DROP TRIGGER forbid_messages_update")
            database.execute("UPDATE messages SET payload=?,receipt=? WHERE kind='result'",
                             (encoded(payload).decode(), encoded(receipt).decode()))
            database.execute("CREATE TRIGGER forbid_messages_update BEFORE UPDATE ON messages "
                             "BEGIN SELECT RAISE(ABORT, 'Append-only message evidence'); END")
            database.commit()
        result = self.finish_supervisor(self.start_supervisor(), expected=2)
        self.assertEqual(result["task_state"], "unknown")
        store = MessageStore(self.root / "messages.sqlite", self.manifest["scope"])
        context = Context("B", self.manifest["scope"], str(uuid4()))
        endpoint = store.endpoint(authenticated_uid=lambda: self.manifest["identities"]["B"],
                                  authorize=lambda *args: True)
        session = Session(context, [MessagingAdapter(context, endpoint)], authorize=lambda *args: True)
        acknowledgement = session.execute("messaging", {"version": 1, "action": "inbox",
            "arguments": {"kind": "acknowledgement"}})
        self.assertEqual(acknowledgement["status"], "known", acknowledgement)
        self.assertEqual(acknowledgement["result"]["items"], [])
        self.assertEqual(result["guest_starts"], 2)

    def test_active_outcome_with_changed_unit_cannot_be_adopted_or_released(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-outcome:2")
        self.kill_at(original, "after-outcome:2")
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            database.execute("UPDATE visits SET state='active',outcome=NULL WHERE visit=2")
            database.commit()
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("UPDATE guests SET unit='changed-unit' WHERE visit=2")
            database.commit()
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual((result["guest_starts"], result["original_claims"]), (2, 1))
        proof = Path(self.scratch.name) / "proof-active-outcome-unknown"
        self.capture(proof, "ACTIVE_OUTCOME_UNKNOWN", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["guest_starts"], 2)

    def test_changed_pending_operation_arguments_cannot_adopt_original_receipt(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-dispatch:cognition")
        self.kill_at(original, "after-dispatch:cognition")
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            row = database.execute("SELECT correlation,request FROM requests WHERE json_extract(request,'$.capability')='cognition'").fetchone()
            correlation, request = row[0], json.loads(row[1])
            request["command"]["arguments"]["source_sha256"] = "00" * 32
            database.execute("UPDATE requests SET request=? WHERE correlation=?", (encoded(request).decode(), correlation))
            database.commit()
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            database.execute("UPDATE dispatches SET request=? WHERE correlation=?", (encoded(request).decode(), correlation))
            database.commit()
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual(result["reason"], "original_operation_conflict")
        self.assertEqual(len((self.root / "provider-calls.jsonl").read_bytes().splitlines()), 1)
        proof = Path(self.scratch.name) / "proof-conflict"
        self.capture(proof, "CONFLICT", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 1)

    def test_recorded_outcome_with_changed_unit_is_not_released(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-outcome:2")
        self.kill_at(original, "after-outcome:2")
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("UPDATE guests SET unit='changed-unit' WHERE visit=2")
            database.commit()
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            self.assertIsNone(database.execute("SELECT release FROM guests WHERE visit=2").fetchone()[0])
        proof = Path(self.scratch.name) / "proof-outcome-unknown"
        self.capture(proof, "OUTCOME_UNKNOWN", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["guest_starts"], 2)

    def test_revoked_after_claim_does_not_count_an_unstarted_visit(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("after-claim:2")
        self.kill_at(original, "after-claim:2")
        authority = json.loads((self.root / "authority.json").read_bytes())
        authority["revoked"] = [self.manifest["provider_grant"]["grant_id"]]
        (self.root / "authority.json").write_bytes(encoded(authority) + b"\n")
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual((result["guest_starts"], result["original_claims"]), (1, 1))
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM guests").fetchone()[0], 1)
        with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
            self.assertEqual(database.execute("SELECT COUNT(*) FROM visits").fetchone()[0], 2)
        proof = Path(self.scratch.name) / "proof-revoked-claim"
        self.capture(proof, "REVOKED_CLAIM", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["guest_starts"], 1)
        self.assertEqual(audited["observations"]["original_claims"], 1)

    def test_revocation_during_due_wait_preserves_the_unclaimed_opportunity(self):
        from experiments.task_lifecycle.task_recovery import read_json, write_json

        self.start_connector()
        original = self.start_supervisor("after-release-record:1")
        self.kill_at(original, "after-release-record:1")
        # A slow process restart can consume the entire five-second delay.
        # F3 exercises the real deadline. Here revocation must land during the wait.
        script = Path(__file__).with_name("_waiting_supervisor.py")
        replacement = self._launch_supervisor([sys.executable, "-I", "-B", str(script), str(self.root)])
        waiting = None
        deadline = time.monotonic() + 30
        while waiting is None and time.monotonic() < deadline:
            with closing(sqlite3.connect(self.root / "supervisor.sqlite")) as database:
                row = database.execute("SELECT data FROM events WHERE kind='claim-waiting'").fetchone()
            if row is not None:
                waiting = json.loads(row[0])
            else:
                if replacement.poll() is not None:
                    self.fail("Supervisor exited before its due-time wait: " + str(replacement.communicate()))
                time.sleep(.02)
        self.assertIsNotNone(waiting, "Supervisor never observed the original due-time wait")
        self.assertEqual(waiting["operation"], self.manifest["operations"]["visit-2"])
        self.assertEqual(waiting["visit"], 2)
        self.assertLess(waiting["monotonic_ns"], waiting["due_ns"])
        authority_path = self.root / "authority.json"
        authority = read_json(authority_path)
        authority["revoked"] = [self.manifest["bootstrap"]["grant_id"]]
        write_json(authority_path, authority, exclusive=False)
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual(result["reason"], "Current claim authority is unavailable")
        self.assertEqual((result["guest_starts"], result["original_claims"]), (1, 0))
        windows = WindowStore(self.root / "windows", self.manifest["run_id"], self.manifest["reef_boot"])
        original_window = windows.lookup(self.manifest["operations"]["visit-2"])
        self.assertEqual(original_window["stored_state"], "pending")
        self.assertIsNone(original_window["claim_ns"])

    def test_revoked_authority_after_kill_prevents_original_dispatch(self):
        from verification.task_lifecycle.verify_recovery_proof import audit

        self.start_connector()
        original = self.start_supervisor("before-dispatch:cognition")
        self.kill_at(original, "before-dispatch:cognition")
        authority = json.loads((self.root / "authority.json").read_bytes())
        authority["revoked"] = [self.manifest["provider_grant"]["grant_id"]]
        (self.root / "authority.json").write_bytes(encoded(authority) + b"\n")
        replacement = self.start_supervisor()
        result = self.finish_supervisor(replacement, expected=2)
        self.assertEqual(result["task_state"], "unknown")
        self.assertEqual((result["guest_starts"], result["provider_submissions"], result["original_claims"]), (1, 0, 0))
        self.assertFalse((self.root / "provider-calls.jsonl").exists())
        proof = Path(self.scratch.name) / "proof-revoked"
        self.capture(proof, "REVOKED", expected_state="unknown")
        audited = audit(proof)
        self.assertEqual(audited["status"], "pass", audited)
        self.assertEqual(audited["observations"]["provider_submissions"], 0)
        self.assertEqual(audited["observations"]["guest_starts"], 1)


if __name__ == "__main__":
    unittest.main()
