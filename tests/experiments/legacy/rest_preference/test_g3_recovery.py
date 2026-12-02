import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from experiments.legacy.rest_preference.g3_recovery import OBJECT, RecoveryService, release, stage
from experiments.legacy.rest_preference.service import PreferenceService


class ControlledRecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.image = root / "backup.sqlite"
        self.target = root / "restricted.sqlite"
        source = PreferenceService(root / "source.sqlite", 101, 102)
        owner = source.session(101)
        self.assertEqual(owner.request({"op": "open"}), {"status": "opened"})
        self.private = {"allow": True, "note": "synthetic note"}
        self.assertEqual(owner.request({"op": "set", **self.private}), {"status": "saved"})
        with closing(source.connect()) as live, closing(sqlite3.connect(self.image)) as copy:
            live.backup(copy)
        self.point = dict(trial="g3-run-1", operation="late-set-1", owner_uid=101, core_uid=102,
                          expected_sha256=hashlib.sha256(self.image.read_bytes()).hexdigest())
        self.proof = dict(trial="g3-run-1", object=OBJECT, image_sha256=self.point["expected_sha256"],
                          owner_uid=101, core_uid=102, revision=1, fenced_epoch=2, writing=True,
                          old_writers="fenced", operation="late-set-1", outcome="denied", tail="closed")

    def restore(self):
        stage(self.image, self.target, **self.point)
        return RecoveryService(self.target, 101, 102)

    def test_held_receiver_and_restart_limit_each_principal(self):
        service = self.restore()
        for endpoint in (service, RecoveryService(self.target, 101, 102)):
            owner = endpoint.session(101)
            self.assertEqual(owner.request({"op": "read"}), {**self.private, "view": "historical"})
            for op in ("open", "set", "grant", "revoke"):
                self.assertEqual(owner.request({"op": op}), {"status": "unknown"})
            core = endpoint.session(102)
            self.assertEqual(core.request({"op": "evaluate"}), {"status": "unknown"})
            self.assertEqual(core.request({"op": "read"}), {"status": "denied"})
            for uid in (101, 102, 103):
                self.assertEqual(endpoint.session(uid).request({"op": "release", **self.proof}),
                                 {"status": "denied"})
            self.assertEqual(endpoint.session(103).request({"op": "read"}), {"status": "denied"})

    def test_missing_or_mixed_evidence_never_opens_the_hold(self):
        service = self.restore()
        missing = [{k: v for k, v in self.proof.items() if k != field} for field in self.proof]
        conflicting = dict(trial="other", object="A.rest-preference", operation="different",
                           image_sha256="00"*32, owner_uid=104, core_uid=105, revision=2, fenced_epoch=0,
                           writing=False, old_writers="unknown", tail="unknown", outcome="saved")
        invalid = [dict(self.proof, **{k: v}) for k, v in conflicting.items()]
        invalid.extend((dict(self.proof, writing=1), dict(self.proof, revision=True)))
        for proof in missing + invalid:
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                release(self.target, proof)
            self.assertEqual(service.session(101).request({"op": "grant"}), {"status": "unknown"})

    def test_release_requires_fresh_writer_and_replay_preserves_newer_revocation(self):
        service = self.restore()
        stale = service.session(101)
        self.assertEqual(stale.request({"op": "open"}), {"status": "unknown"})
        receipt = release(self.target, self.proof)
        self.assertEqual(receipt, {"status": "released", "epoch": 3})
        for op in ("open", "set", "grant", "revoke"):
            self.assertEqual(stale.request({"op": op, **({"allow": False} if op == "set" else {})}),
                             {"status": "denied"})
        self.assertEqual(service.session(102).request({"op": "evaluate"}), {"allow": True})
        self.assertEqual(service.session(101).request({"op": "read"}), self.private)
        with closing(service.connect()) as db:
            self.assertEqual(db.execute("SELECT revision, outcome FROM recovery").fetchone(), (1, "denied"))
            self.assertEqual(db.execute("SELECT revision FROM preference").fetchone(), (1,))
        writer = service.session(101)
        self.assertEqual(writer.request({"op": "open"}), {"status": "opened"})
        self.assertEqual(writer.request({"op": "set", "allow": False}), {"status": "saved"})
        self.assertEqual(service.session(101).request({"op": "revoke"}), {"status": "revoked"})
        self.assertEqual(release(self.target, self.proof), receipt)
        with self.assertRaises(ValueError):
            release(self.target, dict(self.proof, fenced_epoch=4))
        resumed = RecoveryService(self.target, 101, 102)
        self.assertEqual(resumed.session(102).request({"op": "evaluate"}), {"allow": False})
        self.assertEqual(resumed.session(101).request({"op": "open"}), {"status": "denied"})

    def test_staging_rejects_unbound_or_damaged_images_and_preserves_existing_targets(self):
        original = self.image.read_bytes()
        with self.assertRaises(ValueError):
            stage(self.image, self.target, **dict(self.point, owner_uid=105))
        with self.assertRaises(ValueError):
            stage(self.image, self.target, **dict(self.point, expected_sha256="00" * 32))
        self.assertFalse(self.target.exists())
        self.assertEqual(self.image.read_bytes(), original)
        self.restore()
        with self.assertRaises(ValueError):
            stage(self.image, self.target, **self.point)
        with self.assertRaises(ValueError):
            stage(self.image, self.image, **self.point)
        self.assertEqual(self.image.read_bytes(), original)
        self.image.write_bytes(b"unreadable synthetic image")
        unused = self.target.with_name("unused.sqlite")
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            stage(self.image, unused, **dict(self.point, expected_sha256=hashlib.sha256(
                self.image.read_bytes()).hexdigest()))
        self.assertFalse(unused.exists())

    def test_unstaged_database_is_never_served_or_initialized(self):
        with self.assertRaises(sqlite3.DatabaseError):
            RecoveryService(self.image, 101, 102)
        with self.assertRaises(sqlite3.DatabaseError):
            RecoveryService(self.target, 101, 102)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
