"""Offline controls for bounded enrolled-visit coordination, without a Habitat."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import experiments.legacy.g4_cognition.rule_revision_stage as stage


class Adapter:
    def __init__(self, choice="kept", followup=None, failure=None):
        self.choice, self.followup, self.failure = choice, followup, failure
        self.calls = []

    def visit(self, number, purpose, inputs=None, claim=None):
        self.calls.append((number, purpose, inputs, claim))
        if purpose == self.failure:
            raise RuntimeError("Current state is unknown")
        return {"outcome": {"admission": "admitted", "decision": self.choice,
                            "return": "returned"}[purpose],
                "followup_operation": self.followup if purpose == "decision" else None,
                "reevaluation": "not_exercised"}

    def after_admission(self):
        self.calls.append("admission-read-only")

    def claim(self, operation):
        self.calls.append(("claim", operation))
        return {"operation": operation}

    def complete(self, claim):
        self.calls.append(("complete", claim["operation"]))

    def verify_followup(self, operation):
        self.calls.append(("verify-followup", operation))


class CoordinationTests(unittest.TestCase):
    def test_keep_without_followup_stops_after_two_visits(self):
        adapter = Adapter()
        result = stage.coordinate(adapter, {"consider_revision": False,
            "candidate_available": True, "request_followup": False})
        self.assertEqual([row[1] for row in adapter.calls if isinstance(row, tuple)
                          and isinstance(row[0], int)], ["admission", "decision"])
        self.assertEqual(result["starts"], 2)
        self.assertEqual(result["outcome"], "kept")
        self.assertIsNone(result["followup_operation"])

    def test_revision_and_recorded_followup_use_at_most_three_starts(self):
        operation = "a" * 32
        adapter = Adapter("revised", operation)
        result = stage.coordinate(adapter, {"consider_revision": True,
            "candidate_available": True, "request_followup": True})
        self.assertEqual(result["starts"], 3)
        self.assertIn(("claim", operation), adapter.calls)
        self.assertIn(("complete", operation), adapter.calls)
        self.assertEqual(adapter.calls[2][0:2], (2, "decision"))
        self.assertEqual(adapter.calls[4][0:2], (3, "return"))

    def test_unknown_admission_prevents_decision_or_return(self):
        adapter = Adapter(failure="admission")
        with self.assertRaisesRegex(RuntimeError, "unknown"):
            stage.coordinate(adapter, {"consider_revision": True,
                "candidate_available": True, "request_followup": True})
        self.assertEqual(len(adapter.calls), 1)

    def test_unknown_decision_does_not_create_followup(self):
        adapter = Adapter(failure="decision")
        with self.assertRaisesRegex(RuntimeError, "unknown"):
            stage.coordinate(adapter, {"consider_revision": True,
                "candidate_available": True, "request_followup": True})
        self.assertEqual(len(adapter.calls), 3)

    def test_fabricated_followup_is_rejected_before_third_start(self):
        adapter = Adapter("kept", "a" * 32)
        with self.assertRaisesRegex(RuntimeError, "follow-up"):
            stage.coordinate(adapter, {"consider_revision": False,
                "candidate_available": True, "request_followup": False})
        self.assertEqual(len(adapter.calls), 3)

    def test_postpone_is_valid_without_revision(self):
        result = stage.coordinate(Adapter("postponed"), {"consider_revision": True,
            "candidate_available": False, "request_followup": False})
        self.assertEqual(result["outcome"], "postponed")
        self.assertEqual(result["starts"], 2)


def binding_fixture():
    return {"format": stage.FORMAT,
            "authorization": {"decision": "authorized", "scope": "enrolled-private-rule-revision",
                              "reference": "Offline authorization fixture only"},
            "run": "ab" * 16, "reef_boot": "2e3c0e0b-fcb8-410d-a976-353a067ef837",
            "hostname": "reef-core-01", "guest_bios_uuid": "52504d56-021a-dcc2-72dd-d2740216e95b",
            "head_sha256": "aa" * 32, "head_file_sha256": "bb" * 32,
            "decision_inputs": {"consider_revision": True, "candidate_available": True, "request_followup": False},
            "maximum_starts": 3,
            "operator_grants": [{"id": str(number) * 32, "ordinal": number,
                                  "not_before_monotonic_ns": 1, "expires_monotonic_ns": 100}
                                 for number in (1, 2)],
            "source_files": {"experiments/legacy/g4_cognition/rule_revision_stage.py": {"bytes": 1, "sha256": "cc" * 32}},
            "entry_files": {"return_store.py": "dd" * 32},
            "images": {key: "ee" * 32 for key in ("kernel_sha256", "stock_initramfs_sha256", "qemu_sha256", "image_sha256")},
            "inbox_binding_sha256": "ff" * 32, "terms_sha256": "12" * 32}


class BindingTests(unittest.TestCase):
    def test_only_explicit_authorization_and_two_distinct_grants_are_admissible(self):
        original = binding_fixture()
        self.assertEqual(stage.validate_binding(original), original)
        for change in (lambda b: b["authorization"].update(decision="proposed"),
                       lambda b: b["operator_grants"][1].update(id=b["operator_grants"][0]["id"]),
                       lambda b: b.update(maximum_starts=4),
                       lambda b: b["operator_grants"][0].update(expires_monotonic_ns=900_000_000_000)):
            bad = deepcopy(original)
            change(bad)
            with self.assertRaises(RuntimeError):
                stage.validate_binding(bad)

    def test_fourth_start_and_return_without_two_predecessors_are_rejected(self):
        adapter = object.__new__(stage.LiveAdapter)
        adapter.attempts = 3
        with self.assertRaisesRegex(RuntimeError, "maximum"):
            adapter.visit(4, "return")
        adapter.attempts = 0
        with self.assertRaisesRegex(RuntimeError, "maximum"):
            adapter.visit(3, "return")

    def test_second_operator_grant_is_consumed_once_and_bound_to_ordinal(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            boot = root / "boot"
            approved = binding_fixture()
            boot.write_text(approved["reef_boot"])

            def write(path, value):
                with path.open("x") as stream:
                    json.dump(value, stream)

            runtime = SimpleNamespace(write=write, stamp=lambda: {"monotonic_ns": 3},
                                      base=SimpleNamespace(BOOT=boot), store=SimpleNamespace(sync=lambda p: None))
            guest = SimpleNamespace(unit="fixture.service", instance="fixture-instance", b=SimpleNamespace(pw_uid=981))
            grant = stage.OperatorGrant(approved, 2, guest, root, runtime)
            with patch.object(stage.time, "monotonic_ns", return_value=50):
                with self.assertRaises(RuntimeError):
                    grant.consume(1)
                grant.consume(2)
                with self.assertRaises(FileExistsError):
                    grant.consume(2)
            self.assertEqual(json.loads((root / "bootstrap.json").read_text())["record"]["ordinal"], 2)

    def test_expired_or_rebound_grant_never_creates_consumption(self):
        for changed in ("expiry", "uid", "boot", "file"):
            with self.subTest(changed=changed), TemporaryDirectory() as temporary:
                root = Path(temporary)
                approved = binding_fixture()
                boot = root / "boot"
                boot.write_text(approved["reef_boot"])
                def write(path, value):
                    with path.open("x") as stream:
                        json.dump(value, stream)
                runtime = SimpleNamespace(write=write, stamp=lambda: {}, base=SimpleNamespace(BOOT=boot),
                                          store=SimpleNamespace(sync=lambda p: None))
                guest = SimpleNamespace(unit="fixture.service", instance="fixture-instance", b=SimpleNamespace(pw_uid=981))
                grant = stage.OperatorGrant(approved, 1, guest, root, runtime)
                now = 100 if changed == "expiry" else 50
                if changed == "uid":
                    guest.b.pw_uid = 982
                elif changed == "boot":
                    boot.write_text("wrong")
                elif changed == "file":
                    (root / "opportunity.json").write_text("{}")
                with patch.object(stage.time, "monotonic_ns", return_value=now):
                    with self.assertRaises(RuntimeError):
                        grant.consume(1)
                self.assertFalse((root / "bootstrap.json").exists())


class ScopedAPITests(unittest.TestCase):
    def setUp(self):
        self.called = []
        raw = SimpleNamespace(authorize=lambda r: self.called.append("authorize"),
                              publish=lambda r: self.called.append("publish"),
                              register=lambda *args: self.called.append("register"))
        runtime = SimpleNamespace(API=lambda *args: raw)
        self.rows = []
        self.api = stage.ScopedAPI(runtime, None, None, SimpleNamespace(snapshot=lambda: self.rows))

    def test_admission_and_return_cannot_publish_or_register(self):
        for number, purpose in ((1, "admission"), (3, "return")):
            self.api.enter(number, purpose, "boot", None)
            for call in (lambda: self.api.authorize({"op": "submit-revision"}),
                         lambda: self.api.publish({"op": "submit-revision"}),
                         lambda: self.api.register("a" * 32, 90, 45, "visit-3")):
                with self.assertRaises(RuntimeError):
                    call()
        self.assertEqual(self.called, [])

    def test_keep_and_postpone_cannot_authorize_a_revision(self):
        for consider, candidate in ((False, True), (True, False)):
            self.api.enter(2, "decision", "boot", {"consider_revision": consider,
                "candidate_available": candidate, "request_followup": False})
            with self.assertRaises(RuntimeError):
                self.api.authorize({"op": "submit-revision"})
        self.assertEqual(self.called, [])

    def test_only_one_requested_followup_may_be_registered(self):
        self.api.enter(2, "decision", "boot", {"consider_revision": False,
            "candidate_available": True, "request_followup": True})
        self.api.register("a" * 32, 90, 45, "visit-3")
        self.rows.append({"operation": "a" * 32})
        with self.assertRaises(RuntimeError):
            self.api.register("b" * 32, 90, 45, "visit-3")
        self.assertEqual(self.called, ["register"])


class EvidenceTests(unittest.TestCase):
    def test_finalizer_seals_sizes_hashes_and_new_archive_format(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "raw.txt").write_bytes(b"original observation\n")
            stage.finalize(root, {"verdict": "incomplete"})
            manifest = json.loads((root / "evidence-manifest.json").read_text())
            self.assertEqual(manifest["format"], "reef-private-rule-revision-evidence-v1")
            self.assertEqual(set(manifest["files"]), {"raw.txt", "summary.json"})
            self.assertEqual(manifest["files"]["raw.txt"], {"bytes": 21,
                "sha256": hashlib.sha256(b"original observation\n").hexdigest()})

    def test_invalid_state_capture_retains_raw_bytes_and_original_failure(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            role, out = root / "B", root / "evidence"
            (role / "return" / "editions").mkdir(parents=True)
            out.mkdir()
            (role / "head.json").write_bytes(b"incomplete-head")
            (role / "return" / "editions" / "saved.json").write_bytes(b"saved-edition")
            def invalid(*args):
                raise RuntimeError("Current head is unknown")
            def write(path, value):
                with path.open("x") as stream:
                    json.dump(value, stream)
            one = SimpleNamespace(B=role, capture=invalid, write=write, stamp=lambda: {})
            stage.capture_failure(one, out, None)
            self.assertEqual((out / "failure-after-raw" / "head.json").read_bytes(), b"incomplete-head")
            self.assertEqual((out / "failure-after-raw" / "return-saved.json").read_bytes(), b"saved-edition")
            self.assertEqual((role / "head.json").read_bytes(), b"incomplete-head")
            self.assertIn("unknown", json.loads((out / "failure-capture-error.json").read_text())["error"])


class SerialTransportTests(unittest.TestCase):
    def test_revision_receipt_frame_fits_without_replacing_guarded_cleanup(self):
        class Guarded:
            def close(self):
                return "original-invocation-guard"
        transport = stage.revision_habitat(Guarded)()
        frames, events = [], []
        transport.unit = "fixture.service"
        transport.serial = SimpleNamespace(sendall=frames.append)
        transport.log = lambda event, **fields: events.append((event, fields))
        receipt = "RES RECEIPT revision " + "a" * 2000
        transport.send(receipt)
        self.assertEqual(frames, [(receipt + "\n").encode("ascii")])
        self.assertEqual(events[0][0], "to_guest")
        self.assertIs(type(transport).close, Guarded.close)
        for invalid in ("a" * 4097, "RES\ninvalid", "RES\rinvalid"):
            with self.assertRaises(RuntimeError):
                transport.send(invalid)
        self.assertEqual(len(frames), 1)


if __name__ == "__main__":
    unittest.main()
