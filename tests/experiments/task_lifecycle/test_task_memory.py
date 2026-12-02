"""Public Interface tests for the separately versioned private task ledger."""

from pathlib import Path
from contextlib import closing
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_memory import LedgerUncertain, MemoryAdapter, TaskLedger, digest


TASK = "12" * 16
BOOT = "233cba9d-0c64-47b9-82ad-c75b42d8e2b6"
SCOPE = "34" * 16 + ":" + BOOT


def reference(capability, operation, principal="B"):
    return {"principal": principal, "scope": SCOPE, "capability": capability,
            "version": 1, "operation_id": operation}


def binding():
    fixture = {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
    return {"task_id": TASK, "scope": SCOPE, "principal": "B", "source_sha256": "ab" * 32,
            "fixture_sha256": digest(fixture), "fixture": fixture,
            "rule_ref": {"generation": 7, "head_sha256": "cd" * 32,
                         "rule_version": "bounded-rest-deferral-v2", "rule_sha256": "ef" * 32},
            "request_ref": reference("messaging", "56" * 16, "A")}


class TaskMemoryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-task-memory-")
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "task.sqlite"
        self.binding = binding()
        TaskLedger.create(self.path, self.binding)
        self.session = self.new_session()

    def new_session(self, *, principal="B", boot=BOOT, authorize=None, ledger=None):
        context = Context(principal, SCOPE, boot)
        return Session(context, [MemoryAdapter(context, ledger or TaskLedger(self.path, self.binding))],
                       authorize=authorize or (lambda *args: True))

    def call(self, action, arguments=None, operation=None, session=None):
        command = {"version": 1, "action": action, "arguments": arguments or {}}
        if operation is not None:
            command["operation_id"] = operation
        return (session or self.session).execute("memory", command)

    def read(self, session=None):
        return self.call("read", {"task_id": TASK}, session=session)

    def transition(self, event, data, version=0, operation="78" * 16, session=None):
        return self.call("transition", {"task_id": TASK, "expected_version": version,
                                       "event": event, "data": data}, operation, session)

    def test_identity_discovery_and_durable_decision_survive_a_fresh_session(self):
        discovered = self.call("discover")
        self.assertEqual(discovered["result"]["task_id"], TASK)
        self.assertEqual(discovered["result"]["version"], 0)
        saved = self.transition("decision", {"choice": "perform", "reason": "Private synthetic task."})
        self.assertEqual(saved["status"], "known")
        later = self.new_session(boot="3015fe9a-cedb-4191-aecb-776a5a9c6a69")
        recovered = self.read(later)["result"]["task"]
        self.assertEqual(recovered["version"], 1)
        self.assertEqual(recovered["decision"], {"choice": "perform", "reason": "Private synthetic task."})
        self.assertEqual(later.lookup(saved["operation"])["result"], saved["result"])

    def test_reserved_effects_retain_original_references_and_uncertainty_across_boots(self):
        self.transition("decision", {"choice": "perform", "reason": "Private synthetic task."})
        effect = reference("cognition", "90" * 16)
        reserved = self.transition("intent", {"slot": "cognition", "operation": effect,
                                              "request_sha256": "ab" * 32}, 1, "91" * 16)
        self.assertEqual(reserved["status"], "known")
        observed = self.transition("observation", {"slot": "cognition", "status": "unknown",
                                                   "reason": "Guest reply withheld after durable result."},
                                   2, "92" * 16)
        self.assertEqual(observed["status"], "known")
        recovered = self.read(self.new_session())["result"]["task"]
        self.assertEqual(recovered["intents"]["cognition"]["operation"], effect)
        self.assertEqual(recovered["observations"][0]["status"], "unknown")
        conflict = self.transition("intent", {"slot": "cognition", "operation": reference("cognition", "93" * 16),
                                              "request_sha256": "ab" * 32}, 3, "94" * 16)
        self.assertEqual(conflict["status"], "rejected")
        self.assertEqual(self.read()["result"]["task"]["version"], 3)

    def complete_records(self, *, omit_ack=False):
        cognition = reference("cognition", "90" * 16)
        message = reference("messaging", "91" * 16)
        result = {"operation": "sum", "value": 46}
        candidate_hash = digest({"operation": "sum"})
        ack = {"sender": "A", "task_id": TASK, "result_operation": message,
               "result_sha256": digest(result), "message_operation": reference("messaging", "92" * 16, "A"),
               "receipt_sha256": "bc" * 32}
        records = [("decision", {"choice": "perform", "reason": "Bounded private task."}),
                   ("intent", {"slot": "cognition", "operation": cognition, "request_sha256": "ab" * 32}),
                   ("checkpoint", {"visit": 1, "state": "recoverable", "reason": "Recover by original operation."}),
                   ("candidate", {"operation": "sum", "input_sha256": self.binding["fixture_sha256"],
                                  "candidate_sha256": candidate_hash, "provenance": cognition}),
                   ("result", {**result, "result_sha256": digest(result), "candidate_sha256": candidate_hash}),
                   ("intent", {"slot": "result", "operation": message, "request_sha256": "ef" * 32}),
                   ("delivery", {"message": message, "result_sha256": digest(result), "receipt_sha256": "de" * 32}),
                   ("checkpoint", {"visit": 2, "state": "waiting", "reason": "Await acknowledgement."})]
        if not omit_ack:
            records.append(("acknowledgement", ack))
        for index, (event, data) in enumerate(records):
            saved = self.transition(event, data, index, f"{index + 1:032x}")
            self.assertEqual(saved["status"], "known", (event, saved))
        return ack, result, len(records)

    def test_completion_requires_the_exact_acknowledgement_and_preserves_every_record(self):
        ack, result, version = self.complete_records()
        completed = self.transition("completion", {"acknowledgement_sha256": digest(ack),
                                                   "result_sha256": digest(result)}, version, "fe" * 16)
        self.assertEqual(completed["status"], "known")
        task = self.read(self.new_session())["result"]["task"]
        self.assertEqual(task["state"], "completed")
        self.assertEqual(len(task["history"]), 10)
        self.assertEqual(task["history"][0]["data"]["choice"], "perform")
        self.assertEqual(task["result"]["value"], 46)

    def test_queue_receipt_is_not_acknowledgement_or_completion(self):
        ack, result, version = self.complete_records(omit_ack=True)
        response = self.transition("completion", {"acknowledgement_sha256": digest(ack),
                                                  "result_sha256": digest(result)}, version, "fe" * 16)
        self.assertEqual(response["status"], "rejected")
        self.assertEqual(self.read()["result"]["task"]["state"], "waiting")

    def test_stale_and_changed_requests_do_not_replace_committed_state(self):
        data = {"choice": "perform", "reason": "Original decision."}
        saved = self.transition("decision", data)
        self.assertEqual(self.transition("decision", data), saved)
        changed = self.transition("decision", {**data, "reason": "Replacement decision."})
        self.assertEqual((changed["status"], changed["reason"]), ("rejected", "operation_conflict"))
        stale = self.transition("waiting", {"state": "waiting", "reason": "Stale writer."}, operation="99" * 16)
        self.assertEqual((stale["status"], stale["reason"]), ("rejected", "stale_task_version"))
        self.assertEqual(self.read()["result"]["task"]["version"], 1)
        self.assertEqual(self.session.lookup(saved["operation"])["result"], saved["result"])

    def test_lost_memory_reply_recovers_original_receipt_without_replacement(self):
        def lose_reply(receipt):
            raise TimeoutError("Injected after durable memory commit")
        session = self.new_session(ledger=TaskLedger(self.path, self.binding, after_commit=lose_reply))
        lost = self.transition("decision", {"choice": "perform", "reason": "Durable decision."}, session=session)
        self.assertEqual(lost["status"], "unknown")
        found = self.new_session().lookup(lost["operation"])
        self.assertEqual(found["status"], "known")
        self.assertEqual(found["result"]["receipt"]["version"], 1)
        self.assertEqual(self.read()["result"]["task"]["version"], 1)

    def test_denied_revoked_foreign_and_malformed_calls_preserve_state(self):
        for principal in ("A", "Core"):
            foreign = self.call("discover", session=self.new_session(principal=principal))
            self.assertEqual((foreign["status"], foreign["reason"]), ("rejected", "not_authorized"))
        authority = [True]
        session = self.new_session(authorize=lambda *args: authority[0])
        self.assertTrue(session.describe())
        authority[0] = False
        denied = self.transition("decision", {"choice": "perform", "reason": "Denied."}, session=session)
        self.assertEqual((denied["status"], denied["reason"]), ("rejected", "not_authorized"))
        for extra in ({"path": "arbitrary"}, {"shell": "no"}, {"choice": "accept"}):
            malformed = self.transition("decision", {"choice": "perform", "reason": "Malformed.", **extra})
            self.assertEqual((malformed["status"], malformed["reason"]), ("rejected", "invalid_command"))
        self.assertEqual(self.read()["result"]["task"]["version"], 0)

    def test_foreign_receipt_cannot_be_imported_as_an_effect_intent(self):
        self.transition("decision", {"choice": "perform", "reason": "Private task."})
        foreign = self.transition("intent", {"slot": "cognition",
                                            "operation": reference("cognition", "99" * 16, "A"),
                                            "request_sha256": "ab" * 32}, 1, "98" * 16)
        self.assertEqual(foreign["status"], "rejected")
        self.assertEqual(self.read()["result"]["task"]["intents"], {})

    def test_missing_history_latches_a_pause_even_after_bytes_are_restored(self):
        self.transition("decision", {"choice": "perform", "reason": "Retained decision."})
        original = self.path.read_bytes()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM events")
        unknown = self.read()
        self.assertEqual(unknown["status"], "unknown")
        self.assertEqual(unknown["result"], {"writes_paused": True})
        self.path.write_bytes(original)
        restored = self.read(self.new_session())
        self.assertEqual(restored["status"], "unknown")
        self.assertEqual(restored["result"], {"writes_paused": True})

    def test_anchored_missing_binding_retains_pause_after_restoration(self):
        owner = {"owner_uid": os.geteuid() if os.name == "posix" else 1,
                 "owner_gid": os.getegid() if os.name == "posix" else 1}
        if owner["owner_uid"] == 0:
            self.skipTest("The anchor is an unprivileged native worker contract; native controls switch UID")
        path = self.path.with_name("anchored.sqlite")
        value = {**self.binding, **owner}
        TaskLedger.create(path, value)
        anchor = {key: value[key] for key in ("principal", "task_id", "scope", "owner_uid", "owner_gid")}
        anchor["binding_sha256"] = digest(value)
        original = path.read_bytes()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM meta")
        with self.assertRaises(LedgerUncertain) as missing:
            TaskLedger.from_anchor(path, anchor)
        self.assertIs(missing.exception.writes_paused, True)
        path.write_bytes(original)
        with self.assertRaises(LedgerUncertain) as restored:
            TaskLedger.from_anchor(path, anchor)
        self.assertIs(restored.exception.writes_paused, True)
        self.assertTrue(path.with_name("anchored.sqlite.paused").is_file())

    def test_restart_in_fresh_python_process_has_no_authoritative_cache(self):
        saved = self.transition("decision", {"choice": "perform", "reason": "Process restart."})
        program = (
            "import json,sys\n"
            "from reef.capabilities import Context,Session\n"
            "from experiments.task_lifecycle.task_memory import TaskLedger,MemoryAdapter\n"
            "payload=json.loads(sys.stdin.read())\n"
            "context=Context('B',payload['binding']['scope'],payload['boot'])\n"
            "session=Session(context,[MemoryAdapter(context,TaskLedger(payload['path'],payload['binding']))],authorize=lambda *a:True)\n"
            "print(json.dumps(session.lookup(payload['reference'])))\n")
        import json
        result = subprocess.run([sys.executable, "-B", "-c", program], input=json.dumps({
            "path": str(self.path), "binding": self.binding, "reference": saved["operation"],
            "boot": "3015fe9a-cedb-4191-aecb-776a5a9c6a69"}), text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["result"], saved["result"])

    def test_defer_and_decline_are_valid_terminal_private_decisions(self):
        for choice, expected in (("defer", "deferred"), ("decline", "declined")):
            with self.subTest(choice=choice):
                path = self.path.with_name(choice + ".sqlite")
                TaskLedger.create(path, self.binding)
                session = self.new_session(ledger=TaskLedger(path, self.binding))
                saved = self.transition("decision", {"choice": choice, "reason": "Rest is allowed."}, session=session)
                self.assertEqual(saved["status"], "known")
                self.assertEqual(self.read(session)["result"]["task"]["state"], expected)
                later = self.transition("waiting", {"state": "waiting", "reason": "Do not reopen."}, 1,
                                        "99" * 16, session)
                self.assertEqual(later["status"], "rejected")

    def test_finite_retention_and_history_capacity_do_not_clear_original_receipts(self):
        capacity_binding = {**self.binding, "max_events": 1}
        path = self.path.with_name("bounded.sqlite")
        TaskLedger.create(path, capacity_binding)
        session = self.new_session(ledger=TaskLedger(path, capacity_binding))
        saved = self.transition("decision", {"choice": "perform", "reason": "One record only."}, session=session)
        full = self.transition("waiting", {"state": "waiting", "reason": "Full."}, 1, "99" * 16, session)
        self.assertEqual((full["status"], full["reason"]), ("rejected", "task_ledger_full"))
        self.assertEqual(session.lookup(saved["operation"])["result"], saved["result"])
        expired_binding = {**self.binding, "retention_until_ns": 1}
        expired_path = self.path.with_name("expired.sqlite")
        TaskLedger.create(expired_path, expired_binding)
        expired_session = self.new_session(ledger=TaskLedger(expired_path, expired_binding))
        self.assertEqual(self.read(expired_session)["status"], "unknown")

    @unittest.skipUnless(os.name == "posix", "Actual native worker identity requires POSIX")
    def test_actual_worker_identity_is_checked_separately_from_session_context(self):
        native_binding = {**self.binding, "owner_uid": os.geteuid() + 1, "owner_gid": os.getegid()}
        session = self.new_session(ledger=TaskLedger(self.path, native_binding))
        response = self.call("discover", session=session)
        self.assertEqual((response["status"], response["reason"]), ("rejected", "not_authorized"))


if __name__ == "__main__":
    unittest.main()
