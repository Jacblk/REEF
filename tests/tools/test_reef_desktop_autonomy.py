"""Autonomous activity status through the public snapshot and desktop seams."""

import unittest

from tools import reef_desktop as desktop
from tests.tools import test_reef_desktop as desktop_tests
from tests.tools import test_reef_desktop_accounts as account_tests
from tests.tools import test_reef_desktop_resources as resource_tests


NEXT_AT = 1_800_000_000_000_000_000
OPPORTUNITY = "e" * 32


def autonomous(state="blocked", **changes):
    return {"state": state, "next_at_ns": NEXT_AT, "reason": "account_busy",
            "operation_id": OPPORTUNITY, "updated_at_ns": NEXT_AT - 1_000_000_000, **changes}


class AutonomyProjectionTests(unittest.TestCase):
    def test_member_rest_and_offline_guest_are_separate_from_restart_decisions(self):
        reply = desktop_tests.response()
        member = reply["result"]["members"][0]
        member["autonomy"] = autonomous("resting", rest_reason="member_rest", habitat_reason="habitat_stopped",
            startup_wake={"state": "completed", "private": "hidden text"})
        member["restart_recovery"] = {"state": "abstained", "reason": "decision_model_not_configured",
                                      "raw": "hidden text"}
        row = desktop.snapshot_view(reply)["members"][0]
        self.assertEqual(row["autonomy"]["rest_reason"], "member_rest")
        self.assertEqual(row["autonomy"]["habitat_reason"], "habitat_stopped")
        self.assertEqual(row["autonomy"]["startup_wake"]["state"], "completed")
        self.assertEqual(row["restart_recovery"]["reason"], "decision_model_not_configured")
        self.assertNotIn("hidden text", repr(row))

    def test_model_pause_is_distinct_from_an_identity_change(self):
        reply = desktop_tests.response()
        member = reply["result"]["members"][0]
        member.update(model_hold_reason="no_allowance", identity_state="registered")
        view = desktop.snapshot_view(reply)["members"][0]
        self.assertEqual(view["model_hold_reason"], "no_allowance")
        self.assertEqual(view["identity_state"], "registered")
        member["model_hold_reason"] = "raw provider diagnostic"
        self.assertNotIn("model_hold_reason", desktop.snapshot_view(reply)["members"][0])

    def test_snapshot_preserves_autonomous_status_without_private_planning_text(self):
        reply = desktop_tests.response()
        reply["result"]["members"][0]["autonomy"] = autonomous(private_prompt="private planning text")
        view = desktop.snapshot_view(reply)
        self.assertEqual(view["members"][0]["autonomy"], autonomous())
        self.assertNotIn("private planning text", repr(view))

    def test_missing_or_malformed_status_is_unavailable_without_losing_member(self):
        reply = desktop_tests.response()
        for value in (None, "unsupported", {"state": "new_state", "reason": "secret\nprovider details",
                    "next_at_ns": True, "updated_at_ns": 2**63, "operation_id": "not-an-operation"}):
            with self.subTest(value=value):
                reply["result"]["members"][0]["autonomy"] = value
                member = desktop.snapshot_view(reply)["members"][0]
                self.assertEqual(member["member_id"], "member-one")
                self.assertEqual(member["autonomy"], {"state": "unavailable", "reason": "", "operation_id": None,
                                                      "next_at_ns": None, "updated_at_ns": None})
        for invalid in (-1, False, 1.5, "1800000000000000000"):
            reply["result"]["members"][0]["autonomy"] = autonomous(next_at_ns=invalid, updated_at_ns=invalid)
            value = desktop.snapshot_view(reply)["members"][0]["autonomy"]
            self.assertIsNone(value["next_at_ns"])
            self.assertIsNone(value["updated_at_ns"])

    def test_poller_reads_autonomy_from_snapshot_without_dispatching_opportunities(self):
        calls = []

        class Client:
            def request(self, action, **arguments):
                calls.append((action, arguments))
                if action == "snapshot":
                    reply = desktop_tests.response()
                    reply["result"]["members"][0]["autonomy"] = autonomous("eligible")
                    reply["result"]["resources"] = {"revision": 4}
                    return reply
                if action == "resources":
                    return {"status": "known", "result": resource_tests.resources()}
                raise AssertionError("Status reads must not dispatch work")

        poller = desktop.SnapshotPoller("unused", client_factory=lambda root: Client(), interval_seconds=60)
        self.addCleanup(poller.close)
        poller.start()
        update = poller.updates.get(timeout=2)
        poller.close()
        poller.thread.join(timeout=2)
        self.assertTrue(update["connected"])
        self.assertEqual(update["snapshot"]["members"][0]["autonomy"]["state"], "eligible")
        self.assertEqual(calls, [("snapshot", {}), ("resources", {})])


class AutonomyWidgetTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWidgetTests.setUp
    make_app = account_tests.AccountWidgetTests.make_app

    def test_member_status_details_and_resource_counts_are_observations_only(self):
        app, actions, reply = self.make_app()
        reply["result"]["resources"] = resource_tests.resources()
        for state, caption in (("resting", "Resting"), ("eligible", "Eligible"), ("blocked", "Blocked"),
                               ("running", "Running"), ("recovery_needed", "Recovery needed")):
            with self.subTest(state=state):
                reply["result"]["members"][0]["autonomy"] = autonomous(state)
                app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
                self.assertEqual(app.member_table.set("member-one", "autonomy"), caption)
                self.assertIn(caption, app.autonomy_notice.get())
                self.assertIn("account busy", app.autonomy_notice.get())
                self.assertIn("Next self-chosen time:", app.autonomy_notice.get())
                self.assertNotIn("Not scheduled", app.autonomy_notice.get())
                self.assertIn(caption + ": 1", app.resource_summary.get())
        self.assertIn("recovery", app.autonomy_notice.get().lower())
        self.assertEqual(actions.calls, [])

    def test_legacy_and_disconnected_states_do_not_claim_a_schedule_or_live_counts(self):
        app, actions, reply = self.make_app()
        self.assertIn("Unavailable", app.autonomy_notice.get())
        self.assertNotIn("Not scheduled", app.autonomy_notice.get())
        reply["result"]["members"][0]["autonomy"] = autonomous("resting", next_at_ns=None, reason=None)
        reply["result"]["snapshot_truncated"] = {"members": {"returned": 1, "available_in_window": 5}}
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertIn("Not scheduled", app.autonomy_notice.get())
        self.assertIn("truncated", app.resource_summary.get())
        app.apply_update({"connected": False, "snapshot": None})
        self.assertEqual(app.member_table.set("member-one", "autonomy"), "Unavailable")
        self.assertIn("disconnected", app.autonomy_notice.get().lower())
        self.assertNotIn("Resting: 1", app.resource_summary.get())
        self.assertEqual(str(app.stop_button["state"]), "disabled")
        self.assertEqual(actions.calls, [])

    def test_stop_uses_resource_activity_not_opportunity_and_lost_ack_keeps_original_id(self):
        app, actions, reply = self.make_app()
        reply["result"]["members"][0]["autonomy"] = autonomous("running")
        reply["result"]["resources"] = resource_tests.resources()
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.stop_activity()
        action, arguments = actions.calls[-1]
        self.assertEqual(action, "activity_stop")
        self.assertEqual(arguments["target_operation_id"], "c" * 32)
        self.assertNotEqual(arguments["target_operation_id"], OPPORTUNITY)
        app.apply_account_result({"action": action, "arguments": arguments, "reply": {"status": "unknown"}})
        reply["result"]["members"][0]["autonomy"] = autonomous("recovery_needed", operation_id="f" * 32)
        reply["result"]["resources"]["activities"][0]["operation_id"] = "d" * 32
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.stop_activity()
        self.assertEqual(len(actions.calls), 1)
        self.assertEqual(app.pending_lookup, arguments["operation_id"])
        self.assertEqual(app.pending_stop["target_operation_id"], "c" * 32)
        self.assertIn("Recovery needed", app.autonomy_notice.get())

    def test_running_opportunity_without_confirmed_resource_activity_cannot_be_stopped(self):
        app, actions, reply = self.make_app()
        reply["result"]["members"][0]["autonomy"] = autonomous("running")
        reply["result"]["resources"] = resource_tests.resources()
        reply["result"]["resources"]["activities"] = []
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertEqual(str(app.stop_button["state"]), "disabled")
        app.stop_activity()
        self.assertEqual(actions.calls, [])


if __name__ == "__main__":
    unittest.main()
