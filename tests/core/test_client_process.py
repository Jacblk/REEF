"""Local process ownership survives pipe closure and preflight cancellation."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from reef._client_process import ClientProcess, start_client


@unittest.skipUnless(sys.platform == "linux", "Local subscription clients use Linux process groups")
class ClientCleanupTests(unittest.TestCase):
    def client(self, program):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (home / "store").mkdir(mode=0o700)

        class Fixture(ClientProcess):
            folder = "store"

        client = Fixture(None, home, time.monotonic() + 5, lambda: False)
        child = start_client([sys.executable, "-IB", "-c", program], stdout=subprocess.PIPE, bufsize=0)
        client.process = child
        client.stream = child.stdout
        self.addCleanup(client.close)
        return client, child

    def test_shutdown_errors_still_close_other_streams_and_clear_private_history(self):
        from unittest.mock import Mock
        for error in (False, True):
            with self.subTest(wait_timeout=error):
                child = Mock()
                child.stdin.close.side_effect = OSError("unavailable pipe")
                if error:
                    child.wait.side_effect = subprocess.TimeoutExpired("fixture", 1)
                client = object.__new__(ClientProcess)
                client.process, client.clear_history = child, Mock()
                with patch("reef._client_process.wait_exit", return_value=True), patch("reef._client_process.signal_client"):
                    with self.assertRaises(TimeoutError if error else OSError):
                        client.close()
                child.stdout.close.assert_called_once_with()
                child.stderr.close.assert_called_once_with()
                client.clear_history.assert_called_once_with()

    def test_buffered_line_survives_expiry_but_not_interruption(self):
        client, _ = self.client("pass")
        client.buffer.extend(b"one\ntwo\n")
        client.deadline = time.monotonic() - 1
        self.assertEqual(client.line(), b"one\n")
        client.interrupted = lambda: True
        with self.assertRaises(InterruptedError):
            client.line()

    def test_exited_leader_stays_owned_until_its_group_is_cleaned(self):
        client, child = self.client("print('done')")
        self.assertEqual(client.complete(32), b"done\n")
        # A launcher exiting does not prove all members of its group exited.
        # Never signal a numeric group after releasing its leader's identity.
        signals = []

        def observe(pid, number, signal_group=os.killpg):
            signals.append((pid, number, child.returncode))
            signal_group(pid, number)

        with patch("os.killpg", observe):
            client.close()
        self.assertIn((child.pid, signal.SIGKILL, None), signals)
        self.assertEqual(child.returncode, 0)

    def test_uncooperative_child_is_reaped_without_unbounded_wait(self):
        client, child = self.client(
            "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ready', flush=True); time.sleep(30)")
        self.assertEqual(client.line(), b"ready\n")
        with patch.object(child, "wait", wraps=child.wait) as wait:
            client.close()
        self.assertEqual(child.returncode, -signal.SIGKILL)
        self.assertTrue(wait.called)
        self.assertTrue(all(call.kwargs.get("timeout") is not None for call in wait.call_args_list))
