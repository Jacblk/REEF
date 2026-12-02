"""Portable checks for native evidence admission; no account isolation is inferred."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

from experiments.task_lifecycle.task_native import confirmed_worker, run
from verification.task_lifecycle.verify_task_native import audit, _transports


def fabricated_transport_fixture():
    """Portable adversarial audit inputs; these are never native evidence."""
    manifest = {"run_id": "1" * 32, "task_id": "2" * 32, "scope": "fabricated-native-audit"}
    fixture_sha = "3" * 64
    result = {"operation": "sum", "value": 46}
    payloads = {
        "request": {"task_id": manifest["task_id"], "fixture_sha256": fixture_sha, "non_binding": True},
        "result": {"task_id": manifest["task_id"], "fixture_sha256": fixture_sha,
                   "result": result, "result_digest": "4" * 64},
        "acknowledgement": {"task_id": manifest["task_id"], "result_operation": "6" * 32,
                            "result_digest": "4" * 64, "acknowledged": True},
    }
    receipts = {kind: {"kind": kind, "sender": "B" if kind == "result" else "A",
                       "operation_id": str(index + 5) * 32, "payload": payload}
                for index, (kind, payload) in enumerate(payloads.items())}
    roles = [("A", "request", "send_request"), ("B", "result", "send_result"),
             ("A", "acknowledge", "inbox"), ("A", "acknowledge", "send_acknowledgement"),
             ("B", "ack-read", "inbox"), ("Core", "negative", "inbox"), ("B", "foreign-reference", "lookup")]
    workers, rows, by_key = [], [], {}
    request_reference = None
    for index, (role, purpose, action) in enumerate(roles):
        reference = None
        if action.startswith("send_"):
            kind = action.removeprefix("send_")
            item = receipts[kind]
            reference = {"principal": item["sender"], "scope": manifest["scope"], "capability": "messaging",
                         "version": 1, "operation_id": item["operation_id"]}
            request = {"method": "execute", "command": {"version": 1, "action": action,
                       "arguments": payloads[kind], "operation_id": item["operation_id"]}}
            response = {"status": "known", "reason": None, "operation": reference, "result": {"receipt": item}}
            if kind == "request":
                request_reference = reference
        elif action == "inbox":
            kind = "result" if role == "A" else "request" if role == "Core" else "acknowledgement"
            request = {"method": "execute", "command": {"version": 1, "action": "inbox", "arguments": {"kind": kind}}}
            response = {"status": "known", "reason": None, "operation": None, "result": {"items": [receipts[kind]]}}
            if role == "Core":
                response = {"status": "rejected", "reason": "identity_denied", "operation": None, "result": None}
        else:
            request = {"method": "lookup", "operation": request_reference}
            response = {"status": "rejected", "reason": "invalid_operation_reference", "operation": None, "result": None}
        context = {"principal": "B" if role == "Core" else role, "scope": manifest["scope"], "guest_boot": "fabricated-context"}
        key = (role, purpose)
        if key not in by_key:
            pid, uid = 100 + index, {"A": 8001, "B": 8002, "Core": 8003}[role]
            value = {"mode": "a_worker" if role == "A" else "messaging", "context": context}
            if role == "A":
                value.update(phase=purpose, task_id=manifest["task_id"], fixture_sha256=fixture_sha)
            else:
                value["request"] = copy.deepcopy(request)
            worker = {"role": role, "purpose": purpose, "request": value,
                      "observed_identity": {"pid": pid, "uid": uid, "gid": uid},
                      "started_ns": 1000, "finished_ns": 2000}
            workers.append(worker)
            by_key[key] = worker
        worker = by_key[key]
        worker["reply"] = copy.deepcopy(response)
        correlation = format(index + 100, "032x")
        rows.append({"peer": worker["observed_identity"].copy(), "started_ns": 1100 + index,
                     "finished_ns": 1200 + index, "request_raw": json.dumps({"transport_id": correlation, "request": request}),
                     "response": {"transport_id": correlation, "context": None if role == "Core" else context,
                                  "response": copy.deepcopy(response)}})
    return rows, workers, receipts, manifest


class NativeWireAuditTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.workers, self.receipts, self.manifest = fabricated_transport_fixture()

    def check(self):
        _transports(self.rows, self.workers, self.receipts, self.manifest)

    def test_complete_typed_exchanges_reconstruct(self):
        self.check()

    def test_changed_raw_arguments_cannot_hide_behind_valid_worker_receipts(self):
        frame = json.loads(self.rows[1]["request_raw"])
        frame["request"]["command"]["arguments"]["result"]["value"] = 999
        self.rows[1]["request_raw"] = json.dumps(frame)
        with self.assertRaisesRegex(ValueError, "Raw message request or response"):
            self.check()

    def test_changed_wire_response_cannot_hide_behind_valid_storage(self):
        self.rows[4]["response"]["response"]["result"]["items"] = []
        with self.assertRaisesRegex(ValueError, "Raw message request or response"):
            self.check()

    def test_acknowledgement_without_prior_result_read_is_rejected(self):
        self.rows[2] = copy.deepcopy(self.rows[3])
        with self.assertRaisesRegex(ValueError, "Raw message request or response"):
            self.check()

    def test_reused_correlation_or_wrong_authenticated_context_is_rejected(self):
        for mutation in ("correlation", "context"):
            with self.subTest(mutation=mutation):
                self.setUp()
                if mutation == "correlation":
                    frame = json.loads(self.rows[1]["request_raw"])
                    frame["transport_id"] = self.rows[0]["response"]["transport_id"]
                    self.rows[1]["request_raw"] = json.dumps(frame)
                    self.rows[1]["response"]["transport_id"] = frame["transport_id"]
                else:
                    self.rows[1]["response"]["context"] = {**self.rows[1]["response"]["context"], "principal": "A"}
                with self.assertRaises(ValueError):
                    self.check()

    def test_exchange_outside_worker_lifetime_is_rejected(self):
        self.rows[0]["started_ns"] = 999
        with self.assertRaisesRegex(ValueError, "outside its observed worker lifetime"):
            self.check()


class NativeWorkerAdmissionTests(unittest.TestCase):
    def test_only_an_exact_normal_authenticated_denial_passes(self):
        expected = {"status": "rejected", "reason": "not_authorized", "operation": None, "result": None}
        observed = {"requested_uid": 981, "requested_gid": 981, "returncode": 0,
                    "stderr": "", "observed_identity": {"uid": 981, "gid": 981, "groups": []},
                    "reply": expected}
        self.assertTrue(confirmed_worker(observed, 981, 981, expected))
        for change in ({"returncode": False}, {"returncode": 1}, {"timed_out": True},
                       {"exception_type": "TimeoutExpired"}, {"stderr": "worker failed"},
                       {"requested_uid": 982},
                       {"observed_identity": {"uid": 981, "gid": 981, "groups": [992]}},
                       {"reply": {**expected, "status": "unknown"}}, {"reply": None}):
            with self.subTest(change=change):
                row = copy.deepcopy(observed)
                row.update(change)
                self.assertFalse(confirmed_worker(row, 981, 981, expected))

    def test_summary_alone_cannot_establish_native_acceptance(self):
        with tempfile.TemporaryDirectory(prefix="reef-native-proof-negative-") as folder:
            (Path(folder) / "summary.json").write_text('{"verdict":"observations_complete"}', encoding="ascii")
            result = audit(folder)
            self.assertEqual(result["verdict"], "fail")
            self.assertFalse(result["native_process_controls"])
            self.assertFalse(result["habitat"])
            self.assertFalse(result["provider"])

    def test_existing_evidence_is_never_reused_or_overwritten(self):
        with tempfile.TemporaryDirectory(prefix="reef-native-existing-") as folder:
            original = Path(folder) / "summary.json"
            original.write_bytes(b'{"original":true}\n')
            with self.assertRaises((RuntimeError, ValueError, FileExistsError)):
                run(folder)
            self.assertEqual(original.read_bytes(), b'{"original":true}\n')
            self.assertEqual({path.name for path in Path(folder).iterdir()}, {"summary.json"})


if __name__ == "__main__":
    unittest.main()
