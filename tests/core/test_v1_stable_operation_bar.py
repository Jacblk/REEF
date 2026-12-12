"""Automated end-to-end acceptance suite for the D10/H41 (B48) first-version stable-operation bar.

Exercises all six B48 Must capabilities (with B51-B67 refinements) against real local Core
instances, durable SQLite stores, simulated clocks, and controlled DecisionModel stubs,
without external network calls, real mailbox credentials, vendor API keys, or KVM VMs.
"""

from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef.core import Core, DecisionModel, LocalDecisionAdapter
from reef.core._impl.birth_requests import BASELINE_RESOURCE_TERMS
from reef.core._impl.decision_execution import (
    AUTO_STOP_CATALOG,
    TERMINATION_REMINDER_TEMPLATE_ID,
    TERMINATION_REMINDER_WAIT_NS,
    TERMINATION_TIMEOUT_WAIT_NS,
)
from reef.core._impl.resources import CoreResources
from tests.habitats._image import raw_image


HUMAN = {"kind": "human"}
LAYA_MODEL_INFO = {
    "id": "convaiinnovations/laya-multilingual",
    "revision": "e4e9ddf21a7b1903b7acffd8814ad4307bf63a67",
    "runtime": "laya",
    "runtime_version": "0.5.12",
}
HARD_EXCLUSIONS = (
    "create_member",
    "terminate_member",
    "delete_member_data",
    "authorize_copy",
    "copy_member",
    "fork_member",
)


class ScriptedDecisionModel(DecisionModel):
    """Controlled DecisionModel double recording all non-private projections."""

    def __init__(self, choose=None):
        self.choose = choose or (lambda purpose, projection, candidates: candidates[0]["id"])
        self.calls = []

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        self.calls.append({
            "purpose": purpose,
            "projection": projection,
            "candidates": [item["id"] for item in candidates],
            "snapshot_revision": snapshot_revision,
            "policy_revision": policy_revision,
        })
        chosen = self.choose(purpose, projection, candidates)
        if chosen == "abstain":
            return {"status": "abstained", "candidate_id": None, "reason": "model_abstained"}
        if chosen == "raise":
            raise RuntimeError("decision backend offline")
        return {"status": "selected", "candidate_id": chosen, "reason": "fixture_selection"}


class FirstVersionStableOperationBarTests(unittest.TestCase):
    """D10/H41 (B48) Must 1-6 + Deferral non-blocking end-to-end acceptance."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-b48-acceptance-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.image = raw_image(self.folder)
        self.principal = "michael-named-human"
        self.host_boot = str(uuid4())
        self.now = 1_700_000_000_000_000_000

    def op(self):
        return uuid4().hex

    def provision(self, name="core", *, max_members=8, model=None):
        root = self.folder / name
        Core.provision(root, image=self.image, disk_mb=32, max_members=max_members, principal=self.principal)
        return root

    def open_core(self, root, *, decision_model=None, reminder_sender=None):
        return Core(
            root,
            principal=self.principal,
            host_boot=self.host_boot,
            model_access_factory=lambda *args, **kwargs: object(),
            decision_model=decision_model,
            decision_clock=lambda: self.now,
            birth_reminder_sender=reminder_sender,
        )

    def birth_member(self, core, *, display_name="Ada", initial_note=None, reviewer_note=None):
        req_id = self.op()
        payload = {"request_id": req_id, "intent": "create_member", "display_name": display_name}
        if initial_note is not None:
            payload["initial_note"] = initial_note
        if reviewer_note is not None:
            payload["reviewer_note"] = reviewer_note
        submitted = core.submit_birth_request(payload, actor=dict(HUMAN))
        self.assertEqual(submitted["status"], "known", submitted)
        self.assertTrue(submitted["result"]["queued"], submitted)
        committed = core.approve_birth_request(req_id, self.op(), actor=dict(HUMAN))
        self.assertEqual(committed["status"], "known", committed)
        self.assertEqual(committed["result"]["birth_state"], "committed", committed)
        return req_id, committed["result"]["member_id"]

    def members(self, core):
        listed = core.execute("members", "list", {"cursor": "", "limit": 32})
        self.assertEqual(listed["status"], "known", listed)
        return listed["result"]["members"]

    def private_sqlite(self, root, member_id):
        return root / "members" / "private" / member_id / "private.sqlite"

    # ------------------------------------------------------------------
    # B48 Must 1: Human-submitted birth (B04/B37/B38/B56-B61)
    # ------------------------------------------------------------------
    def test_must_1_human_submitted_birth_contract_and_zero_inheritance(self):
        root = self.provision("must1-birth", max_members=6, model=None)
        backend = ScriptedDecisionModel()
        core = self.open_core(root, decision_model=backend)

        # Reject non-human submitters and excluded fields (goal, model/creds, copy/fork, manual quota).
        non_human = core.submit_birth_request(
            {"request_id": self.op(), "intent": "create_member"},
            actor={"kind": "member", "member_id": "a" * 32},
        )
        self.assertEqual(non_human["reason"], "human_creation_required")
        for extra, expected_reason in (
            ({"lifelong_goal": "maximize paperclips"}, "birth_goal_or_personality_excluded"),
            ({"model": "gpt-5", "api_key": "sk-never"}, "birth_model_or_credential_excluded"),
            ({"copy_from": "b" * 32}, "birth_copy_or_inheritance_excluded"),
            ({"storage_bytes": 99999999}, "birth_manual_quota_excluded"),
        ):
            bad = core.submit_birth_request(
                {"request_id": self.op(), "intent": "create_member", **extra}, actor=dict(HUMAN),
            )
            self.assertEqual(bad["status"], "rejected", bad)
            self.assertEqual(bad["reason"], expected_reason)
        self.assertEqual(self.members(core), [])

        # Step 1: submit & queue two requests with private initial_note and human-only reviewer_note.
        initial_secret = "INITIAL-NOTE-NON-PERSONAL-EXPERIENCE"
        reviewer_secret = "HUMAN-ONLY-REVIEWER-NOTE"
        r1, r2 = self.op(), self.op()
        q1 = core.submit_birth_request({
            "request_id": r1, "intent": "create_member", "display_name": "Ada",
            "initial_note": initial_secret, "reviewer_note": reviewer_secret,
        }, actor=dict(HUMAN))
        self.assertEqual(q1["result"]["birth_state"], "queued")
        self.assertEqual(q1["result"]["request"]["resource_terms"], BASELINE_RESOURCE_TERMS)
        q2 = core.submit_birth_request({
            "request_id": r2, "intent": "create_member", "display_name": "WithdrawnCandidate",
            "initial_note": "DRAFT-TO-WIPE", "reviewer_note": "REVIEW-TO-WIPE",
        }, actor=dict(HUMAN))
        self.assertEqual(q2["result"]["birth_state"], "queued")
        self.assertEqual(core.decision_status()["result"]["queued_births"], [r1, r2])
        self.assertEqual(self.members(core), [])  # Laya queuing never triggers birth commit.

        # Reviewer note privacy: never enters backend projections, birth_events, or member access.
        self.assertNotIn(reviewer_secret, json.dumps(backend.calls))
        self.assertNotIn(initial_secret, json.dumps(backend.calls))
        human_rev = core.read_birth_reviewer_note(r1, actor=dict(HUMAN))
        self.assertEqual(human_rev["result"]["reviewer_note"], reviewer_secret)
        member_rev = core.read_birth_reviewer_note(r1, actor={"kind": "member", "member_id": "a" * 32})
        self.assertEqual(member_rev["status"], "rejected")

        # Withdrawal immediately zero-wipes uncommitted initial_note and reviewer_note drafts.
        w2 = core.withdraw_birth_request(r2, self.op(), actor=dict(HUMAN))
        self.assertEqual(w2["result"]["birth_state"], "withdrawn")
        self.assertFalse((root / "decisions" / "initial_notes" / f"{r2}.json").exists())
        self.assertFalse((root / "decisions" / "reviewer_notes" / f"{r2}.json").exists())

        # Step 2: Explicit human approval atomically commits identity + minimum starting state
        # with creator rights ended and zero implicit inheritance (B37/B38/B61).
        c1 = core.approve_birth_request(r1, self.op(), actor=dict(HUMAN))
        self.assertEqual(c1["status"], "known", c1)
        self.assertEqual(c1["result"]["birth_state"], "committed")
        self.assertTrue(c1["result"]["creator_rights_ended"])
        member_id = c1["result"]["member_id"]
        self.assertEqual([m["member_id"] for m in self.members(core)], [member_id])

        # Verify initial_note non-personal-experience provenance in member private.sqlite and zero leakage of reviewer_note.
        with closing(sqlite3.connect(self.private_sqlite(root, member_id))) as db:
            seed = json.loads(db.execute("SELECT seed FROM meta WHERE member_id=?", (member_id,)).fetchone()[0])
        self.assertEqual(seed["note"], initial_secret)
        self.assertEqual(seed["provenance"], {
            "source": "creator_initial_note",
            "personal_experience": False,
            "binding": "non_binding",
            "implicit_inheritance": "none",
        })
        self.assertNotIn(reviewer_secret, self.private_sqlite(root, member_id).read_bytes().decode("latin1"))
        self.assertEqual(core.brain(member_id, "read")["result"]["brain"]["state"], "unbound")
        self.assertEqual(core.autonomous_snapshot(member_id)["state"], "resting")

        # Append-only non-private stage log records requester & approver without private note bodies.
        status_r1 = core.birth_request_status(r1, actor=dict(HUMAN))["result"]
        stages = [ev["stage"] for ev in status_r1["events"]]
        self.assertIn("submitted", stages)
        self.assertIn("queued", stages)
        self.assertIn("committed", stages)
        self.assertEqual(status_r1["request"]["requester"], self.principal)
        self.assertEqual(status_r1["request"]["approver"], self.principal)
        self.assertNotIn(initial_secret, json.dumps(status_r1))
        self.assertNotIn(reviewer_secret, json.dumps(status_r1))

        # Laya offline deterministic fallback works end-to-end without model or OAuth credentials.
        offline_core = self.open_core(root, decision_model=None)
        r3 = self.op()
        q3 = offline_core.submit_birth_request(
            {"request_id": r3, "intent": "create_member", "display_name": ""}, actor=dict(HUMAN),
        )
        self.assertTrue(q3["result"]["fallback_used"])
        self.assertTrue(q3["result"]["queued"])
        c3 = offline_core.approve_birth_request(r3, self.op(), actor=dict(HUMAN))
        self.assertTrue(c3["result"]["fallback_used"])
        self.assertEqual(c3["result"]["birth_state"], "committed")
        self.assertEqual(len(self.members(offline_core)), 2)

    # ------------------------------------------------------------------
    # B48 Must 2: Named-human termination & indefinite seal
    #             (B06/B17/B39-B42/B50/B52-B55/B62/B66)
    # ------------------------------------------------------------------
    def test_must_2_named_human_termination_seal_reminders_and_b55_suspension(self):
        root = self.provision("must2-termination", max_members=6, model=None)
        reminders = []
        core = self.open_core(root, decision_model=None, reminder_sender=reminders.append)
        _, m_seal = self.birth_member(core, display_name="ToSeal", initial_note="Sealed private content.")
        _, m_withdraw = self.birth_member(core, display_name="ToWithdraw")
        _, m_timeout = self.birth_member(core, display_name="ToTimeout")
        _, m_paused = self.birth_member(core, display_name="PausedMailbox")

        # Self-termination, cross-member termination, and casual chat text are all rejected.
        self.assertEqual(core.execute_decision(
            "termination_stage_a", self.op(), actor={"kind": "member", "member_id": m_seal},
            member_id=m_seal, intent="terminate",
        )["reason"], "member_cannot_end_itself")
        self.assertEqual(core.execute_decision(
            "termination_stage_a", self.op(), actor={"kind": "member", "member_id": m_withdraw},
            member_id=m_seal, intent="terminate",
        )["reason"], "human_termination_required")
        self.assertEqual(core.execute_decision(
            "termination_stage_a", self.op(), actor=dict(HUMAN),
            member_id=m_seal, intent="please shut down",
        )["reason"], "termination_intent_required")

        # Withdrawal before Stage B reopens admission.
        withdraw_stage_a_id = self.op()
        core.execute_decision("termination_stage_a", withdraw_stage_a_id, actor=dict(HUMAN),
                              member_id=m_withdraw, intent="terminate")
        self.assertTrue(core.decision_status(m_withdraw)["result"]["admissions_closed"])
        withdrawn = core.execute_decision("withdraw_termination", self.op(), actor=dict(HUMAN),
                                          member_id=m_withdraw, stage_a_id=withdraw_stage_a_id)
        self.assertEqual(withdrawn["result"]["stage"], "withdrawn")
        self.assertFalse(core.decision_status(m_withdraw)["result"]["admissions_closed"])

        # Two-stage immediate termination with Laya offline deterministic fallback -> indefinite seal.
        preserved = self.private_sqlite(root, m_seal).read_bytes()
        sa = core.execute_decision("termination_stage_a", self.op(), actor=dict(HUMAN),
                                   member_id=m_seal, intent="terminate")
        self.assertEqual(sa["result"]["stage"], "stage_a")
        sb = core.execute_decision("termination_stage_b", self.op(), actor=dict(HUMAN),
                                   member_id=m_seal, intent="terminate", stage_a_id=sa["result"]["stage_a_id"])
        self.assertEqual(sb["status"], "known", sb)
        self.assertTrue(sb["result"]["fallback_used"])
        self.assertTrue(sb["result"]["termination_decided"])
        self.assertFalse(sb["result"]["execution_confirmed_stopped"])
        record = sb["result"]["record"]
        self.assertEqual(record["requested_by"], self.principal)
        self.assertEqual(record["decided_by"], self.principal)
        self.assertEqual(record["reviewed_by"], self.principal)
        self.assertEqual(record["data_decision"], "sealed_indefinitely")
        self.assertFalse(record["private_content"])
        self.assertNotIn("Sealed private content.", json.dumps(record))
        self.assertEqual(self.private_sqlite(root, m_seal).read_bytes(), preserved)

        # B17: cannot withdraw or revive after Stage B; sealed bytes stay charged in retained_storage.
        self.assertEqual(core.execute_decision(
            "withdraw_termination", self.op(), actor=dict(HUMAN), member_id=m_seal,
            stage_a_id=sa["result"]["stage_a_id"],
        )["reason"], "termination_committed")
        self.assertEqual(core.continue_after_private_state_loss(m_seal, operation_id=self.op())["reason"],
                         "termination_committed")
        retained = core.resource_snapshot()["retained_storage"]
        self.assertIn("sealed_member", {item["kind"] for item in retained["obligations"]})

        # Stage-A 1h reminder -> email_reply clock-stop (never commits Stage B) -> 24h re-trigger -> 7d timeout -> B55.
        timeout_stage_a_id = self.op()
        core.execute_decision("termination_stage_a", timeout_stage_a_id, actor=dict(HUMAN),
                              member_id=m_timeout, intent="terminate")
        self.now += TERMINATION_REMINDER_WAIT_NS
        sent1 = core.evaluate_termination_reminders()
        self.assertEqual(sent1["result"]["sent_member_ids"], [m_timeout])
        self.assertEqual(reminders[-1]["template_id"], TERMINATION_REMINDER_TEMPLATE_ID)
        stop_id = self.op()
        stop_args = dict(actor=dict(HUMAN), channel="email_reply", stage_a_id=timeout_stage_a_id)
        stopped = core.stop_termination_clock(m_timeout, stop_id, **stop_args)
        self.assertFalse(stopped["result"]["committed"])
        self.assertEqual(core.decision_status(m_timeout)["result"]["termination"]["stage"], "stage_a")
        reopened = self.open_core(root, reminder_sender=reminders.append)
        stopped_at = self.now
        hour = 3600 * 1_000_000_000
        for elapsed in (hour, 24 * hour - 1):
            self.now = stopped_at + elapsed
            self.assertEqual(reopened.stop_termination_clock(m_timeout, stop_id, **stop_args), stopped)
            early = core.evaluate_termination_reminders()["result"]
            self.assertEqual(early["ready_member_ids"], [])
            self.assertEqual(early["sent_member_ids"], [])
            self.assertFalse(core.decision_status(m_timeout)["result"]["termination"]["reminder"]["clock_active"])
        self.now = stopped_at + 24 * hour
        sent2 = core.evaluate_termination_reminders()
        self.assertEqual(sent2["result"]["sent_member_ids"], [m_timeout])
        second_sent = reminders[-1]["sent_at_ns"]
        self.assertEqual(second_sent, self.now)
        # B44: the old reply cannot stop the new reminder cycle.
        self.assertEqual(reopened.stop_termination_clock(m_timeout, stop_id, **stop_args), stopped)
        self.assertTrue(core.decision_status(m_timeout)["result"]["termination"]["reminder"]["clock_active"])
        self.now = second_sent + TERMINATION_TIMEOUT_WAIT_NS
        timed_out = core.evaluate_termination_reminders()
        self.assertEqual(timed_out["result"]["timed_out_member_ids"], [m_timeout])
        timeout_status = core.decision_status(m_timeout)["result"]
        self.assertEqual(timeout_status["termination"]["stage"], "withdrawn")
        self.assertEqual(timeout_status["termination"]["withdrawal_reason"], "timeout")
        self.assertEqual(timeout_status["suspension"]["kind"], "b55_indefinite")
        self.assertIsNone(timeout_status["suspension"]["expires_at_ns"])
        self.assertTrue(timeout_status["admissions_closed"])

        # Paused mailbox (birth_reminder_sender=None) sends no email and never starts 7d timeout clock.
        paused_core = self.open_core(root, decision_model=None, reminder_sender=None)
        paused_core.execute_decision("termination_stage_a", self.op(), actor=dict(HUMAN),
                                     member_id=m_paused, intent="terminate")
        self.now += TERMINATION_REMINDER_WAIT_NS + 30 * 86400 * 1_000_000_000
        paused_eval = paused_core.evaluate_termination_reminders()
        self.assertEqual(paused_eval["result"]["sent_member_ids"], [])
        self.assertEqual(paused_eval["result"]["timed_out_member_ids"], [])
        self.assertEqual(paused_core.decision_status(m_paused)["result"]["termination"]["stage"], "stage_a")

    # ------------------------------------------------------------------
    # B48 Must 3: Three stop paths & closed automatic catalog (B43/B49/B63)
    # ------------------------------------------------------------------
    def test_must_3_three_stop_paths_closed_catalog_and_mutual_stops(self):
        root = self.provision("must3-stops", max_members=6, model=None)
        approve_backend = ScriptedDecisionModel(lambda purpose, proj, cands: "approve" if purpose == "member_control" else cands[0]["id"])
        core = self.open_core(root, decision_model=approve_backend)
        _, m_a = self.birth_member(core, display_name="Alpha")
        _, m_b = self.birth_member(core, display_name="Beta")
        _, m_c = self.birth_member(core, display_name="Gamma")
        preserved_a = self.private_sqlite(root, m_a).read_bytes()
        expiry = self.now + 30_000_000_000

        # Path 1: Member requests stop of itself & another member -> Laya approves -> direct execution, no human review.
        self_stop = core.execute_decision(
            "suspend", self.op(), actor={"kind": "member", "member_id": m_c},
            member_id=m_c, reason="member self pause", scope="member_execution", expires_at_ns=expiry,
        )
        self.assertEqual(self_stop["result"]["state"], "executed")
        self.assertTrue(self_stop["result"]["model_consulted"])
        self.assertFalse(self_stop["result"]["human_review"])

        # Path 1 refusal: Laya declines or is offline -> Core never executes member stop.
        decline_core = self.open_core(root, decision_model=ScriptedDecisionModel(lambda *a: "decline"))
        declined = decline_core.execute_decision(
            "isolate", self.op(), actor={"kind": "member", "member_id": m_a},
            member_id=m_b, reason="declined request", scope="member_execution", expires_at_ns=expiry,
        )
        self.assertEqual(declined["reason"], "decision_not_approved")
        self.assertFalse(decline_core.decision_status(m_b)["result"]["admissions_closed"])
        offline_core = self.open_core(root, decision_model=None)
        offline_req = offline_core.execute_decision(
            "isolate", self.op(), actor={"kind": "member", "member_id": m_a},
            member_id=m_b, reason="offline request", scope="member_execution", expires_at_ns=expiry,
        )
        self.assertEqual(offline_req["reason"], "decision_model_not_configured")

        # Path 2: Named human immediate stop without consulting Laya.
        calls_before = len(approve_backend.calls)
        human_stop = core.execute_decision(
            "emergency_stop", self.op(), actor=dict(HUMAN),
            member_id=m_a, reason="human emergency stop", scope="member_execution", expires_at_ns=expiry,
        )
        self.assertEqual(human_stop["result"]["state"], "executed")
        self.assertFalse(human_stop["result"]["model_consulted"])
        self.assertEqual(len(approve_backend.calls), calls_before)

        # Path 3: Core closed automatic catalog (exactly 4 situations; outside catalog rejected).
        self.assertEqual(AUTO_STOP_CATALOG, frozenset({
            "serious_policy_violation", "unrecoverable_failure",
            "host_collapse_resource_use", "isolation_breach_endangers_host",
        }))
        for situation in sorted(AUTO_STOP_CATALOG):
            res = core.execute_decision(
                "emergency_stop", self.op(), actor={"kind": "core", "situation": situation},
                member_id=m_a, reason=situation, scope="host", expires_at_ns=expiry,
            )
            self.assertEqual(res["result"]["state"], "executed", res)
            self.assertEqual(res["result"]["situation"], situation)
            self.assertFalse(res["result"]["model_consulted"])
        for excluded_situation in (
            "persistent_unresponsiveness", "harm_to_other_members",
            "ordinary_rest", "process_exit", "chat_text",
        ):
            rej = core.execute_decision(
                "emergency_stop", self.op(), actor={"kind": "core", "situation": excluded_situation},
                member_id=m_a, reason=excluded_situation, scope="host", expires_at_ns=expiry,
            )
            self.assertEqual(rej["reason"], "automatic_stop_not_in_catalog", rej)

        # Stops carry reason/scope/expiry, never escalate to termination, never delete data, and expire cleanly.
        self.assertEqual(self.private_sqlite(root, m_a).read_bytes(), preserved_a)
        self.assertIsNone(core.decision_status(m_a)["result"]["termination"])
        self.assertEqual(core.execute("members", "read", {"member_id": m_a})["result"]["member"]["identity_state"], "registered")
        self.now = expiry + 1
        self.assertFalse(core.decision_status(m_a)["result"]["admissions_closed"])
        self.assertFalse(core.decision_status(m_c)["result"]["admissions_closed"])

        # Restore host admissions after host_collapse_resource_use freeze, then test mutual A<->B stop & requester invalidation.
        restored = core.restore_resource_admissions(
            {"source": "b48_fixture", "observed_at_ns": self.now, "safe_headroom": True}, self.op(),
        )
        self.assertEqual(restored["status"], "known", restored)
        barrier = threading.Barrier(2)
        mutual_backend = ScriptedDecisionModel(lambda purpose, proj, cands: (barrier.wait(5), "approve")[1])
        mutual_core = self.open_core(root, decision_model=mutual_backend)
        results = {}

        def issue_stop(label, req, tgt):
            results[label] = mutual_core.execute_decision(
                "suspend", self.op(), actor={"kind": "member", "member_id": req},
                member_id=tgt, reason="mutual stop", scope="member_execution",
                expires_at_ns=self.now + 10_000_000_000,
            )

        t1 = threading.Thread(target=issue_stop, args=("ab", m_a, m_b))
        t2 = threading.Thread(target=issue_stop, args=("ba", m_b, m_a))
        t1.start()
        t2.start()
        t1.join(6)
        t2.join(6)
        self.assertFalse(t1.is_alive())
        self.assertFalse(t2.is_alive())
        self.assertIn("executed", {item["result"]["state"] for item in results.values()})
        for item in results.values():
            if item["result"]["state"] == "blocked":
                self.assertEqual(item["reason"], "requester_invalidated")

    # ------------------------------------------------------------------
    # B48 Must 4: Per-member serialization & cross-member concurrency
    #             (B44/B58/B63-B65)
    # ------------------------------------------------------------------
    def test_must_4_serialization_priority_drift_rejection_and_independent_commits(self):
        root = self.provision("must4-concurrency", max_members=6, model=None)
        entered = threading.Event()
        release = threading.Event()
        second_seen = threading.Event()

        def serial_choose(purpose, proj, cands):
            if purpose == "order_work":
                if not entered.is_set():
                    entered.set()
                    self.assertTrue(release.wait(5))
                else:
                    second_seen.set()
                return "order"
            return cands[0]["id"]

        core = self.open_core(root, decision_model=ScriptedDecisionModel(serial_choose))
        _, m1 = self.birth_member(core, display_name="SerialOne")
        _, m2 = self.birth_member(core, display_name="SerialTwo")

        # Per-member queue serializes work orders; priority human stop preempts routine wait; idempotent retry works.
        work_outcomes = []
        w1 = threading.Thread(target=lambda: work_outcomes.append(
            core.execute_decision("order_work", self.op(), actor=dict(HUMAN), member_id=m1, reason="work 1"),
        ))
        w2 = threading.Thread(target=lambda: work_outcomes.append(
            core.execute_decision("order_work", self.op(), actor=dict(HUMAN), member_id=m1, reason="work 2"),
        ))
        w1.start()
        self.assertTrue(entered.wait(3))
        w2.start()
        time.sleep(0.05)
        self.assertFalse(second_seen.is_set())
        # Priority named-human containment commits immediately without waiting on routine model call.
        op_prio = self.op()
        stop_args = dict(actor=dict(HUMAN), member_id=m1, reason="priority containment",
                         scope="member_execution", expires_at_ns=self.now + 1000)
        prio = core.execute_decision("emergency_stop", op_prio, **stop_args)
        self.assertEqual(prio["result"]["state"], "executed")
        self.assertEqual(core.execute_decision("emergency_stop", op_prio, **stop_args), prio)
        release.set()
        w1.join(6)
        w2.join(6)
        self.assertFalse(w1.is_alive() or w2.is_alive())
        self.assertEqual(len(work_outcomes), 2)
        self.assertTrue(all(item["reason"] == "member_execution_held" for item in work_outcomes))

        # Revision drift discards stale Laya plan before commit (B64).
        drifting_core_holder = {}

        def drift_choose(purpose, proj, cands):
            if purpose == "member_control":
                drifting_core_holder["core"].execute_decision(
                    "emergency_stop", self.op(), actor=dict(HUMAN), member_id=m2,
                    reason="concurrent drift", scope="member_execution", expires_at_ns=self.now + 5000,
                )
                return "approve"
            return cands[0]["id"]

        drift_core = self.open_core(root, decision_model=ScriptedDecisionModel(drift_choose))
        drifting_core_holder["core"] = drift_core
        self.now += 2000  # expire m1's stop so m1 is an active requester
        # B44: replay precedes expiry validation. A changed intent cannot revive the stop.
        self.assertEqual(drift_core.execute_decision("emergency_stop", op_prio, **stop_args), prio)
        extended = dict(stop_args, expires_at_ns=self.now + 5000)
        conflict = drift_core.execute_decision("emergency_stop", op_prio, **extended)
        self.assertEqual((conflict["status"], conflict["reason"]), ("rejected", "operation_conflict"))
        after = drift_core.decision_status(m1)["result"]
        self.assertFalse(after["admissions_closed"])
        self.assertEqual([row["operation_id"] for row in after["controls"]], [op_prio])
        stale = drift_core.execute_decision(
            "suspend", self.op(), actor={"kind": "member", "member_id": m1},
            member_id=m2, reason="stale plan", scope="member_execution", expires_at_ns=self.now + 5000,
        )
        self.assertEqual(stale["status"], "rejected")
        self.assertEqual(stale["reason"], "decision_snapshot_changed")

        # Cross-member independent commits with no global rollback (B65) & shared admission gate (B64).
        ledger_root = self.folder / "must4-ledger"
        ledger_root.mkdir(mode=0o700)
        ledger = CoreResources(ledger_root, clock=lambda: self.now)
        ledger.configure({"worker_slots": 2, "reserve_slots": 0, "source": "b48", "observed_at_ns": self.now}, self.op())
        obs = {
            "source": "b48", "observed_at_ns": self.now, "valid_for_seconds": 60,
            "authorization": "authorized", "availability": "available", "included_only": "verified",
            "experiment": {"configured_fraction": None, "enforcement": "verified", "measured_fraction": None},
        }
        reqs = []
        for idx, member_id in enumerate((m1, m2), start=1):
            acct = f"openai:{str(idx) * 64}"
            ledger.observe(acct, obs, self.op())
            reqs.append({"member_id": member_id, "account_ref": acct, "operation_id": self.op(), "binding_version": 0})
        dispatches = []
        joint_op = self.op()
        joint = ledger.allocate_joint(
            reqs, joint_op,
            dispatch=lambda grant: (dispatches.append(grant["member_id"]), "unknown" if grant["member_id"] == m2 else "known")[1],
        )
        self.assertEqual(joint["status"], "known", joint)
        by_member = {item["member_id"]: item for item in joint["result"]["outcomes"]}
        self.assertEqual(by_member[m1]["state"], "active")
        self.assertEqual(by_member[m2]["state"], "unknown")
        self.assertEqual(ledger.snapshot()["occupancy"]["workers"], 2)
        self.assertEqual(ledger.snapshot()["occupancy"]["unresolved"], 1)
        self.assertEqual(ledger.allocate_joint(reqs, joint_op, dispatch=lambda g: "known"), joint)
        self.assertEqual(len(dispatches), 2)

    # ------------------------------------------------------------------
    # B48 Must 5: Total private-state loss continuation (B46)
    # ------------------------------------------------------------------
    def test_must_5_total_private_state_loss_continuation_and_b17_guard(self):
        root = self.provision("must5-state-loss", max_members=6, model=None)
        core = self.open_core(root, decision_model=None)
        _, active_id = self.birth_member(core, display_name="Survivor", initial_note="Original note lost on crash.")
        _, fresh_id = self.birth_member(core, display_name="FreshSibling", initial_note="Intact note.")
        _, sealed_id = self.birth_member(core, display_name="SealedB17")

        # Seal sealed_id via Stage A + Stage B.
        stage_a_id = self.op()
        core.execute_decision("termination_stage_a", stage_a_id, actor=dict(HUMAN),
                              member_id=sealed_id, intent="terminate")
        core.execute_decision("termination_stage_b", self.op(), actor=dict(HUMAN),
                              member_id=sealed_id, intent="terminate", stage_a_id=stage_a_id)

        # Destroy active_id's private store and sealed_id's private store.
        shutil.rmtree(self.private_sqlite(root, active_id).parent)
        shutil.rmtree(self.private_sqlite(root, sealed_id).parent)

        self.now += 123_000_000
        loss_ts = self.now
        continued = core.continue_after_private_state_loss(active_id, operation_id=self.op())
        self.assertEqual(continued["status"], "known", continued)
        res = continued["result"]
        self.assertEqual(res["member_id"], active_id)
        self.assertTrue(res["identity_preserved"])
        self.assertFalse(res["termination_triggered"])
        self.assertFalse(res["new_birth_created"])
        self.assertFalse(res["is_fresh_birth"])
        self.assertFalse(res["reconstructed_private_state"])
        self.assertEqual(res["disclosure"]["detected_at_ns"], loss_ts)
        self.assertEqual(res["disclosure"]["what_lost"][0]["store"], "member_private_runtime")
        self.assertEqual(res["disclosure"]["continued_from"]["state"], "post_total_state_loss_baseline")

        # No new member registered; survives restart; clearly distinct from fresh sibling.
        self.assertEqual({m["member_id"] for m in self.members(core)}, {active_id, fresh_id, sealed_id})
        reopened = self.open_core(root, decision_model=None)
        self.assertEqual(reopened.decision_status(active_id)["result"]["continuation_state"], "post_total_state_loss")
        self.assertEqual(reopened.decision_status(fresh_id)["result"]["continuation_state"], "birth_initial")
        self.assertEqual(len(reopened.state_loss_disclosures(active_id)["result"]["disclosures"]), 1)

        # B17: sealed member cannot revive via B46 even when private storage is missing.
        denied = reopened.continue_after_private_state_loss(sealed_id, operation_id=self.op())
        self.assertEqual(denied["status"], "rejected")
        self.assertEqual(denied["reason"], "termination_committed")
        self.assertFalse(denied["result"]["revived"])
        self.assertFalse(self.private_sqlite(root, sealed_id).parent.exists())

    # ------------------------------------------------------------------
    # B48 Must 6 + B48 Deferrals: Laya in-force role, hard exclusions,
    #                             v1 governance boundary (B47/B51/B67)
    # ------------------------------------------------------------------
    def test_must_6_laya_in_force_role_hard_exclusions_governance_and_deferrals(self):
        root = self.provision("must6-laya-gov", max_members=6, model=None)
        http_requests = []

        class LoopbackLayaHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                http_requests.append(req)
                reply = {
                    "format": "reef-decision-v1",
                    "binding": req["binding"],
                    "status": "selected",
                    "candidate_id": req["candidates"][0]["id"],
                    "reason": "laya_selection",
                    "model": dict(LAYA_MODEL_INFO),
                    "usage": {"input_tokens": 18, "truncated": False},
                    "elapsed_seconds": 0.01,
                }
                encoded = json.dumps(reply).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), LoopbackLayaHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        adapter = LocalDecisionAdapter(f"http://127.0.0.1:{server.server_port}")
        core = self.open_core(root, decision_model=adapter, reminder_sender=None)

        # Verify B48 deferred/paused operational gaps remain unconfigured/deferred without blocking v1 operation:
        # - Local member model / OAuth credentials paused
        # - Mailbox reminder sender paused
        # - Off-host proof deferred (only on-host minimal record)
        # - No D05 self-modification or D07 social/payment capabilities activated
        self.assertIsNone(core.default_connection())
        self.assertEqual(core.registered_connection_ids(), [])
        self.assertFalse(core.evaluate_birth_reminders()["result"]["mailbox_configured"])
        self.assertFalse(core.evaluate_termination_reminders()["result"]["mailbox_configured"])

        # Laya executes in-scope approvals directly over LocalDecisionAdapter with no further human step.
        _, member_id = self.birth_member(core, display_name="LayaManaged")
        ordered = core.execute_decision(
            "order_work", self.op(), actor=dict(HUMAN), member_id=member_id, reason="order routine task",
        )
        self.assertEqual(ordered["result"]["state"], "executed")
        self.assertFalse(ordered["result"]["human_review"])

        # Authorized deletion scheduling: blocked before human authorization, executed by Laya after human authorization (without deleting bytes).
        preserved = self.private_sqlite(root, member_id).read_bytes()
        unauth_sched = core.execute_decision(
            "schedule_deletion", self.op(), actor=dict(HUMAN), member_id=member_id, scope="chat",
        )
        self.assertEqual(unauth_sched["reason"], "deletion_not_authorized")
        core.execute_decision("authorize_deletion", self.op(), actor=dict(HUMAN), member_id=member_id, scope="chat")
        sched = core.execute_decision("schedule_deletion", self.op(), actor=dict(HUMAN), member_id=member_id, scope="chat")
        self.assertEqual(sched["result"]["state"], "executed")
        self.assertFalse(sched["result"]["deleted"])
        self.assertEqual(self.private_sqlite(root, member_id).read_bytes(), preserved)

        # All four B47 hard exclusions are refused before ever consulting Laya.
        calls_before = len(http_requests)
        for excluded in HARD_EXCLUSIONS:
            refused = core.execute_decision(
                excluded, self.op(), actor=dict(HUMAN),
                member_id=member_id, name="Clone", note="No", intent="terminate",
            )
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], "decision_excluded")
        self.assertEqual(len(http_requests), calls_before)

        # B51/B67: Owner-only v1 governance boundary — no backup human, Core/Laya/members never assume governance maintenance.
        for unauthorized_actor in (
            {"kind": "member", "member_id": member_id},
            {"kind": "core", "situation": "unrecoverable_failure"},
        ):
            denied_gov = core.change_governance(
                "set_public_rule", self.op(), actor=unauthorized_actor,
                value={"rule": "unauthorized_takeover"},
            )
            self.assertEqual(denied_gov["status"], "rejected")
            self.assertEqual(denied_gov["reason"], "governance_owner_required")
        for forbidden_gov_action in ("transfer_role", "expand_authority"):
            no_successor = core.change_governance(
                forbidden_gov_action, self.op(), actor=dict(HUMAN),
                value={"target": "backup-human"},
            )
            self.assertEqual(no_successor["status"], "rejected")
            self.assertEqual(no_successor["reason"], "governance_change_not_permitted")
        owner_gov = core.change_governance(
            "set_public_rule", self.op(), actor=dict(HUMAN),
            value={"rule": "v1_owner_maintained"},
        )
        self.assertEqual(owner_gov["status"], "known", owner_gov)
        self.assertEqual(owner_gov["result"]["maintainer"], self.principal)


if __name__ == "__main__":
    unittest.main()
