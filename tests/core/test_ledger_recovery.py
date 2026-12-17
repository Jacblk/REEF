"""Replay safety and operator recovery at small byte thresholds."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from reef.core import Core, CoreService
from reef.core._impl import ledger_archive
from reef.core._impl.resources import CoreResources
from tests.core import test_runtime as fixtures
from tests.core.test_resources import identity


class LedgerRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ledger = CoreResources(self.root)
        self.ledger.configure({"worker_slots": 2, "reserve_slots": 0,
                               "source": "fixture", "observed_at_ns": 1}, identity(1))

    def admit(self, n, connection="local"):
        return self.ledger.admit_api_key(identity(2), identity(n), connection_id=connection)

    def test_closed_ledger_requires_verified_recovery_and_keeps_original_refusal(self):
        self.admit(10)
        refused = self.admit(11)
        self.ledger.finish(identity(10), "ended")
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.execute("INSERT INTO settings VALUES ('admission_closed','true')")
            db.commit()
        self.ledger = CoreResources(self.root)
        self.assertTrue(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
        self.assertEqual(self.admit(12)["reason"], "resource_ledger_capacity")
        self.ledger.compact()
        self.assertTrue(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
        self.assertEqual(self.ledger.recover_capacity()["status"], "known")
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.lookup(identity(11)), refused)
        self.assertEqual(self.admit(11), refused)
        self.assertEqual(self.admit(11, "changed")["reason"], "operation_conflict")
        self.assertEqual(self.admit(12)["reason"], "resource_ledger_capacity")
        self.assertEqual(self.admit(13)["reason"], "operation_retired")
        self.assertEqual(self.ledger.admit_api_key(identity(2), self.ledger.fresh_id(),
                                                 connection_id="local")["status"], "known")

    def test_byte_warning_stop_reserve_recovery_and_identical_new_payload(self):
        self.admit(10)
        self.ledger.dispatch(identity(10), identity(11), kind="model")
        base = self.ledger.snapshot()["ledger_storage"]["active_bytes"]
        with patch.object(ledger_archive, "ADMISSION_BYTES", base + 65536):
            warned = False
            for n in range(100, 250):
                admitted = self.ledger.admit_api_key(identity(3), identity(n), connection_id="local")
                if admitted["status"] != "known":
                    self.assertEqual(admitted["reason"], "resource_ledger_capacity")
                    break
                op = identity(n)
                effect = identity(1000 + n)
                dispatch = self.ledger.dispatch(op, effect, kind="model")
                if dispatch["status"] == "known":
                    self.ledger.settle_dispatch(op, effect, "settled")
                self.ledger.finish(op, "ended")
                storage = self.ledger.snapshot()["ledger_storage"]
                warned |= storage["alert"] and not storage["admission_closed"]
            else:
                self.fail("Active byte threshold was ignored")
            self.assertTrue(warned)
            self.assertGreaterEqual(storage["active_bytes"], storage["active_admission_bytes"])
            self.assertEqual(self.ledger.stop(identity(5), identity(10), identity(2))["status"], "known")
            self.ledger.settle_dispatch(identity(10), identity(11), "settled")
            self.ledger.finish(identity(10), "ended")
            self.ledger = CoreResources(self.root)
            self.assertTrue(self.ledger.snapshot()["ledger_storage"]["recovery_required"])
            result = self.ledger.recover_capacity()
            self.assertEqual(result["status"], "known", result)
            self.assertLess(result["result"]["after"]["active_bytes"], base + 65536)
            self.assertEqual(self.ledger.lookup(identity(n)), admitted)
            self.assertEqual(self.ledger.lookup(identity(100))["result"]["state"], "ended")
            self.assertEqual(self.ledger.admit_api_key(identity(3), identity(999), connection_id="local")["status"],
                             "known")

    def test_archive_failure_rolls_back_original_and_retries_once(self):
        self.admit(10)
        self.ledger.dispatch(identity(10), identity(11), kind="tool")
        self.ledger.settle_dispatch(identity(10), identity(11), "settled")
        end = self.ledger.finish(identity(10), "ended")
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.execute("""CREATE TRIGGER fail_archive BEFORE DELETE ON receipts BEGIN
                SELECT RAISE(ABORT,'simulated interruption'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated interruption"):
            self.ledger.recover_capacity()
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.lookup(identity(10)), end)
        self.assertEqual(self.ledger.dispatches(identity(10))[0]["state"], "settled")
        self.assertEqual(self.ledger.snapshot()["ledger_storage"]["archived_receipts"], 0)
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.execute("DROP TRIGGER fail_archive")
        first = self.ledger.recover_capacity()
        self.assertEqual(first["result"]["compacted"], 1)
        self.assertEqual(self.ledger.recover_capacity()["result"]["archived"], 0)
        self.assertEqual(self.admit(10)["reason"], "original_activity_ended")

    def test_corruption_blocks_recovery_and_fresh_ids_but_allows_settlement(self):
        self.admit(10)
        self.ledger.dispatch(identity(10), identity(11), kind="tool")
        refused = self.admit(12)
        self.assertEqual(refused["status"], "rejected")
        self.ledger.compact()
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.execute("DELETE FROM receipt_archive WHERE operation_id=?", (identity(12),))
            # Simulate a stale clean flag. Startup must recompute the complete chain.
            db.execute("UPDATE archive_manifest SET dirty=0")
            db.commit()
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.snapshot()["ledger_storage"]["reason"], "archive_invalid")
        self.assertEqual(self.ledger.recover_capacity()["reason"], "resource_archive_invalid")
        self.assertEqual(self.ledger.stop(identity(5), identity(10), identity(2))["status"], "known")
        self.ledger.settle_dispatch(identity(10), identity(11), "settled")
        self.ledger.finish(identity(10), "ended")
        for n in (12, 13):
            self.assertEqual(self.admit(n)["status"], "rejected")

    def test_sqlite_full_keeps_closed_and_no_partial_proof(self):
        for n in range(100, 350):
            self.admit(n)
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.execute("UPDATE archive_manifest SET closed=1")
            db.commit()
        connect = sqlite3.connect

        def full(*args, **kwargs):
            db = connect(*args, **kwargs)
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={pages}")
            return db

        with patch("sqlite3.connect", full), self.assertRaises(sqlite3.OperationalError) as failure:
            self.ledger.recover_capacity()
        self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.ledger = CoreResources(self.root)
        self.assertTrue(self.ledger.snapshot()["ledger_storage"]["recovery_required"])
        self.assertEqual(self.ledger.snapshot()["ledger_storage"]["archived_receipts"], 0)
        self.assertEqual(self.ledger.lookup(identity(200))["status"], "rejected")
        self.assertEqual(self.ledger.recover_capacity()["status"], "known")

    def test_unresolved_bytes_and_physical_pressure_cannot_be_cleared_by_authority(self):
        self.admit(10)
        self.ledger.dispatch(identity(10), identity(11), kind="tool")
        self.ledger.settle_dispatch(identity(10), identity(11), "unknown")
        self.ledger.finish(identity(10), "ended")
        with patch.object(ledger_archive, "ADMISSION_BYTES", 4096):
            self.assertEqual(self.admit(20)["reason"], "resource_ledger_capacity")
            self.assertEqual(self.ledger.recover_capacity()["status"], "rejected")
        with patch("shutil.disk_usage", side_effect=OSError):
            self.assertEqual(self.ledger.recover_capacity()["status"], "rejected")
        self.ledger = CoreResources(self.root)
        self.assertTrue(self.ledger.snapshot()["ledger_storage"]["recovery_required"])
        self.ledger.configure_retained(1024, 512, identity(30))
        self.ledger.track_retained("sealed_member", identity(2), 1024)
        self.ledger.freeze_admissions("host_collapse_resource_use", identity(31))
        self.assertEqual(self.ledger.recover_capacity()["status"], "known")
        snap = self.ledger.snapshot()
        self.assertTrue(snap["retained_storage"]["pressure"])
        self.assertTrue(snap["admission_frozen"])
        self.assertEqual(self.admit(21)["reason"], "host_exhaustion_admission_frozen")
        self.assertEqual(self.ledger.dispatches(identity(10))[0]["state"], "unknown")

    def test_competing_writers_and_unknown_dispatches(self):
        self.admit(10)
        self.ledger.dispatch(identity(10), identity(11), kind="model")
        self.ledger.settle_dispatch(identity(10), identity(11), "unknown")
        unknown = self.ledger.finish(identity(10), "ended")
        effects = self.ledger.dispatches(identity(10))
        refused = self.admit(20)
        other = CoreResources(self.root)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(other.compact), pool.submit(self.ledger.recover_capacity),
                    pool.submit(self.admit, 20), pool.submit(self.admit, 20, "different")]
            results = [job.result(timeout=10) for job in jobs]
        self.assertEqual([r["status"] for r in results[:2]], ["known", "known"])
        self.assertEqual(results[2], refused)
        self.assertEqual(results[3]["reason"], "operation_conflict")
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.lookup(identity(10)), unknown)
        self.assertEqual(self.ledger.dispatches(identity(10)), effects)
        self.assertEqual(self.ledger.snapshot()["occupancy"]["unresolved"], 1)
        self.assertEqual(self.admit(20), refused)


class ServiceLedgerRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def test_archived_refusal_keeps_owner_hash_lookup_and_reason_after_restart(self):
        member = self.member(start=False)
        request = dict(member_id=member, operation_id=identity(100), target_operation_id=identity(101))
        with CoreService(self.core) as service:
            refused = service.request("interrupt", **request)
            self.assertEqual(refused["reason"], "target_activity_not_active")
        result = self.core.recover_ledger_capacity("service", actor={"kind": "human"})
        self.assertEqual(result["result"]["archived"], 1)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=identity(100))["result"], refused["result"])
            self.assertEqual(service.request("interrupt", **request), refused)
            self.assertEqual(service.request("interrupt", **dict(request, target_operation_id=identity(102)))["reason"],
                             "operation_conflict")
            status = service.request("snapshot")["result"]["service"]["control_storage"]
            self.assertEqual(status["archived_receipts"], 1)

    def test_operator_authority_corruption_and_unconfirmed_evidence(self):
        member = self.member(start=False)
        human = {"kind": "human"}
        with CoreService(self.core) as service:
            path = service._path
            alice = service.request("human_add", display_name="Alice", linux_uid=3031,
                                    operation_id=identity(501))["result"]["human"]["human_id"]
            with self.assertRaises(PermissionError):
                self.core.recover_ledger_capacity("service", actor=human)
            args = dict(member_id=member, operation_id=identity(50), target_operation_id=identity(51))
            original = service.request("interrupt", **args)
        for actor in (dict(kind="member", member_id=member), dict(kind="human", human_id=alice)):
            self.assertEqual(self.core.recover_ledger_capacity("service", actor=actor)["reason"],
                             "ledger_recovery_owner_required")
        with closing(sqlite3.connect(path)) as db:
            db.executemany("INSERT INTO receipts VALUES (?,?, 'run', ?, ?, 1,1,?)", (
                (identity(i), "f" * 64, member, state, outcome) for i, (state, outcome) in enumerate((
                    ("unknown", '{"status":"unknown","generation":7}'),
                    ("settled", '{"status":"unknown","operation_state":"unknown","generation":7}'),
                    ("settled", '{"status":"known","operation_state":"held","generation":7}'),
                    ("settled", 'malformed'),
                    ("settled", '{"status":"rejected","reason":"account_action_unavailable"}'),
                ), 100)))
            db.execute("UPDATE receipts SET action='account_bind' WHERE operation_id=?", (identity(104),))
            db.commit()
        recovered = self.core.recover_ledger_capacity("service", actor=human)
        # The actor-bound human registration acknowledgement is also
        # a settled receipt. No ambiguous or incomplete evidence may move.
        self.assertEqual(recovered["result"]["archived"], 2)
        with closing(sqlite3.connect(path)) as db:
            archived = dict(db.execute("SELECT operation_id,action FROM receipt_archive"))
            self.assertEqual(archived, {identity(50): "interrupt", identity(501): "human_add"})
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            self.assertEqual(service.request("lookup", operation_id=identity(501))["status"], "known")
            self.assertEqual(service.request_as(alice, "lookup", operation_id=identity(501))["status"], "unknown")
            self.assertEqual(service.request("interrupt", **args), original)
            self.assertEqual(service.request_as(alice, "lookup", operation_id=identity(50))["status"], "unknown")
            for n in range(100, 103):
                row = service.request("lookup", operation_id=identity(n))["result"]
                self.assertEqual(row["outcome"]["generation"], 7)
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE receipt_archive SET request_hash=?", ("a" * 64,))
            db.commit()
        self.assertEqual(self.core.recover_ledger_capacity("service", actor=human)["reason"], "service_archive_invalid")
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            self.assertTrue(service.request("snapshot")["result"]["service"]["control_storage"]["admission_closed"])
            self.assertNotEqual(service.request("run", member_id=member, objective="Blocked",
                                                operation_id=identity(777))["status"], "known")
        self.assertFalse(self.model_requests)

    def test_service_pressure_denial_does_not_become_work(self):
        member = self.member()
        args = dict(member_id=member, objective="Once", operation_id=identity(301))
        with CoreService(self.core) as service:
            control = service.request("snapshot")["result"]["service"]["control_storage"]
            with patch.object(ledger_archive, "ADMISSION_BYTES", control["active_bytes"]):
                original = service.request("run", **args)
                self.assertEqual(original["reason"], "service_receipt_capacity_unavailable")
                self.assertEqual(original["result"]["state"], "refused")
        self.assertEqual(self.core.recover_ledger_capacity("service", actor={"kind": "human"})["status"], "known")
        self.steps.append(fixtures.CoreRuntimeTests.final("New ID"))
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("run", **args), original)
            self.assertEqual(service.request("run", **dict(args, objective="Other"))["reason"], "operation_conflict")
            self.assertEqual(service.request("run", **dict(args, operation_id=identity(302)))["status"], "known")
        self.assertEqual(len(self.model_requests), 1)

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0, "Linux operator required")
    def test_offline_operator_upgrades_pre_owner_service_without_starting_workers(self):
        root = self.folder / "operator"
        Core.provision(root, image=self.core.profile["image"], disk_mb=32)
        path = root / "service" / "receipts.sqlite3"
        path.parent.mkdir(mode=0o700)
        path.touch(mode=0o600)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE receipts (operation_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
                    action TEXT NOT NULL, member_id TEXT NOT NULL, state TEXT NOT NULL,
                    created_ns INTEGER NOT NULL, updated_ns INTEGER NOT NULL, outcome TEXT NOT NULL);
                CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
                    member_id TEXT NOT NULL, state TEXT NOT NULL, at_ns INTEGER NOT NULL);
            """)
            db.execute("INSERT INTO receipts VALUES (?,?,'run',?,'refused',1,2,?)",
                       (identity(1), "f" * 64, identity(2), '{"status":"rejected","reason":"member_busy"}'))
            db.commit()
        command = [sys.executable, "-B", "-m", "reef.core", "--root", str(root),
                   "recover-ledger-capacity", "--store", "service"]
        denied = subprocess.run(command, capture_output=True, timeout=15)
        self.assertNotEqual(denied.returncode, 0)
        accepted = subprocess.run([*command, "--authorize"], capture_output=True, timeout=15)
        self.assertEqual(accepted.returncode, 0, accepted.stdout)
        self.assertEqual(json.loads(accepted.stdout)["result"]["archived"], 1)
        self.assertFalse((root / "control.sock").exists())
        with CoreService(Core(root)) as service:
            prior = service.request("lookup", operation_id=identity(1))
            self.assertEqual(prior["result"]["outcome"]["reason"], "member_busy")
