"""Tamper controls for the independent supervisor-recovery auditor."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

import tests.experiments.task_lifecycle.test_task_recovery as recovery
from tests.experiments.task_lifecycle.test_task_recovery import encoded
from verification.task_lifecycle.verify_recovery_proof import audit


class RecoveryProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="reef-recovery-proof-fixture-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.proof = Path(cls.temp.name) / "original"
        case = recovery.RecoveryProcessTests(methodName="test_f1_intent_without_dispatch_recovers_in_a_new_process")
        case.setUp()
        try:
            case.start_connector()
            original = case.start_supervisor("before-dispatch:cognition")
            case.kill_at(original, "before-dispatch:cognition")
            replacement = case.start_supervisor()
            case.finish_supervisor(replacement)
            case.capture(cls.proof, "F1")
        finally:
            case.tearDown()
            case.doCleanups()

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-recovery-proof-copy-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name) / "proof"
        shutil.copytree(self.proof, self.root)

    def reseal(self, name):
        path = self.root / "manifest.json"
        manifest = json.loads(path.read_bytes())
        raw = (self.root / name).read_bytes()
        manifest["members"][name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        path.write_bytes(encoded(manifest) + b"\n")

    def append(self, name, value):
        with (self.root / name).open("ab") as stream:
            stream.write(encoded(value) + b"\n")
        self.reseal(name)

    def test_local_real_process_pass_has_no_native_habitat_or_provider_promotion(self):
        result = audit(self.root)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["scope"], "local-process")
        self.assertEqual(result["pending"], ["native", "habitat", "provider"])
        self.assertFalse(result["gates"]["native"] or result["gates"]["habitat"] or result["gates"]["provider"])
        self.assertEqual(result["observations"]["external_kills"], 1)

    def test_missing_external_kill_is_rejected(self):
        path = self.root / "harness-processes.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        rows = [row for row in rows if not row["externally_killed"]]
        path.write_bytes(b"\n".join(encoded(row) for row in rows) + b"\n")
        self.reseal("harness-processes.jsonl")
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_duplicate_provider_submission_is_rejected(self):
        row = json.loads((self.root / "provider-calls.jsonl").read_bytes().splitlines()[0])
        row["created_ns"] = time.time_ns()
        self.append("provider-calls.jsonl", row)
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("provider", result["errors"][0].lower())

    def test_duplicate_original_effect_dispatch_is_rejected(self):
        path = self.root / "supervisor.sqlite"
        with closing(sqlite3.connect(path)) as database:
            row = database.execute("SELECT * FROM dispatches WHERE json_extract(request,'$.capability')='cognition'").fetchone()
            columns = [item[1] for item in database.execute("PRAGMA table_info(dispatches)")]
            values = list(row)
            values[0] = "ef" * 16
            database.execute("INSERT INTO dispatches VALUES(" + ",".join("?" for _ in columns) + ")", values)
            database.commit()
        self.reseal("supervisor.sqlite")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("more than once", result["errors"][0])

    def test_changed_guest_identity_is_rejected(self):
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("UPDATE guests SET guest_boot='00000000-0000-4000-8000-000000000000' WHERE visit=2")
            database.commit()
        self.reseal("connector.sqlite")
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_duplicate_guest_process_identity_is_rejected(self):
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            pid, start = database.execute("SELECT pid,process_start FROM guests WHERE visit=1").fetchone()
            database.execute("UPDATE guests SET pid=?,process_start=? WHERE visit=2", (pid, start))
            database.commit()
        self.reseal("connector.sqlite")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("process identities", result["errors"][0])

    def test_changed_preservation_inventory_is_rejected(self):
        path = self.root / "enrolled-after.json"
        value = json.loads(path.read_bytes())
        value["head.json"]["sha256"] = "00" * 32
        path.write_bytes(encoded(value) + b"\n")
        self.reseal("enrolled-after.json")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("preservation", result["errors"][0].lower())

    def test_changed_summary_cannot_claim_another_task(self):
        path = self.root / "summary.json"
        value = json.loads(path.read_bytes())
        value["task_id"] = "ab" * 16
        path.write_bytes(encoded(value) + b"\n")
        self.reseal("summary.json")
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_manifest_label_cannot_promote_verification_level(self):
        path = self.root / "manifest.json"
        value = json.loads(path.read_bytes())
        value["mode"] = "habitat"
        path.write_bytes(encoded(value) + b"\n")
        self.assertEqual(audit(self.root)["status"], "fail")

    def test_incomplete_live_package_cannot_promote_native_gates(self):
        from verification.task_lifecycle.verify_live_recovery import FAULTS

        path = self.root / "manifest.json"
        value = json.loads(path.read_bytes())
        value.update(format="reef-live-supervisor-recovery-proof-v1", mode="native-habitat",
                     provider_mode="live", scenario="INTEGRATED", fault_points=list(FAULTS))
        path.write_bytes(encoded(value) + b"\n")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertFalse(result["gates"]["native"] or result["gates"]["habitat"] or result["gates"]["provider"])

    def test_missing_guest_frames_are_rejected(self):
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as database:
            database.execute("DELETE FROM frames")
            database.commit()
        self.reseal("connector.sqlite")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("frame", result["errors"][0].lower())

    def test_post_completion_history_is_rejected(self):
        path = self.root / "memory/task.sqlite"
        with closing(sqlite3.connect(path)) as database:
            binding_raw, version, head = database.execute("SELECT binding,version,head FROM meta").fetchone()
            task_id = json.loads(binding_raw)["task_id"]
            last = json.loads(database.execute("SELECT receipt FROM events ORDER BY version DESC LIMIT 1").fetchone()[0])
            data = {"slot": "cognition", "status": "unknown", "reason": "post-terminal"}
            request = {"task_id": task_id, "expected_version": version, "event": "observation", "data": data}
            operation = "cd" * 16
            receipt = {"task_id": task_id, "version": version + 1, "operation_id": operation,
                       "guest_boot": last["guest_boot"], "request_sha256": hashlib.sha256(encoded(request)).hexdigest(),
                       "previous_head_sha256": head, "event": "observation", "data": data}
            receipt["head_sha256"] = hashlib.sha256(encoded({key: value for key, value in receipt.items()
                                                             if key != "head_sha256"})).hexdigest()
            database.execute("INSERT INTO events VALUES(?,?,?,?)", (version + 1, operation,
                             encoded(request).decode(), encoded(receipt).decode()))
            database.execute("UPDATE meta SET version=?,head=?", (version + 1, receipt["head_sha256"]))
            database.commit()
        self.reseal("memory/task.sqlite")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("history", result["errors"][0].lower())

    def test_missing_permission_metadata_is_rejected(self):
        for name in ("enrolled-before.json", "enrolled-after.json", "grant-before.json", "grant-after.json"):
            path = self.root / name
            value = json.loads(path.read_bytes())
            records = value.values() if name.startswith("enrolled-") else [value]
            for record in records:
                for key in ("mode", "uid", "gid"):
                    record.pop(key, None)
            path.write_bytes(encoded(value) + b"\n")
            self.reseal(name)
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("permission metadata", result["errors"][0])

    def test_changed_provider_raw_response_is_rejected(self):
        path = self.root / "cognition/provider-response.json"
        value = json.loads(path.read_bytes())
        value["choices"][0]["message"]["content"] = '{"operation":"sum"}'
        path.write_bytes(encoded(value) + b"\n")
        self.reseal("cognition/provider-response.json")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("provider", result["errors"][0].lower())

    def test_self_consistent_provider_candidate_cannot_differ_from_guest_history(self):
        self.assertEqual(audit(self.root)["status"], "pass")
        response_path = self.root / "cognition/provider-response.json"
        response = json.loads(response_path.read_bytes())
        self.assertEqual(json.loads(response["choices"][0]["message"]["content"]),
                         {"operation": "compare"})
        response["choices"][0]["message"]["content"] = '{"operation":"sum"}'
        raw = encoded(response)
        response_path.write_bytes(raw)
        (self.root / "cognition/response-body.raw").write_bytes(raw)
        outcome_path = self.root / "cognition/outcome.json"
        outcome = json.loads(outcome_path.read_bytes())
        outcome["result"]["candidate"] = '{"operation":"sum"}'
        outcome["result"]["provenance"]["response_sha256"] = hashlib.sha256(raw).hexdigest()
        outcome_path.write_bytes(encoded(outcome) + b"\n")
        for name in ("cognition/provider-response.json", "cognition/response-body.raw",
                     "cognition/outcome.json"):
            self.reseal(name)

        # The original guest frames, dispatches and private compare result are unchanged.
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("candidate", result["errors"][0].lower())

    def test_self_consistent_delivered_result_and_ack_cannot_differ_from_private_result(self):
        self.assertEqual(audit(self.root)["status"], "pass")
        with closing(sqlite3.connect(self.root / "messages.sqlite")) as database:
            trigger, = database.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='forbid_messages_update'").fetchone()
            database.execute("DROP TRIGGER forbid_messages_update")
            payload_raw, receipt_raw = database.execute(
                "SELECT payload,receipt FROM messages WHERE kind='result'").fetchone()
            payload, receipt = json.loads(payload_raw), json.loads(receipt_raw)
            self.assertEqual(payload["result"], {"operation": "compare", "value": -1})
            payload["result"]["value"] = 0
            result_digest = hashlib.sha256(encoded(payload["result"])).hexdigest()
            payload["result_digest"] = result_digest
            receipt["payload"] = payload
            receipt["payload_sha256"] = hashlib.sha256(encoded(payload)).hexdigest()
            database.execute("UPDATE messages SET payload=?,receipt=? WHERE kind='result'",
                             (encoded(payload).decode(), encoded(receipt).decode()))
            payload_raw, receipt_raw = database.execute(
                "SELECT payload,receipt FROM messages WHERE kind='acknowledgement'").fetchone()
            payload, receipt = json.loads(payload_raw), json.loads(receipt_raw)
            payload["result_digest"] = result_digest
            receipt["payload"] = payload
            receipt["payload_sha256"] = hashlib.sha256(encoded(payload)).hexdigest()
            database.execute("UPDATE messages SET payload=?,receipt=? WHERE kind='acknowledgement'",
                             (encoded(payload).decode(), encoded(receipt).decode()))
            database.execute(trigger)
            database.commit()
        self.reseal("messages.sqlite")

        # The provider, guest exchange and private result still establish compare=-1.
        result = audit(self.root)
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("result", result["errors"][0].lower())

    def test_changed_authority_binding_is_rejected(self):
        path = self.root / "authority.json"
        value = json.loads(path.read_bytes())
        value["run_id"] = "ab" * 16
        path.write_bytes(encoded(value) + b"\n")
        self.reseal("authority.json")
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("authority", result["errors"][0].lower())

    def test_changed_frozen_supervisor_source_is_rejected(self):
        name = "source/experiments/task_lifecycle/task_recovery.py"
        with (self.root / name).open("ab") as stream:
            stream.write(b"\n# changed after sealing\n")
        self.reseal(name)
        result = audit(self.root)
        self.assertEqual(result["status"], "fail")
        self.assertIn("source", result["errors"][0].lower())

    def test_cli_json_and_exit_codes(self):
        script = (Path(__file__).resolve().parents[3] / "verification/task_lifecycle/verify_recovery_proof.py")
        passed = subprocess.run([sys.executable, "-I", "-B", str(script), str(self.root)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertEqual(json.loads(passed.stdout)["status"], "pass")
        path = self.root / "manifest.json"
        value = json.loads(path.read_bytes())
        value["scenario"] = "unsupported"
        path.write_bytes(encoded(value) + b"\n")
        failed = subprocess.run([sys.executable, "-I", "-B", str(script), str(self.root)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["status"], "fail")


if __name__ == "__main__":
    unittest.main()
