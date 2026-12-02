"""Integrated public-Interface controls; provider and OS observations substituted."""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session, response
from experiments.task_lifecycle.rules import RulesAdapter
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.task_lifecycle.task_memory import MemoryAdapter, TaskLedger
from experiments.task_lifecycle.task_cognition import CognitionAdapter, CognitionBackend, draft_grant
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter
from experiments.task_lifecycle.task_workflow import TaskWorkflow, a_worker, digest, operation_id
from experiments.task_lifecycle.task_evidence import Evidence, source_inventory
from tests.experiments.task_lifecycle.test_rules import FileEntry, fixture
from experiments.legacy.g4_cognition.trial_windows import WindowStore


class ScopedRuleEntry(FileEntry):
    """Keep the historical rule fixture's POSIX substitutions inside its calls."""

    def open(self):
        with fixture.portable_boundaries(self.role):
            return super().open()

    def lookup(self, operation):
        with fixture.portable_boundaries(self.role):
            return super().lookup(operation)

    def publish(self, request):
        with fixture.portable_boundaries(self.role):
            return super().publish(request)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="reef-task-workflow-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.run, self.task_id, self.outer_boot = uuid4().hex, uuid4().hex, str(uuid4())
        self.scope = self.run + ":" + self.outer_boot
        self.source_files = source_inventory()
        role = self.root / "B"
        fixture.create_entry(role)
        self.api = ScopedRuleEntry(role)
        request = fixture.request_fixture(self.api.open())
        self.api.publish(request)
        current = self.api.open()
        self.rule_before = (role / "head.json").read_bytes()
        self.role = role
        self.binding = {"principal": "B", "scope": self.scope, "task_id": self.task_id,
                        "fixture": {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]},
                        "source_sha256": digest(self.source_files),
                        "rule_ref": {"generation": 7, "head_sha256": current["head_sha256"],
                                     "rule_version": current["rule"]["rule_version"],
                                     "rule_sha256": current["rule"]["rule_sha256"]},
                        "request_ref": {"principal": "A", "scope": self.scope, "capability": "messaging",
                                        "version": 1, "operation_id": operation_id(self.task_id, "request")}}
        self.binding["fixture_sha256"] = digest(self.binding["fixture"])
        self.task_path = self.root / "task.sqlite"
        TaskLedger.create(self.task_path, self.binding)
        self.messages = self.root / "messages.sqlite"
        MessageStore.provision(self.messages, scope=self.scope, task_id=self.task_id,
                               identities={"A": 1001, "B": 1002}, fixture_sha256=self.binding["fixture_sha256"],
                               expires_at_ns=time.time_ns() + 900 * 10**9,
                               retention_until_ns=time.time_ns() + 7 * 86400 * 10**9)
        args = {"task_id": self.task_id, "fixture_sha256": self.binding["fixture_sha256"],
                "source_sha256": self.binding["source_sha256"], "rule_sha256": self.binding["rule_ref"]["rule_sha256"],
                "projection": self.binding["fixture"]}
        grant = draft_grant(self.scope, **args, grant_id=uuid4().hex, not_before=100, expires_at=200, retain_until=300)
        grant.update(authorized=True, approval_ref="local-substituted-integration")
        self.grants = self.root / "grants"
        self.grants.mkdir()
        self.grant_folder = CognitionBackend.provision(self.grants, grant)
        self.calls, self.trace = [], []
        self.candidate = '{"operation":"compare"}'
        self.clock = self.enterContext(patch("experiments.legacy.g4_cognition.trial_windows.time.monotonic_ns", return_value=10**9))
        self.enterContext(patch("experiments.legacy.g4_cognition.trial_windows.live_boot", return_value=self.outer_boot))
        self.window_dir = self.root / "windows"
        self.window_dir.mkdir(mode=0o700)
        self.windows = WindowStore.create(self.window_dir, self.run, self.outer_boot)

    def sender(self, body, grant, record):
        self.calls.append(body)
        return {"id": "substituted-provider", "model": "deepseek-flash", "choices": [{"finish_reason": "stop",
                    "message": {"role": "assistant", "content": self.candidate}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 7, "total_tokens": 87}}

    def session(self, principal="B", *, lose_reply=False, authorize=None, boot=None):
        context = Context(principal, self.scope, boot or str(uuid4()))
        endpoint = MessageStore(self.messages, self.scope).endpoint(
            authenticated_uid=lambda: {"A": 1001, "B": 1002}[principal], authorize=lambda *args: True)
        adapters = [MessagingAdapter(context, endpoint)]
        if principal == "B":
            adapters.extend([MemoryAdapter(context, TaskLedger(self.task_path, self.binding)), RulesAdapter(context, self.api),
                WakeupAdapter(context, WindowStore(self.window_dir, self.run, self.outer_boot)),
                CognitionAdapter(context, CognitionBackend(self.grant_folder, sender=self.sender,
                                                          authorize=lambda *args: True, now=lambda: 150))])
        session = Session(context, adapters, authorize=authorize or (lambda *args: True))
        if lose_reply:
            execute = session.execute
            def lost(capability, command):
                result = execute(capability, command)
                if capability == "cognition" and result["status"] == "known":
                    return response("unknown", "injected_guest_reply_loss", result["operation"])
                return result
            session.execute = lost
        return session

    def seed(self):
        result = a_worker(self.session("A"), self.task_id, self.binding["fixture_sha256"], "request")
        self.assertEqual(result["status"], "known", result)

    def visit(self, number, **options):
        policy = options.pop("decision", "perform")
        return TaskWorkflow(self.session(**options), source_sha256=self.binding["source_sha256"],
                            decision=policy, trace=self.trace.append).run(number)

    def claim(self, outcome):
        operation = outcome["next_opportunity"]
        self.clock.return_value += 6 * 10**9
        claimed = self.windows.claim(operation)
        self.assertIsNotNone(claimed)
        self.assertIsNone(self.windows.claim(operation))
        return claimed

    def finish(self, claim):
        self.windows.finish(claim["operation"], claim["unit"], uuid4().hex, str(uuid4()))

    def read_task(self):
        return self.session().execute("memory", {"version": 1, "action": "read",
                                               "arguments": {"task_id": self.task_id}})["result"]["task"]

    def test_three_visits_recover_lost_candidate_and_close_only_after_a_acknowledges(self):
        self.seed()
        first = self.visit(1, lose_reply=True)
        self.assertEqual(first["state"], "recoverable", self.trace[-3:])
        self.assertEqual(self.read_task()["observations"][0]["status"], "unknown")
        claim2 = self.claim(first)
        second = self.visit(2)
        self.assertEqual(second["state"], "waiting", self.trace[-3:])
        self.finish(claim2)
        acknowledged = a_worker(self.session("A"), self.task_id, self.binding["fixture_sha256"], "acknowledge")
        self.assertEqual(acknowledged["status"], "known", acknowledged)
        claim3 = self.claim(second)
        third = self.visit(3)
        self.finish(claim3)
        self.assertEqual(third, {"state": "completed", "next_opportunity": None}, self.trace[-3:])
        recovered = self.read_task()
        self.assertEqual(recovered["state"], "completed")
        self.assertEqual(recovered["result"]["value"], -1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.windows.snapshot()), 2)
        self.assertIsNone(self.windows.claim())
        self.assertEqual((self.role / "head.json").read_bytes(), self.rule_before)

    def test_missing_acknowledgement_preserves_waiting_without_a_new_opportunity(self):
        self.seed()
        first = self.visit(1, lose_reply=True)
        claim2 = self.claim(first)
        second = self.visit(2)
        self.finish(claim2)
        claim3 = self.claim(second)
        last = self.visit(3)
        self.finish(claim3)
        self.assertEqual(last["state"], "unknown")
        self.assertEqual(last["reason"], "acknowledgement_missing_or_conflicting")
        self.assertIsNone(last["next_opportunity"])
        self.assertNotEqual(self.read_task()["state"], "completed")
        self.assertEqual(len(self.windows.snapshot()), 2)
        self.assertEqual(len(self.calls), 1)

    def test_decline_is_a_durable_valid_branch_without_model_or_wakeup(self):
        self.seed()
        outcome = self.visit(1, decision="decline")
        self.assertEqual(outcome, {"state": "declined", "next_opportunity": None})
        self.assertEqual(self.read_task()["decision"]["choice"], "decline")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.windows.snapshot(), [])

    def test_defer_is_a_durable_valid_branch_without_model_or_wakeup(self):
        self.seed()
        outcome = self.visit(1, decision="defer")
        self.assertEqual(outcome, {"state": "deferred", "next_opportunity": None})
        self.assertEqual(self.calls, [])

    def test_invalid_candidate_stops_at_recovery_and_preserves_the_original_send(self):
        self.seed()
        self.candidate = '{"operation":"sum","command":"arbitrary"}'
        first = self.visit(1, lose_reply=True)
        claim2 = self.claim(first)
        second = self.visit(2)
        self.finish(claim2)
        self.assertEqual(second["state"], "unknown")
        self.assertEqual(second["reason"], "candidate_rejected")
        self.assertIsNone(self.read_task()["result"])
        self.assertEqual(len(self.windows.snapshot()), 1)
        self.assertEqual(len(self.calls), 1)

    def test_current_authority_denial_does_not_become_a_provider_retry(self):
        self.seed()
        first = self.visit(1, authorize=lambda ctx, cap, action, args, op: not (cap == "cognition" and action == "submit" and args is not None))
        self.assertEqual(first["state"], "unknown")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.windows.snapshot(), [])

    def test_request_with_unbound_original_operation_is_not_adopted(self):
        result = self.session("A").execute("messaging", {"version": 1, "action": "send_request",
            "operation_id": uuid4().hex, "arguments": {"task_id": self.task_id,
                "fixture_sha256": self.binding["fixture_sha256"], "non_binding": True}})
        self.assertEqual(result["status"], "known")
        outcome = self.visit(1)
        self.assertEqual(outcome["state"], "unknown")
        self.assertEqual(self.calls, [])

    def test_interrupted_candidate_save_resumes_by_original_memory_operation(self):
        self.seed()
        first = self.visit(1, lose_reply=True)
        self.claim(first)
        class Crash(BaseException):
            pass
        def interrupt(row):
            if (row["kind"] == "call" and row["capability"] == "memory"
                    and row["command"]["arguments"].get("event") == "candidate"
                    and row["response"]["status"] == "known"):
                raise Crash()
        with self.assertRaises(Crash):
            TaskWorkflow(self.session(), source_sha256=self.binding["source_sha256"], trace=interrupt).run(2)
        resumed = self.visit(2)
        self.assertEqual(resumed["state"], "waiting")
        self.assertEqual(self.read_task()["result"]["value"], -1)
        self.assertEqual(len(self.calls), 1)

    def test_rule_fixture_does_not_change_identity_for_other_capability_backends(self):
        import os
        from contextlib import ExitStack
        from unittest.mock import patch
        with ExitStack() as stack:
            for name, value in (("geteuid", 12345), ("getegid", 23456), ("getgroups", [34567])):
                stack.enter_context(patch.object(os, name, return_value=value, create=True))
            self.assertEqual(self.api.open()["generation"], 7)
            self.assertEqual(os.geteuid(), 12345)
            self.assertEqual(os.getegid(), 23456)
            self.assertEqual(os.getgroups(), [34567])


def capture_local(directory):
    """Retain a substituted integration package; never label it native or live."""
    import os
    import shutil
    import subprocess
    from experiments.task_lifecycle.task_protocol import GuestSession, guest_init
    from tests.experiments.task_lifecycle.test_task_protocol import Shell

    test = WorkflowTests()
    test.setUp()
    evidence = Evidence(directory)
    boots = []
    try:
        evidence.freeze(test.source_files)
        enrolled = {p.relative_to(test.role).as_posix(): {"bytes": p.stat().st_size,
                    "sha256": __import__("hashlib").sha256(p.read_bytes()).hexdigest()}
                    for p in test.role.rglob("*") if p.is_file()}
        evidence.write("enrolled-before.json", enrolled)
        evidence.write("entry-before.json", {})
        a = evidence.session(test.session("A"), 0)
        test.assertEqual(a_worker(a, test.task_id, test.binding["fixture_sha256"], "request")["status"], "known")
        for number in (1, 2, 3):
            claim = test.claim(outcome) if number > 1 else None
            boot = str(uuid4())
            busybox = os.environ.get("REEF_INDEX_BUSYBOX")
            shell = busybox or shutil.which("bash") or shutil.which("sh")
            if not shell:
                raise RuntimeError("Actual shell required for local relay capture")
            guest_dir = test.root / ("shell-" + str(number))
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
                test.assertEqual(guest.line("G4 READY ", 5), f"G4 READY {boot} fixture")
                nonce = uuid4().hex
                guest.send("CHALLENGE " + nonce)
                test.assertEqual(guest.line("G4 CHALLENGE ", 5), f"G4 CHALLENGE {nonce} {boot}")
                proxy = GuestSession(guest, test.session(boot=boot),
                    lambda row: evidence.append("guest-frames.jsonl", {"visit": number, **row}), lose_cognition_reply=number == 1)
                outcome = TaskWorkflow(evidence.session(proxy, number), source_sha256=test.binding["source_sha256"]).run(number)
                proxy.finish(outcome)
                guest.send("CLOSE " + boot)
                test.assertEqual(guest.line("G4 POWEROFF ", 5), "G4 POWEROFF " + boot)
                test.assertEqual(proc.wait(5), 0)
                boots.append({"visit": number, "guest_boot": boot, "principal": "B", "mode": "substituted"})
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(5)
                guest.reader.join(5)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    stream.close()
            if claim:
                test.windows.finish(claim["operation"], claim["unit"], uuid4().hex, boot)
            if number == 2:
                ack = a_worker(evidence.session(test.session("A"), 0), test.task_id,
                               test.binding["fixture_sha256"], "acknowledge")
                test.assertEqual(ack["status"], "known")
        test.assertEqual(outcome["state"], "completed")
        evidence.write("boots.json", boots)
        evidence.write("memory/binding.json", test.binding)
        evidence.copy(test.task_path, "memory/task.sqlite")
        evidence.copy(test.messages, "messaging/messages.sqlite")
        evidence.copy(test.window_dir / "windows.sqlite", "wakeup.sqlite")
        for path in test.grant_folder.iterdir():
            evidence.copy(path, "cognition/" + path.name)
        evidence.write("enrolled-after.json", {p.relative_to(test.role).as_posix(): {"bytes": p.stat().st_size,
                       "sha256": __import__("hashlib").sha256(p.read_bytes()).hexdigest()}
                       for p in test.role.rglob("*") if p.is_file()})
        evidence.write("entry-after.json", {})
        evidence.append("workers.jsonl", {"mode": "substituted"})
        evidence.write("completion-readback.json", test.read_task())
        evidence.seal({"format": "reef-task-proof-v1", "run_id": test.run, "scope": test.scope,
                       "task_id": test.task_id, "fixture": test.binding["fixture"],
                       "fixture_sha256": test.binding["fixture_sha256"], "source_sha256": test.binding["source_sha256"],
                       "rule_sha256": test.binding["rule_ref"]["rule_sha256"], "mode": "substituted",
                       "provider_mode": "substituted", "identities": {"A": {"uid": 1001, "gid": 1001},
                           "B": {"uid": 1002, "gid": 1002}, "Core": {"uid": 1003, "gid": 1003}},
                       "operations": {label: operation_id(test.task_id, label) for label in
                                      ("request", "cognition", "result", "acknowledgement", "visit-2", "visit-3")}})
        return {"state": "completed", "mode": "substituted", "provider_calls": len(test.calls)}
    finally:
        test.doCleanups()


if __name__ == "__main__":
    unittest.main()
