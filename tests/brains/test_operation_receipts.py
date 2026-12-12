"""Stable receipts for completed work without repeated connection snapshots."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch

from reef.brains._impl import transcripts
from tests.brains import test_manager as fixtures


class OperationReceiptTests(unittest.TestCase):
    setUp = fixtures.BrainManagerTests.setUp
    close_managers = fixtures.BrainManagerTests.close_managers
    open_session = fixtures.BrainManagerTests.open_session
    command = fixtures.BrainManagerTests.command
    bind = fixtures.BrainManagerTests.bind
    wait_state = fixtures.BrainManagerTests.wait_state
    open_brain = fixtures.BrainManagerTests.open_brain

    def test_repeated_profile_fits_without_losing_the_original_binding_receipt(self):
        connection = replace(self.connection, model="树" * 200)
        session = self.open_session(connections=[connection], transcript_retention_seconds=60)
        original = self.bind(session)
        self.assertEqual(original["status"], "known", original)
        for generation in range(1, 140):
            self.assertEqual(self.bind(session, expected_generation=generation)["status"], "known")
        base = {"member_id": self.member_id, "generation": 140}
        session.execute("brains", self.command("open", base))
        self.wait_state(session, {"ready"})
        # One turn plus room for the proofs, too little for 140 full JSON snapshots.
        with patch.object(transcripts, "MANAGER_BYTES", transcripts.MANAGER_TURN_BYTES + 224 * 1024):
            work = session.execute("brains", self.command("submit", {**base, "prompt": "Still here"}))
            self.assertEqual(work["status"], "known", work)
            self.wait_state(session, {"completed"})
        self.managers[-1].close()
        fresh = self.open_session()
        self.assertEqual(fresh.lookup(original["operation"]), original)
        self.assertEqual(original["result"]["brain"]["connection"]["model"], "树" * 200)

    def test_completed_receipts_survive_legacy_upgrade_and_rebinding(self):
        self.open_brain()
        base = {"member_id": self.member_id, "generation": 1}
        old = self.command("submit", {**base, "prompt": "Older task"})
        reference = self.session.execute("brains", old)["operation"]
        self.wait_state(self.session, {"completed"})
        original = self.session.lookup(reference)
        self.managers[-1].close()
        # Model an existing v1 journal with a full JSON receipt.
        with closing(sqlite3.connect(self.brain_root / "brains.sqlite")) as db, db:
            db.execute("UPDATE operations SET result=? WHERE operation_id=?",
                       (json.dumps(original["result"]), old["operation_id"]))
        session = self.open_session()
        self.assertEqual(session.lookup(reference), original)
        session.execute("brains", self.command("submit", {**base, "prompt": "New work"}))
        self.wait_state(session, {"completed"})
        self.assertEqual(self.backend.calls[-1][1].history[0]["content"], "Older task")
        self.assertEqual(self.bind(session, expected_generation=1)["status"], "known")
        fresh = self.open_session()
        self.assertEqual(fresh.execute("brains", old), original)
        self.assertEqual(fresh.lookup(reference), original)
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit", "submit"])
        with closing(sqlite3.connect(self.brain_root / "brains.sqlite")) as db:
            size = db.execute("SELECT length(result) FROM operations WHERE operation_id=?",
                              (old["operation_id"],)).fetchone()[0]
        self.assertLess(size, len(json.dumps(original["result"])) // 2)

    def test_missing_receipt_profile_never_substitutes_a_newer_route_or_dispatches(self):
        self.open_brain()
        work = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "One effect"})
        reference = self.session.execute("brains", work)["operation"]
        self.wait_state(self.session, {"completed"})
        self.managers[-1].close()
        with closing(sqlite3.connect(self.brain_root / "brains.sqlite")) as db, db:
            db.execute("DELETE FROM receipt_profiles")
        fresh = self.open_session(connections=[replace(self.connection, model="other")])
        self.assertEqual(self.bind(fresh, expected_generation=1)["status"], "known")
        self.assertEqual(fresh.lookup(reference)["status"], "unknown")
        self.assertEqual(fresh.execute("brains", work)["status"], "unknown")
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_corrupt_shared_profile_does_not_lose_an_independent_new_outcome(self):
        self.open_brain()
        with closing(sqlite3.connect(self.brain_root / "brains.sqlite")) as db, db:
            db.execute("UPDATE receipt_profiles SET profile='{}'")
        work = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "One task"})
        reference = self.session.execute("brains", work)["operation"]
        self.managers[-1].close()
        fresh = self.open_session()
        observed = fresh.lookup(reference)
        self.assertEqual(observed["result"]["operation_state"], "completed")
        self.assertEqual(fresh.execute("brains", work), observed)
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_a_finished_open_receipt_survives_uncertain_session_recovery(self):
        self.bind()
        base = {"generation": 1, "member_id": self.member_id}
        command = self.command("open", base)
        ref = self.session.execute("brains", command)["operation"]
        self.wait_state(self.session, {"ready"})
        original = self.session.lookup(ref)
        self.backend.resume_state = "unknown"
        retry = self.session.execute("brains", self.command("resume", base))
        self.managers[-1].close()
        fresh = self.open_session()
        self.assertEqual(fresh.lookup(retry["operation"])["result"]["operation_state"], "unknown")
        self.assertEqual(fresh.lookup(ref), original)
        self.assertEqual(fresh.execute("brains", command), original)
        self.assertEqual(fresh.execute("brains", self.command("submit", {**base, "prompt": "Too soon"}))
                         ["reason"], "session_not_ready")

    def test_delayed_duplicate_cannot_mask_a_lost_settlement(self):
        self.open_brain()
        reserved, release = threading.Event(), threading.Event()

        def pause_first(event):
            if event == "reserved" and not reserved.is_set():
                reserved.set()
                if not release.wait(5):
                    raise TimeoutError("Duplicate barrier expired")
            if event == "backend_returned":
                raise sqlite3.OperationalError("Simulated write failure")

        session = self.open_session(checkpoint=pause_first)
        work = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Only once"})
        with ThreadPoolExecutor(max_workers=1) as pool:
            delayed = pool.submit(session.execute, "brains", work)
            try:
                self.assertTrue(reserved.wait(3))
                ref = session.execute("brains", work)["operation"]
                self.wait_state(session, {"unknown"})
            finally:
                release.set()
            self.assertEqual(delayed.result()["operation"], ref)
        self.managers[-1].close()
        self.assertEqual(session.lookup(ref)["result"]["operation_state"], "unknown")
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_legacy_snapshots_can_shrink_before_charging_the_next_transcript(self):
        session = self.open_session(transcript_retention_seconds=60)
        with closing(sqlite3.connect(self.brain_root / "brains.sqlite")) as db:
            for generation in range(24):
                old = self.bind(session, expected_generation=generation)
                with db:
                    db.execute("UPDATE operations SET result=? WHERE operation_id=?",
                               (json.dumps(old["result"]), old["operation"]["operation_id"]))
        base = {"member_id": self.member_id, "generation": 24}
        session.execute("brains", self.command("open", base))
        self.wait_state(session, {"ready"})
        # A later turn needs more physical headroom than this small logical
        # fixture. The legacy receipts should still shrink on an admission attempt.
        work = self.command("submit", {**base, "prompt": "First turn"})
        with patch.object(transcripts, "MANAGER_BYTES", transcripts.MANAGER_TURN_BYTES + 21 * 1024):
            submitted = session.execute("brains", work)
            self.assertEqual(submitted["reason"], "event_storage_unavailable")
        self.assertEqual(session.lookup(old["operation"]), old)
        with closing(sqlite3.connect(self.brain_root / "brains.sqlite")) as db:
            size = db.execute("SELECT length(result) FROM operations WHERE operation_id=?",
                              (old["operation"]["operation_id"],)).fetchone()[0]
        self.assertLess(size, len(json.dumps(old["result"])) // 2)
        self.assertEqual(session.execute("brains", work)["status"], "known")
        self.wait_state(session, {"completed"})
