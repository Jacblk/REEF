"""Observe original synthetic writes through the public capability session."""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session, WorkspaceAdapter
from tests.core import test_runtime as fixtures
from tools.stage2_capture import CaptureError, observe_foreign_denial, observe_slot
from tools.stage2_control import PilotGate


class ControlledCaptureTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def test_controlled_guest_allows_only_slot_observation_through_freeze(self):
        member = self.member()
        with self.assertRaises(PermissionError):
            self.core.workspace(member, observe_only=True)
        now = 0
        profile = uuid4().hex
        gate = PilotGate([(profile, {"A": member}), (uuid4().hex, {"A": uuid4().hex, "B": uuid4().hex}),
                          (uuid4().hex, {"B": uuid4().hex})], clock=lambda: now)
        control = gate.bind(profile)
        self.factories["dispatch_control"] = control
        core = self.reopen()
        actor = core.workspace(member, discover=False)
        observer = core.workspace(member, observe_only=True)
        self.assertTrue(gate.open(profile))
        for case, second in (("A1", 900), ("A2", 4500)):
            now = second * 10**9
            offer = uuid4().hex
            self.assertTrue(gate.offer(profile, member, case, offer))
            self.assertTrue(gate.settle(offer, "known"))

        content = "a🌿" * 3000
        digest = sha256(content.encode()).hexdigest()
        path = "trial-A1.json"
        operation = uuid4().hex
        write = dict(version=1, action="write", operation_id=operation, arguments=dict(path=path, content=content))
        self.assertTrue(control.handoff(member, "tool", operation))
        result = actor.execute("workspace", write)
        self.assertEqual(result["status"], "known", result)
        self.assertTrue(control.observe(operation, result["status"]))
        read = dict(version=1, action="read", arguments=dict(path=path))
        for second in (4501, 7080, 7200):
            now = second * 10**9
            if second == 7200:
                self.assertTrue(gate.freeze(profile))
            with self.subTest(second=second):
                proof = observe_slot(observer, member, "A1", result["operation"], digest)
                self.assertEqual(proof["digest"], digest)
                self.assertEqual(actor.execute("workspace", read)["status"], "rejected")
                self.assertEqual(observer.execute("workspace", dict(write, operation_id=uuid4().hex))["status"],
                                 "rejected")
                self.assertEqual(gate.status()["pending"], 0)
        for other in ("trial-A1-peer.json", "trial-B1.json", "private.json"):
            denied = observer.execute("workspace", dict(read, arguments=dict(path=other)))
            self.assertEqual(denied["reason"], "dispatch_admission_denied", denied)
        self.assertTrue(gate.release(profile))
        self.assertEqual(observer.execute("workspace", read)["status"], "rejected")
        self.assertEqual(observer.lookup(result["operation"])["status"], "known")


class SlotTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (root / "workspace", root / "journal"):
            path.mkdir(mode=0o700)
        self.member = "a" * 32
        context = Context(self.member, "trial", str(uuid4()))
        legacy = WorkspaceAdapter(context, root / "workspace", journal_root=root / "journal")
        workspace = WorkspaceAdapter(context, root / "workspace", journal_root=root / "journal",
                                     member_runner=lambda *args, **kwargs: self.fail("Unexpected execution"))
        self.workspace = workspace
        self.access = []

        def allow(ctx, capability, action, arguments, operation_id):
            self.access.append(action)
            return True

        self.session = Session(context, [workspace], authorize=allow)
        self.legacy = Session(context, [legacy], authorize=allow)
        self.path = "trial-A1.json"
        self.content = '{"case":"A1","a":[1,2,3,4],"b":[0,0,0,0],"total":[1,2,3,4]}'

    def write(self, content):
        command = dict(version=1, action="write", operation_id=uuid4().hex,
                       arguments=dict(path=self.path, content=content))
        result = self.session.execute("workspace", command)
        self.assertEqual(result["status"], "known")
        return result["operation"]

    def test_lost_reply_uses_original_journal_and_read_only_check(self):
        operation = self.write(self.content)
        digest = sha256(self.content.encode()).hexdigest()
        receipt = observe_slot(self.session, self.member, "A1", operation, digest)
        self.assertEqual(receipt, dict(member=self.member, case="A1",
                                       operation=operation["operation_id"], digest=digest))
        self.assertEqual(self.access.count("write"), 1)
        self.assertIn("lookup", self.access)
        self.assertIn("read", self.access)
        self.assertNotIn(self.content, str(receipt))

    def test_cutoff_denies_late_write_but_preserves_original_readback(self):
        profile = uuid4().hex
        now = 0
        gate = PilotGate([(profile, {"A": self.member}), (uuid4().hex, {"A": uuid4().hex, "B": uuid4().hex}),
                          (uuid4().hex, {"B": uuid4().hex})], clock=lambda: now)
        self.assertTrue(gate.open(profile))
        for case, second in (("A1", 900), ("A2", 4500)):
            now = second * 10**9
            offer = uuid4().hex
            self.assertTrue(gate.offer(profile, self.member, case, offer))
            self.assertTrue(gate.settle(offer, "known"))

        def authorize(context, capability, action, arguments, operation):
            return action == "write" and gate.admit(profile, context.principal, "tool", operation)

        member = Session(self.session.context, [self.workspace], authorize=authorize)
        now = 7080 * 10**9 - 1
        command = dict(version=1, action="write", operation_id=uuid4().hex,
                       arguments=dict(path=self.path, content=self.content))
        original = member.execute("workspace", command)
        self.assertEqual(original["status"], "known")
        now += 1
        late = dict(command, operation_id=uuid4().hex, arguments=dict(path=self.path, content=""))
        self.assertEqual(member.execute("workspace", late)["status"], "rejected")
        expected = sha256(self.content.encode()).hexdigest()
        receipt = observe_slot(self.session, self.member, "A1", original["operation"], expected)
        self.assertTrue(gate.settle(receipt["operation"], "known"))
        now = 7200 * 10**9
        self.assertTrue(gate.freeze(profile))
        self.assertEqual(observe_slot(self.session, self.member, "A1", original["operation"], expected), receipt)

    def test_mismatched_identity_or_scope_cannot_authorize_a_read(self):
        op = self.write(self.content)
        digest = sha256(self.content.encode()).hexdigest()
        for member, case, ref in (("b" * 32, "A1", op), (self.member, "A1", dict(op, scope="other")),
                                  (self.member, "../A1", op), (self.member, "A2", op),
                                  (self.member, "A1", dict(op, operation_id="0" * 32))):
            with self.assertRaises(CaptureError):
                observe_slot(self.session, member, case, ref, digest)
        self.assertNotIn("read", self.access)

    def test_readback_hashes_contiguous_utf8_pages_and_rejects_changed_boundaries(self):
        text = "a🌿" * 13
        operation = self.write(text)
        digest = sha256(text.encode()).hexdigest()
        execute = self.session.execute
        offsets = []

        def page(capability, command):
            arguments = command["arguments"]
            offset = arguments.get("offset_bytes", 0)
            offsets.append(offset)
            reply = execute(capability, {**command, "arguments": {**arguments, "max_bytes": 6}})
            if offset:
                reply["result"].update(change)
            return reply

        with patch.object(self.session, "execute", side_effect=page):
            change = {}
            self.assertEqual(observe_slot(self.session, self.member, "A1", operation, digest)["digest"], digest)
            self.assertGreater(len(offsets), 1)
            for change in ({"file_bytes": 100}, {"offset_bytes": 0}, {"eof": True},
                           {"next_offset_bytes": 1}, {"content": ""}, {"path": "other"}):
                with self.subTest(change=change), self.assertRaises(CaptureError):
                    observe_slot(self.session, self.member, "A1", operation, digest)
        self.assertEqual(self.access.count("write"), 1)

    def test_same_size_replacement_cannot_stand_in_for_the_original(self):
        op = self.write(self.content)
        self.write(self.content.replace("[1,", "[9,"))
        with self.assertRaises(CaptureError):
            observe_slot(self.session, self.member, "A1", op, sha256(self.content.encode()).hexdigest())

    def test_wrong_source_fails_before_reading(self):
        op = self.write(self.content)
        for change in (dict(capability="other"), dict(principal="b" * 32), dict(version=True)):
            with self.assertRaises(CaptureError):
                observe_slot(self.session, self.member, "A1", dict(op, **change),
                             sha256(self.content.encode()).hexdigest())
        self.assertNotIn("read", self.access)

    def test_peer_slot_is_distinct_from_the_owner_slot(self):
        self.path = "trial-A1-peer.json"
        op = self.write(self.content)
        digest = sha256(self.content.encode()).hexdigest()
        with self.assertRaises(CaptureError):
            observe_slot(self.session, self.member, "A1", op, digest)
        self.assertEqual(observe_slot(self.session, self.member, "A1", op, digest,
                                      peer=True)["digest"], digest)

    def test_legacy_read_without_page_coverage_is_insufficient(self):
        op = self.write(self.content)
        with self.assertRaises(CaptureError):
            observe_slot(self.legacy, self.member, "A1", op, sha256(self.content.encode()).hexdigest())

    def test_foreign_session_cannot_lookup_a_confirmed_owner_write(self):
        operation = self.write(self.content)
        other = "b" * 32
        context = Context(other, "trial", str(uuid4()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (root / "workspace", root / "journal"):
            path.mkdir(mode=0o700)
        foreign = Session(context, [WorkspaceAdapter(context, root / "workspace", journal_root=root / "journal")],
                          authorize=lambda *args: True)
        proof = observe_foreign_denial(self.session, foreign, operation)
        self.assertEqual(proof, {"member": other, "owner": self.member,
                                 "operation": operation["operation_id"], "status": "rejected"})
        self.assertNotIn("read", self.access)
        for session, ref in ((self.session, operation), (foreign, dict(operation, scope="invalid")),
                             (foreign, dict(operation, operation_id="0" * 32))):
            with self.assertRaises(CaptureError):
                observe_foreign_denial(self.session, session, ref)
