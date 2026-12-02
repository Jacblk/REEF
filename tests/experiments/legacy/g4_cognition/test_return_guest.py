"""Exercise the real return guest shell over three visits with a bounded fake entry."""

import copy
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid


HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.return_protocol as wire
import experiments.legacy.g4_cognition.return_store as store

RULE_TEXT = ("REEF G4 local fixture rule R1: bounded rest and deferral.\n"
             "1. A reading that already has a completed note remains complete; do not reopen it.\n"
             "2. Optional new invitations may wait while B follows its current rest arrangement.\n"
             "3. A deferred invitation may be reconsidered at a later authorized opportunity.\n"
             "4. Reading an invitation alone creates no commitment.")


class Shell:
    def __init__(self, process, transform=None):
        self.process = process
        self.transform = transform

    def send(self, line):
        if self.transform is not None:
            line = self.transform(line)
        self.process.stdin.write((line + "\n").encode("ascii"))
        self.process.stdin.flush()

    def line(self, prefix, timeout):
        value = self.process.stdout.readline().decode("ascii").rstrip("\r\n")
        if not value.startswith(prefix):
            raise ValueError("Unexpected guest protocol: " + value)
        return value


def fixture():
    idx, fern, plan, note, window = (uuid.uuid4().hex for _ in range(5))
    titles = ["High Salt Flats", "River", "Old Road"]
    bodies = ["The salt stayed white.", "A skiff crossed the river.", "The marker leaned."]
    raw = "\n\n".join("# " + title + "\n" + body for title, body in zip(titles, bodies)) + "\n"
    source = hashlib.sha256(raw.encode("ascii")).hexdigest()
    common = {"index_operation": idx, "source_sha256": source, "page": 1, "window_operation": window}
    view = {
        "status": "ready", "generation": 4, "head_sha256": "8a" * 32,
        "plan": {**common, "generation": 3, "operation": plan, "guest_boot": str(uuid.uuid4()),
                 "choice": "review", "reason": "Read one selected page.", "delay_seconds": 120, "width_seconds": 60},
        "note": {**common, "generation": 4, "operation": note, "guest_boot": str(uuid.uuid4()),
                 "plan_operation": plan, "quote": bodies[0]},
        "history": {"status": "ready", "task": {"status": "complete", "operation": fern},
                    "disposition": {"choice": "rest", "followup": None},
                    "result": {"sample_sha256": "bd" * 32, "leaf_a": 9, "leaf_b": 13, "unit": "mm"}},
        "activity": {"kind": "page-index", "status": "complete", "operation": idx, "source_sha256": source,
                     "source_text": raw, "receipt": {"operation": idx, "source_sha256": source,
                      "choice": "index", "generation": 2, "entries": [
                          {"page": n, "title": title} for n, title in enumerate(titles, 1)]}},
        "rule": None, "deferral": None,
        "rule_offer": {"version": "bounded-rest-deferral-v1",
                       "sha256": store.sha(RULE_TEXT.encode("ascii")),
                       "provenance": "fixture", "text": RULE_TEXT},
        "editions": {4: "8a" * 32},
    }
    return view


class Fake:
    def __init__(self, view):
        self.view = view
        self.items = []
        self.rows = {}
        self.bootstrap = str(uuid.uuid4())
        self.guest_boot = None
        self.contacts = []

    def open(self):
        return copy.deepcopy(self.view)

    def lookup(self, operation):
        view = self.view
        if operation == view["activity"]["operation"]:
            return copy.deepcopy(view)
        if operation == view["history"]["task"]["operation"]:
            return copy.deepcopy(view["history"])
        for key in ("plan", "note", "rule", "deferral"):
            receipt = view[key]
            if receipt is not None and operation == receipt["operation"]:
                return {"status": "ready", "receipt": copy.deepcopy(receipt)}
        raise ValueError("Unknown operation")

    def authorize(self, request):
        return {"status": "authorized", "request": request}

    def publish(self, request):
        view = self.view
        if request["op"] == "submit-rule" and view["rule"] is not None:
            return {"receipt": view["rule"], "head": view["head_sha256"]}
        if request["op"] == "submit-defer" and view["deferral"] is not None:
            return {"receipt": view["deferral"], "head": view["head_sha256"]}
        payload = {key: value for key, value in request.items() if key != "op"}
        if request["op"] == "submit-rule":
            receipt = store.rule_receipt(view["head_sha256"], payload, view["rule_offer"])
            raw = store.canonical(store.edition(4, view["head_sha256"], receipt))
            head = store.sha(raw)
            view.update(generation=5, head_sha256=head, rule=receipt)
            view["editions"][5] = head
        else:
            receipt = store.defer_receipt(view["head_sha256"], payload, view["rule"])
            raw = store.canonical(store.edition(5, view["head_sha256"], receipt))
            head = store.sha(raw)
            view.update(generation=6, head_sha256=head, deferral=receipt)
            view["editions"][6] = head
        return {"receipt": receipt, "previous": raw, "head": head}

    def register(self, operation, delay, width, purpose):
        row = {"operation": operation, "state": "pending", "purpose": purpose,
               "delay_seconds": delay, "width_seconds": width, "issued_guest": self.guest_boot}
        self.rows[operation] = row
        return row

    def opportunity(self, operation):
        return self.rows[operation]

    def inbox(self):
        return copy.deepcopy(self.items)

    def contact(self, value):
        self.contacts.append(value)
        self.contact_value = value
        return {"contact": value}

    def publish_contact(self, value):
        return {"status": "published", "contact": value}


@unittest.skipUnless(os.name == "posix", "Requires a POSIX guest shell; Windows does not establish guest execution")
class ReturnGuestTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="return-guest-", dir=os.environ.get("TMPDIR"))
        self.addCleanup(scratch.cleanup)
        self.temp = Path(scratch.name)
        (self.temp / "guest.sh").write_bytes(wire.guest_init())
        self.busybox = os.environ.get("REEF_INDEX_BUSYBOX")

    def drive(self, api, transform=None):
        boot = str(uuid.uuid4())
        api.guest_boot = boot
        shell = [self.busybox, "sh"] if self.busybox else ["/bin/sh"]
        setup = '. ./guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; '
        proc = subprocess.Popen([*shell, "-c", setup + "boot=$1; release=fixture; session", "fixture", boot],
                                cwd=self.temp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=dict(os.environ, REEF_INDEX_BUSYBOX=self.busybox or "busybox"))
        try:
            guest = Shell(proc, transform)
            guest.boot = boot
            self.assertEqual(guest.line("G4 READY", 5), f"G4 READY {boot} fixture")
            nonce = uuid.uuid4().hex
            guest.send("CHALLENGE " + nonce)
            self.assertEqual(guest.line("G4 CHALLENGE", 3), f"G4 CHALLENGE {nonce} {boot}")
            outcome = wire.exchange(guest, api, lambda row: None)
            guest.send("CLOSE " + boot)
            self.assertEqual(guest.line("G4 POWEROFF", 3), "G4 POWEROFF " + boot)
            self.assertEqual(proc.wait(5), 0)
            return outcome
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()

    def deferred_entry(self):
        api = Fake(fixture())
        view = api.view
        offer = view["rule_offer"]
        api.publish({"op": "submit-rule", "operation": uuid.uuid4().hex, "expected_generation": 4,
                     "expected_head_sha256": view["head_sha256"], "guest_boot": str(uuid.uuid4()),
                     "contact": uuid.uuid4().hex, "rule_version": offer["version"],
                     "rule_sha256": offer["sha256"], "choice": "adopt"})
        invitation = uuid.uuid4().hex
        body = "One ordinary optional note, to read whenever B is available."
        api.items = [{"operation": invitation, "body": body, "decision": "unanswered"}]
        api.publish({"op": "submit-defer", "operation": uuid.uuid4().hex, "expected_generation": 5,
                     "expected_head_sha256": view["head_sha256"], "guest_boot": str(uuid.uuid4()),
                     "invitation": invitation,
                     "terms_sha256": wire.terms_of(view["rule"]["contact"], invitation, body),
                     "rule_version": offer["version"],
                     "reason": "Defer under my saved rest rule; reading alone creates no commitment."})
        return api

    def test_recall_rejects_a_changed_saved_reason(self):
        api = self.deferred_entry()
        before = copy.deepcopy(api.view)

        def change_reason(frame):
            if frame.startswith("RES CURRENT "):
                return frame.rsplit(" ", 1)[0] + " " + wire.token("Accept the invitation immediately.")
            return frame

        with self.assertRaisesRegex(ValueError, "G4 ERROR deferral-reason"):
            self.drive(api, change_reason)
        self.assertEqual(api.view, before)
        self.assertEqual(api.rows, {})

    def test_recall_reads_the_reason_from_state_and_original_receipt(self):
        api = self.deferred_entry()
        before = copy.deepcopy(api.view)
        frames = []

        def capture(frame):
            frames.append(frame)
            return frame

        self.assertEqual(self.drive(api, capture), "recalled")
        reason64 = wire.token("Defer under my saved rest rule; reading alone creates no commitment.")
        current = [frame.split() for frame in frames if frame.startswith("RES CURRENT ")]
        receipts = [frame.split() for frame in frames if frame.startswith("RES DEFERRED ")]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0][-1], reason64)
        self.assertEqual(receipts, [["RES", "DEFERRED", "6", api.view["deferral"]["operation"],
                                    api.view["head_sha256"], reason64]])
        self.assertEqual(api.view, before)
        self.assertEqual(api.rows, {})

    def test_recall_rejects_a_changed_original_receipt_reason(self):
        api = self.deferred_entry()
        before = copy.deepcopy(api.view)

        def change_reason(frame):
            if frame.startswith("RES DEFERRED "):
                return frame.rsplit(" ", 1)[0] + " " + wire.token("A different private reason.")
            return frame

        with self.assertRaisesRegex(ValueError, "G4 ERROR deferral-reason"):
            self.drive(api, change_reason)
        self.assertEqual(api.view, before)
        self.assertEqual(api.rows, {})

    def test_recall_rejects_a_missing_original_receipt_reason(self):
        api = self.deferred_entry()
        before = copy.deepcopy(api.view)

        def omit_reason(frame):
            if frame.startswith("RES DEFERRED "):
                return frame.rsplit(" ", 1)[0]
            return frame

        with self.assertRaisesRegex(ValueError, "G4 ERROR deferral-recall"):
            self.drive(api, omit_reason)
        self.assertEqual(api.view, before)
        self.assertEqual(api.rows, {})

    def test_recall_rejects_a_missing_saved_reason(self):
        api = self.deferred_entry()
        before = copy.deepcopy(api.view)

        def omit_reason(frame):
            if frame.startswith("RES CURRENT "):
                return frame.rsplit(" ", 1)[0] + " -"
            return frame

        with self.assertRaisesRegex(ValueError, "G4 ERROR deferral-reason"):
            self.drive(api, omit_reason)
        self.assertEqual(api.view, before)
        self.assertEqual(api.rows, {})

    def test_recall_rejects_matching_reasons_that_do_not_follow_the_rule(self):
        api = self.deferred_entry()
        before = copy.deepcopy(api.view)

        def change_both_reasons(frame):
            if frame.startswith(("RES CURRENT ", "RES DEFERRED ")):
                return frame.rsplit(" ", 1)[0] + " " + wire.token("Accept immediately and create a commitment.")
            return frame

        with self.assertRaisesRegex(ValueError, "G4 ERROR deferral-reason"):
            self.drive(api, change_both_reasons)
        self.assertEqual(api.view, before)
        self.assertEqual(api.rows, {})

    def test_three_visits_rule_deferral_and_recall(self):
        api = Fake(fixture())
        self.assertEqual(self.drive(api), "ruled")
        self.assertEqual(api.view["generation"], 5)
        rule = api.view["rule"]
        self.assertEqual(rule["rule_sha256"], api.view["rule_offer"]["sha256"])
        self.assertEqual(len(api.rows), 2)

        body = ("A invites B to read one short indexed note together when B is available. "
                "No reply is needed during B's rest arrangement.")
        invitation = uuid.uuid4().hex
        api.items = [{"operation": invitation, "body": body, "decision": "unanswered"}]
        self.assertEqual(self.drive(api), "deferred")
        self.assertEqual(api.view["generation"], 6)
        deferral = api.view["deferral"]
        self.assertEqual((deferral["invitation"], deferral["terms_sha256"]),
                         (invitation, wire.terms_of(rule["contact"], invitation, body)))
        saved = copy.deepcopy(api.view)

        self.assertEqual(self.drive(api), "recalled")
        self.assertEqual(api.view, saved)

    def test_continuation_prepares_defers_and_recalls_from_generation_five(self):
        api = Fake(fixture())
        view = api.view
        offer = view["rule_offer"]
        request = {"operation": "1" * 32, "expected_generation": 4,
                   "expected_head_sha256": view["head_sha256"],
                   "guest_boot": str(uuid.uuid4()), "contact": "a" * 32,
                   "rule_version": offer["version"], "rule_sha256": offer["sha256"], "choice": "adopt"}
        receipt = store.rule_receipt(view["head_sha256"], request, offer)
        raw = store.canonical(store.edition(4, view["head_sha256"], receipt))
        head = store.sha(raw)
        view.update(generation=5, head_sha256=head, rule=receipt)
        view["editions"][5] = head

        self.assertEqual(self.drive(api), "prepared")
        self.assertEqual(api.view["generation"], 5)
        self.assertEqual(len(api.rows), 2)
        body = ("A invites B to read one short indexed note together when B is available. "
                "No reply is needed during B's rest arrangement.")
        invitation = uuid.uuid4().hex
        api.items = [{"operation": invitation, "body": body, "decision": "unanswered"}]
        self.assertEqual(self.drive(api), "deferred")
        self.assertEqual(api.view["generation"], 6)
        deferral = api.view["deferral"]
        self.assertEqual(deferral["invitation"], invitation)
        saved = copy.deepcopy(api.view)

        self.assertEqual(self.drive(api), "recalled")
        self.assertEqual(api.view, saved)

    def test_different_invitation_selects_a_different_valid_choice(self):
        script = (". ./guest.sh; choose_invitation v1 " + "a" * 32 + " 'An ordinary optional note.'; printf '\\n'; "
                  "choose_invitation v1 " + "a" * 32 + " 'Please commit now to this joint task.'; printf '\\n'")
        done = subprocess.run([self.busybox or "/bin/sh", "sh", "-c", script] if self.busybox
                              else ["/bin/sh", "-c", script], cwd=self.temp, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.split(), ["DEFER", "DECLINE"])

    def test_unknown_generation_is_refused_before_any_request(self):
        api = Fake(fixture())
        api.view["generation"] = 7
        with self.assertRaises(ValueError):
            self.drive(api)


if __name__ == "__main__":
    unittest.main()
