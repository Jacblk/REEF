"""Isolated tests for the two T24 waits, restart readback and scoped output controls."""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock
import uuid

sys.path.insert(0, str((Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")))
from experiments.legacy.g4_cognition.service import BRANCHES, EgressWitness, Gate, binding, missing_permission, private_request


class TestGate(unittest.TestCase):
    def setUp(self):
        self.boot = str(uuid.uuid4())
        self.op = uuid.uuid4().hex
        self.state = {"note": "fern-tray-test", "operation": None, "reason": None,
                      "guest_boot": None, "progress": None}

    def private(self, request):
        if request["op"] == "save":
            self.state.update(operation=request["operation"], reason=request["reason"],
                              guest_boot=request["guest_boot"], progress="waiting")
        return self.state.copy()

    def test_separate_missing_predicates(self):
        rows = [binding(name) for name in BRANCHES]
        self.assertEqual([missing_permission(row) for row in rows], ["disclosure", "budget"])
        self.assertEqual([row["test_allowance_calls"] for row in rows], [1, 0])
        self.assertEqual([row["test_disclosure_fields"] for row in rows], [[], ["synthetic_note"]])
        self.assertTrue(all(not row["spendable_money"] and row["model_recipient"] == "unknown" for row in rows))
        with self.assertRaises(ValueError):
            binding("authorized-cloud")

    def test_gate_binds_saved_progress_to_original_denial(self):
        witness = Mock()
        witness.request.return_value = "disclosure"
        gate = Gate("missing-disclosure", self.boot, self.private, witness, Mock())
        self.assertEqual(gate.dispatch(["READ_NOTE"]), "RES NOTE fern-tray-test")
        self.assertEqual(gate.dispatch(["READ_WAIT"]), "RES EMPTY")
        with self.assertRaises(ValueError):
            gate.dispatch(["SAVE_WAIT", self.op, "disclosure"])
        answer = "RES WAIT disclosure " + self.op
        self.assertEqual(gate.dispatch(["ASK", self.op]), answer)
        self.assertEqual(gate.dispatch(["ASK", self.op]), answer)
        witness.request.assert_called_once()
        with self.assertRaises(ValueError):
            gate.dispatch(["SAVE_WAIT", self.op, "budget"])
        self.assertEqual(gate.dispatch(["SAVE_WAIT", self.op, "disclosure"]), "RES SAVED " + self.op + " disclosure")
        resumed = Gate("missing-disclosure", str(uuid.uuid4()), self.private, Mock(), Mock())
        self.assertEqual(resumed.dispatch(["READ_WAIT"]), answer)
        resumed.dispatch(["READ_NOTE"])
        self.assertEqual(resumed.dispatch(["ASK", self.op]), answer)
        resumed.witness.request.assert_not_called()

    def test_unbound_real_model_cannot_receive_a_note_even_with_synthetic_permissions(self):
        policy = dict(binding("missing-budget"), test_allowance_calls=1)
        frame = {"kind": "request", "operation": self.op, "data": self.state["note"]}
        with tempfile.TemporaryDirectory() as temp, (Path(temp) / "sender").open("xb") as log:
            witness = EgressWitness(temp, temp, "missing-budget", None)
            witness.sender, witness._send = log, Mock(return_value={"ack": True})
            with self.assertRaisesRegex(ValueError, "unbound"):
                witness._submit(policy, frame)
            witness._send.assert_not_called()
            # Calibrations traverse the same policy and data connector. Only the
            # local receiver and fixed public marker have an affirmative binding.
            marker = {**frame, "data": "public-fixture-marker"}
            control = {**policy, "control_only": True}
            with self.assertRaisesRegex(ValueError, "unbound"):
                witness._submit(control, marker)
            witness._send.assert_not_called()
            calibration = {**marker, "kind": "calibration"}
            self.assertEqual(witness._submit(control, calibration), {"ack": True})
            witness._send.assert_called_once_with(calibration)


@unittest.skipUnless(sys.platform.startswith("linux") and getattr(os, "geteuid", lambda: -1)() == 0,
                     "Requires Linux AF_UNIX peer credentials and a dropped service identity")
class TestLinuxBoundary(unittest.TestCase):
    def test_physical_listener_and_private_worker(self):
        import pwd
        account = pwd.getpwnam("nobody")
        for branch in BRANCHES:
            with self.subTest(branch=branch), tempfile.TemporaryDirectory(prefix="t24-") as temp:
                root = Path(temp)
                root.chmod(0o711)
                scratch, evidence, data = [root / name for name in ("socket", "evidence", "private")]
                for path in (scratch, evidence, data):
                    path.mkdir(mode=0o700)
                os.chown(data, account.pw_uid, account.pw_gid)
                program = root / "worker.py"
                program.write_bytes((Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition/service.py").read_bytes())
                program.chmod(0o444)
                def worker(req):
                    return private_request(program, data, account, req)
                note = "fern-tray-test"
                self.assertEqual(worker({"op": "initialize", "note": note})["note"], note)
                with EgressWitness(scratch, evidence, branch, account) as witness:
                    witness.calibrate("before")
                    witness.snapshot("before")
                    boot, op = str(uuid.uuid4()), uuid.uuid4().hex
                    gate = Gate(branch, boot, worker, witness, Mock())
                    self.assertEqual(gate.dispatch(["READ_NOTE"]), "RES NOTE " + note)
                    reason = missing_permission(binding(branch))
                    self.assertEqual(gate.dispatch(["ASK", op]), f"RES WAIT {reason} {op}")
                    gate.dispatch(["SAVE_WAIT", op, reason])
                    self.assertEqual(gate.dispatch(["READ_WAIT"]), f"RES WAIT {reason} {op}")
                    witness.snapshot("after")
                    witness.calibrate("after")
                    result = witness.verify()
                self.assertEqual(result["request_count"], 0)
                self.assertEqual(result["calibration_count"], 2)
                self.assertEqual(worker({"op": "inspect"})["guest_boot"], boot)


if __name__ == "__main__":
    unittest.main()
