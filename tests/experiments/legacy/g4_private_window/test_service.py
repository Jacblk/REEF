"""Exercise persistence and race boundaries without starting any VM."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_private_window")
sys.path.insert(0, str(HERE))
from experiments.legacy.g4_private_window.service import WindowStore


class WindowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.run = uuid.uuid4().hex
        self.reef = (Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                     if sys.platform.startswith("linux") else str(uuid.uuid4()))
        self.guest = str(uuid.uuid4())
        self.op = uuid.uuid4().hex
        self.now = 14 * 10**9
        self.clock = patch("experiments.legacy.g4_private_window.service.time.monotonic_ns", side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.store = WindowStore.create(self.folder, self.run, self.reef)

    def reopen(self):
        return WindowStore(self.folder, self.run, self.reef)

    def request(self, *fields):
        return self.store.dispatch(list(fields), self.guest, lambda: 0, lambda req: None)

    def issue(self):
        self.assertEqual(self.request("GRANT", self.op, "8", "4"), "RES WINDOW " + self.op + " pending")

    def test_original_grant_replay_has_original_deadline(self):
        self.issue()
        original = self.store.snapshot()
        self.now += 4 * 10**9
        self.store = self.reopen()
        self.issue()
        self.assertEqual(self.store.snapshot(), original)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            self.request("GRANT", self.op, "9", "4")
        self.assertIsNone(self.store.replay(self.op))
        self.assertEqual(self.request("READ_CURRENT"), self.request("QUERY", self.op))
        self.assertEqual(self.request("READ_INBOX"), "RES INBOX 0")

    def test_revocation_and_expiry_never_resurrect(self):
        self.issue()
        result = self.request("REVOKE", self.op)
        self.assertEqual(result, "RES WINDOW " + self.op + " revoked")
        self.now += 8 * 10**9
        self.assertIsNone(self.reopen().claim(self.op))
        self.assertEqual(self.request("GRANT", self.op, "8", "4"), result)
        new = uuid.uuid4().hex
        self.request("GRANT", new, "2", "4")
        self.now += 6 * 10**9
        self.assertIsNone(self.reopen().claim(new))
        self.assertEqual(self.request("QUERY", new), "RES WINDOW " + new + " expired")
        self.assertEqual(self.request("REVOKE", new), self.request("QUERY", new))

    def test_pending_claim_suppresses_another_start_after_restart(self):
        self.issue()
        self.now += 8 * 10**9
        claim = self.store.claim(self.op)
        self.assertEqual(claim["unit"], f"reef-g4w-{self.run}-{self.op}-b.service")
        self.store = self.reopen()  # Lost every in-process indication of whether the launch happened.
        self.assertIsNone(self.store.replay(self.op))
        self.assertEqual(self.request("REVOKE", self.op), "RES WINDOW " + self.op + " claimed")
        next_op = uuid.uuid4().hex
        self.request("GRANT", next_op, "2", "4")
        self.now += 2 * 10**9
        self.assertIsNone(self.store.claim())
        invocation = uuid.uuid4().hex
        another_guest = str(uuid.uuid4())
        finished = self.store.finish(self.op, claim["unit"], invocation, another_guest)
        self.assertEqual(finished["state"], "completed")
        self.assertEqual(finished, self.reopen().finish(self.op, claim["unit"], invocation, another_guest))
        with self.assertRaisesRegex(ValueError, "another invocation"):
            self.store.finish(self.op, claim["unit"], uuid.uuid4().hex, another_guest)
        self.assertIsNone(self.reopen().replay(self.op))
        self.assertEqual(self.store.claim()["operation"], next_op)

    def test_concurrent_scheduler_instances_can_obtain_only_one_claim(self):
        self.issue()
        self.now += 8 * 10**9
        ready = threading.Barrier(4)

        def attempt(_):
            peer = self.reopen()
            ready.wait(timeout=3)
            return peer.replay(self.op)

        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(attempt, range(4)))
        self.assertEqual(sum(claim is not None for claim in claims), 1)
        self.assertEqual(self.request("QUERY", self.op), "RES WINDOW " + self.op + " claimed")

    def test_scope_and_private_protocol(self):
        with self.assertRaisesRegex(ValueError, "Wrong trial or Reef boot"):
            WindowStore(self.folder, self.run, str(uuid.uuid4()))
        with self.assertRaises(FileExistsError):
            WindowStore.create(self.folder, self.run, self.reef)
        self.assertEqual(self.request("READ_CURRENT"), "RES EMPTY")
        self.assertEqual(self.request("QUERY", self.op), "RES WINDOW " + self.op + " unknown")
        for args in (("GRANT", self.op, "1", "30"), ("GRANT", self.op, "8", "3"),
                     ("SAVE_PLAN", "../../state"), ("GRANT", self.op.upper(), "8", "4")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.request(*args)


if __name__ == "__main__":
    unittest.main()
