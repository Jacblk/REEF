"""Only original operation evidence survives the end of an ordinary activity."""

from contextlib import closing
import json
import sqlite3
import unittest
from uuid import uuid4

from reef.brains import ModelStepError, ReefAgentBackend
from tests.core import test_runtime as fixtures


class TerminalContentTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def run_turn(self, member, *steps):
        self.steps.extend(steps)
        request = dict(operation_id=uuid4().hex, objective="Transient objective 7937", wait_seconds=10)
        return request, self.core.brain(member, "run", **request)

    def assert_clear(self, state, *texts):
        for name in ("harness/harness.sqlite", "brains/brains.sqlite"):
            raw = (self.root / name).read_bytes()
            for text in ("Transient objective 7937", *texts):
                self.assertFalse(text.encode() in raw, (name, text))
        with closing(sqlite3.connect(self.root / "harness" / "harness.sqlite")) as db:
            key, raw = db.execute("SELECT turn_key,document FROM turns LIMIT 1").fetchone()
            self.assertEqual(db.execute("SELECT count(*) FROM turn_audit WHERE turn_key=?", (key,)).fetchone()[0], 0)
            document = json.loads(raw)
        self.assertTrue(document["content_cleared"])
        self.assertEqual(document["state"], state)
        for field in ("context_segments", "context_archive", "compactions", "memory", "settings"):
            self.assertNotIn(field, document)
        return document

    def test_completed_task_keeps_guest_product_and_exact_receipts_without_working_copies(self):
        member = self.member()
        request, reply = self.run_turn(member, self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "keep.txt", "content": "Guest draft 6521"}, "private-call-83"),
            self.final("Transient final text 962"))
        self.assertEqual(reply["result"]["operation_state"], "completed", reply)
        document = self.assert_clear("completed", "Transient final text 962", "Guest draft 6521", "private-call-83")
        self.assertEqual((self.services[member].workspace / "keep.txt").read_text(), "Guest draft 6521")
        self.assertEqual(document["calls"][-1]["result"], {"status": "known"})
        self.assertEqual(document["calls"][-1]["reference"]["capability"], "workspace")
        self.assertTrue(all(item["dispatch_reported"] == "settled" for item in document["steps"]))
        self.core = self.reopen()
        event, = self.core.brain(member, "events")["result"]["events"]
        self.assertTrue(event["content_cleared"])
        self.assertNotIn("text", event)
        self.assertEqual(self.core.brain(member, "run", **request)["result"], reply["result"])
        self.assertEqual(len(self.model_requests), 4)
        self.steps.append(self.final("Another task"))
        self.core.brain(member, "run", operation_id=uuid4().hex, objective="Start afresh.")
        self.assertNotIn("Transient", str(self.model_requests[-1]["input_items"]))

    def test_completed_turn_preserves_an_unconfirmed_guest_effect_without_replay(self):
        member = self.member()
        guest = self.services[member]
        original = guest.handle
        writes = []

        def lose(request):
            result = original(request)
            if request.get("command", {}).get("action") == "write":
                writes.append(request["command"]["operation_id"])
                raise TimeoutError
            return result

        guest.handle = lose
        request, reply = self.run_turn(member, self.choose("tools.discover", {}, "discover"),
            self.choose("tools.connect", {"capability": "workspace"}, "connect"),
            self.choose("workspace.write", {"path": "saved.txt", "content": "Sensitive write 88"}, "write"),
            self.final("Unknown write 443"))
        self.assertEqual(reply["result"]["operation_state"], "completed", reply)
        document = self.assert_clear("completed", "Sensitive write 88", "Unknown write 443")
        self.assertEqual(writes, [document["calls"][-1]["operation_id"]])
        self.assertEqual(document["calls"][-1]["result"]["status"], "unknown")
        replay = self.reopen().brain(member, "run", **request)
        self.assertEqual(replay["result"], reply["result"])
        self.assertEqual(len(writes), 1)

    def test_confirmed_failure_clears_content_and_keeps_the_specific_reason(self):
        member = self.member(start=False)

        def reject(_):
            raise ModelStepError("model_http_400", delivery="response_received")

        request, result = self.run_turn(member, reject)
        self.assertEqual(result["result"]["operation_state"], "failed", result)
        document = self.assert_clear("failed")
        self.assertEqual(document["reason"], "model_http_400")
        self.assertEqual(self.reopen().brain(member, "run", **request)["result"], result["result"])
        self.assertEqual(len(self.model_requests), 1)

    def test_pause_remains_private_until_confirmed_stop(self):
        member = self.member(start=False)

        def pause(_):
            raise ModelStepError("model_rate_limited", delivery="response_received")

        request, result = self.run_turn(member, pause)
        self.assertEqual(result["result"]["operation_state"], "held", result)
        path = self.root / "harness" / "harness.sqlite"
        self.assertIn(b"Transient objective 7937", path.read_bytes())
        self.core = self.reopen()
        self.core.brain(member, "interrupt", operation_id=uuid4().hex, target_operation_id=request["operation_id"])
        stopped = self.core.brain(member, "lookup", operation_id=request["operation_id"])
        self.assertEqual(stopped["result"]["operation_state"], "cancelled", stopped)
        self.assert_clear("cancelled")
        self.assertEqual(len(self.model_requests), 1)

    def test_late_save_cannot_restore_working_text_or_change_the_recorded_outcome(self):
        member = self.member(start=False)
        saved = []
        save = ReefAgentBackend._save

        def observe(backend, key, doc, **options):
            if doc["state"] == "running" and doc.get("steps"):
                saved.append((backend, key, json.loads(json.dumps(doc))))
            return save(backend, key, doc, **options)

        from unittest.mock import patch
        with patch.object(ReefAgentBackend, "_save", observe):
            _, reply = self.run_turn(member, self.final("Original answer 287"))
        self.assertEqual(reply["result"]["operation_state"], "completed")
        backend, key, stale = saved[-1]
        stale.update(final="Late private content 62", state="failed")
        snapshot = backend._read(key)
        save(backend, key, stale)
        self.assertEqual(backend._read(key), snapshot)
        self.assert_clear("completed", "Late private content 62", "Original answer 287")
