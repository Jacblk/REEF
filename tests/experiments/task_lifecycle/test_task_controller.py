"""Actual-shell controls for the guest-local bounded task controller."""

import copy
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from uuid import uuid4

from reef.capabilities import response
from experiments.task_lifecycle.task_memory import TaskLedger
from experiments.task_lifecycle.task_protocol import GuestSession, guest_init
from experiments.task_lifecycle.task_workflow import digest, operation_id
import tests.experiments.task_lifecycle.test_task_workflow as legacy
from tests.experiments.task_lifecycle.test_task_protocol import Shell


OPERATION_LABELS = (
    "cognition", "result", "visit-2", "visit-3", "memory:decision",
    *(f"memory:{kind}:{slot}" for kind in ("intent", "observation", "reconciled")
      for slot in ("cognition", "result", "visit-2", "visit-3")),
    *(f"memory:{name}" for name in ("candidate", "result", "delivery", "acknowledgement", "completion")),
    "memory:checkpoint:1", "memory:checkpoint:2",
    "memory:waiting:1", "memory:waiting:2", "memory:waiting:3",
)


def operation_catalogue(task_id):
    return {"op:" + label: operation_id(task_id, label) for label in OPERATION_LABELS}


class SyntheticRuleEntry:
    """A fresh file-backed rule, independent from the enrolled generation-7 entry."""

    def __init__(self, path, choice):
        text = "REEF bounded task controller fixture: " + choice + " a new non-binding task."
        rule = {"rule_version": "task-controller-" + choice + "-v1",
                "rule_sha256": __import__("hashlib").sha256(text.encode("ascii")).hexdigest(),
                "rule_text": text, "task_choice": choice}
        self.view = {"status": "ready", "writes_paused": False, "generation": 1,
                     "head_sha256": digest(rule), "rule": rule, "adoption": None, "revision": None}
        path.write_text(json.dumps(self.view, sort_keys=True, separators=(",", ":")), encoding="ascii")
        self.path = path

    def open(self):
        return json.loads(self.path.read_text(encoding="ascii"))

    def reference(self):
        return {key: self.view[key] for key in ("generation", "head_sha256")} | {
            "rule_version": self.view["rule"]["rule_version"],
            "rule_sha256": self.view["rule"]["rule_sha256"]}


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = legacy.WorkflowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.trace, self.boots = [], []

    def bind_rule(self, choice=None, seed=True):
        fixture = self.fixture
        binding = copy.deepcopy(fixture.binding)
        if choice is not None:
            fixture.api = SyntheticRuleEntry(fixture.root / ("rule-" + choice + ".json"), choice)
            binding["rule_ref"] = fixture.api.reference()
        binding["controller"] = {"version": 1, "operations": operation_catalogue(fixture.task_id)}
        fixture.binding = binding
        fixture.task_path.unlink()
        TaskLedger.create(fixture.task_path, binding)
        if seed:
            fixture.seed()

    def run_visit(self, number, *, lose_reply=False, authorize=None,
                  lose_memory_event=None, lose_result_reply=False, evidence=None, boots=None):
        fixture = self.fixture
        boot = str(uuid4())
        busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        shell = busybox or shutil.which("bash") or shutil.which("sh")
        if not shell:
            self.skipTest("Requires an existing shell; no software is installed")
        guest_dir = fixture.root / ("controller-shell-" + str(number) + "-" + boot)
        guest_dir.mkdir()
        (guest_dir / "guest.sh").write_bytes(guest_init())
        setup = '. ./guest.sh; bb() { command "$@"; }; boot=$1; release=fixture; session'
        if busybox:
            setup = '. ./guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; boot=$1; release=fixture; session'
        proc = subprocess.Popen([*([shell, "sh"] if busybox else [shell]), "-c", setup, "fixture", boot],
            cwd=guest_dir, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        guest = Shell(proc)
        guest.boot = boot
        try:
            ready = guest.line("G4 READY ", 5)
            self.assertEqual(ready, f"G4 READY {boot} fixture")
            if evidence is not None:
                evidence.append("guest-frames.jsonl", {"visit": number, "event": "frame",
                                                       "from": "guest", "line": ready})
            nonce = uuid4().hex
            guest.send("CHALLENGE " + nonce)
            if evidence is not None:
                evidence.append("guest-frames.jsonl", {"visit": number, "event": "frame",
                                                       "from": "driver", "line": "CHALLENGE " + nonce})
            challenged = guest.line("G4 CHALLENGE ", 5)
            self.assertEqual(challenged, f"G4 CHALLENGE {nonce} {boot}")
            if evidence is not None:
                evidence.append("guest-frames.jsonl", {"visit": number, "event": "frame",
                                                       "from": "guest", "line": challenged})
            session = fixture.session(boot=boot, authorize=authorize)
            original_execute = session.execute
            lost = set()
            def execute(capability, command):
                result = original_execute(capability, command)
                kind = (capability, command.get("action"), command.get("arguments", {}).get("event"))
                if (result["status"] == "known" and kind not in lost
                        and (capability == "memory" and lose_memory_event is not None
                             and command.get("arguments", {}).get("event") == lose_memory_event
                             or capability == "messaging" and command.get("action") == "send_result" and lose_result_reply)):
                    lost.add(kind)
                    return response("unknown", "injected_committed_reply_loss", result["operation"])
                return result
            session.execute = execute
            backend = session if evidence is None else evidence.session(session, number)
            trace = self.trace.append if evidence is None else lambda row: evidence.append(
                "guest-frames.jsonl", {"visit": number, **row})
            proxy = GuestSession(guest, backend, trace, lose_cognition_reply=lose_reply)
            outcome = proxy.run_controller(fixture.binding["source_sha256"])
            self.boots.append((number, boot))
            guest.send("CLOSE " + boot)
            self.assertEqual(guest.line("G4 POWEROFF ", 5), "G4 POWEROFF " + boot)
            self.assertEqual(proc.wait(5), 0, proc.stderr.read())
            if boots is not None:
                boots.append({"visit": number, "guest_boot": boot, "principal": "B", "mode": "substituted",
                              "outcome": outcome})
            return outcome
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(5)
            guest.reader.join(5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()

    def test_guest_selects_decline_from_an_independent_persistent_rule(self):
        enrolled_before = self.fixture.rule_before
        self.bind_rule("decline")
        outcome = self.run_visit(1)
        self.assertEqual(outcome, {"state": "declined", "next_opportunity": None, "reason": None})
        task = self.fixture.read_task()
        self.assertEqual(task["decision"]["choice"], "decline")
        self.assertEqual(task["decision"]["basis"]["rule_ref"], self.fixture.binding["rule_ref"])
        self.assertEqual(self.fixture.calls, [])
        self.assertEqual(self.fixture.windows.snapshot(), [])
        self.assertEqual((self.fixture.role / "head.json").read_bytes(), enrolled_before)
        requests = [row for row in self.trace if row.get("event") == "guest-request"]
        self.assertEqual(requests[0]["request"], {"method": "describe"})
        self.assertTrue(requests)
        self.assertFalse(any(row.get("event") == "frame" and row.get("from") == "driver"
                             and row.get("line", "").startswith("RPC ") for row in self.trace))

    def test_same_guest_controller_defers_without_model_or_wakeup(self):
        self.bind_rule("defer")
        outcome = self.run_visit(1)
        self.assertEqual(outcome, {"state": "deferred", "next_opportunity": None, "reason": None})
        self.assertEqual(self.fixture.read_task()["decision"]["choice"], "defer")
        self.assertEqual(self.fixture.calls, [])
        self.assertEqual(self.fixture.windows.snapshot(), [])

    def test_guest_performs_three_visits_and_recovers_original_operations(self):
        self.bind_rule()
        first = self.run_visit(1, lose_reply=True)
        self.assertEqual(first["state"], "recoverable", self.trace[-3:])
        self.assertEqual(self.fixture.read_task()["observations"][0]["status"], "unknown")
        claim2 = self.fixture.claim(first)
        second = self.run_visit(2)
        self.assertEqual(second["state"], "waiting", self.trace[-3:])
        self.fixture.finish(claim2)
        acknowledged = legacy.a_worker(self.fixture.session("A"), self.fixture.task_id,
                                       self.fixture.binding["fixture_sha256"], "acknowledge")
        self.assertEqual(acknowledged["status"], "known")
        claim3 = self.fixture.claim(second)
        third = self.run_visit(3)
        self.fixture.finish(claim3)
        self.assertEqual(third, {"state": "completed", "next_opportunity": None, "reason": None})
        task = self.fixture.read_task()
        self.assertEqual(task["state"], "completed")
        self.assertEqual(task["decision"]["basis"]["rule_ref"], self.fixture.binding["rule_ref"])
        self.assertEqual(task["result"]["value"], -1)
        self.assertEqual(len(self.fixture.calls), 1)
        self.assertEqual(len(self.fixture.windows.snapshot()), 2)
        self.assertIsNone(self.fixture.windows.claim())
        self.assertEqual((self.fixture.role / "head.json").read_bytes(), self.fixture.rule_before)
        for number, boot in self.boots:
            requests = [row["request"] for row in self.trace
                        if row.get("event") == "guest-request" and row.get("guest_boot") == boot]
            self.assertEqual(requests[0], {"method": "describe"}, number)

    def test_missing_ack_cannot_complete_or_create_another_effect(self):
        self.bind_rule()
        first = self.run_visit(1, lose_reply=True)
        claim2 = self.fixture.claim(first)
        second = self.run_visit(2)
        self.fixture.finish(claim2)
        claim3 = self.fixture.claim(second)
        third = self.run_visit(3)
        self.fixture.finish(claim3)
        self.assertEqual(third["state"], "unknown")
        self.assertEqual(third["reason"], "acknowledgement_missing_or_conflicting")
        self.assertIsNone(third["next_opportunity"])
        task = self.fixture.read_task()
        self.assertEqual(task["state"], "unknown")
        self.assertIsNone(task["acknowledgement"])
        waiting = [row for row in task["history"] if row["event"] == "waiting"]
        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0]["data"]["reason"], "acknowledgement_missing_or_conflicting")
        self.assertEqual(len(self.fixture.windows.snapshot()), 2)
        self.assertEqual(len(self.fixture.calls), 1)

    def test_conflicting_ack_cannot_complete(self):
        self.bind_rule()
        first = self.run_visit(1, lose_reply=True)
        claim2 = self.fixture.claim(first)
        second = self.run_visit(2)
        self.fixture.finish(claim2)
        acknowledged = legacy.a_worker(self.fixture.session("A"), self.fixture.task_id,
                                       self.fixture.binding["fixture_sha256"], "acknowledge")
        self.assertEqual(acknowledged["status"], "known")
        with closing(sqlite3.connect(self.fixture.messages)) as database, database:
            database.execute("DROP TRIGGER forbid_messages_update")
            raw_payload, raw_receipt = database.execute(
                "SELECT payload,receipt FROM messages WHERE kind='acknowledgement'").fetchone()
            payload, receipt = json.loads(raw_payload), json.loads(raw_receipt)
            payload["result_digest"] = "00" * 32
            receipt["payload"] = payload
            receipt["payload_sha256"] = digest(payload)
            database.execute("UPDATE messages SET payload=?,receipt=? WHERE kind='acknowledgement'",
                (json.dumps(payload, sort_keys=True, separators=(",", ":")),
                 json.dumps(receipt, sort_keys=True, separators=(",", ":"))))
        claim3 = self.fixture.claim(second)
        third = self.run_visit(3)
        self.fixture.finish(claim3)
        self.assertEqual(third["state"], "unknown")
        self.assertEqual(third["reason"], "acknowledgement_missing_or_conflicting")
        self.assertNotEqual(self.fixture.read_task()["state"], "completed")

    def test_illegal_candidate_is_not_adopted_or_resubmitted(self):
        self.bind_rule()
        self.fixture.candidate = '{"operation":"sum","command":"arbitrary"}'
        first = self.run_visit(1, lose_reply=True)
        claim2 = self.fixture.claim(first)
        second = self.run_visit(2)
        self.fixture.finish(claim2)
        self.assertEqual(second["state"], "unknown")
        self.assertEqual(second["reason"], "candidate_rejected")
        self.assertIsNone(self.fixture.read_task()["result"])
        self.assertIsNone(self.fixture.read_task()["candidate"])
        self.assertEqual(len(self.fixture.windows.snapshot()), 1)
        self.assertEqual(len(self.fixture.calls), 1)

    def test_revoked_cognition_authority_has_no_send_or_replacement_effect(self):
        self.bind_rule()
        def authorize(context, capability, action, arguments, operation):
            return not (capability == "cognition" and action == "submit" and arguments is not None)
        outcome = self.run_visit(1, authorize=authorize)
        self.assertEqual(outcome["state"], "unknown")
        self.assertEqual(outcome["reason"], "not_authorized")
        self.assertEqual(self.fixture.calls, [])
        self.assertEqual(self.fixture.windows.snapshot(), [])
        task = self.fixture.read_task()
        self.assertEqual(task["decision"]["choice"], "perform")
        self.assertIsNone(task["candidate"])
        self.assertIsNone(task["result"])

    def test_missing_private_evidence_keeps_a_sticky_pause_across_boots(self):
        self.bind_rule()
        with closing(sqlite3.connect(self.fixture.task_path)) as database, database:
            database.execute("DELETE FROM meta")
        for _ in range(2):
            outcome = self.run_visit(1)
            self.assertEqual(outcome["state"], "unknown")
            self.assertEqual(outcome["reason"], "task_evidence_unavailable")
            self.assertTrue(self.fixture.task_path.with_name(self.fixture.task_path.name + ".paused").is_file())
            self.assertEqual(self.fixture.calls, [])
            self.assertEqual(self.fixture.windows.snapshot(), [])

    def test_terminal_decline_replay_recovers_the_original_decision_only(self):
        self.bind_rule("decline")
        for _ in range(2):
            outcome = self.run_visit(1)
            self.assertEqual(outcome["state"], "declined")
            self.assertEqual(self.fixture.calls, [])
            self.assertEqual(self.fixture.windows.snapshot(), [])
        task = self.fixture.read_task()
        self.assertEqual(task["version"], 1)
        self.assertEqual(len(task["history"]), 1)
        self.assertEqual(task["decision"]["choice"], "decline")

    def test_committed_memory_and_message_reply_losses_recover_by_original_reference(self):
        self.bind_rule()
        first = self.run_visit(1, lose_reply=True)
        claim2 = self.fixture.claim(first)
        second = self.run_visit(2, lose_memory_event="candidate", lose_result_reply=True)
        self.assertEqual(second["state"], "waiting")
        self.fixture.finish(claim2)
        acknowledged = legacy.a_worker(self.fixture.session("A"), self.fixture.task_id,
                                       self.fixture.binding["fixture_sha256"], "acknowledge")
        self.assertEqual(acknowledged["status"], "known")
        claim3 = self.fixture.claim(second)
        third = self.run_visit(3)
        self.fixture.finish(claim3)
        self.assertEqual(third["state"], "completed")
        task = self.fixture.read_task()
        operations = [row["operation_id"] for row in task["history"]]
        self.assertEqual(len(operations), len(set(operations)))
        self.assertEqual(len([row for row in task["history"] if row["event"] == "candidate"]), 1)
        self.assertEqual(len([row for row in task["history"] if row["event"] == "delivery"]), 1)
        self.assertEqual(len(self.fixture.calls), 1)
        self.assertEqual(len(self.fixture.windows.snapshot()), 2)


def capture_controller_local(directory, choice=None):
    """Capture substituted guest-controller evidence without native or live claims."""
    import hashlib
    from experiments.task_lifecycle.task_evidence import Evidence
    from experiments.task_lifecycle.task_workflow import a_worker

    test = ControllerTests()
    test.setUp()
    fixture = test.fixture
    evidence = Evidence(directory)
    boots = []
    try:
        test.bind_rule(choice, seed=False)
        evidence.freeze(fixture.source_files)
        enrolled = {path.relative_to(fixture.role).as_posix(): {
            "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in fixture.role.rglob("*") if path.is_file()}
        evidence.write("enrolled-before.json", enrolled)
        evidence.write("entry-before.json", {})
        requester = evidence.session(fixture.session("A"), 0)
        test.assertEqual(a_worker(requester, fixture.task_id,
                                  fixture.binding["fixture_sha256"], "request")["status"], "known")
        if choice in ("defer", "decline"):
            outcome = test.run_visit(1, evidence=evidence, boots=boots)
        else:
            first = test.run_visit(1, lose_reply=True, evidence=evidence, boots=boots)
            claim2 = fixture.claim(first)
            second = test.run_visit(2, lose_memory_event="candidate", lose_result_reply=True,
                                    evidence=evidence, boots=boots)
            fixture.windows.finish(claim2["operation"], claim2["unit"], uuid4().hex, boots[-1]["guest_boot"])
            acknowledged = a_worker(evidence.session(fixture.session("A"), 0), fixture.task_id,
                                    fixture.binding["fixture_sha256"], "acknowledge")
            test.assertEqual(acknowledged["status"], "known")
            claim3 = fixture.claim(second)
            outcome = test.run_visit(3, evidence=evidence, boots=boots)
            fixture.windows.finish(claim3["operation"], claim3["unit"], uuid4().hex, boots[-1]["guest_boot"])
        expected_state = "completed" if choice is None else {"defer": "deferred", "decline": "declined"}[choice]
        test.assertEqual(outcome["state"], expected_state)
        evidence.write("boots.json", boots)
        evidence.write("memory/binding.json", fixture.binding)
        evidence.copy(fixture.task_path, "memory/task.sqlite")
        evidence.copy(fixture.messages, "messaging/messages.sqlite")
        evidence.copy(fixture.window_dir / "windows.sqlite", "wakeup.sqlite")
        for path in fixture.grant_folder.iterdir():
            evidence.copy(path, "cognition/" + path.name)
        evidence.write("enrolled-after.json", {path.relative_to(fixture.role).as_posix(): {
            "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in fixture.role.rglob("*") if path.is_file()})
        evidence.write("entry-after.json", {})
        evidence.append("workers.jsonl", {"mode": "substituted"})
        evidence.write("completion-readback.json", fixture.read_task())
        evidence.seal({"format": "reef-task-controller-proof-v1", "mode": "substituted",
            "provider_mode": "substituted", "controller_sha256": hashlib.sha256(guest_init()).hexdigest(),
            "run_id": fixture.run, "scope": fixture.scope, "task_id": fixture.task_id,
            "fixture": fixture.binding["fixture"], "fixture_sha256": fixture.binding["fixture_sha256"],
            "source_sha256": fixture.binding["source_sha256"],
            "rule_sha256": fixture.binding["rule_ref"]["rule_sha256"],
            "expected_state": expected_state,
            "identities": {"A": {"uid": 1001, "gid": 1001}, "B": {"uid": 1002, "gid": 1002},
                           "Core": {"uid": 1003, "gid": 1003}},
            "operations": {label: operation_id(fixture.task_id, label) for label in
                           ("request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}})
        return {"state": outcome["state"], "mode": "substituted", "provider_calls": len(fixture.calls)}
    finally:
        test.doCleanups()


if __name__ == "__main__":
    unittest.main()
