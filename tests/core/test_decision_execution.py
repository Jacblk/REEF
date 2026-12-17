"""Core executes in-scope decision approvals and refuses the hard exclusions."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core, DecisionModel, LocalDecisionAdapter
from tests.habitats._image import raw_image


MODEL = {"id": "convaiinnovations/laya-multilingual",
         "revision": "e4e9ddf21a7b1903b7acffd8814ad4307bf63a67",
         "runtime": "laya", "runtime_version": "0.5.12"}
HUMAN = {"kind": "human"}
NOTE = "A bounded starting note."
EXCLUDED = ("create_member", "terminate_member", "delete_member_data",
            "authorize_copy", "copy_member", "fork_member")


class ScriptedBackend:
    """Duck-typed decision backend. It is not the local Laya adapter."""

    def __init__(self, choose):
        self.choose = choose
        self.calls = []

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        self.calls.append({"purpose": purpose, "projection": projection,
                           "candidates": [item["id"] for item in candidates]})
        chosen = self.choose(purpose, candidates)
        if chosen == "abstain":
            return {"status": "abstained", "candidate_id": None, "reason": "model_abstained"}
        if chosen == "raise":
            raise RuntimeError("backend down")
        return {"status": "selected", "candidate_id": chosen, "reason": "model_selection"}


class VendorBackend(DecisionModel):
    """Stand-in for a later closed-source decision API."""

    def __init__(self):
        self.calls = []

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        self.calls.append(purpose)
        return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "vendor_selection"}


class DecisionExecutionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-decision-execution-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.root = self.folder / "core"
        image = raw_image(self.folder)
        self.principal, self.host_boot = "decision-operator", str(uuid4())
        Core.provision(self.root, image=image, disk_mb=32, principal=self.principal)
        self.now = 1_000_000_000_000

    def core(self, backend, clock=None, reminder_sender=None):
        return Core(self.root, principal=self.principal, host_boot=self.host_boot,
                    model_access_factory=lambda *args, **kwargs: object(),
                    decision_model=backend, decision_clock=clock, birth_reminder_sender=reminder_sender)

    def op(self):
        return uuid4().hex

    def members(self, core):
        listed = core.execute("members", "list", {"cursor": "", "limit": 32})
        self.assertEqual(listed["status"], "known", listed)
        return listed["result"]["members"]

    def private_bytes(self):
        return [(path.relative_to(self.root).as_posix(), path.read_bytes())
                for path in sorted(self.root.rglob("private.sqlite"))]

    def birth(self, core, backend=None):
        request_id = self.op()
        queued = core.execute_decision(
            "queue_birth", self.op(), actor=dict(HUMAN),
            request_id=request_id, intent="create_member", name="Ada", note=NOTE,
        )
        self.assertEqual(queued["status"], "known", queued)
        self.assertEqual(queued["result"]["queued"], True, queued)
        created = core.execute_decision(
            "commit_birth", self.op(), actor=dict(HUMAN), request_id=request_id,
        )
        self.assertEqual(created["status"], "known", created)
        self.assertEqual(created["result"]["state"], "executed")
        return created["result"]["member_id"]

    def test_execution_path_accepts_any_backend_and_is_not_the_laya_adapter(self):
        source = (Path(__file__).resolve().parents[2] / "reef/core/_impl/decision_execution.py").read_text(encoding="utf-8")
        self.assertNotIn("LocalDecisionAdapter", source)
        self.assertNotIn("laya", source.lower())
        vendor = VendorBackend()
        duck = ScriptedBackend(lambda purpose, candidates: candidates[0]["id"])
        for backend in (vendor, duck):
            root = self.folder / backend.__class__.__name__
            Core.provision(root, image=self.folder / "trixie.raw", disk_mb=32, principal=self.principal)
            core = Core(root, principal=self.principal, host_boot=self.host_boot,
                        model_access_factory=lambda *args, **kwargs: object(), decision_model=backend)
            member = self.birth(core)
            ordered = core.execute_decision("order_work", self.op(), actor=dict(HUMAN),
                                            member_id=member, reason="Inspect the queue")
            self.assertEqual(ordered["result"]["state"], "executed", ordered)
            self.assertIs(ordered["result"]["human_review"], False)
            self.assertFalse(ordered["result"]["dispatched"])
            self.assertEqual(ordered["result"]["effect"], "work_order_recorded")
        self.assertEqual(vendor.calls, ["birth_precheck", "birth_recheck", "order_work"])
        self.assertIsInstance(LocalDecisionAdapter("http://127.0.0.1:9"), DecisionModel)

    def test_local_laya_backend_executes_an_in_scope_approval(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(request)
                result = {"format": "reef-decision-v1", "binding": request["binding"],
                          "status": "selected", "candidate_id": request["candidates"][0]["id"],
                          "reason": "model_selection", "model": dict(MODEL),
                          "usage": {"input_tokens": 12, "truncated": False}, "elapsed_seconds": 0.01}
                data = json.dumps(result).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        core = self.core(LocalDecisionAdapter("http://127.0.0.1:%d" % server.server_port))
        member = self.birth(core)
        ordered = core.execute_decision("order_work", self.op(), actor=dict(HUMAN),
                                        member_id=member, reason="Inspect the queue")
        self.assertEqual(ordered["result"]["state"], "executed", ordered)
        self.assertEqual([item["binding"]["purpose"] for item in requests],
                         ["birth_precheck", "birth_recheck", "order_work"])
        self.assertNotIn(NOTE, json.dumps(requests))

    def test_excluded_acts_do_not_run_even_when_a_human_asks(self):
        backend = ScriptedBackend(lambda purpose, candidates: candidates[0]["id"])
        core = self.core(backend)
        for action in EXCLUDED:
            with self.subTest(action=action):
                refused = core.execute_decision(action, self.op(), actor=dict(HUMAN),
                                                member_id="ab" * 16, name="Ada", note=NOTE, intent="terminate")
                self.assertEqual(refused["status"], "rejected", refused)
                self.assertEqual(refused["reason"], "decision_excluded")
        self.assertEqual(backend.calls, [])
        self.assertEqual(self.members(core), [])
        again = core.execute_decision("create_member", self.op(), actor={"kind": "member", "member_id": "cd" * 16},
                                     name="Ada", note=NOTE)
        self.assertEqual(again["reason"], "decision_excluded")
        with self.assertRaises(ValueError):
            core.execute_decision("commit_birth", self.op(), actor={"kind": "model"}, name="Ada", note=NOTE)
        self.assertEqual(self.members(core), [])

    def test_birth_is_queued_without_commit_and_recheck_gates_the_human_commit(self):
        backend = ScriptedBackend(lambda purpose, candidates: "queue" if purpose == "birth_precheck" else "defer")
        core = self.core(backend)
        missing_req = core.execute_decision("commit_birth", self.op(), actor=dict(HUMAN), name="Ada", note=NOTE)
        self.assertEqual(missing_req["reason"], "birth_request_required")
        req_id = self.op()
        queued = core.execute_decision("queue_birth", self.op(), actor=dict(HUMAN),
                                       request_id=req_id, intent="create_member", name="Ada", note=NOTE)
        self.assertEqual(queued["result"]["queued"], True, queued)
        self.assertEqual(self.members(core), [])
        self.assertEqual(backend.calls[0]["candidates"], ["queue", "defer"])
        self.assertNotIn("create_member", backend.calls[0]["candidates"])
        self.assertNotIn(NOTE, json.dumps(backend.calls))
        deferred = core.execute_decision("commit_birth", self.op(), actor=dict(HUMAN), request_id=req_id)
        self.assertEqual(deferred["result"]["state"], "deferred", deferred)
        self.assertEqual(self.members(core), [])
        member_actor = core.execute_decision("commit_birth", self.op(),
                                             actor={"kind": "member", "member_id": "ab" * 16},
                                             request_id=req_id)
        self.assertEqual(member_actor["reason"], "human_creation_required")
        hostile = self.core(ScriptedBackend(lambda purpose, candidates: "create_member"))
        refused = hostile.execute_decision("commit_birth", self.op(), actor=dict(HUMAN), request_id=req_id)
        self.assertEqual(refused["reason"], "decision_excluded", refused)
        self.assertEqual(self.members(core) + self.members(hostile), [])

        blocked = self.core(ScriptedBackend(lambda purpose, candidates: "raise"))
        fallback_commit = blocked.execute_decision("commit_birth", self.op(), actor=dict(HUMAN), request_id=req_id)
        self.assertEqual(fallback_commit["status"], "known", fallback_commit)
        self.assertEqual(fallback_commit["result"]["state"], "executed")
        self.assertIs(fallback_commit["result"]["fallback_used"], True)
        self.assertEqual(len(self.members(blocked)), 1)

        missing_root = self.folder / "missing-backend-core"
        Core.provision(missing_root, image=self.folder / "trixie.raw", disk_mb=32, principal=self.principal)
        missing = Core(missing_root, principal=self.principal, host_boot=self.host_boot,
                       model_access_factory=lambda *args, **kwargs: object(), decision_model=None)
        missing_req_id = self.op()
        missing_q = missing.execute_decision("queue_birth", self.op(), actor=dict(HUMAN),
                                             request_id=missing_req_id, intent="create_member",
                                             name="Ada", note=NOTE)
        self.assertIs(missing_q["result"]["queued"], True)
        self.assertIs(missing_q["result"]["fallback_used"], True)
        missing_c = missing.execute_decision("commit_birth", self.op(), actor=dict(HUMAN),
                                             request_id=missing_req_id)
        self.assertEqual(missing_c["result"]["state"], "executed")
        self.assertIs(missing_c["result"]["fallback_used"], True)
        self.assertEqual(len(self.members(missing)), 1)

        passing = ScriptedBackend(lambda purpose, candidates: candidates[0]["id"])
        pass_root = self.folder / "passing-core"
        Core.provision(pass_root, image=self.folder / "trixie.raw", disk_mb=32, principal=self.principal)
        born = Core(pass_root, principal=self.principal, host_boot=self.host_boot,
                    model_access_factory=lambda *args, **kwargs: object(), decision_model=passing)
        pass_req_id = self.op()
        other_req_id = self.op()
        born.execute_decision("queue_birth", self.op(), actor=dict(HUMAN),
                              request_id=pass_req_id, intent="create_member", name="Ada", note=NOTE)
        first = born.execute_decision("commit_birth", operation := self.op(), actor=dict(HUMAN),
                                      request_id=pass_req_id)
        retry = born.execute_decision("commit_birth", operation, actor=dict(HUMAN),
                                      request_id=pass_req_id)
        self.assertEqual(retry, first)
        self.assertEqual(len(self.members(born)), 1)
        self.assertEqual(len(passing.calls), 2)
        conflict = born.execute_decision("commit_birth", operation, actor=dict(HUMAN),
                                         request_id=other_req_id)
        self.assertEqual(conflict["reason"], "operation_conflict")
        self.assertEqual(len(self.members(born)), 1)

    def test_only_a_human_terminates_and_stage_b_recheck_cannot_decide_it(self):
        backend = ScriptedBackend(lambda purpose, candidates: candidates[0]["id"])
        core = self.core(backend)
        member = self.birth(core)
        other = self.birth(core)
        self_end = core.execute_decision("termination_stage_a", self.op(),
                                        actor={"kind": "member", "member_id": member},
                                        member_id=member, intent="terminate")
        self.assertEqual(self_end["reason"], "member_cannot_end_itself", self_end)
        other_end = core.execute_decision("termination_stage_a", self.op(),
                                          actor={"kind": "member", "member_id": member},
                                          member_id=other, intent="terminate")
        self.assertEqual(other_end["reason"], "human_termination_required")
        chat = core.execute_decision("termination_stage_a", self.op(), actor=dict(HUMAN),
                                     member_id=member, intent="I am done, please stop")
        self.assertEqual(chat["reason"], "termination_intent_required")
        self.assertIsNone(core.decision_status(member)["result"]["termination"])
        stage_a = core.execute_decision("termination_stage_a", self.op(), actor=dict(HUMAN),
                                        member_id=member, intent="terminate")
        self.assertEqual(stage_a["result"]["stage"], "stage_a", stage_a)
        self.assertEqual(len(backend.calls), 4)
        stage_a_id = stage_a["result"]["stage_a_id"]
        early = core.execute_decision("termination_stage_b", self.op(), actor=dict(HUMAN),
                                      member_id=other, intent="terminate")
        self.assertEqual(early["reason"], "termination_stage_a_required")
        deferring = ScriptedBackend(lambda purpose, candidates: "defer" if purpose == "termination_recheck" else "pass")
        held = self.core(deferring)
        deferred = held.execute_decision("termination_stage_b", self.op(), actor=dict(HUMAN),
                                         member_id=member, stage_a_id=stage_a_id, intent="terminate")
        self.assertEqual(deferred["result"]["state"], "deferred", deferred)
        self.assertEqual(held.decision_status(member)["result"]["termination"]["stage"], "stage_a")
        self.assertFalse(held.decision_status(member)["result"]["termination"]["termination_decided"])
        hostile = self.core(ScriptedBackend(lambda purpose, candidates: "terminate_member"))
        self.assertEqual(hostile.execute_decision(
            "termination_stage_b", self.op(), actor=dict(HUMAN), member_id=member, stage_a_id=stage_a_id, intent="terminate")["reason"],
            "decision_excluded")
        self.assertNotEqual(hostile.decision_status(member)["result"]["termination"]["stage"], "sealed")
        missing = self.core(None)
        fallback = missing.execute_decision(
            "termination_stage_b", self.op(), actor=dict(HUMAN), member_id=member, stage_a_id=stage_a_id, intent="terminate")
        self.assertEqual(fallback["result"]["state"], "executed", fallback)
        self.assertIs(fallback["result"]["fallback_used"], True)
        self.assertEqual(deferring.calls[0]["candidates"], ["pass", "defer"])
        self.assertNotIn("terminate_member", deferring.calls[0]["candidates"])

    def test_passing_stage_b_seals_without_deleting_or_confirming_an_off_host_stop(self):
        backend = ScriptedBackend(lambda purpose, candidates: "pass")
        core = self.core(backend)
        member = self.birth(core)
        preserved = self.private_bytes()
        self.assertTrue(preserved)
        stage_a_id = self.op()
        core.execute_decision("termination_stage_a", stage_a_id, actor=dict(HUMAN),
                              member_id=member, intent="terminate")
        finished = core.execute_decision("termination_stage_b", self.op(), actor=dict(HUMAN),
                                         member_id=member, stage_a_id=stage_a_id, intent="terminate")
        record = finished["result"]["record"]
        self.assertTrue(finished["result"]["termination_decided"])
        self.assertFalse(finished["result"]["execution_confirmed_stopped"])
        self.assertEqual(record["requested_by"], self.principal)
        self.assertEqual(record["decided_by"], self.principal)
        self.assertEqual(record["reviewed_by"], self.principal)
        self.assertEqual(record["data_decision"], "sealed_indefinitely")
        self.assertFalse(record["private_content"])
        self.assertNotIn("note", record)
        observed = core.execute("members", "read", {"member_id": member})
        self.assertEqual(observed["result"]["member"]["identity_state"], "registered")
        self.assertEqual(self.private_bytes(), preserved)
        status = core.decision_status(member)["result"]
        self.assertTrue(status["admissions_closed"])
        self.assertTrue(status["termination"]["termination_decided"])
        self.assertFalse(status["termination"]["execution_confirmed_stopped"])
        withdrawn = core.execute_decision("withdraw_termination", self.op(), actor=dict(HUMAN),
                                          member_id=member, stage_a_id=stage_a_id)
        self.assertEqual(withdrawn["reason"], "termination_committed")
        run = core.brain(member, "run", operation_id=self.op(), objective="Continue after termination")
        self.assertEqual(run["reason"], "member_execution_held")

    def test_only_the_matching_stage_a_can_be_confirmed_withdrawn_or_paused(self):
        core = self.core(None, clock=lambda: self.now)
        member = self.birth(core)
        first, second = self.op(), self.op()
        target = {"member_id": member, "actor": dict(HUMAN)}
        begin = core.execute_decision("termination_stage_a", first, **target, intent="terminate")
        self.assertEqual(begin["result"]["stage_a_id"], first)
        duplicate = core.execute_decision("termination_stage_a", self.op(), **target, intent="terminate")
        self.assertEqual(duplicate["reason"], "termination_already_pending")
        withdrawal = core.execute_decision("withdraw_termination", self.op(), **target, stage_a_id=first)
        self.assertEqual(withdrawal["result"]["stage"], "withdrawn")

        # A fresh intent at the very same clock tick must still have a distinct identity.
        core.execute_decision("termination_stage_a", second, **target, intent="terminate")
        reopened = self.core(None, clock=lambda: self.now)
        current = reopened.decision_status(member)["result"]["termination"]
        self.assertEqual(current["stage_a_id"], second)
        for fields, reason in (({}, "termination_intent_id_required"),
                               ({"stage_a_id": first}, "termination_intent_mismatch")):
            with self.subTest(reason=reason):
                delayed = reopened.execute_decision(
                    "termination_stage_b", self.op(), **target, intent="terminate", **fields)
                self.assertEqual(delayed["reason"], reason)
                cancelled = reopened.execute_decision("withdraw_termination", self.op(), **target, **fields)
                self.assertEqual(cancelled["reason"], reason)
                paused = reopened.stop_termination_clock(member, self.op(), actor=dict(HUMAN), **fields)
                self.assertEqual(paused["reason"], reason)
                self.assertEqual(reopened.decision_status(member)["result"]["termination"], current)

        confirmation = self.op()

        def finish(stage_a_id):
            return reopened.execute_decision("termination_stage_b", confirmation, **target,
                                             intent="terminate", stage_a_id=stage_a_id)

        sealed = finish(second)
        self.assertEqual(sealed["result"]["record"]["request"]["stage_a_id"], second)
        self.assertEqual(finish(second), sealed)
        self.assertEqual(finish(first)["reason"], "operation_conflict")

    def test_reminder_finishing_after_withdrawal_does_not_start_the_next_clock(self):
        first, second = self.op(), self.op()

        def deliver(payload):
            core.execute_decision("withdraw_termination", self.op(), **target, stage_a_id=first)
            core.execute_decision("termination_stage_a", second, **target, intent="terminate")

        core = self.core(None, clock=lambda: self.now, reminder_sender=deliver)
        member = self.birth(core)
        target = {"member_id": member, "actor": dict(HUMAN)}
        core.execute_decision("termination_stage_a", first, **target, intent="terminate")
        self.now += 3600 * 10**9
        core.evaluate_termination_reminders()
        current = core.decision_status(member)["result"]["termination"]
        self.assertEqual(current["stage_a_id"], second)
        self.assertFalse(current["reminder"]["clock_active"])

    def test_stage_a_closes_new_execution_until_withdrawal(self):
        backend = ScriptedBackend(lambda purpose, candidates: "pass")
        core = self.core(backend)
        member = self.birth(core)
        stage_a_id = self.op()
        core.execute_decision("termination_stage_a", stage_a_id, actor=dict(HUMAN),
                              member_id=member, intent="terminate")
        self.assertTrue(core.decision_status(member)["result"]["admissions_closed"])
        run = core.brain(member, "run", operation_id=self.op(), objective="Continue current work")
        self.assertEqual(run["reason"], "member_execution_held")
        allocated = core.allocate_activities(
            [{"member_id": member, "operation_id": self.op(), "objective": "Continue current work"}], self.op())
        self.assertEqual(allocated["reason"], "member_execution_held")
        withdrawn = core.execute_decision("withdraw_termination", self.op(), actor=dict(HUMAN),
                                          member_id=member, stage_a_id=stage_a_id)
        self.assertEqual(withdrawn["result"]["stage"], "withdrawn", withdrawn)
        self.assertFalse(core.decision_status(member)["result"]["admissions_closed"])

    def test_host_and_human_stops_preempt_a_pending_stage_b_recheck(self):
        entered, release = threading.Event(), threading.Event()

        def choose(purpose, candidates):
            if purpose == "termination_recheck":
                entered.set()
                release.wait(10)
            return candidates[0]["id"]

        core = self.core(ScriptedBackend(choose), clock=lambda: self.now)
        member = self.birth(core)
        stage_a_id = self.op()
        core.execute_decision("termination_stage_a", stage_a_id, actor=dict(HUMAN),
                              member_id=member, intent="terminate")
        with ThreadPoolExecutor(max_workers=2) as pool:
            review = pool.submit(core.execute_decision, "termination_stage_b", self.op(),
                                 actor=dict(HUMAN), member_id=member, stage_a_id=stage_a_id, intent="terminate")
            try:
                self.assertTrue(entered.wait(3))
                concurrent = pool.submit(core.execute_decision, "termination_stage_b", self.op(),
                                         actor=dict(HUMAN), member_id=member,
                                         stage_a_id=stage_a_id, intent="terminate")
                self.assertEqual(concurrent.result(timeout=3)["reason"], "termination_review_busy")
                for actor in ({"kind": "core", "situation": "host_collapse_resource_use"}, dict(HUMAN)):
                    stop = pool.submit(core.execute_decision, "emergency_stop", self.op(), actor=actor,
                                       member_id=member, reason="protect host", scope="host",
                                       expires_at_ns=self.now + 10**9)
                    self.assertTrue(stop.result(timeout=3)["result"]["effective"])
                self.assertTrue(core.resource_snapshot()["admission_frozen"])
                self.assertFalse(review.done())
            finally:
                release.set()
            self.assertEqual(review.result(timeout=3)["reason"], "decision_snapshot_changed")
        status = core.decision_status(member)["result"]
        self.assertEqual(status["termination"]["stage"], "stage_a")
        self.assertEqual([stop["actor_kind"] for stop in status["controls"]], ["core", "human"])

    def test_member_control_requires_timely_approval_of_the_supplied_grounds(self):
        def choose(purpose, candidates):
            if purpose == "member_control":
                self.now += 5_000_000_000
                return "approve"
            return candidates[0]["id"]

        backend = ScriptedBackend(choose)
        core = self.core(backend, clock=lambda: self.now)
        member, target = self.birth(core), self.birth(core)
        expiry = self.now + 1_000_000_000
        operation = self.op()
        fields = dict(actor={"kind": "member", "member_id": member}, member_id=target,
                      reason="Wait for the workspace to recover", scope="member_execution", expires_at_ns=expiry)
        late = core.execute_decision("suspend", operation, **fields)
        self.assertEqual(late["reason"], "control_expired", late)
        self.assertFalse(late["result"]["executed"])
        self.assertEqual(core.execute_decision("suspend", operation, **fields), late)
        self.assertEqual(core.decision_status(target)["result"]["controls"], [])
        facts = backend.calls[-1]["projection"]
        self.assertEqual(facts["reason"], fields["reason"])
        self.assertEqual(facts["expires_at_ns"], expiry)
        self.assertEqual(facts["remaining_ns"], 1_000_000_000)
        self.assertFalse(facts["self_request"])

    def test_three_stop_paths_and_the_closed_automatic_catalog(self):
        backend = ScriptedBackend(lambda purpose, candidates: "approve" if purpose == "member_control" else "pass")
        core = self.core(backend)
        member = self.birth(core)
        other = self.birth(core)
        calls = len(backend.calls)
        expiry = time.time_ns() + 10**15
        human = core.execute_decision("emergency_stop", self.op(), actor=dict(HUMAN), member_id=member,
                                      reason="ordinary_rest", scope="member_execution", expires_at_ns=expiry)
        self.assertEqual(human["result"]["state"], "executed", human)
        self.assertFalse(human["result"]["model_consulted"])
        self.assertIs(human["result"]["human_review"], False)
        self.assertEqual(human["result"]["activity_interrupt"], "idle")
        self.assertEqual(len(backend.calls), calls)
        declined = ScriptedBackend(lambda purpose, candidates: "decline")
        quiet = self.core(declined)
        invalidated = quiet.execute_decision("suspend", self.op(), actor={"kind": "member", "member_id": member},
                                             member_id=other, reason="pause the other member",
                                             scope="member_execution", expires_at_ns=expiry)
        self.assertEqual(invalidated["reason"], "requester_invalidated")
        self.assertEqual(declined.calls, [])
        requester = self.birth(core)
        refused = quiet.execute_decision("suspend", self.op(), actor={"kind": "member", "member_id": requester},
                                         member_id=other, reason="pause the other member",
                                         scope="member_execution", expires_at_ns=expiry)
        self.assertEqual(refused["result"]["state"], "deferred", refused)
        self.assertEqual(refused["reason"], "decision_not_approved")
        self.assertEqual(quiet.decision_status(other)["result"]["controls"], [])
        absent = self.core(None)
        before = absent.decision_status(member)["result"]["controls"]
        self.assertEqual(absent.execute_decision(
            "isolate", self.op(), actor={"kind": "member", "member_id": member}, member_id=member,
            reason="isolate me", scope="member_execution", expires_at_ns=expiry)["reason"],
            "decision_model_not_configured")
        self.assertEqual(absent.decision_status(member)["result"]["controls"], before)
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1
            approved = core.execute_decision("isolate", self.op(), actor={"kind": "member", "member_id": requester},
                                             member_id=other, reason="isolate the other member",
                                             scope="member_execution", expires_at_ns=expiry)
        self.assertEqual(approved["result"]["state"], "executed", approved)
        self.assertTrue(approved["result"]["model_consulted"])
        self.assertIsNone(approved["result"]["situation"])
        self.assertTrue(core.decision_status(other)["result"]["admissions_closed"])
        for situation in ("serious_policy_violation", "unrecoverable_failure",
                          "host_collapse_resource_use", "isolation_breach_endangers_host"):
            with self.subTest(situation=situation):
                stopped = core.execute_decision("emergency_stop", self.op(),
                                                actor={"kind": "core", "situation": situation},
                                                member_id=member, reason=situation, scope="host",
                                                expires_at_ns=expiry)
                self.assertEqual(stopped["result"]["state"], "executed", stopped)
                self.assertEqual(stopped["result"]["situation"], situation)
                self.assertFalse(stopped["result"]["model_consulted"])
        for situation in ("persistent_unresponsiveness", "harm_to_other_members",
                          "ordinary_rest", "process_exit", "chat_text"):
            with self.subTest(situation=situation):
                rejected = core.execute_decision("emergency_stop", self.op(),
                                                 actor={"kind": "core", "situation": situation},
                                                 member_id=member, reason=situation, scope="host",
                                                 expires_at_ns=expiry)
                self.assertEqual(rejected["reason"], "automatic_stop_not_in_catalog", rejected)
        observed = core.execute("members", "read", {"member_id": member})
        self.assertEqual(observed["result"]["member"]["identity_state"], "registered")

    def test_stop_expiry_reopens_admission_and_same_member_operations_serialize(self):
        clock = lambda: self.now
        backend = ScriptedBackend(lambda purpose, candidates: "pass")
        core = self.core(backend, clock=clock)
        member = self.birth(core)
        core.execute_decision("suspend", self.op(), actor=dict(HUMAN), member_id=member,
                             reason="short hold", scope="member_execution", expires_at_ns=self.now + 50)
        self.assertTrue(core.decision_status(member)["result"]["admissions_closed"])
        self.now += 50
        self.assertFalse(core.decision_status(member)["result"]["admissions_closed"])
        entered, release, second, started_call = (threading.Event(), threading.Event(),
                                                  threading.Event(), threading.Event())

        def choose(purpose, candidates):
            if purpose != "order_work":
                return "pass"
            if not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(2))
            else:
                second.set()
            return "order"

        serial = ScriptedBackend(choose)
        waiting = self.core(serial)
        errors = []

        def order(label):
            try:
                if label == "two":
                    started_call.set()
                result = waiting.execute_decision("order_work", self.op(), actor=dict(HUMAN),
                                                  member_id=member, reason="order " + label)
                if result["result"]["state"] != "executed":
                    errors.append(result)
            except Exception as exc:
                errors.append(exc)

        first = threading.Thread(target=order, args=("one",))
        second_thread = threading.Thread(target=order, args=("two",))
        first.start()
        self.assertTrue(entered.wait(2))
        second_thread.start()
        self.assertTrue(started_call.wait(2))
        time.sleep(0.05)
        self.assertFalse(second.is_set())
        release.set()
        first.join(2)
        second_thread.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(second.is_set())
        self.assertEqual(len(waiting.decision_status(member)["result"]["work_orders"]), 2)

    def test_deletion_and_copies_leave_member_bytes_in_place(self):
        backend = ScriptedBackend(lambda purpose, candidates: candidates[0]["id"])
        core = self.core(backend)
        member = self.birth(core)
        calls = len(backend.calls)
        preserved = self.private_bytes()
        deleted = core.execute_decision("delete_member_data", self.op(), actor=dict(HUMAN), member_id=member)
        self.assertEqual(deleted["reason"], "decision_excluded")
        unscheduled = core.execute_decision("schedule_deletion", self.op(), actor=dict(HUMAN),
                                            member_id=member, scope="chat")
        self.assertEqual(unscheduled["reason"], "deletion_not_authorized")
        self.assertEqual(len(backend.calls), calls)
        authorized = core.execute_decision("authorize_deletion", self.op(), actor=dict(HUMAN),
                                           member_id=member, scope="chat")
        self.assertFalse(authorized["result"]["deleted"])
        self.assertEqual(len(backend.calls), calls)
        scheduled = core.execute_decision("schedule_deletion", self.op(), actor=dict(HUMAN),
                                          member_id=member, scope="chat")
        self.assertEqual(scheduled["result"]["state"], "executed", scheduled)
        self.assertFalse(scheduled["result"]["deleted"])
        self.assertEqual(scheduled["result"]["effect"], "deletion_scheduled")
        copied = core.execute_decision("fork_member", self.op(), actor={"kind": "member", "member_id": member})
        self.assertEqual(copied["reason"], "decision_excluded")
        self.assertEqual(len(self.members(core)), 1)
        self.assertEqual(self.private_bytes(), preserved)
        self.assertEqual(core.execute("members", "read", {"member_id": member})["result"]["member"]["identity_state"],
                         "registered")


if __name__ == "__main__":
    unittest.main()
