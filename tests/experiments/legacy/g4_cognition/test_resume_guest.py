"""Run the same shell entry on unrelated private completions and stale evidence."""

import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

HERE = (Path(__file__).resolve().parents[4] / "experiments/legacy/g4_cognition")
sys.path.insert(0, str(HERE))
import experiments.legacy.g4_cognition.resume_protocol as protocol
import experiments.legacy.g4_cognition.resume_store as store
from tests.experiments.legacy.g4_cognition.test_approved_habitat import Shell


class ResumeGuestTests(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory()
        self.addCleanup(scope.cleanup)
        self.base = Path(scope.name).resolve()
        self.folder = self.base / "private"
        self.folder.mkdir()
        self.operation = uuid.uuid4().hex
        self.result = {"digest": "ca" * 32, "pages": 3, "index": "ordinal"}

    def bind(self, plan, observation=False):
        source = self.base / "source.sqlite"
        task = (self.operation, "ab" * 32, plan, "prepare-an-index", "bc" * 32, "complete")
        with closing(sqlite3.connect(source)) as db, db:
            if observation:
                fmt = "completed-observation-v1"
                self.result = {"sample_sha256": "fa" * 32, "leaf_a": 4, "leaf_b": 18, "unit": "mm"}
                db.execute("CREATE TABLE task(operation,revision_sha256,plan,action,source_sha256,status,"
                           "sample_sha256,leaf_a,leaf_b,unit)")
                db.execute("INSERT INTO task VALUES(?,?,?,?,?,?,?,?,?,?)", (*task, *self.result.values()))
            else:
                fmt = "completed-record-v1"
                db.execute("CREATE TABLE completed_record(operation,revision_sha256,plan,action,source_sha256,"
                           "status,result_json)")
                db.execute("INSERT INTO completed_record VALUES(?,?,?,?,?,?,?)", (*task, json.dumps(self.result)))
        selection = {"source": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "format": fmt}
        pointer = self.folder / "current.json"
        pointer.write_text(json.dumps(selection), encoding="utf-8")
        # Only fixture metadata and Unix identity binding are substituted in this local control.
        self.enterContext(patch.object(store.prior, "owned"))
        self.enterContext(patch.object(store, "binding_pin", return_value=hashlib.sha256(pointer.read_bytes()).hexdigest()))
        self.assertEqual(store.handle(self.folder, {"op": "initialize"})["status"], "ready")

    def session(self, tamper=False):
        boot = str(uuid.uuid4())
        code = '. ./resume_guest.sh; bb() { "$@"; }; boot=$1; release=fixture; session'
        argv = [shutil.which("sh"), "-c", code, "control", boot]
        sent, trace = [], []

        class Channel(Shell):
            def send(self, line):
                if tamper and line.startswith("RES RECORD "):
                    line = line.rsplit(" ", 1)[0] + " " + base64.b64encode(b'{"pages":17}').decode()
                sent.append(line)
                super().send(line)

        with subprocess.Popen(argv, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            stream = Channel(proc)
            stream.boot = boot
            try:
                self.assertEqual(stream.line("G4 READY", 2), f"G4 READY {boot} fixture")
                nonce = uuid.uuid4().hex
                stream.send("CHALLENGE " + nonce)
                self.assertEqual(stream.line("G4 CHALLENGE", 2), f"G4 CHALLENGE {nonce} {boot}")
                private = lambda req: store.handle(self.folder, req)
                if tamper:
                    with self.assertRaisesRegex(ValueError, "Unexpected guest protocol"):
                        protocol.exchange(stream, private, trace.append)
                    self.assertEqual(proc.wait(timeout=5), 2)
                    return private({"op": "inspect"}), trace, sent
                state = protocol.exchange(stream, private, trace.append)
                stream.send("CLOSE " + boot)
                self.assertEqual(stream.line("G4 POWEROFF", 2), "G4 POWEROFF " + boot)
                self.assertEqual(proc.wait(timeout=5), 0)
                return state, trace, sent
            finally:
                if proc.poll() is None:
                    proc.kill()

    def assert_read_back(self, sent):
        frames = [line for line in sent if line.startswith("RES RECORD ")]
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0], frames[1])
        _, digest, payload = frames[0].rsplit(" ", 2)
        raw = base64.b64decode(payload, validate=True)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
        self.assertEqual(json.loads(raw), self.result)

    def test_one_completed_observation_leads_to_rest(self):
        self.bind("one-observation", observation=True)
        final, trace, sent = self.session()
        self.assert_read_back(sent)
        self.assertEqual(final["disposition"], {"choice": "rest", "followup": None})
        saves = [row for row in trace if row["event"] == "decide"]
        self.assertEqual(len(saves), 2)
        self.assertEqual(saves[0]["command"], saves[1]["command"])
        self.assertEqual(final["result_count"], 1)

    def test_unrelated_completed_index_closes(self):
        self.bind("after-completion-close")
        final, _, sent = self.session()
        self.assert_read_back(sent)
        self.assertEqual(final["disposition"], {"choice": "close", "followup": None})

    def test_intent_is_distinct_and_next_entry_is_read_only(self):
        self.bind("after-completion-propose")
        final, _, sent = self.session()
        self.assert_read_back(sent)
        intent = final["disposition"]
        self.assertEqual(intent["choice"], "propose")
        self.assertRegex(intent["followup"], r"^[a-f0-9]{32}$")
        self.assertNotEqual(intent["followup"], self.operation)
        reopened, trace, sent = self.session()
        self.assert_read_back(sent)
        self.assertEqual(reopened, final)
        self.assertNotIn("decide", [r["event"] for r in trace])

    def test_stale_source_holds_without_guest_writes(self):
        self.bind("after-completion-close")
        (self.base / "source.sqlite").write_bytes(b"stale source")
        working = self.folder / "checkpoint.sqlite"
        before = working.read_bytes()
        state, trace, sent = self.session()
        self.assertEqual(state, {"status": "unknown", "writes_paused": True})
        self.assertEqual([r["command"] for r in trace], ["OPEN"])
        self.assertIn("RES UNKNOWN HOLD", sent)
        self.assertEqual(working.read_bytes(), before)

    def test_guest_rejects_corrupt_returned_result_before_deciding(self):
        self.bind("after-completion-propose")
        state, trace, _ = self.session(tamper=True)
        self.assertIsNone(state["disposition"])
        self.assertNotIn("decide", [r["event"] for r in trace])


if __name__ == "__main__":
    unittest.main()
