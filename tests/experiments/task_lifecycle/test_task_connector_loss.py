"""Exercise connector takeover through the actual local task entry point."""

import json
from pathlib import Path
import tempfile
import unittest

from experiments.task_lifecycle.task_connector_loss import run_local


class ActiveGuestTakeoverTests(unittest.TestCase):
    def test_guest_continues_original_terminal_task_after_connector_death(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proof"
            outcome = run_local(root)
            self.assertEqual(outcome["state"], "declined", outcome)
            replay = json.loads((root / "terminal-replay.json").read_bytes())
            self.assertEqual(replay["after"], replay["before"])
            self.assertEqual(replay["after"]["memory_version"], 1)
            self.assertEqual(replay["after"]["messages"], 1)
            release = json.loads((root / "local-release.json").read_bytes())
            self.assertEqual(release["returncode"], 0)
            self.assertTrue(release["process_absent"])
            with self.assertRaises(FileExistsError):
                run_local(root)
