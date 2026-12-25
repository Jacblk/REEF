"""Desktop v1 lifecycle projections, controller flows, privacy guards, and Tk widgets."""

from pathlib import Path
import threading
import time
import unittest
from unittest import mock

from tools import reef_desktop as desktop
from tests.tools import test_reef_desktop as desktop_tests


REQ_A = "1" * 32
REQ_B = "2" * 32
REQ_C = "3" * 32
REQ_D = "4" * 32
REQ_E = "5" * 32
MEMBER_A = "a" * 32
MEMBER_B = "b" * 32
OP_1 = "c" * 32
INITIAL_SECRET = "SECRET-INITIAL-NOTE-PLAINTEXT-9090"
REVIEWER_SECRET = "SECRET-REVIEWER-NOTE-PLAINTEXT-8080"


class RecordingActions:
    def __init__(self):
        self.calls = []
        self.closed = False

    def submit(self, action, /, **arguments):
        self.calls.append((action, arguments))
        return True

    def take_result(self):
        return None

    def close(self):
        self.closed = True


def _birth_item(request_id, state, *, display_name="Ada", queue_order=None,
                initial_present=False, initial_discarded=False,
                reviewer_present=False, reviewer_discarded=False,
                reminder=None, member_id=None, creator_rights_ended=False,
                terminal_reason=None, fallback_used=False, extra=None):
    item = {
        "request_id": request_id,
        "state": state,
        "display_name": display_name,
        "requester": "named-human",
        "approver": "named-human" if state == "committed" else None,
        "queue_order": queue_order,
        "submitted_at_ns": 1_700_000_000_000_000_000,
        "queued_at_ns": 1_700_000_001_000_000_000 if state in {"queued", "committed"} else None,
        "ready_since_ns": 1_700_000_001_000_000_000 if state == "queued" else None,
        "approved_at_ns": 1_700_000_002_000_000_000 if state == "committed" else None,
        "committed_at_ns": 1_700_000_003_000_000_000 if state == "committed" else None,
        "member_id": member_id,
        "creator_rights_ended": creator_rights_ended,
        "terminal_at_ns": 1_700_000_004_000_000_000 if state in {"withdrawn", "rejected"} else None,
        "terminal_reason": terminal_reason,
        "initial_note_present": initial_present,
        "initial_note_sha256": "0" * 64 if initial_present else None,
        "initial_note_discarded": initial_discarded,
        "reviewer_note_present": reviewer_present,
        "reviewer_note_sha256": "1" * 64 if reviewer_present else None,
        "reviewer_note_discarded": reviewer_discarded,
        "reviewer_note_deleted_at_ns": None,
        "reminder": reminder or {
            "mailbox_configured": False,
            "ready": False,
            "sent_at_ns": None,
            "timeout_due_at_ns": None,
            "clock_stopped_at_ns": None,
            "clock_stop_channel": None,
            "clock_active": False,
        },
        "fallback_used": fallback_used,
    }
    if extra:
        item.update(extra)
    return item


def _lifecycle_snapshot(*, births_requests=None, queue=None, mailbox_configured=False,
                        stage_a_ids=(), sealed_ids=(), b55_ids=(), active_controls=(),
                        retained_storage=None, state_loss_ids=(), total_disclosures=0,
                        members=None):
    reply = desktop_tests.response()
    if members is not None:
        reply["result"]["members"] = members
    else:
        reply["result"]["members"][0]["member_id"] = MEMBER_A
        reply["result"]["members"][0]["lifecycle"] = {
            "admissions_closed": False,
            "active_control_count": 0,
            "termination_stage": None,
            "termination_clock_active": False,
            "b55_suspended": False,
            "deletions": [],
            "state_loss": {
                "disclosure_count": 0,
                "continued_after_total_state_loss": False,
                "continuation_state": "birth_initial",
                "latest_detected_at_ns": None,
            },
        }
    requests = list(births_requests or [])
    reply["result"]["births"] = {
        "mailbox_configured": mailbox_configured,
        "reminder_timer_active": any((item.get("reminder") or {}).get("clock_active") for item in requests),
        "queue": list(queue or []),
        "counts": {
            "total": len(requests),
            "submitted": sum(item["state"] == "submitted" for item in requests),
            "queued": sum(item["state"] == "queued" for item in requests),
            "in_progress": sum(item["state"] in {"submitted", "queued"} for item in requests),
            "ready_for_reminder": sum(bool((item.get("reminder") or {}).get("ready")) for item in requests),
            "clock_active": sum(bool((item.get("reminder") or {}).get("clock_active")) for item in requests),
            "committed": sum(item["state"] == "committed" for item in requests),
            "withdrawn": sum(item["state"] == "withdrawn" for item in requests),
            "rejected": sum(item["state"] == "rejected" for item in requests),
        },
        "requests": requests,
    }
    reply["result"]["lifecycle"] = {
        "terminations": {
            "stage_a_member_ids": list(stage_a_ids),
            "sealed_member_ids": list(sealed_ids),
            "b55_suspended_member_ids": list(b55_ids),
            "counts": {
                "stage_a": len(stage_a_ids),
                "sealed": len(sealed_ids),
                "b55_suspended": len(b55_ids),
            },
        },
        "active_controls": list(active_controls),
        "retained_storage": retained_storage or {
            "capacity_bytes": 100_000,
            "alert_remaining_bytes": 10_000,
            "occupied_bytes": 1_000,
            "pressure": False,
            "alert": False,
            "obligation_count": 1,
            "admission_frozen": False,
            "admission_freeze_reason": None,
        },
        "reminders": {
            "mailbox_configured": mailbox_configured,
            "state": "configured" if mailbox_configured else "paused_unconfigured",
            "timeout_clock_started": False,
            "birth_clock_active_count": 0,
            "termination_clock_active_count": 0,
        },
        "state_loss": {
            "affected_member_count": len(state_loss_ids),
            "total_disclosure_count": total_disclosures,
            "affected_member_ids": list(state_loss_ids),
        },
    }
    return reply


def _disclosure(event_id=OP_1, detected_at_ns=1_700_000_050_000_000_000):
    return {
        "event_id": event_id,
        "member_id": MEMBER_A,
        "what_lost": [
            {
                "store": "member_private_runtime",
                "condition": "missing",
                "reason": "private_runtime_missing",
                "private_content_reconstructed": False,
            },
        ],
        "detected_at_ns": detected_at_ns,
        "continued_from": {
            "state": "post_total_state_loss_baseline",
            "baseline_kind": "verified_empty_continuation_baseline",
            "member_id": MEMBER_A,
            "preserved_identity": True,
            "is_fresh_birth": False,
            "is_historical_recovery": False,
            "reconstructed_private_state": False,
            "reinitialized_stores": ["member_private_runtime"],
        },
        "termination_triggered": False,
        "new_birth_created": False,
        "is_fresh_birth": False,
        "reconstructed_private_state": False,
        "private_content": False,
    }


class PureLifecycleProjectionTests(unittest.TestCase):
    def test_birth_queue_view_covers_all_five_states_reminders_fallback_and_privacy(self):
        requests = [
            _birth_item(
                REQ_A, "queued", display_name="Ada", queue_order=1,
                initial_present=True, reviewer_present=True,
                reminder={"mailbox_configured": False, "ready": True, "clock_active": False},
                extra={"initial_note": INITIAL_SECRET, "reviewer_note": REVIEWER_SECRET},
            ),
            _birth_item(
                REQ_B, "queued", display_name="", queue_order=2,
                reminder={"mailbox_configured": True, "ready": False,
                          "sent_at_ns": 1_700_000_010_000_000_000,
                          "timeout_due_at_ns": 1_700_604_810_000_000_000,
                          "clock_active": True},
            ),
            _birth_item(
                REQ_C, "submitted", display_name=None,
                reminder={"mailbox_configured": False, "ready": False,
                          "clock_stopped_at_ns": 1_700_000_020_000_000_000,
                          "clock_stop_channel": "in_reef", "clock_active": False},
            ),
            _birth_item(
                REQ_D, "committed", display_name="Beacon", member_id=MEMBER_A,
                creator_rights_ended=True, initial_present=True, initial_discarded=True,
                reviewer_present=True, reviewer_discarded=False,
            ),
            _birth_item(
                REQ_E, "withdrawn", display_name="Cancelled",
                terminal_reason="human_cancelled", initial_present=True, initial_discarded=True,
                reviewer_present=True, reviewer_discarded=True,
            ),
            _birth_item(
                "6" * 32, "rejected", display_name="Denied", terminal_reason="not_needed_now",
            ),
        ]
        snap = desktop.snapshot_view(_lifecycle_snapshot(births_requests=requests, queue=[REQ_A, REQ_B]))
        status_detail = {
            "status": "known",
            "result": {
                "request": _birth_item(REQ_A, "queued", display_name="Ada", queue_order=1,
                                       initial_present=True, reviewer_present=True,
                                       reminder={"mailbox_configured": False, "ready": True, "clock_active": False}),
                "events": [
                    {
                        "sequence": 1, "request_id": REQ_A, "stage": "submitted",
                        "timestamp_ns": 1_700_000_000_000_000_000, "actor_role": "named_human",
                        "initial_note": INITIAL_SECRET, "reviewer_note": REVIEWER_SECRET,
                    },
                    {
                        "sequence": 2, "request_id": REQ_A, "stage": "prechecked",
                        "timestamp_ns": 1_700_000_001_000_000_000, "actor_role": "core",
                        "fallback_used": True, "fallback_reason": "decision_model_not_configured",
                    },
                ],
            },
        }
        view = desktop.birth_queue_view(snap, status_detail)
        self.assertEqual(view["counts"]["submitted"], 1)
        self.assertEqual(view["counts"]["queued"], 2)
        self.assertEqual(view["counts"]["committed"], 1)
        self.assertEqual(view["counts"]["withdrawn"], 1)
        self.assertEqual(view["counts"]["rejected"], 1)
        self.assertEqual([item["request_id"] for item in view["requests"][:2]], [REQ_A, REQ_B])

        by_id = {item["request_id"]: item for item in view["requests"]}
        self.assertEqual(by_id[REQ_A]["queue_position"], 1)
        self.assertEqual(by_id[REQ_A]["reminder_state"], "ready_paused_mailbox")
        self.assertTrue(by_id[REQ_A]["fallback_used"])
        self.assertTrue(by_id[REQ_A]["initial_note_present"])
        self.assertTrue(by_id[REQ_A]["reviewer_note_readable"])
        self.assertIn("prechecked", by_id[REQ_A]["stage_log_summary"])
        self.assertIn("fallback", by_id[REQ_A]["stage_log_summary"])

        self.assertEqual(by_id[REQ_B]["display_name"], "")
        self.assertEqual(by_id[REQ_B]["queue_position"], 2)
        self.assertEqual(by_id[REQ_B]["reminder_state"], "clock_active")

        self.assertEqual(by_id[REQ_C]["display_name"], "")
        self.assertEqual(by_id[REQ_C]["reminder_state"], "clock_stopped")
        self.assertIn("in_reef", by_id[REQ_C]["reminder_label"])

        self.assertTrue(by_id[REQ_D]["creator_rights_ended"])
        self.assertTrue(by_id[REQ_D]["reviewer_note_readable"])
        self.assertFalse(by_id[REQ_E]["reviewer_note_readable"])

        # Strict privacy: note plaintext must never survive snapshot_view or birth_queue_view.
        for secret in (INITIAL_SECRET, REVIEWER_SECRET):
            self.assertNotIn(secret, repr(snap))
            self.assertNotIn(secret, repr(view))

    def test_stage_a_id_is_from_the_displayed_status_or_snapshot(self):
        reply = _lifecycle_snapshot(stage_a_ids=[MEMBER_A])
        reply["result"]["members"][0]["lifecycle"].update(termination_stage="stage_a", stage_a_id=OP_1)
        member = desktop.snapshot_view(reply)["members"][0]
        self.assertEqual(desktop.member_lifecycle_view(member)["termination"]["stage_a_id"], OP_1)
        for value, expected in ((REQ_A, REQ_A), (None, None), ("invalid", None)):
            detail = {"termination": {"stage": "stage_a", "stage_a_id": value}}
            view = desktop.member_lifecycle_view(member, detail)
            self.assertEqual(view["termination"]["stage_a_id"], expected)

    def test_member_lifecycle_view_covers_normal_containment_stage_a_b55_sealed_and_b46(self):
        now = 1_700_000_000_000_000_000
        base_member = {"member_id": MEMBER_A, "display_name": "Aster", "identity_state": "registered"}

        # Normal state
        normal = desktop.member_lifecycle_view(base_member, {"admissions_closed": False, "controls": []}, now_ns=now)
        self.assertEqual(normal["badge"], "normal")
        self.assertFalse(normal["admissions_closed"])
        self.assertFalse(normal["state_loss"]["has_alert"])
        self.assertTrue(normal["state_loss"]["continuation_permitted"])

        # Active B43/B49 containment (ignores expired control)
        containment = desktop.member_lifecycle_view(
            base_member,
            {
                "admissions_closed": True,
                "controls": [
                    {"operation_id": OP_1, "action": "emergency_stop", "actor_kind": "human",
                     "reason": "operator_audit", "scope": "member_execution",
                     "effective_scope": "emergency_stop:member_execution",
                     "expires_at_ns": now + 60_000_000_000, "effective": True},
                    {"operation_id": "d" * 32, "action": "suspend", "actor_kind": "human",
                     "reason": "expired_old", "scope": "member_execution",
                     "effective_scope": "suspend:member_execution",
                     "expires_at_ns": now - 1, "effective": True},
                ],
            },
            now_ns=now,
        )
        self.assertEqual(containment["badge"], "containment_active")
        self.assertEqual(len(containment["active_controls"]), 1)
        self.assertEqual(containment["active_controls"][0]["reason"], "operator_audit")
        self.assertIn("B43/B49", containment["badge_label"])
        self.assertIsNone(containment["suspension"])

        # Stage A pending
        stage_a = desktop.member_lifecycle_view(
            base_member,
            {
                "admissions_closed": True,
                "controls": [],
                "termination": {
                    "stage": "stage_a",
                    "stage_a_at_ns": now - 1000,
                    "reminder": {"sent_at_ns": now - 100, "clock_active": True},
                },
            },
            now_ns=now,
        )
        self.assertEqual(stage_a["badge"], "stage_a")
        self.assertTrue(stage_a["termination"]["reminder"]["clock_active"])
        self.assertFalse(stage_a["termination"]["verification_record"]["present"])

        # B55 indefinite suspension (distinct from timed B43/B49)
        b55 = desktop.member_lifecycle_view(
            base_member,
            {
                "admissions_closed": True,
                "controls": [],
                "termination": {"stage": "withdrawn", "withdrawal_reason": "timeout"},
                "suspension": {"kind": "b55_indefinite", "expires_at_ns": None,
                               "reminder_sent_at_ns": now - 1000, "withdrawn_at_ns": now - 10},
            },
            now_ns=now,
        )
        self.assertEqual(b55["badge"], "b55_suspended")
        self.assertTrue(b55["suspension"]["indefinite"])
        self.assertIsNone(b55["suspension"]["expires_at_ns"])
        self.assertIn("no expiry", b55["badge_label"].lower())

        # Sealed indefinitely + explicit verification record split + deletion authorization + B17 no continuation
        sealed = desktop.member_lifecycle_view(
            base_member,
            {
                "admissions_closed": True,
                "controls": [],
                "termination": {
                    "stage": "sealed",
                    "termination_decided": True,
                    "execution_confirmed_stopped": False,
                    "record": {
                        "final_status": "termination_decided",
                        "stop_status": "not_confirmed",
                        "execution_confirmed_stopped": False,
                        "data_decision": "sealed_indefinitely",
                        "authorizations_closed": True,
                        "revocation_status": "closed",
                    },
                },
                "deletions": [{"scope": "sealed_member", "state": "authorized"}],
            },
            now_ns=now,
        )
        self.assertEqual(sealed["badge"], "sealed")
        verif = sealed["termination"]["verification_record"]
        self.assertTrue(verif["present"])
        self.assertTrue(verif["termination_decided"])
        self.assertFalse(verif["execution_confirmed_stopped"])
        self.assertIn("Termination decided: Yes", verif["summary"])
        self.assertIn("Execution confirmed stopped: No", verif["summary"])
        self.assertIn("sealed_indefinitely", verif["summary"])
        self.assertEqual(sealed["deletions"], [{"scope": "sealed_member", "state": "authorized"}])
        self.assertIn("no automatic deletion", sealed["deletion_summary"].lower())
        self.assertTrue(sealed["state_loss"]["b17_sealed"])
        self.assertFalse(sealed["state_loss"]["continuation_permitted"])

        # B46 total private-state loss disclosure on active member
        b46 = desktop.member_lifecycle_view(
            base_member,
            {"admissions_closed": False, "controls": [], "continued_after_total_state_loss": True},
            {"status": "known", "result": {"disclosures": [_disclosure()]}},
            now_ns=now,
            inspection={"status": "known", "result": {
                "member_id": MEMBER_A, "identity_state": "registered", "b17_sealed": False,
                "continuation_permitted": True, "loss_detected": True,
                "what_lost": [{"store": "member_private_runtime", "condition": "missing", "reason": "missing"}],
            }},
        )
        sl = b46["state_loss"]
        self.assertTrue(sl["has_alert"])
        self.assertTrue(sl["loss_detected_now"])
        self.assertTrue(sl["continuation_permitted"])
        self.assertEqual(sl["continuation_state"], "post_total_state_loss")
        self.assertEqual(len(sl["disclosures"]), 1)
        self.assertEqual(sl["disclosures"][0]["what_lost"][0]["store"], "member_private_runtime")
        self.assertNotEqual(sl["disclosures"][0]["detected_at"], "time unavailable")
        self.assertEqual(sl["disclosures"][0]["continued_from"]["baseline_kind"],
                         "verified_empty_continuation_baseline")
        self.assertFalse(sl["disclosures"][0]["termination_triggered"])
        self.assertFalse(sl["disclosures"][0]["new_birth_created"])
        self.assertIn("same identity continues", sl["summary"].lower())

    def test_system_alerts_view_reports_b62_b64_b54_and_pending_counts(self):
        snap = desktop.snapshot_view(_lifecycle_snapshot(
            births_requests=[_birth_item(REQ_A, "queued", queue_order=1), _birth_item(REQ_B, "submitted")],
            queue=[REQ_A],
            mailbox_configured=False,
            stage_a_ids=[MEMBER_A],
            b55_ids=[MEMBER_B],
            retained_storage={
                "capacity_bytes": 100_000,
                "alert_remaining_bytes": 20_000,
                "occupied_bytes": 95_000,
                "pressure": True,
                "alert": True,
                "obligation_count": 3,
                "admission_frozen": True,
                "admission_freeze_reason": "host_collapse_resource_use",
            },
            state_loss_ids=[MEMBER_A],
            total_disclosures=2,
        ))
        alerts = desktop.system_alerts_view(snap)
        codes = {item["code"] for item in alerts["alerts"]}
        self.assertIn("host_admissions_frozen", codes)
        self.assertIn("retained_storage_pressure", codes)
        alert = next(item for item in alerts["alerts"] if item["code"] == "retained_storage_pressure")
        self.assertIn("births and retained storage growth", alert["detail"])
        self.assertIn("reminder_mailbox_paused", codes)
        self.assertIn("pending_births", codes)
        self.assertIn("pending_stage_a", codes)
        self.assertIn("b55_suspended", codes)
        self.assertIn("state_loss_disclosures", codes)
        self.assertTrue(alerts["has_critical"])
        self.assertEqual(alerts["counts"]["pending_births"], 2)
        self.assertEqual(alerts["counts"]["stage_a"], 1)
        self.assertEqual(alerts["counts"]["b55_suspended"], 1)
        self.assertEqual(alerts["counts"]["state_loss_disclosures"], 2)
        self.assertIn("B62", alerts["banner_text"])
        self.assertIn("B54", alerts["banner_text"])

        # Alert-only (non-pressure) B62 + configured mailbox omits B54 paused alert
        snap_alert = desktop.snapshot_view(_lifecycle_snapshot(
            mailbox_configured=True,
            retained_storage={
                "capacity_bytes": 100_000,
                "alert_remaining_bytes": 20_000,
                "occupied_bytes": 85_000,
                "pressure": False,
                "alert": True,
                "obligation_count": 1,
                "admission_frozen": False,
                "admission_freeze_reason": None,
            },
        ))
        alerts_only = desktop.system_alerts_view(snap_alert)
        codes_only = {item["code"] for item in alerts_only["alerts"]}
        self.assertIn("retained_storage_alert", codes_only)
        self.assertNotIn("reminder_mailbox_paused", codes_only)
        self.assertFalse(alerts_only["has_critical"])
        self.assertTrue(alerts_only["has_warnings"])


class LifecycleControllerAndPrivacyTests(unittest.TestCase):
    def test_poller_never_caches_private_notes_or_calls_reviewer_note_read(self):
        calls = []

        class Client:
            def request(self, action, **arguments):
                calls.append((action, arguments))
                if action == "snapshot":
                    return _lifecycle_snapshot(births_requests=[
                        _birth_item(
                            REQ_A, "queued", display_name="Ada", queue_order=1,
                            initial_present=True, reviewer_present=True,
                            extra={"initial_note": INITIAL_SECRET, "reviewer_note": REVIEWER_SECRET},
                        ),
                    ], queue=[REQ_A])
                raise AssertionError("Unexpected poller RPC: " + action)

        poller = desktop.SnapshotPoller("unused", client_factory=lambda root: Client(), interval_seconds=60)
        self.addCleanup(poller.close)
        poller.start()
        update = poller.updates.get(timeout=2)
        poller.close()
        poller.thread.join(timeout=2)
        self.assertTrue(update["connected"])
        self.assertEqual(calls, [("snapshot", {})])
        self.assertNotIn(INITIAL_SECRET, repr(update))
        self.assertNotIn(REVIEWER_SECRET, repr(update))

    def test_account_actions_strips_birth_note_plaintext_from_result_events(self):
        received = []

        class Client:
            def request(self, action, **arguments):
                received.append((action, arguments))
                return {"status": "known", "result": {"birth_state": "queued"}}

        actions = desktop.AccountActions(Path("unused"), client_factory=lambda root: Client())
        self.addCleanup(actions.close)
        self.assertTrue(actions.submit(
            "birth_submit", request_id=REQ_A, intent="create_member",
            display_name="Ada", initial_note=INITIAL_SECRET, reviewer_note=REVIEWER_SECRET,
        ))
        event = actions.results.get(timeout=2)
        self.assertEqual(received[0][1]["initial_note"], INITIAL_SECRET)
        self.assertEqual(received[0][1]["reviewer_note"], REVIEWER_SECRET)
        self.assertNotIn("initial_note", event["arguments"])
        self.assertNotIn("reviewer_note", event["arguments"])
        self.assertNotIn(INITIAL_SECRET, repr(event))
        self.assertNotIn(REVIEWER_SECRET, repr(event))

    def test_birth_two_step_flows_idempotent_retry_and_ephemeral_reviewer_note(self):
        actions = RecordingActions()
        ctrl = desktop.LifecycleController(actions)
        ctrl.set_connected(True)

        # Stable request_id reused across unknown/failed submit, then rotated on known submit.
        first_id = ctrl.draft_request_id
        self.assertTrue(ctrl.submit_birth(display_name="   ", initial_note=INITIAL_SECRET, reviewer_note=REVIEWER_SECRET))
        action, args = actions.calls[-1]
        self.assertEqual(action, "birth_submit")
        self.assertEqual(args["request_id"], first_id)
        self.assertEqual(args["intent"], "create_member")
        self.assertNotIn("display_name", args)
        self.assertEqual(args["initial_note"], INITIAL_SECRET)
        self.assertEqual(args["reviewer_note"], REVIEWER_SECRET)
        # Controller itself never retains plaintext notes.
        self.assertNotIn(INITIAL_SECRET, repr(ctrl.__dict__))
        self.assertNotIn(REVIEWER_SECRET, repr(ctrl.__dict__))

        # Simulated unknown reply keeps same draft_request_id for idempotent retry.
        ctrl.apply_result({"action": "birth_submit", "arguments": {"request_id": first_id},
                           "reply": {"status": "unknown", "reason": "service_reply_unknown"}})
        self.assertEqual(ctrl.draft_request_id, first_id)
        self.assertFalse(ctrl.clear_birth_draft)

        # Successful submit rotates draft_request_id and requests snapshot refresh.
        ctrl.apply_result({"action": "birth_submit", "arguments": {"request_id": first_id},
                           "reply": {"status": "known", "result": {"birth_state": "submitted", "fallback_used": True}}})
        self.assertNotEqual(ctrl.draft_request_id, first_id)
        self.assertTrue(ctrl.clear_birth_draft)
        self.assertTrue(ctrl.needs_snapshot_refresh)
        self.assertIn("fallback", ctrl.birth_notice)

        # Precheck, reorder, clock_stop (no channel arg!), approve, withdraw, reject, delete note/record.
        self.assertTrue(ctrl.precheck_birth(REQ_A))
        self.assertEqual(actions.calls[-1][0], "birth_precheck")
        self.assertTrue(ctrl.reorder_birth(REQ_A))
        self.assertEqual(actions.calls[-1][0], "birth_reorder")
        self.assertTrue(ctrl.stop_birth_clock(REQ_A))
        self.assertEqual(actions.calls[-1][0], "birth_clock_stop")
        self.assertNotIn("channel", actions.calls[-1][1])
        self.assertTrue(ctrl.approve_birth(REQ_A))
        self.assertEqual(actions.calls[-1][0], "birth_approve")
        ctrl.apply_result({"action": "birth_approve", "arguments": {"request_id": REQ_A},
                           "reply": {"status": "known", "result": {"member_id": MEMBER_A, "creator_rights_ended": True}}})
        self.assertIn("B38", ctrl.birth_notice)
        self.assertTrue(ctrl.withdraw_birth(REQ_B))
        self.assertEqual(actions.calls[-1][0], "birth_withdraw")
        self.assertFalse(ctrl.reject_birth(REQ_C, reason="Invalid Freeform!"))
        self.assertTrue(ctrl.reject_birth(REQ_C, reason="not_needed_now"))
        self.assertEqual(actions.calls[-1][0], "birth_reject")
        self.assertEqual(actions.calls[-1][1]["reason"], "not_needed_now")
        self.assertTrue(ctrl.delete_birth_reviewer_note(REQ_A))
        self.assertEqual(actions.calls[-1][0], "birth_reviewer_note_delete")
        self.assertTrue(ctrl.delete_birth_record(REQ_A))
        self.assertEqual(actions.calls[-1][0], "birth_record_delete")

        # On-demand reviewer_note read and immediate wipe on close / disconnect / late reply.
        self.assertTrue(ctrl.open_reviewer_note(REQ_D))
        self.assertEqual(actions.calls[-1], ("birth_reviewer_note_read", {"request_id": REQ_D}))
        ctrl.apply_result({"action": "birth_reviewer_note_read", "arguments": {"request_id": REQ_D},
                           "reply": {"status": "known", "result": {
                               "request_id": REQ_D, "state": "queued",
                               "reviewer_note": REVIEWER_SECRET, "reviewer_note_discarded": False}}})
        self.assertEqual(ctrl.reviewer_note_text, REVIEWER_SECRET)
        ctrl.close_reviewer_note()
        self.assertIsNone(ctrl.reviewer_note_text)
        self.assertIsNone(ctrl.reviewer_note_request_id)
        self.assertNotIn(REVIEWER_SECRET, repr(ctrl.__dict__))

        # Late reply after dialog closed must be discarded without populating reviewer_note_text.
        ctrl.apply_result({"action": "birth_reviewer_note_read", "arguments": {"request_id": REQ_D},
                           "reply": {"status": "known", "result": {
                               "request_id": REQ_D, "state": "queued",
                               "reviewer_note": REVIEWER_SECRET, "reviewer_note_discarded": False}}})
        self.assertIsNone(ctrl.reviewer_note_text)
        self.assertNotIn(REVIEWER_SECRET, repr(ctrl.__dict__))

    def test_member_lifecycle_termination_deletion_and_b46_controller_flows(self):
        actions = RecordingActions()
        ctrl = desktop.LifecycleController(actions)
        ctrl.set_connected(True)

        expiry = time.time_ns() + 3600 * 1_000_000_000
        self.assertFalse(ctrl.issue_control(MEMBER_A, control_action="bad", reason="x",
                                            scope="member_execution", expires_at_ns=expiry))
        self.assertFalse(ctrl.issue_control(MEMBER_A, control_action="emergency_stop", reason="  ",
                                            scope="member_execution", expires_at_ns=expiry))
        self.assertTrue(ctrl.issue_control(MEMBER_A, control_action="emergency_stop", reason="operator check",
                                           scope="member_execution", expires_at_ns=expiry))
        action, args = actions.calls[-1]
        self.assertEqual(action, "lifecycle_control")
        self.assertEqual(args["action"], "emergency_stop")
        self.assertEqual(args["scope"], "member_execution")
        self.assertNotIn("actor", args)

        # Stage A -> clock stop -> withdraw -> Stage A -> Stage B
        self.assertTrue(ctrl.termination_stage_a(MEMBER_A))
        self.assertEqual(actions.calls[-1][0], "termination_stage_a")
        self.assertEqual(actions.calls[-1][1]["intent"], "terminate")
        first = actions.calls[-1][1]["operation_id"]
        self.assertTrue(ctrl.termination_clock_stop(MEMBER_A, stage_a_id=first))
        self.assertEqual(actions.calls[-1][0], "termination_clock_stop")
        self.assertEqual(actions.calls[-1][1]["stage_a_id"], first)
        self.assertNotIn("channel", actions.calls[-1][1])
        self.assertTrue(ctrl.termination_withdraw(MEMBER_A, stage_a_id=first))
        self.assertEqual(actions.calls[-1][0], "termination_withdraw")
        self.assertEqual(actions.calls[-1][1]["stage_a_id"], first)
        self.assertTrue(ctrl.termination_stage_a(MEMBER_A))
        second = actions.calls[-1][1]["operation_id"]
        self.assertNotEqual(first, second)
        self.assertTrue(ctrl.termination_stage_b(MEMBER_A, stage_a_id=second))
        self.assertEqual(actions.calls[-1][0], "termination_stage_b")
        self.assertEqual(actions.calls[-1][1]["stage_a_id"], second)
        self.assertNotEqual(actions.calls[-1][1]["operation_id"], second)
        self.assertEqual(actions.calls[-1][1]["intent"], "terminate")

        # Deletion authorization & scheduling
        self.assertTrue(ctrl.deletion_authorize(MEMBER_A, scope="sealed_member"))
        self.assertEqual(actions.calls[-1][0], "deletion_authorize")
        self.assertTrue(ctrl.deletion_schedule(MEMBER_A, scope="sealed_member"))
        self.assertEqual(actions.calls[-1][0], "deletion_schedule")

        # B46 inspection & continuation + B17 sealed refusal
        self.assertTrue(ctrl.inspect_private_state(MEMBER_A))
        self.assertEqual(actions.calls[-1], ("private_state_inspect", {"member_id": MEMBER_A}))
        self.assertTrue(ctrl.fetch_member_disclosures(MEMBER_A))
        self.assertEqual(actions.calls[-1], ("state_loss_disclosures", {"member_id": MEMBER_A}))
        self.assertFalse(ctrl.continue_after_state_loss(MEMBER_A, is_sealed=True))
        self.assertIn("B17", ctrl.lifecycle_notice)
        self.assertTrue(ctrl.continue_after_state_loss(MEMBER_A, is_sealed=False))
        self.assertEqual(actions.calls[-1][0], "state_loss_continue")
        ctrl.apply_result({"action": "state_loss_continue", "arguments": {"member_id": MEMBER_A},
                           "reply": {"status": "known", "result": {"disclosures": [_disclosure()]}}})
        self.assertEqual(len(ctrl.member_disclosures_by_id[MEMBER_A]), 1)
        self.assertIn("B46", ctrl.lifecycle_notice)

    def test_termination_missing_or_stale_stage_a_requires_operator_refresh(self):
        actions = RecordingActions()
        ctrl = desktop.LifecycleController(actions)
        ctrl.set_connected(True)
        ctrl.member_lifecycle_by_id[MEMBER_A] = {"termination": {"stage": "stage_a", "stage_a_id": OP_1}}
        for submit in (ctrl.termination_stage_b, ctrl.termination_withdraw, ctrl.termination_clock_stop):
            self.assertFalse(submit(MEMBER_A))
            for invalid in (None, "not-an-id"):
                self.assertFalse(submit(MEMBER_A, stage_a_id=invalid))
                self.assertIn("Refresh lifecycle", ctrl.lifecycle_notice)
        self.assertEqual(actions.calls, [])
        self.assertTrue(ctrl.termination_stage_b(MEMBER_A, stage_a_id=REQ_A))
        action, args = actions.calls[-1]
        self.assertEqual(args["stage_a_id"], REQ_A)
        ctrl.apply_result({"action": action, "arguments": args,
                           "reply": {"status": "rejected", "reason": "termination_intent_mismatch"}})
        self.assertIn("Refresh lifecycle", ctrl.lifecycle_notice)
        self.assertEqual(len(actions.calls), 1)

    def test_deferred_stage_b_does_not_report_an_irreversible_commit(self):
        ctrl = desktop.LifecycleController(RecordingActions())
        ctrl.apply_result({"action": "termination_stage_b", "arguments": {"member_id": MEMBER_A},
                           "reply": {"status": "known", "result": {"state": "deferred"}}})
        self.assertIn("deferred", ctrl.lifecycle_notice)
        self.assertNotIn("committed", ctrl.lifecycle_notice)

    def test_detail_reload_after_change_does_not_merge_old_rows_or_resend_continuation(self):
        def page(version, offset, disclosure):
            return {"status": "known", "reason": None, "result": {
                "available": {"disclosures": 2}, "disclosures": [disclosure], "offset": offset,
                "version": version, "next_cursor": "" if offset else f"{version}:1"}}

        client = mock.Mock()
        client.request.side_effect = [
            page("a", 0, "old"), {"status": "unknown", "reason": "snapshot_changed", "result": None},
            page("b", 0, "start"), page("b", 1, "end")]
        worker = desktop.AccountActions(Path("unused"), client_factory=lambda root: client)
        self.addCleanup(worker.close)
        ctrl = desktop.LifecycleController(worker)
        ctrl.set_connected(True)
        ctrl.apply_result({"action": "state_loss_continue", "arguments": {"member_id": MEMBER_A},
                           "reply": {"status": "known", "result": {"disclosures": ["end"], "disclosure_count": 2}}})
        ctrl.apply_result(worker.results.get(timeout=2))
        self.assertEqual(ctrl.member_disclosures_by_id[MEMBER_A], ["start", "end"])
        self.assertEqual(client.request.call_count, 4)
        for call in client.request.call_args_list:
            self.assertEqual(call.args, ("state_loss_disclosures",))
            self.assertEqual(call.kwargs["member_id"], MEMBER_A)

    def test_account_actions_forwards_lifecycle_control_action_argument_to_client(self):
        received = []

        class Client:
            def request(self, rpc_action, /, **arguments):
                received.append((rpc_action, arguments))
                return {"status": "known", "result": {"state": "executed"}}

        actions = desktop.AccountActions(Path("unused"), client_factory=lambda root: Client())
        self.addCleanup(actions.close)
        ctrl = desktop.LifecycleController(actions)
        ctrl.set_connected(True)
        expiry = time.time_ns() + 60 * 1_000_000_000
        self.assertTrue(ctrl.issue_control(
            MEMBER_A, control_action="emergency_stop", reason="operator check",
            scope="member_execution", expires_at_ns=expiry,
        ))
        event = actions.results.get(timeout=2)
        self.assertEqual(received[0][0], "lifecycle_control")
        self.assertEqual(received[0][1]["action"], "emergency_stop")
        self.assertEqual(event["action"], "lifecycle_control")
        self.assertEqual(event["reply"]["status"], "known")

    def test_pending_control_owns_its_slot_after_stage_b_returns_and_closes_with_desktop(self):
        regular, priority = RecordingActions(), RecordingActions()
        ctrl = desktop.LifecycleController(regular, control_actions=priority)
        ctrl.set_connected(True)
        self.assertTrue(ctrl.termination_stage_b(MEMBER_A, stage_a_id=OP_1))
        self.assertTrue(ctrl.issue_control(MEMBER_A, control_action="suspend", reason="stop",
                                           scope="host", expires_at_ns=time.time_ns() + 60_000_000_000))
        self.assertEqual([name for name, _ in priority.calls], ["lifecycle_control"])
        ctrl.apply_result({"action": "termination_stage_b", "arguments": regular.calls[0][1],
                           "reply": {"status": "rejected", "reason": "decision_snapshot_changed"}})
        self.assertTrue(ctrl.inflight)
        self.assertFalse(ctrl.can_issue_control)
        self.assertFalse(ctrl.fetch_member_lifecycle(MEMBER_A))
        ctrl.close()
        self.assertTrue(regular.closed and priority.closed)
        self.assertFalse(ctrl.tick())
        self.assertFalse(ctrl.inflight)

    def test_containment_remains_available_during_birth_approval(self):
        regular, priority = RecordingActions(), RecordingActions()
        ctrl = desktop.LifecycleController(regular, control_actions=priority)
        self.addCleanup(ctrl.close)
        ctrl.set_connected(True)
        self.assertTrue(ctrl.approve_birth(REQ_A))
        self.assertTrue(ctrl.can_issue_control)
        stop = dict(control_action="suspend", reason="stop", scope="host",
                    expires_at_ns=time.time_ns() + 60_000_000_000)
        self.assertTrue(ctrl.issue_control(MEMBER_A, **stop))
        self.assertEqual([name for name, _ in priority.calls], ["lifecycle_control"])
        self.assertFalse(ctrl.issue_control(MEMBER_A, **stop))
        ctrl.apply_result({"action": "lifecycle_control", "arguments": priority.calls[0][1],
                           "reply": {"status": "known", "result": {"state": "executed"}}})
        self.assertTrue(ctrl.inflight)
        self.assertTrue(ctrl.can_issue_control)
        ctrl.apply_result({"action": "birth_approve", "arguments": regular.calls[0][1],
                           "reply": {"status": "rejected", "reason": "decision_snapshot_changed"}})
        self.assertFalse(ctrl.inflight)

    def test_human_stop_can_finish_while_stage_b_is_pending_on_the_same_desktop(self):
        started, release = threading.Event(), threading.Event()
        received = []

        class Client:
            def request(self, action_name, /, **arguments):
                received.append(action_name)
                if action_name == "termination_stage_b":
                    started.set()
                    release.wait(5)
                    return {"status": "rejected", "reason": "decision_snapshot_changed"}
                return {"status": "known", "result": {"state": "executed"}}

        ctrl = desktop.LifecycleController(desktop.AccountActions("unused", client_factory=lambda root: Client()))
        self.addCleanup(ctrl.close)
        self.addCleanup(release.set)
        ctrl.set_connected(True)
        self.assertTrue(ctrl.termination_stage_b(MEMBER_A, stage_a_id=OP_1))
        self.assertTrue(started.wait(2))
        stop = dict(control_action="emergency_stop", reason="stop", scope="host",
                    expires_at_ns=time.time_ns() + 60_000_000_000)
        self.assertTrue(ctrl.issue_control(MEMBER_A, **stop))
        self.assertFalse(ctrl.issue_control(MEMBER_A, **stop))
        for expected in ("containment recorded", "decision snapshot changed"):
            deadline = time.monotonic() + 2
            while not ctrl.tick() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertIn(expected, ctrl.lifecycle_notice)
            if not release.is_set():
                self.assertTrue(ctrl.inflight)
                ctrl.set_connected(False)
                self.assertFalse(ctrl.issue_control(MEMBER_A, **stop))
                release.set()
        self.assertFalse(ctrl.inflight)
        self.assertEqual(received, ["termination_stage_b", "lifecycle_control"])


class LifecycleWidgetTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWidgetTests.setUp

    def make_app(self, actions=None):
        class Poller:
            refreshed = 0

            def start(self):
                pass

            def refresh(self):
                self.refreshed += 1

            def take_latest(self):
                return None

            def close(self):
                pass

        actions = actions or RecordingActions()
        poller = Poller()
        app = desktop.ReefDesktop(self.window, poller, lifecycle_actions=actions)
        self.addCleanup(app.close)
        return app, actions, poller

    def test_birth_panel_approval_confirmation_and_ephemeral_reviewer_note_modal(self):
        app, actions, _ = self.make_app()
        reply = _lifecycle_snapshot(
            births_requests=[
                _birth_item(
                    REQ_A, "queued", display_name="Ada", queue_order=1,
                    initial_present=True, reviewer_present=True,
                    extra={"initial_note": INITIAL_SECRET, "reviewer_note": REVIEWER_SECRET},
                ),
                _birth_item(REQ_B, "committed", display_name="Beacon", member_id=MEMBER_A,
                            creator_rights_ended=True, reviewer_present=True),
            ],
            queue=[REQ_A],
        )
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.show_page("Births")

        # Ordinary table & detail views never contain plaintext notes.
        self.assertNotIn(INITIAL_SECRET, app.birth_detail_var.get())
        self.assertNotIn(REVIEWER_SECRET, app.birth_detail_var.get())
        self.assertNotIn(REVIEWER_SECRET, app.system_alerts_var.get())
        self.assertIn("B54", app.system_alerts_var.get())

        # Final approve requires confirmation dialog; declining sends nothing, confirming sends birth_approve.
        app.birth_table.selection_set(REQ_A)
        app.render_selected_birth_detail()
        with mock.patch("tkinter.messagebox.askyesno", return_value=False):
            app.approve_selected_birth()
        self.assertEqual(actions.calls, [])
        with mock.patch("tkinter.messagebox.askyesno", return_value=True):
            app.approve_selected_birth()
        self.assertEqual(actions.calls[-1][0], "birth_approve")
        self.assertEqual(actions.calls[-1][1]["request_id"], REQ_A)
        app.lifecycle.inflight = False

        # On-demand reviewer_note modal shows text while open and wipes immediately on close.
        app.open_selected_reviewer_note()
        self.assertEqual(actions.calls[-1], ("birth_reviewer_note_read", {"request_id": REQ_A}))
        app.lifecycle.apply_result({
            "action": "birth_reviewer_note_read", "arguments": {"request_id": REQ_A},
            "reply": {"status": "known", "result": {
                "request_id": REQ_A, "state": "queued",
                "reviewer_note": REVIEWER_SECRET, "reviewer_note_discarded": False,
            }},
        })
        app.render_reviewer_note_dialog()
        self.assertIn(REVIEWER_SECRET, app.reviewer_note_text_widget.get("1.0", "end-1c"))
        app.close_reviewer_note_dialog()
        self.assertIsNone(app.reviewer_note_window)
        self.assertIsNone(app.lifecycle.reviewer_note_text)
        self.assertNotIn(REVIEWER_SECRET, repr(app.lifecycle.__dict__))

    def test_stage_b_wait_keeps_only_human_containment_available(self):
        release = threading.Event()

        class Client:
            def request(self, action_name, /, **arguments):
                release.wait(4)
                return {"status": "known", "result": {"state": "executed"}}

        app, _, _ = self.make_app(desktop.AccountActions("unused", client_factory=lambda root: Client()))
        self.addCleanup(release.set)
        reply = _lifecycle_snapshot(stage_a_ids=[MEMBER_A])
        reply["result"]["members"][0]["lifecycle"].update(termination_stage="stage_a", stage_a_id=OP_1)
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.member_table.selection_set(MEMBER_A)
        app.show_member_activity()
        with mock.patch("tkinter.messagebox.askyesno", return_value=True):
            app.confirm_termination_stage_b()
        self.assertEqual(str(app.stage_b_button["state"]), "disabled")
        self.assertEqual(str(app.term_withdraw_button["state"]), "disabled")
        self.assertEqual(str(app.apply_control_button["state"]), "normal")
        app.control_reason_var.set("operator stop")
        app.apply_member_control()
        self.assertEqual(str(app.apply_control_button["state"]), "disabled")

    def test_termination_buttons_bind_to_the_stage_a_displayed_before_confirmation(self):
        app, actions, _ = self.make_app()
        reply = _lifecycle_snapshot(stage_a_ids=[MEMBER_A])
        lifecycle = reply["result"]["members"][0]["lifecycle"]

        def show_stage_a(stage_a_id):
            lifecycle.update(termination_stage="stage_a", stage_a_id=stage_a_id)
            app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
            app.member_table.selection_set(MEMBER_A)
            app.show_member_activity()

        show_stage_a(None)
        for button in (app.stage_b_button, app.term_withdraw_button, app.term_clock_stop_button):
            self.assertEqual(str(button["state"]), "disabled")
        self.assertIn("Refresh lifecycle", app.termination_detail_var.get())

        def confirm_with_new_snapshot(title, message, **kwargs):
            self.assertIn(OP_1, message)
            show_stage_a(REQ_A)
            return True

        for submit, action in ((app.confirm_termination_stage_b, "termination_stage_b"),
                               (app.withdraw_termination, "termination_withdraw")):
            show_stage_a(OP_1)
            app.lifecycle.apply_result({
                "action": "lifecycle_status", "arguments": {"member_id": MEMBER_A},
                "reply": {"status": "known", "result": {"termination": {"stage": "stage_a", "stage_a_id": OP_1}}},
            })
            app.render_member_lifecycle()
            with mock.patch("tkinter.messagebox.askyesno", side_effect=confirm_with_new_snapshot):
                submit()
            self.assertEqual(actions.calls[-1][0], action)
            self.assertEqual(actions.calls[-1][1]["stage_a_id"], OP_1)
            self.assertIn(REQ_A, app.termination_detail_var.get())
            app.lifecycle.inflight = False
        app.stop_termination_clock()
        self.assertEqual(actions.calls[-1][0], "termination_clock_stop")
        self.assertEqual(actions.calls[-1][1]["stage_a_id"], REQ_A)

    def test_member_lifecycle_panel_termination_sealed_record_and_b46_b17_guard(self):
        app, actions, _ = self.make_app()
        now = time.time_ns()
        reply = _lifecycle_snapshot(
            members=[
                {
                    "member_id": MEMBER_A, "display_name": "Survivor", "identity_state": "registered",
                    "brain_state": "resting", "habitat_state": "stopped",
                    "lifecycle": {
                        "admissions_closed": False, "active_control_count": 0,
                        "termination_stage": None, "termination_clock_active": False,
                        "b55_suspended": False, "deletions": [],
                        "state_loss": {"disclosure_count": 1, "continued_after_total_state_loss": True,
                                       "continuation_state": "post_total_state_loss",
                                       "latest_detected_at_ns": now},
                    },
                },
                {
                    "member_id": MEMBER_B, "display_name": "SealedOne", "identity_state": "registered",
                    "brain_state": "resting", "habitat_state": "stopped",
                    "lifecycle": {
                        "admissions_closed": True, "active_control_count": 0,
                        "termination_stage": "sealed", "termination_clock_active": False,
                        "b55_suspended": False,
                        "deletions": [{"scope": "sealed_member", "state": "authorized"}],
                        "state_loss": {"disclosure_count": 0, "continued_after_total_state_loss": False,
                                       "continuation_state": "birth_initial", "latest_detected_at_ns": None},
                    },
                },
            ],
            sealed_ids=[MEMBER_B],
            state_loss_ids=[MEMBER_A],
            total_disclosures=1,
        )
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.show_page("Members")

        # Active B46 member shows disclosure badge and allows continuation button.
        app.member_table.selection_set(MEMBER_A)
        app.lifecycle.member_disclosures_by_id[MEMBER_A] = [_disclosure()]
        app.show_member_activity()
        self.assertIn("B46", app.member_table.set(MEMBER_A, "lifecycle"))
        self.assertIn("same identity continues", app.state_loss_summary_var.get().lower())
        self.assertEqual(str(app.continue_state_loss_button["state"]), "normal")

        with mock.patch("tkinter.messagebox.askyesno", return_value=True):
            app.continue_selected_state_loss()
        self.assertEqual(actions.calls[-1][0], "state_loss_continue")
        self.assertEqual(actions.calls[-1][1]["member_id"], MEMBER_A)
        app.lifecycle.inflight = False

        # Sealed member shows explicit verification record split and hides/disables B46 continuation (B17).
        app.member_table.selection_set(MEMBER_B)
        app.show_member_activity()
        self.assertIn("Sealed", app.member_table.set(MEMBER_B, "lifecycle"))
        self.assertIn("Termination decided: Yes", app.verification_record_var.get())
        self.assertIn("Execution confirmed stopped: No", app.verification_record_var.get())
        self.assertEqual(str(app.continue_state_loss_button["state"]), "disabled")
        self.assertEqual(str(app.deletion_authorize_button["state"]), "normal")
        self.assertEqual(str(app.deletion_schedule_button["state"]), "normal")


if __name__ == "__main__":
    unittest.main()
