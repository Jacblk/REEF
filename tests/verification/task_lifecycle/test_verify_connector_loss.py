"""Reseal deliberately altered evidence to exercise the independent fault and wire checks."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from verification.task_lifecycle.verify_connector_loss import audit, native_attachments, original_native_deadline
from verification.task_lifecycle.verify_task_proof import InvalidProof
from tests.verification.task_lifecycle.test_verify_native_terminal import generated_proof


def encoded(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii") + b"\n"


@unittest.skipUnless(os.environ.get("REEF_INDEX_BUSYBOX") or shutil.which("bash") or shutil.which("sh"),
                     "An existing local shell is required")
class ConnectorProofControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from experiments.task_lifecycle.task_connector_loss import run_local
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.root = Path(scratch.name) / "proof"
        run_local(cls.root)
        original = audit(cls.root)
        if original["status"] != "pass":
            raise AssertionError(original)

    @contextmanager
    def altering(self, *names, reason=None):
        manifest_path = self.root / "manifest.json"
        original = manifest_path.read_bytes()
        manifest = json.loads(original)
        copies = {name: (self.root / name).read_bytes() for name in names}
        try:
            yield
            for name in names:
                raw = (self.root / name).read_bytes()
                self.assertNotEqual(raw, copies[name], name)
                manifest["members"][name] = {"bytes": len(raw), "sha256": sha256(raw).hexdigest()}
            manifest_path.write_bytes(encoded(manifest))
            result = audit(self.root)
            self.assertEqual(result["status"], "fail")
            if reason is None:
                self.assertTrue(result["gates"]["sealed_source"], result)
            else:
                self.assertEqual(result["errors"], [reason])
        finally:
            for name, raw in copies.items():
                (self.root / name).write_bytes(raw)
            manifest_path.write_bytes(original)

    def update_lines(self, name, mutate):
        with self.altering(name):
            path = self.root / name
            rows = [json.loads(line) for line in path.read_bytes().splitlines()]
            mutate(rows)
            path.write_bytes(b"".join(encoded(row) for row in rows))

    def test_rejects_missing_kill_reused_pid_or_successful_connector_exit(self):
        name = "connector-loss/connector-processes.jsonl"
        def same_pid(rows):
            for i in (2, 3):
                rows[i].update(pid=rows[0]["pid"], process_start=rows[0]["process_start"])
        for mutate in (lambda rows: rows.pop(1), same_pid, lambda rows: rows[1].update(returncode=0),
                       lambda rows: rows[1].update(returncode=2)):
            with self.subTest(mutate=mutate):
                self.update_lines(name, mutate)

    def test_rejects_replaced_supervisor_guest_or_boot(self):
        for key, value in (("pid", 987654), ("guest_process_start", "1"), ("reef_boot", "different")):
            def mutate(rows):
                next(row for row in rows if row["kind"] == "resumed")[key] = value
            with self.subTest(key=key):
                self.update_lines("connector-loss/supervisor.jsonl", mutate)

    def test_rejects_duplicate_decision_dispatch_even_with_one_durable_effect(self):
        def insert(rows):
            i = next(i for i, row in enumerate(rows) if row["kind"] == "held")
            rows.insert(i, dict(rows[i - 2]))
        self.update_lines("connector-loss/supervisor.jsonl", insert)

    def test_rejects_changed_guest_challenge_response_or_second_bind(self):
        name = "connector-loss/guest-serial.raw"
        with self.altering(name):
            path = self.root / name
            path.write_bytes(path.read_bytes().replace(b" awaiting-response", b" received-response"))
        name = "connector-loss/connector-input.raw"
        with self.altering(name):
            path = self.root / name
            raw = path.read_bytes()
            line, = [line for line in raw.splitlines(keepends=True) if line.startswith(b"BIND B ")]
            path.write_bytes(raw + line)

    def test_rejects_early_response_reissued_request_and_missing_guest_receipt(self):
        for statement in ("UPDATE requests SET sent_generation=1 WHERE wire_id=printf('%032x',6)",
                          "UPDATE requests SET accepted_generation=2 WHERE wire_id=printf('%032x',6)",
                          "DELETE FROM events WHERE kind='frame' AND data LIKE '%G4 RECEIVED %'"):
            with self.subTest(statement=statement), self.altering("connector-loss/connector.sqlite"):
                with closing(sqlite3.connect(self.root / "connector-loss/connector.sqlite")) as db:
                    db.execute(statement)
                    db.commit()

    def test_rejects_changed_release_and_post_terminal_effects(self):
        for name, change in (("local-release.json", lambda record: record.update(returncode=2)),
                             ("terminal-replay.json", lambda record: record["after"].update(messages=2))):
            with self.subTest(name=name), self.altering(name):
                path = self.root / name
                record = json.loads(path.read_bytes())
                change(record)
                path.write_bytes(encoded(record))

    def test_binding_pin_cannot_promote_local_transport(self):
        self.assertEqual(audit(self.root, expected_binding_sha256="1" * 64)["status"], "fail")

    def test_rejects_resealed_replacement_of_the_actual_local_guest_script(self):
        name = "connector-loss/guest/guest.sh"
        with self.altering(name, reason="Executed local guest script differs from the frozen controller"):
            with (self.root / name).open("ab") as stream:
                stream.write(b"\n# replacement\n")

    def test_isolated_cli_validates_the_real_proof_from_an_unrelated_working_directory(self):
        script = Path(__file__).resolve().parents[3] / "verification/task_lifecycle/verify_connector_loss.py"
        result = subprocess.run([sys.executable, "-I", "-B", str(script), str(self.root)],
                                cwd=self.root.parent, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "pass")


class NativeConnectorProofScope(unittest.TestCase):
    def test_resume_cannot_extend_any_original_native_deadline(self):
        second = 10**9
        for run, grant, lifetime in ((120, 130, 100), (90, 100, 100), (120, 85, 100)):
            with self.subTest(run=run, grant=grant, lifetime=lifetime):
                approved = {"expires_ns": run * second, "bootstrap": {"expires_ns": grant * second},
                            "limits": {"habitat_runtime_seconds": lifetime}}
                deadline = min(run, grant, 3 + lifetime) * second
                original_native_deadline(approved, 3 * second, deadline)
                with self.assertRaisesRegex(InvalidProof, "deadline"):
                    original_native_deadline(approved, 3 * second, deadline + 1)

    def test_terminal_native_proof_cannot_reuse_historical_authority_for_connector_kill(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "proof"
            pin = generated_proof(root, "decline")
            self.assertEqual(audit(root, expected_binding_sha256=pin)["status"], "fail")
            record = json.loads((root / "manifest.json").read_bytes())
            record["format"] = "reef-native-connector-loss-proof-v1"
            (root / "manifest.json").write_bytes(encoded(record))
            self.assertEqual(audit(root, expected_binding_sha256=pin)["status"], "fail")

    def test_both_actual_socket_peers_and_inodes_must_match_the_original_guest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "boot-1").mkdir()
            (root / "connector-loss").mkdir()
            binding = {"guest_boot": "guest", "reef_boot": "host", "unit": "example.service", "invocation": "unit-id"}
            boot = {"start": {"pid": 321}}
            transport = {"guest_pid": 321, "process_start": "4455"}
            approved = {"identities": {"B": {"uid": 16, "gid": 16}}}
            processes = ({"pid": 1001, "process_start": "678", "recorded_ns": 500_000_000, "online_ns": 1_500_000_000},
                         {"pid": 1002, "process_start": "982", "recorded_ns": 2_900_000_000, "online_ns": 3_100_000_000},
                         {"recorded_ns": 2_000_000_000})
            peers = [321, 16, 16]
            raw = [{"event": "registered_b", "instance": "instance-id", "start_ticks": "4455"},
                   {"event": "bound_transport", "path": "/fixture/serial.sock", "inode": 100, "peer": peers},
                   {"event": "bound_transport", "path": "/fixture/control.sock", "inode": 101, "peer": peers},
                   {"event": "authenticated_guest", "new_york": "1969-12-31T19:00:00-05:00"},
                   {"event": "released_original_b", "new_york": "1969-12-31T19:00:04-05:00"}]
            (root / "boot-1/events.jsonl").write_bytes(b"".join(encoded(row) for row in raw))
            witness = root / "connector-loss/native-attachments.jsonl"
            pair = [{**binding, **processes[i], "generation": i + 1, "guest_pid": 321, "guest_process_start": "4455",
                     "qmp_uuid": "instance-id", "qmp_name": "example", "qmp_status": {"running": True, "status": "running"},
                     "qmp_kvm": {"enabled": True, "present": True}, "qmp_block": [],
                     "serial_peer": peers, "qmp_peer": peers, "serial_inode": 100, "qmp_inode": 101,
                     "observed_ns": (1 + 2 * i) * 1_000_000_000} for i in range(2)]
            inputs = (root, binding, transport, processes, approved, boot)
            witness.write_bytes(b"".join(encoded(row) for row in pair))
            native_attachments(*inputs)
            for key, replacement in (("pid", 1001), ("serial_peer", [322, 16, 16]), ("qmp_inode", 999),
                                     ("guest_process_start", "4456"), ("observed_ns", 2_500_000_000),
                                     ("observed_ns", 3_500_000_000)):
                with self.subTest(key=key):
                    witness.write_bytes(encoded(pair[0]) + encoded({**pair[1], key: replacement}))
                    with self.assertRaises(InvalidProof):
                        native_attachments(*inputs)
