"""External process loss cannot duplicate compaction or erase its source history."""

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from reef.brains import ReefAgentBackend
from tests.brains._compaction_recovery_fixture import HISTORICAL_TEXT, OBJECTIVE, fixture


def model_requests(root):
    path = root / "models.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class CompactionProcessRecoveryTests(unittest.TestCase):
    def stop_at_checkpoint(self, root, phase):
        process = subprocess.Popen([sys.executable, "-B", "-m", "tests.brains._compaction_recovery_fixture",
            str(root), phase], cwd=Path(__file__).resolve().parents[2],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 8
            while not (root / "barrier.txt").exists() and time.monotonic() < deadline:
                if process.poll() is not None:
                    self.fail("Fixture exited before checkpoint: " + repr(process.communicate()))
                time.sleep(.01)
            self.assertTrue((root / "barrier.txt").exists(), "Fixture did not reach " + phase)
            self.assertEqual((root / "barrier.txt").read_text(encoding="utf-8"), phase)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
        self.assertIsNotNone(process.returncode)

    def test_saved_boundaries_resume_without_repeating_summary_and_preserve_source(self):
        for phase in ("compaction_planned", "compaction_response_saved", "compaction_applied"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory(prefix="reef-compact-kill-") as folder:
                root = Path(folder)
                ReefAgentBackend.provision(root / "harness")
                self.stop_at_checkpoint(root, phase)
                backend, call = fixture(root)
                before = backend.inspect(call)
                self.assertEqual(before["compaction_policy"]["context_window_tokens"], 10000)
                self.assertEqual(before["compaction_policy"]["auto_compact_token_limit"], 4000)
                self.assertEqual(before["compaction_policy"]["retained_history_tokens"], 1000)
                source = [*call.history, {"role": "user", "content": OBJECTIVE}]
                self.assertEqual(before["compactions"][0]["source_context"], source)
                self.assertEqual(len(model_requests(root)), 0 if phase == "compaction_planned" else 1)
                events = []
                result = backend.resume(replace(call, operation_id="b" * 32), events.append, lambda *args: True)
                self.assertEqual(result.state, "completed")
                self.assertEqual(result.usage, {"input_tokens": 22, "output_tokens": 6})
                self.assertEqual("".join(event["text"] for event in events if event["kind"] == "output"), "Final 42.")
                requests = model_requests(root)
                self.assertEqual([request["kind"] for request in requests], ["summary", "task"])
                self.assertEqual(requests[0]["tools"], [])
                self.assertIn({"role": "user", "content": OBJECTIVE}, requests[1]["input_items"])
                self.assertNotIn(HISTORICAL_TEXT, json.dumps(requests[1]["input_items"]))
                after = backend.inspect(call)
                self.assertEqual(after["compactions"][0]["source_context"], source)
                self.assertEqual(after["compactions"][0]["state"], "completed")
                self.assertEqual(len(after["compactions"]), 1)
                self.assertNotIn(HISTORICAL_TEXT, json.dumps(after["context"]))
                restarted, _ = fixture(root)
                replay = restarted.resume(replace(call, operation_id="c" * 32), lambda event: None, lambda *args: True)
                self.assertEqual(replay.state, "completed")
                self.assertEqual(model_requests(root), requests)

    def test_killed_after_compaction_intent_remains_unknown_without_new_dispatch(self):
        with tempfile.TemporaryDirectory(prefix="reef-compact-intent-kill-") as folder:
            root = Path(folder)
            ReefAgentBackend.provision(root / "harness")
            self.stop_at_checkpoint(root, "compaction_intent")
            backend, call = fixture(root)
            before = backend.inspect(call)
            self.assertEqual(model_requests(root), [])
            events = []
            result = backend.resume(replace(call, operation_id="b" * 32), events.append, lambda *args: True)
            self.assertEqual(result.state, "unknown")
            self.assertEqual(result.reason, "compaction_outcome_unknown")
            self.assertEqual(model_requests(root), [])
            self.assertEqual(events, [])
            after = backend.inspect(call)
            self.assertEqual(after["context"], before["context"])
            self.assertEqual(after["compactions"], before["compactions"])
            self.assertIn(HISTORICAL_TEXT, json.dumps(after["context"]))
            restarted, _ = fixture(root)
            self.assertEqual(restarted.resume(replace(call, operation_id="c" * 32),
                lambda event: None, lambda *args: True).state, "unknown")
            self.assertEqual(model_requests(root), [])


if __name__ == "__main__":
    unittest.main()
