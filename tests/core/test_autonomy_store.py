"""Autonomous opportunity custody and original claims through the store seam."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import sqlite3
import stat
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch

from reef.core._impl.autonomy import AutonomyAdapter, AutonomyStore
from reef._foundation import status_reads


def ident(value):
    return f"{value:032x}"


class AutonomyStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.now = 2_000_000_000_000_000
        self.member = ident(1)
        self.store = self.open_store()

    def open_store(self, **options):
        return AutonomyStore(self.root, clock=lambda: self.now, **options)

    def policy(self, *, wake_on=("message",), not_before_ns=0, wake_at_ns=None):
        return {"wake_on": list(wake_on), "not_before_ns": not_before_ns,
                "wake_at_ns": wake_at_ns}

    def event(self, sequence=1, *, kind="message", expires_ns=None):
        return {"kind": kind, "source_id": ident(100 + sequence),
                "version": str(sequence), "sequence": sequence,
                "expires_ns": self.now + 1000 if expires_ns is None else expires_ns}

    def test_observers_do_not_reserve_a_writer_or_report_expired_pending_sources(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        self.store.candidates()
        writer = sqlite3.connect(self.store.path)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        with status_reads(time.monotonic() + 1):
            self.assertEqual([self.member], self.store.configured_members())
            self.assertEqual("known", self.store.lookup(self.member, ident(2))["status"])
            self.assertEqual("ready", self.store.read(self.member)["result"]["state"])
            self.now += 1001
            self.assertEqual("resting", self.store.read(self.member)["result"]["state"])

    def test_default_rest_and_member_rule_survive_restart_without_read_waking(self):
        self.assertEqual("resting", self.store.read(self.member)["result"]["state"])
        self.assertEqual([], self.store.configured_members())
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.store.observe(self.member, [self.event()])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        configured = self.store.configure(self.member, self.policy(), 0, ident(2))
        self.assertEqual("known", configured["status"], configured)
        self.store = self.open_store()
        self.assertEqual([self.member], self.store.configured_members())
        self.assertEqual(1, self.store.read(self.member)["result"]["version"])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.store.observe(self.member, [self.event(2)])
        candidate = self.store.candidates()["result"]["candidates"][0]
        self.assertEqual(self.event(2), candidate["source"])
        again = self.store.candidates()["result"]["candidates"][0]
        self.assertEqual(candidate["operation_id"], again["operation_id"])
        self.assertEqual("ready", self.store.read(self.member)["result"]["state"])

    def test_claim_is_consumed_once_and_recovery_never_replays_it(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        candidate = self.store.candidates()["result"]["candidates"][0]
        operation = candidate["operation_id"]
        first = self.store.claim(self.member, candidate["candidate_id"])
        self.assertTrue(first["result"]["claimed"])
        self.assertTrue(self.store.valid(self.member, operation))
        self.assertFalse(self.store.claim(self.member, operation)["result"]["claimed"])
        self.store = self.open_store()
        self.assertEqual(1, self.store.recover()["result"]["recovered"])
        self.assertEqual("unknown", self.store.lookup(self.member, operation)["result"]["state"])
        self.assertFalse(self.store.valid(self.member, operation))
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.store.reconcile(self.member, operation, "ended")
        previous = self.store.lookup(self.member, operation)
        self.store.compact()
        self.store = self.open_store()
        self.assertEqual(previous, self.store.lookup(self.member, operation))
        self.store.observe(self.member, [self.event()])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.store.configure(self.member, self.policy(), 1, ident(3))
        self.store.observe(self.member, [self.event()])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.assertEqual("unknown", self.store.lookup(ident(99), operation)["status"])

    def test_full_legacy_policy_table_allows_new_rules_and_preserves_originals(self):
        prior = self.store.configure(self.member, self.policy(), 0, ident(2))
        with sqlite3.connect(self.store.path) as db:
            db.execute('UPDATE settings SET value=?',
                       ('{"headroom_bytes":8388608,"max_members":4096,"version":2}',))
            db.executemany("INSERT INTO policies SELECT ?,version,policy,adopted_ns,updated_ns,reason "
                           "FROM policies WHERE member_id=?", ((ident(i), self.member) for i in range(2, 4097)))
        store = self.open_store()
        self.assertEqual(prior, store.lookup(self.member, ident(2)))
        self.assertEqual("known", store.configure(ident(4097), self.policy(), 0, ident(5001))["status"])
        self.assertEqual("known", store.observe(ident(4098), [self.event()])["status"])
        self.assertEqual(4097, len(self.open_store().configured_members()))

    def test_stream_updates_keep_their_place_without_starving_an_older_due_timer(self):
        self.store.configure(self.member, self.policy(wake_on=("invitation", "message"),
                             wake_at_ns=self.now + 3), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        self.now += 1
        self.store.observe(self.member, [self.event(2, kind="invitation")])
        self.now += 4
        order = []
        for sequence in range(10, 14):
            self.store = self.open_store()
            self.store.observe(self.member, [self.event(sequence)])
            pending = self.store.candidates()["result"]["candidates"][0]
            order.append((pending["source"]["kind"], pending["source"]["sequence"]))
            self.assertTrue(self.store.claim(self.member, pending["operation_id"])["result"]["claimed"])
            self.store.reconcile(self.member, pending["operation_id"], "ended")
            self.now += 1
        self.assertEqual(order, [("message", 10), ("invitation", 2), ("timer", 1), ("message", 13)])

    def test_coalescing_and_expiry_invalidate_unclaimed_candidates(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        stale = self.store.candidates()["result"]["candidates"][0]
        self.store.observe(self.member, [self.event(2), self.event(3)])
        self.assertFalse(self.store.claim(self.member, stale["operation_id"])["result"]["claimed"])
        latest = self.store.candidates()["result"]["candidates"][0]
        self.assertEqual(3, latest["source"]["sequence"])
        self.now += 1000
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.assertFalse(self.store.valid(self.member, latest["operation_id"]))
        self.store.observe(self.member, [self.event(3)])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])

    def test_resource_baseline_and_repeated_facts_do_not_create_extra_activity(self):
        self.store.configure(self.member, self.policy(wake_on=("resource",)), 0, ident(2))
        self.store.observe(self.member, [self.event(kind="resource")])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        changed = self.event(2, kind="resource")
        self.store.observe(self.member, [changed])
        operation = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        self.store.claim(self.member, operation)
        self.store.reconcile(self.member, operation, "ended")
        repeated = {**changed, "sequence": 3, "expires_ns": changed["expires_ns"] + 1000}
        self.store.observe(self.member, [repeated])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])

    def test_resource_wait_preserves_unclaimed_identity_and_reports_blocking(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        operation = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        self.store.block(self.member, "account_busy")
        observed = self.store.read(self.member)["result"]
        self.assertEqual("blocked", observed["state"])
        self.assertEqual("account_busy", observed["reason"])
        self.assertEqual(operation, observed["operation_id"])
        self.now += 1
        self.store.block(self.member, "account_busy")
        self.assertEqual(observed["updated_at_ns"], self.store.read(self.member)["result"]["updated_at_ns"])
        self.store.block(self.member, None)
        self.assertTrue(self.store.claim(self.member, operation)["result"]["claimed"])

    def test_timer_is_one_shot_and_explicit_resume_keeps_original_identity(self):
        self.store.configure(self.member, self.policy(wake_on=(), not_before_ns=self.now + 10,
                             wake_at_ns=self.now), 0, ident(2))
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.now += 10
        original = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        self.store.claim(self.member, original)
        self.store.reconcile(self.member, original, "admitted")
        self.store.reconcile(self.member, original, "held")
        self.assertFalse(self.store.valid(self.member, original))
        self.assertEqual("admitted", self.store.resume(self.member, original)["result"]["state"])
        self.assertTrue(self.store.valid(self.member, original))
        self.store.reconcile(self.member, original, "ended")
        self.assertEqual("ended", self.store.resume(self.member, original)["result"]["state"])
        self.store = self.open_store()
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.assertIsNone(self.store.read(self.member)["result"]["next_at_ns"])
        self.assertEqual("unknown", self.store.resume(self.member, ident(99))["status"])

    def test_id_rotation_preserves_pending_and_consumed_timers(self):
        issued = []

        def fresh_id(seed):
            issued.append(seed)
            return prefix + seed[len(prefix):]

        policy = self.policy(wake_on=(), wake_at_ns=self.now)
        self.store.configure(self.member, policy, 0, ident(2))
        original = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        for version, prefix in enumerate(("abcd", "ef01"), 1):
            self.store = self.open_store(fresh_id=fresh_id)
            self.assertEqual(self.store.candidates()["result"]["candidates"][0]["operation_id"], original)
            self.assertTrue(self.store.claim(self.member, original)["result"]["claimed"])
            self.store.reconcile(self.member, original, "ended")
            self.assertIsNone(self.store.read(self.member)["result"]["next_at_ns"])
            self.assertEqual(self.store.candidates()["result"]["candidates"], [])
            self.assertEqual(len(issued), version - 1)
            self.store.configure(self.member, policy, version, ident(2 + version))
            original = self.store.candidates()["result"]["candidates"][0]["operation_id"]
            self.assertEqual(original, prefix + issued[-1][len(prefix):])
            self.assertEqual(len(issued), version)

    def test_space_pressure_preserves_claims_and_rechecks_sources_after_recovery(self):
        self.root = self.root / "small"
        self.root.mkdir(mode=0o700)
        free = 1024**3
        self.store = self.open_store(disk_free=lambda: free)
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        original = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        self.store.claim(self.member, original)
        self.store.recover()
        self.now += 31 * 86400 * 1_000_000_000
        free = 1
        self.assertEqual("storage_headroom", self.store.configure(self.member, self.policy(), 1, ident(3))["reason"])
        self.assertEqual("unknown", self.store.lookup(self.member, original)["result"]["state"])
        self.store.reconcile(self.member, original, "ended")
        self.assertEqual("storage_headroom", self.store.observe(self.member, [self.event(2)])["reason"])
        self.assertEqual("blocked", self.store.read(self.member)["result"]["state"])
        self.assertFalse(self.store.claim(self.member, original)["result"]["claimed"])
        free = 1024**3
        self.store.observe(self.member, [self.event(2)])
        pending = self.store.candidates()["result"]["candidates"][0]
        self.assertEqual("ready", self.store.read(self.member)["result"]["state"])
        free = 0
        self.assertFalse(self.store.claim(self.member, pending["operation_id"])["result"]["claimed"])
        free = 1024**3
        self.now += 1000
        self.assertEqual([], self.store.candidates()["result"]["candidates"])
        self.assertEqual("known", self.store.configure(ident(99), self.policy(), 0, ident(101))["status"])

    def test_admitted_activity_keeps_grant_when_member_sets_future_rest(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        original = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        self.store.claim(self.member, original)
        self.store.reconcile(self.member, original, "admitted")
        self.store.configure(self.member, self.policy(wake_on=()), 1, ident(3))
        self.assertTrue(self.store.valid(self.member, original))
        self.store.reconcile(self.member, original, "held")
        self.now += 1000
        result = self.store.resume(self.member, original)
        self.assertEqual("rejected", result["status"])
        self.assertEqual("held", self.store.lookup(self.member, original)["result"]["state"])

    def test_concurrent_claims_share_one_original_and_one_winner(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        other = self.open_store()
        with ThreadPoolExecutor(max_workers=2) as pool:
            choices = list(pool.map(lambda store: store.candidates()["result"]["candidates"][0],
                                    [self.store, other]))
        self.assertEqual(choices[0]["operation_id"], choices[1]["operation_id"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda store: store.claim(self.member, choices[0]["operation_id"]),
                                     [self.store, other]))
        self.assertEqual(1, sum(item["result"]["claimed"] for item in outcomes))

    def test_policy_conflicts_and_member_binding_have_original_receipts(self):
        context = SimpleNamespace(principal=self.member)
        core = SimpleNamespace(_autonomy=self.store, _member_available=lambda member: member == self.member)
        adapter = AutonomyAdapter(context, core)
        with self.assertRaises(ValueError):
            adapter.execute("configure", {"policy": self.policy(), "expected_version": 0,
                                          "member_id": ident(99)}, ident(2))
        accepted = adapter.execute("configure", {"policy": self.policy(), "expected_version": 0}, ident(2))
        self.assertEqual("known", accepted.status)
        repeat = adapter.execute("configure", {"policy": self.policy(), "expected_version": 0}, ident(2))
        self.assertEqual(accepted.result, repeat.result)
        conflict = adapter.execute("configure", {"policy": self.policy(wake_on=()), "expected_version": 0}, ident(2))
        self.assertEqual("operation_conflict", conflict.reason)
        refused = adapter.execute("configure", {"policy": self.policy(), "expected_version": 0}, ident(3))
        self.assertEqual("policy_version_conflict", refused.reason)
        known = adapter.lookup(ident(3))
        self.assertEqual("refused", known.result["state"])
        self.assertTrue(adapter.operation_complete(ident(3), {"status": known.status, "result": known.result}))
        self.assertFalse(adapter.operation_complete(ident(3), {"status": "known", "result": accepted.result}))
        self.assertEqual(1, self.store.read(self.member)["result"]["version"])
        with self.assertRaises(ValueError):
            self.store.observe(self.member, [{**self.event(), "body": "Private content"}])
        with self.assertRaises(ValueError):
            self.store.configure(self.member, {**self.policy(), "member_id": ident(99)}, 1, ident(4))

    def test_read_does_not_let_callers_mutate_default_policy(self):
        default = self.store.read(self.member)["result"]["policy"]
        default["wake_on"].append("message")
        self.assertEqual([], self.store.read(ident(99))["result"]["policy"]["wake_on"])

    def test_unclaimed_policy_change_fences_candidate_and_does_not_replay_source(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        old = self.store.candidates()["result"]["candidates"][0]["operation_id"]
        self.store.configure(self.member, self.policy(), 1, ident(3))
        self.assertFalse(self.store.valid(self.member, old))
        self.assertFalse(self.store.claim(self.member, old)["result"]["claimed"])
        self.store.observe(self.member, [self.event()])
        self.assertEqual([], self.store.candidates()["result"]["candidates"])

    def test_storage_headroom_blocks_growth_without_discarding_existing_evidence(self):
        free = [1024**3]
        self.root = self.root / "headroom"
        self.root.mkdir(mode=0o700)
        self.store = self.open_store(disk_free=lambda: free[0])
        self.store.configure(self.member, self.policy(), 0, ident(2))
        free[0] = 1
        self.assertEqual("storage_headroom", self.store.observe(self.member, [self.event()])["reason"])
        self.assertEqual("blocked", self.store.read(self.member)["result"]["state"])
        self.assertEqual("known", self.store.lookup(self.member, ident(2))["status"])

    def test_recheck_a_deleted_journal_without_trusting_its_replacement(self):
        journal = Path(str(self.store.path) + "-journal")
        fields = list(self.store.path.lstat())
        fields[stat.ST_NLINK] = 0
        removed = os.stat_result(fields)
        original = Path.lstat

        def during_unlink(path):
            # lstat can see an unlinked inode while another connection commits.
            if path == journal and sample:
                return sample.pop()
            return original(path)

        with patch.object(Path, "lstat", during_unlink):
            sample = [removed]
            self.assertEqual(self.store.read(self.member)["result"]["state"], "resting")
            self.assertFalse(sample)
            journal.mkdir(mode=0o700)
            sample = [removed]
            with self.assertRaises(PermissionError):
                self.store.read(self.member)

    def test_required_database_and_existing_unsafe_sidecars_fail_closed(self):
        journal = Path(str(self.store.path) + "-journal")
        journal.mkdir(mode=0o700)
        with self.assertRaises(PermissionError):
            self.store.read(self.member)
        journal.rmdir()
        try:
            os.link(self.store.path, journal)
        except OSError:
            pass
        else:
            with self.assertRaises(PermissionError):
                self.store.read(self.member)
            journal.unlink()
        if os.name == "posix":
            journal.symlink_to(self.root / "absent")
            with self.assertRaises(PermissionError):
                self.store.read(self.member)
            journal.unlink()
            os.chmod(self.store.path, 0o644)
            with self.assertRaises(PermissionError):
                self.store.read(self.member)
            os.chmod(self.store.path, 0o600)
        self.store.path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.store.read(self.member)

    def test_activity_receipt_cannot_settle_a_wake_policy_mutation(self):
        self.store.configure(self.member, self.policy(), 0, ident(2))
        self.store.observe(self.member, [self.event()])
        candidate = self.store.candidates()["result"]["candidates"][0]
        core = SimpleNamespace(_autonomy=self.store, _member_available=lambda member: True)
        adapter = AutonomyAdapter(SimpleNamespace(principal=self.member), core)
        self.assertEqual("unknown", adapter.lookup(candidate["operation_id"]).status)
        self.assertFalse(adapter.operation_complete(candidate["operation_id"],
            self.store.lookup(self.member, candidate["operation_id"])))
