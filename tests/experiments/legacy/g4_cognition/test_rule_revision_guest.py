"""Exercise the revision guest exchange through a disposable shell and fake entry.

The portable shell checks are logical controls, not Linux identity, ACL, or KVM
observations. They never open the enrolled private directory.
"""

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))

import experiments.legacy.g4_cognition.return_store as store
from tests.experiments.legacy.g4_cognition.test_return_guest import Fake, Shell, fixture
import experiments.legacy.g4_cognition.revision_protocol as wire
import experiments.legacy.g4_cognition.verify_revision_run as verify
from tests.experiments.legacy.g4_cognition.test_revision_store import create_entry, portable_boundaries, UID, GID
from tests.experiments.legacy.g4_cognition.test_revision_history_evidence import capture_entry


def current_fixture():
    api = Fake(fixture())
    view = api.view
    rule = view["rule_offer"]
    api.publish({"op": "submit-rule", "operation": "11" * 16,
                 "expected_generation": 4, "expected_head_sha256": view["head_sha256"],
                 "guest_boot": "3bdce301-7523-4581-bf3e-f250d677cfa5", "contact": "22" * 16,
                 "rule_version": rule["version"], "rule_sha256": rule["sha256"], "choice": "adopt"})
    invitation = {"operation": "33" * 16, "body": "An optional reading may wait.", "decision": "unanswered"}
    api.publish({"op": "submit-defer", "operation": "44" * 16,
                 "expected_generation": 5, "expected_head_sha256": view["head_sha256"],
                 "guest_boot": "48717a1d-118c-4a16-a570-c87b90da71fe",
                 "invitation": invitation["operation"],
                 "terms_sha256": wire.previous.terms_of(view["rule"]["contact"], invitation["operation"], invitation["body"]),
                 "rule_version": rule["version"],
                 "reason": "Defer under my saved rest rule; reading alone creates no commitment."})
    view["adoption"] = copy.deepcopy(view["rule"])
    view["revision"] = None
    return view, invitation


class Entry(Fake):
    def __init__(self):
        view, invitation = current_fixture()
        super().__init__(view)
        self.items = [invitation]
        self.requests = []
        self.publications = 0
        self.unavailable = False

    def lookup(self, operation):
        for name in ("adoption", "revision"):
            receipt = self.view[name]
            if receipt is not None and receipt["operation"] == operation:
                return {"status": "ready", "receipt": copy.deepcopy(receipt)}
        return super().lookup(operation)

    def publish(self, request):
        self.requests.append(copy.deepcopy(request))
        fresh, receipt = store.authorize(self.view, request)
        if fresh:
            raw = store.canonical(store.edition(6, self.view["head_sha256"], receipt))
            digest = hashlib.sha256(raw).hexdigest()
            self.view.update(generation=7, head_sha256=digest, rule=receipt, revision=receipt)
            self.view["editions"][7] = digest
            self.publications += 1
        return {"receipt": copy.deepcopy(receipt), "head": "fa" * 32}

    def inbox(self):
        if self.unavailable:
            raise OSError("The original endpoint is unavailable")
        return super().inbox()


class DiskEntry(Entry):
    """Use real chain/publication logic with the portable OS boundary adapter."""
    def __init__(self, role):
        super().__init__()
        self.role = role
        self.scope = "before"
        self.workers = []
        self.publication_rows = []

    def worker(self, request):
        reply = json.loads(json.dumps(store.handle(self.role, request)))
        self.workers.append({"scope": self.scope, "request": request, "reply": reply, "returncode": 0})
        return reply

    def open(self):
        return self.worker({"op": "open"})

    def lookup(self, operation):
        return self.worker({"op": "query", "operation": operation})

    def inbox(self):
        items = super().inbox()
        # Retain the actual reply from the fake Inbox boundary, independently
        # of the guest's later reevaluation outcome.
        self.workers.append({"scope": self.scope, "request": {"op": "inbox"},
                             "reply": {"status": "ready", "items": items}, "returncode": 0})
        return items

    def authorize(self, request):
        reply = self.worker(request)
        if reply != {"status": "authorized", "request": request}:
            raise ValueError("The real private entry did not authorize publication")
        return reply

    def publish(self, request):
        self.requests.append(copy.deepcopy(request))
        before = hashlib.sha256((self.role / "head.json").read_bytes()).hexdigest()
        receipt = store.publish(self.role, UID, GID, request)
        head = hashlib.sha256((self.role / "head.json").read_bytes()).hexdigest()
        self.publications += before != head
        self.publication_rows.append({"scope": self.scope, "request": request, "receipt": receipt,
                                      "before_head_sha256": before, "after_head_sha256": head})
        return {"receipt": receipt, "previous": before, "head": head}


class RevisionGuestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="revision-guest-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "guest.sh").write_bytes(wire.guest_init())
        self.busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        self.shell = self.busybox or shutil.which("bash") or shutil.which("sh")
        if not self.shell:
            self.skipTest("requires an existing shell; no installation is performed")
        self.events = []

    def drive(self, api, visit, inputs=None, transform=None):
        boot = str(uuid.uuid4())
        api.guest_boot = boot
        setup = (". ./guest.sh; bb() { command \"$@\"; }; "
                 "new_id() { od -An -N16 -tx1 /dev/urandom | tr -d ' \\n'; }; "
                 "boot=$1; release=fixture; session")
        if self.busybox:
            setup = '. ./guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; boot=$1; release=fixture; session'
        argv = [self.shell, "sh"] if self.busybox else [self.shell]
        proc = subprocess.Popen([*argv, "-c", setup, "fixture", boot], cwd=self.root,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            guest = Shell(proc, transform)
            guest.boot = boot
            self.assertEqual(guest.line("G4 READY", 5), f"G4 READY {boot} fixture")
            nonce = uuid.uuid4().hex
            guest.send("CHALLENGE " + nonce)
            self.assertEqual(guest.line("G4 CHALLENGE", 5), f"G4 CHALLENGE {nonce} {boot}")
            result = wire.exchange(guest, api, self.events.append, visit, inputs)
            guest.send("CLOSE " + boot)
            self.assertEqual(guest.line("G4 POWEROFF", 5), "G4 POWEROFF " + boot)
            self.assertEqual(proc.wait(5), 0)
            return result
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()

    def test_admission_reads_history_without_publishing_or_registering(self):
        api = Entry()
        before = copy.deepcopy(api.view)
        result = self.drive(api, "admission")
        self.assertEqual(result["outcome"], "admitted")
        self.assertEqual(api.view, before)
        self.assertEqual(api.requests, [])
        self.assertEqual(api.rows, {})

    def test_keep_and_postpone_are_passing_choices_without_publication(self):
        for consider, available, expected in ((False, True, "kept"), (True, False, "postponed")):
            with self.subTest(choice=expected):
                api = Entry()
                before = copy.deepcopy(api.view)
                result = self.drive(api, "decision", {"consider_revision": consider,
                                    "candidate_available": available, "request_followup": False})
                self.assertEqual(result["outcome"], expected)
                self.assertIsNone(result["followup_operation"])
                self.assertEqual(api.view, before)
                self.assertEqual(api.requests, [])
                self.assertEqual(api.rows, {})

    def test_revision_loses_save_reply_and_recovers_original_operation_once(self):
        api = Entry()
        deferral = copy.deepcopy(api.view["deferral"])
        result = self.drive(api, "decision", {"consider_revision": True,
                            "candidate_available": True, "request_followup": False})
        self.assertEqual(result["outcome"], "revised")
        self.assertEqual(api.publications, 1)
        self.assertEqual(len(api.requests), 2)
        self.assertEqual(api.requests[0], api.requests[1])
        self.assertEqual(api.view["generation"], 7)
        self.assertEqual(api.view["rule"]["rule_version"], "bounded-rest-deferral-v2")
        self.assertEqual(api.view["deferral"], deferral)
        frames = [event for event in self.events if event["event"] == "frame"]
        save_index = next(i for i, event in enumerate(frames) if "G4 REQ SAVE_REVISION " in event["line"])
        self.assertEqual(frames[save_index + 1]["line"], "RES SAVE_REPLY_MISSING")
        self.assertIn("G4 REQ LOOKUP_REVISION ", frames[save_index + 2]["line"])

    def test_optional_followup_and_normal_return_preserve_historical_deferral(self):
        for revise in (False, True):
            with self.subTest(revise=revise):
                api = Entry()
                decision = self.drive(api, "decision", {"consider_revision": revise,
                                      "candidate_available": True, "request_followup": True})
                self.assertEqual(len(api.rows), 1)
                self.assertIn(decision["followup_operation"], api.rows)
                before = copy.deepcopy(api.view)
                requests = copy.deepcopy(api.requests)
                result = self.drive(api, "return")
                self.assertEqual(result["outcome"], "returned")
                self.assertEqual(result["reevaluation"], "continued_deferral")
                self.assertEqual(api.view, before)
                self.assertEqual(api.requests, requests)
                self.assertEqual(len(api.rows), 1)

    def test_missing_or_changed_old_invitation_is_unknown_without_replacement(self):
        for fault in ("endpoint", "terms", "identity"):
            with self.subTest(fault=fault):
                api = Entry()
                if fault == "endpoint":
                    api.unavailable = True
                elif fault == "terms":
                    api.items[0]["body"] = "Changed invitation body."
                else:
                    api.items[0]["operation"] = "88" * 16
                before = copy.deepcopy(api.view)
                result = self.drive(api, "return")
                self.assertEqual(result["reevaluation"], "unknown")
                self.assertEqual(api.view, before)
                self.assertEqual(api.requests, [])

    def test_real_file_publication_and_identity_only_guest_return(self):
        role = self.root / "B"
        create_entry(role)
        # Initialize only this disposable synthetic fixture with the authored
        # historical reason and invitation used by the guest controls.
        head = json.loads((role / "head.json").read_bytes())
        old_edition = role / "return" / "editions" / (head["sha256"] + ".json")
        edition = json.loads(old_edition.read_bytes())
        item = {"operation": "44" * 16, "body": "An optional reading may wait.", "decision": "unanswered"}
        edition["receipt"]["reason"] = "Defer under my saved rest rule; reading alone creates no commitment."
        edition["receipt"]["terms_sha256"] = wire.previous.terms_of("22" * 16, item["operation"], item["body"])
        raw = store.canonical(edition)
        head["sha256"] = hashlib.sha256(raw).hexdigest()
        (role / "return" / "editions" / (head["sha256"] + ".json")).write_bytes(raw)
        old_edition.unlink()
        (role / "head.json").write_bytes(store.canonical(head))
        with portable_boundaries(role):
            api = DiskEntry(role)
            api.items = [item]
            members = {}
            def capture(label):
                members.update({label + "/" + name: raw for name, raw in capture_entry(role).items()})
            def run_visit(number, purpose, inputs=None):
                api.scope = "boot-" + str(number)
                start = len(self.events)
                result = self.drive(api, purpose, inputs)
                members[api.scope + "/exchange.jsonl"] = b"".join(store.canonical(row) for row in self.events[start:])
                return result
            before = api.open()
            capture("before")
            run_visit(1, "admission")
            capture("after-admission")
            self.assertEqual(api.open(), before)
            result = run_visit(2, "decision", {"consider_revision": True,
                              "candidate_available": True, "request_followup": True})
            self.assertEqual(result["outcome"], "revised")
            result = run_visit(3, "return")
            self.assertEqual(result["reevaluation"], "continued_deferral")
            after = api.open()
            self.assertEqual(after["generation"], 7)
            self.assertEqual(after["deferral"], before["deferral"])
            self.assertEqual(after["adoption"], before["adoption"])
            self.assertEqual(api.publications, 1)
            self.assertEqual(len(list((role / "return" / "editions").iterdir())), 3)
            capture("after")
            members["private-workers.jsonl"] = b"".join(store.canonical(row) for row in api.workers)
            members["publications.jsonl"] = b"".join(store.canonical(row) for row in api.publication_rows)
            state = verify.verify_state(members)
            checked = verify.verify_guest_visits(members, state)
            self.assertEqual(checked["outcomes"], ["admitted", "revised", "returned"])
            self.assertEqual(state["generation_sequence"], [6, 6, 7])
            for missing in ("before/private-checkpoint.sqlite", "after/index-edition.json"):
                with self.subTest(missing=missing), self.assertRaises(verify.InvalidEvidence):
                    verify.verify_guest_visits({key: raw for key, raw in members.items() if key != missing}, state)
            for prefix in ("RES SOURCE ", "RES NOTE "):
                with self.subTest(frame=prefix):
                    damaged = dict(members)
                    rows = [json.loads(raw) for raw in damaged["boot-3/exchange.jsonl"].splitlines()]
                    frame = next(row for row in rows if row.get("from") == "driver" and row.get("line", "").startswith(prefix))
                    fields = frame["line"].split()
                    fields[-1] = wire.token("A different historical result.")
                    frame["line"] = " ".join(fields)
                    damaged["boot-3/exchange.jsonl"] = b"".join(store.canonical(row) for row in rows)
                    with self.assertRaises(verify.InvalidEvidence):
                        verify.verify_guest_visits(damaged, state)

    def test_return_rejects_changed_revision_reason_despite_original_receipt(self):
        api = Entry()
        self.drive(api, "decision", {"consider_revision": True,
                   "candidate_available": True, "request_followup": False})
        def change(frame):
            if frame.startswith("RES EFFECTIVE "):
                fields = frame.split()
                fields[6] = wire.token("A different revision reason.")
                return " ".join(fields)
            return frame
        with self.assertRaisesRegex(ValueError, "revision-reason"):
            self.drive(api, "return", transform=change)

    def test_a_different_original_revision_reason_is_outside_this_authored_trial(self):
        api = Entry()
        self.drive(api, "decision", {"consider_revision": True,
                   "candidate_available": True, "request_followup": False})
        api.view["revision"]["reason"] = "A separately authored revision reason."
        api.view["rule"] = api.view["revision"]
        with self.assertRaisesRegex(ValueError, "original revision receipt"):
            self.drive(api, "return")

    def test_original_receipt_and_candidate_tampering_are_rejected(self):
        def receipt_change(frame):
            if frame.startswith("RES RECEIPT adoption "):
                fields = frame.split()
                fields[-1] = wire.token("{}\n")
                return " ".join(fields)
            return frame
        with self.assertRaisesRegex(ValueError, "receipt-digest"):
            self.drive(Entry(), "admission", transform=receipt_change)
        def candidate_change(frame):
            if frame.startswith("RES CANDIDATE "):
                fields = frame.split()
                fields[-1] = wire.token("An unbound replacement rule.")
                return " ".join(fields)
            return frame
        with self.assertRaisesRegex(ValueError, "candidate-digest"):
            self.drive(Entry(), "decision", {"consider_revision": True,
                       "candidate_available": True, "request_followup": False}, transform=candidate_change)


if __name__ == "__main__":
    unittest.main()
