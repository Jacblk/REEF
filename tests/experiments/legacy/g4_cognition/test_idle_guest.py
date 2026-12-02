"""Run the normal B shell entry on complete, inconsistent and active synthetic states."""

import copy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.idle_protocol as wire
import tests.experiments.legacy.g4_cognition.test_followup_guest as active
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell


def completed(page=1):
    idx, fern, plan, note, window = (uuid.uuid4().hex for _ in range(5))
    titles = ["High Salt Flats", "River", "Old Road"]
    bodies = ["The salt stayed white.", "A skiff crossed the river.", "The marker leaned."]
    raw = "\n\n".join("# " + title + "\n" + body for title, body in zip(titles, bodies)) + "\n"
    source = hashlib.sha256(raw.encode("ascii")).hexdigest()
    common = {"index_operation": idx, "source_sha256": source, "page": page, "window_operation": window}
    return {
        "status": "ready", "generation": 4, "head_sha256": "8a" * 32,
        "plan": {**common, "generation": 3, "operation": plan, "guest_boot": str(uuid.uuid4()),
                 "choice": "review", "reason": "Read one selected page.", "delay_seconds": 120, "width_seconds": 60},
        "note": {**common, "generation": 4, "operation": note, "guest_boot": str(uuid.uuid4()),
                 "plan_operation": plan, "quote": bodies[page-1]},
        "history": {"status": "ready", "task": {"status": "complete", "operation": fern},
                    "disposition": {"choice": "rest", "followup": None},
                    "result": {"sample_sha256": "bd" * 32, "leaf_a": 9, "leaf_b": 13, "unit": "mm"}},
        "activity": {"kind": "page-index", "status": "complete", "operation": idx, "source_sha256": source,
                     "source_text": raw, "receipt": {"operation": idx, "source_sha256": source,
                      "choice": "index", "generation": 2, "entries": [
                          {"page": n, "title": title} for n, title in enumerate(titles, 1)]}},
    }


class IdleGuestTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        (self.folder / "followup_guest.sh").write_bytes(wire.guest_init())

    def visit(self, view):
        original = copy.deepcopy(view)
        ops = []

        def private(request):
            ops.append(request)
            if request == {"op": "open"} or request == {"op": "query", "operation": view["activity"]["operation"]}:
                return copy.deepcopy(view)
            if request == {"op": "query", "operation": view["history"]["task"]["operation"]}:
                return copy.deepcopy(view["history"])
            for key in ("plan", "note"):
                if request == {"op": "query", "operation": view[key]["operation"]}:
                    return {"status": "ready", "receipt": copy.deepcopy(view[key])}
            self.fail("Requested an operation outside the read-only view")

        busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        shell = [busybox, "sh"] if busybox else [shutil.which("bash")]
        setup = '. ./followup_guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; ' if busybox else (
                '. ./followup_guest.sh; bb() { "$@"; }; ')
        boot = str(uuid.uuid4())
        with subprocess.Popen([*shell, "-c", setup+"boot=$1; release=fixture; session", "fixture", boot],
                              cwd=self.folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            try:
                guest = Shell(proc)
                guest.boot = boot
                self.assertEqual(guest.line("G4 READY", 5), f"G4 READY {boot} fixture")
                nonce = uuid.uuid4().hex
                guest.send("CHALLENGE " + nonce)
                self.assertEqual(guest.line("G4 CHALLENGE", 3), f"G4 CHALLENGE {nonce} {boot}")
                trace = []
                outcome, final = wire.exchange(guest, private, trace.append)
                guest.send("CLOSE " + boot)
                self.assertEqual(guest.line("G4 POWEROFF", 3), "G4 POWEROFF " + boot)
                self.assertEqual(proc.wait(3), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(final, original)
        self.assertEqual(outcome, "rest")
        self.assertEqual(ops, [{"op": "open"}] + [{"op": "query", "operation": op} for op in (
            view["activity"]["operation"], view["activity"]["operation"], view["history"]["task"]["operation"],
            view["plan"]["operation"], view["note"]["operation"], view["activity"]["operation"])])
        self.assertEqual(trace[-1], {"event": "decision", "choice": "rest", "reason": "no-pending", "boot": boot,
                         "plan_operation": view["plan"]["operation"], "note_operation": view["note"]["operation"]})

    def test_completed_note_and_its_receipts_support_zero_write_rest(self):
        self.visit(completed())

    def test_same_init_recognizes_a_different_completed_page_and_quote(self):
        self.visit(completed(3))

    def test_guest_refuses_quote_from_the_wrong_page(self):
        view = completed()
        view["note"]["quote"] = "A skiff crossed the river."
        with self.assertRaisesRegex(ValueError, "Unexpected guest protocol"):
            self.visit(view)

    def test_guest_refuses_note_bound_to_another_plan(self):
        view = completed()
        view["note"]["plan_operation"] = uuid.uuid4().hex
        with self.assertRaisesRegex(ValueError, "Unexpected guest protocol"):
            self.visit(view)

    def test_read_only_grant_cannot_run_an_unfinished_plan(self):
        view = completed()
        view["generation"], view["note"] = 3, None
        with self.assertRaisesRegex(ValueError, "requires completed private work"):
            self.visit(view)

    def test_same_init_preserves_prior_plan_and_due_note_actions(self):
        with patch.object(active, "HERE", self.folder):
            active.FollowupGuestTests().exercise(["East", "Long Road", "East Sea"], ["One.", "Two.", "Three."], 1)

    def test_same_init_preserves_prior_choice_to_rest(self):
        with patch.object(active, "HERE", self.folder):
            active.FollowupGuestTests().exercise(["Too long for one page"] * 3, ["One.", "Two.", "Three."], None)


if __name__ == "__main__":
    unittest.main()
