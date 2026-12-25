"""Public-contract controls for the bounded local member worker."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.members import LocalRuntime


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
        self.member = uuid4().hex
        self.seed = {"introduction": "A private initial note."}
        self.binding = {"member_id": self.member, "creator": "operator", "scope": "members"}
        self.runtime = LocalRuntime(self.root)

    def spilled_journal(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        path = self.root / self.member / "private.sqlite"
        subprocess.run([sys.executable, "-IB", "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA synchronous=FULL")
db.execute("PRAGMA cache_size=3")
db.execute("PRAGMA cache_spill=ON")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE meta SET version=2")
db.execute("INSERT INTO observations VALUES (?, zeroblob(500000))", (sys.argv[2],))
os._exit(0)
""", str(path), uuid4().hex], check=True)
        journal = path.with_name(path.name + "-journal")
        self.assertGreater(journal.stat().st_size, 512)
        return path, journal

    def test_only_a_writable_recovery_rolls_back_owned_hot_journal_without_starting_a_worker(self):
        path, journal = self.spilled_journal()
        original = path.read_bytes(), journal.read_bytes()
        operation = uuid4().hex
        self.assertEqual(self.runtime.observe(self.member, operation)["state"], "unknown")
        with self.assertRaises(ValueError):
            self.runtime.inspect_prepared(self.member, self.binding)
        self.assertEqual((path.read_bytes(), journal.read_bytes()), original)
        with patch("subprocess.Popen", side_effect=AssertionError("No launch")):
            self.assertTrue(self.runtime.recover_prepared(self.member, self.binding))
        self.assertFalse(journal.exists())
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 0)
        self.assertEqual(self.runtime.observe(self.member, operation)["state"], "not_started")

    def test_precommit_exit_and_live_writer_allow_only_committed_inspection(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        path = self.root / self.member / "private.sqlite"
        journal = path.with_name(path.name + "-journal")
        changed = "UPDATE meta SET version=2"
        with closing(sqlite3.connect(path)) as writer:
            writer.execute(changed)
            self.assertTrue(self.runtime.inspect_prepared(self.member, self.binding))
            self.assertTrue(writer.in_transaction)
            writer.rollback()
        subprocess.run([sys.executable, "-IB", "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute(sys.argv[2])
os._exit(0)
""", str(path), changed], check=True)
        self.assertGreater(journal.stat().st_size, 512)
        self.assertEqual(journal.read_bytes()[:12], bytes(12))
        before = path.read_bytes(), journal.read_bytes()
        with patch("subprocess.Popen", side_effect=AssertionError("No launch")):
            self.assertTrue(self.runtime.inspect_private_state(self.member, self.binding)["healthy"])
            self.assertEqual(self.runtime.observe(self.member, uuid4().hex)["state"], "not_started")
            for _ in range(2):
                self.assertTrue(self.runtime.recover_prepared(self.member, self.binding))
        self.assertEqual((path.read_bytes(), journal.read_bytes()), before)

    def test_preparation_accepts_empty_or_header_only_journals_but_preserves_truncated_records(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        path = self.root / self.member / "private.sqlite"
        journal = path.with_name(path.name + "-journal")
        main = path.read_bytes()
        page = int.from_bytes(main[16:18], "big")
        page = 65536 if page == 1 else page

        def header(count):
            fields = (count, 12345, len(main) // page, 512, page)
            return bytes.fromhex("d9d505f920a163d7") + b"".join(i.to_bytes(4, "big") for i in fields) + bytes(484)

        for raw in (b"", bytes(512), header(0), header(0xffffffff), header(1), b"truncated"):
            with self.subTest(size=len(raw), count=raw[8:12]):
                journal.write_bytes(raw)
                journal.chmod(0o600)
                if raw in (b"", bytes(512)):
                    self.assertTrue(self.runtime.inspect_prepared(self.member, self.binding))
                    self.assertTrue(self.runtime.inspect_private_state(self.member, self.binding)["healthy"])
                else:
                    with self.assertRaises(ValueError):
                        self.runtime.inspect_prepared(self.member, self.binding)
                if raw in (header(1), b"truncated"):
                    with self.assertRaises(ValueError):
                        self.runtime.recover_prepared(self.member, self.binding)
                    self.assertEqual(journal.read_bytes(), raw)
                else:
                    self.assertTrue(self.runtime.recover_prepared(self.member, self.binding))
                self.assertEqual(path.read_bytes(), main)

    def test_concurrent_journal_retirement_rechecks_private_files(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        path = self.root / self.member / "private.sqlite"
        journal = path.with_name(path.name + "-journal")
        resolve = Path.resolve
        for read in (self.runtime.inspect_prepared, self.runtime.recover_prepared):
            with closing(sqlite3.connect(path)) as writer:
                writer.execute("UPDATE meta SET version=2")

                def retire(item, *args, **kwargs):
                    if item == journal and writer.in_transaction:
                        writer.rollback()
                    return resolve(item, *args, **kwargs)

                with patch.object(Path, "resolve", retire):
                    self.assertTrue(read(self.member, self.binding))
                self.assertFalse(writer.in_transaction)

    def test_recovery_never_uses_an_unsafe_or_orphaned_journal(self):
        path, journal = self.spilled_journal()
        raw = journal.read_bytes()
        alias = self.root / "other"
        os.link(journal, alias)
        with self.assertRaises(ValueError):
            self.runtime.recover_prepared(self.member, self.binding)
        alias.unlink()
        if os.name == "posix":
            journal.chmod(0o644)
            with self.assertRaises(ValueError):
                self.runtime.recover_prepared(self.member, self.binding)
            journal.chmod(0o600)
        journal.write_bytes(b"not a valid rollback" + raw[20:])
        with self.assertRaises(ValueError):
            self.runtime.recover_prepared(self.member, self.binding)
        journal.write_bytes(raw)
        path.unlink()
        with self.assertRaises(ValueError):
            self.runtime.recover_prepared(self.member, self.binding)
        self.assertFalse(path.exists())
        self.assertEqual(journal.read_bytes(), raw)

    def test_simultaneous_observers_can_reap_one_worker_without_relaunch(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        activation = uuid4().hex
        with patch("subprocess.Popen") as launch:
            child = launch.return_value
            child.poll.return_value = None
            self.runtime.start(self.member, activation, expires_ns=time.time_ns() + 10_000_000_000)
            both = threading.Barrier(2)
            child.poll.side_effect = lambda: both.wait(5)
            with ThreadPoolExecutor(2) as pool:
                observations = [pool.submit(self.runtime.observe, self.member, activation) for _ in range(2)]
                self.assertEqual([f.result()["state"] for f in observations], ["unknown", "unknown"])
            self.assertEqual(self.runtime.observe(self.member, activation)["state"], "unknown")
            launch.assert_called_once()

    def test_preparation_is_idempotent_and_immutable(self):
        receipt = self.runtime.prepare(self.member, self.seed, self.binding)
        self.assertEqual(receipt["member_id"], self.member)
        self.assertEqual(len(receipt["seed_sha256"]), 64)
        self.assertEqual(self.runtime.prepare(self.member, self.seed, self.binding), receipt)
        self.assertTrue(LocalRuntime(self.root).inspect_prepared(self.member, self.binding))
        with self.assertRaises(ValueError):
            self.runtime.prepare(self.member, {"introduction": "Changed."}, self.binding)
        with self.assertRaises(ValueError):
            self.runtime.inspect_prepared(self.member, {**self.binding, "creator": "someone-else"})

    def wait_for_completion(self, runtime, activation):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            result = runtime.observe(self.member, activation)
            if result["state"] == "completed":
                return result
            time.sleep(.02)
        self.fail(f"Worker did not complete: {result}")

    def test_first_start_commits_once_and_reconstruction_recovers_receipt(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        activation, expires = uuid4().hex, time.time_ns() + 10_000_000_000
        self.assertEqual(self.runtime.observe(self.member, activation)["state"], "not_started")
        self.runtime.start(self.member, activation, expires_ns=expires)
        result = self.wait_for_completion(self.runtime, activation)
        self.assertEqual(result["receipt"]["member_id"], self.member)
        self.assertEqual(result["receipt"]["activation_id"], activation)
        self.assertNotIn(self.seed["introduction"], json.dumps(result))
        recovered = LocalRuntime(self.root)
        self.assertEqual(recovered.observe(self.member, activation), result)
        self.assertEqual(recovered.start(self.member, activation, expires_ns=expires), result)
        with self.assertRaises(ValueError):
            recovered.start(self.member, uuid4().hex, expires_ns=expires)

    def test_reserved_before_dispatch_is_unknown_and_never_relaunched(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        activation, expires = uuid4().hex, time.time_ns() + 10_000_000_000

        def fail_after_reservation(event):
            if event == "reserved":
                raise RuntimeError("Simulated coordinator interruption")

        interrupted = LocalRuntime(self.root, hook=fail_after_reservation)
        with self.assertRaises(RuntimeError):
            interrupted.start(self.member, activation, expires_ns=expires)
        self.assertEqual(self.runtime.observe(self.member, activation)["state"], "unknown")
        self.assertEqual(self.runtime.start(self.member, activation, expires_ns=expires)["state"], "unknown")
        self.assertNotIn("process", self.runtime.observe(self.member, activation))

    def test_corrupt_process_record_is_unknown_without_disclosing_private_text(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        activation, expires = uuid4().hex, time.time_ns() + 10_000_000_000
        self.runtime.start(self.member, activation, expires_ns=expires)
        self.wait_for_completion(self.runtime, activation)
        with closing(sqlite3.connect(self.root / self.member / "private.sqlite")) as database, database:
            database.execute("UPDATE activation SET process_start=?", (self.seed["introduction"],))
        result = self.runtime.observe(self.member, activation)
        self.assertEqual(result["state"], "unknown")
        self.assertNotIn(self.seed["introduction"], json.dumps(result))

    def test_killed_worker_remains_unknown_without_replacement(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        delayed = LocalRuntime(self.root, worker_delay_seconds=5)
        activation, expires = uuid4().hex, time.time_ns() + 10_000_000_000
        delayed.start(self.member, activation, expires_ns=expires)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            original = delayed.observe(self.member, activation)
            if original["state"] == "running":
                break
            time.sleep(.01)
        self.assertEqual(original["state"], "running")
        os.kill(original["process"]["pid"], signal.SIGTERM)
        while time.monotonic() < deadline:
            result = delayed.observe(self.member, activation)
            if result["state"] == "unknown":
                break
            time.sleep(.01)
        self.assertEqual(result["state"], "unknown")
        replay = self.runtime.start(self.member, activation, expires_ns=expires)
        self.assertEqual(replay["state"], "unknown")
        self.assertEqual(replay["process"], original["process"])

    def test_missing_store_and_invalid_identifiers_do_not_create_files(self):
        activation = uuid4().hex
        self.assertEqual(self.runtime.observe(self.member, activation)["state"], "unknown")
        self.assertFalse((self.root / self.member).exists())
        for name in ("../escape", "A" * 32, "member", "a" * 33):
            with self.assertRaises(ValueError):
                self.runtime.prepare(name, self.seed, self.binding)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_revocation_after_reservation_prevents_dispatch(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        activation, expires = uuid4().hex, time.time_ns() + 10_000_000_000
        permission = [True]

        def revoke(event):
            if event == "reserved":
                permission[0] = False

        revoked = LocalRuntime(self.root, hook=revoke)
        with self.assertRaises(PermissionError):
            revoked.start(self.member, activation, expires_ns=expires, authorize=lambda: permission[0])
        result = self.runtime.observe(self.member, activation)
        self.assertEqual(result["state"], "unknown")
        self.assertNotIn("process", result)
        self.assertEqual(self.runtime.start(self.member, activation, expires_ns=expires)["state"], "unknown")

    def test_deadline_expiry_after_reservation_prevents_dispatch(self):
        self.runtime.prepare(self.member, self.seed, self.binding)
        activation, expires = uuid4().hex, time.time_ns() + 10_000_000_000
        expired = [False]
        actual_clock = time.time_ns

        def expire(event):
            if event == "reserved":
                expired[0] = True

        with patch("reef.members._impl.runtime.time.time_ns",
                   side_effect=lambda: expires if expired[0] else actual_clock()):
            with self.assertRaises(PermissionError):
                LocalRuntime(self.root, hook=expire).start(self.member, activation, expires_ns=expires)
        result = self.runtime.observe(self.member, activation)
        self.assertEqual(result["state"], "unknown")
        self.assertNotIn("process", result)


if __name__ == "__main__":
    unittest.main()
