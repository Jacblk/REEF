"""Resource projections and original-turn stopping through desktop controls."""

import unittest

from tools import reef_desktop as desktop
from tests.tools import test_reef_desktop as desktop_tests
from tests.tools import test_reef_desktop_accounts as account_tests


def resources():
    return {"revision": 4, "supply": {"worker_slots": 3, "reserve_slots": 1,
                "source": "authorized_profile", "observed_at_ns": 100},
        "occupancy": {"workers": 1, "account_owners": 1, "unresolved": 0},
        "limits": {"turn_elapsed_seconds": None, "model_request_count": None},
        "hardware_reservation": "not_enforced_by_ledger",
        "activities": [{"member_id": "member-one", "operation_id": "c" * 32,
            "account_ref": "openai:known", "binding_version": 1, "turn_id": "c" * 32,
            "state": "active", "worker": True, "stop_state": "none", "reason": None,
            "created_at_ns": 100, "updated_at_ns": 200, "private_prompt": "private-goal"}],
        "observations": [{"account_ref": "openai:known", "source": "provider_response",
            "observed_at_ns": 100, "authorization": "unknown", "availability": "unknown",
            "included_only": "unverified", "credential": "secret"}]}


class ResourceProjectionTests(unittest.TestCase):
    def test_renewal_instructions_follow_the_selected_account_and_admission_result(self):
        reply = desktop_tests.response()
        row = {"provider": "Grok", "renewal_owner": "host_operator", "method": "private_feed",
               "version": 1, "comment": "secret"}
        account = {"provider": "Grok", "account_id": "a" * 32, "state": "verified", "account_ref": "grok:one"}
        reply["result"].update(resources=resources(), accounts=[account])
        reply["result"]["service"].update(subscription_routes=[row])
        reply["result"]["resources"]["observations"][0].update(route_id="a" * 32, account_ref="grok:one",
            availability="available", admission_reason="provider_observation_expired", renewal_due=True)
        view = desktop.snapshot_view(reply)
        self.assertIn("operator", view["accounts"][0]["renewal"])
        self.assertNotIn("secret", repr(view))
        self.assertEqual(view["resources"]["observations"][0]["admission_reason"], "provider_observation_expired")
        for updates in ({"version": 2}, {"method": "codex_cli"}, {"provider": "Kimi-Code"},
                        {"renewal_owner": "other"}):
            reply["result"]["service"]["subscription_routes"] = [{**row, **updates}]
            self.assertFalse(desktop.snapshot_view(reply)["accounts"][0]["renewal"])

    def test_capacity_only_projects_recognized_limits(self):
        view = desktop.resource_view({**resources(), "capacity": {"usable_slots": 1, "available_slots": 0,
            "limiting_reasons": ["host_memory_capacity", "private detail"]}})
        self.assertEqual(view["capacity"], {"usable_slots": 1, "available_slots": 0,
                                           "limits": ["available memory"]})

    def test_new_activity_operations_use_the_current_ledger_prefix(self):
        reply = desktop_tests.response()
        reply["result"]["resources"] = {**resources(), "operation_prefix": "012345abcdef"}
        snapshot = desktop.snapshot_view(reply)
        first = desktop.new_activity_operation_id(snapshot)
        second = desktop.new_activity_operation_id(snapshot)
        self.assertRegex(first, r"^012345abcdef[0-9a-f]{20}$")
        self.assertRegex(second, r"^012345abcdef[0-9a-f]{20}$")
        self.assertNotEqual(first, second)

    def test_legacy_resource_snapshots_still_use_uuid4_operations(self):
        reply = desktop_tests.response()
        for fields in ({}, {"operation_prefix": ""}):
            with self.subTest(fields=fields):
                reply["result"]["resources"] = {**resources(), **fields}
                operation = desktop.new_activity_operation_id(desktop.snapshot_view(reply))
                self.assertRegex(operation, r"^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$")

    def test_invalid_prefix_does_not_authorize_a_stop_or_expose_private_data(self):
        for prefix in ("ABCDEF012345", "abcd", "a" * 13, "private diagnostic", None, 1):
            with self.subTest(prefix=prefix):
                self.assertIsNone(desktop.resource_view({**resources(), "operation_prefix": prefix}))

    def test_poller_only_reads_resource_evidence_and_keeps_core_connected_on_missing_details(self):
        calls = []

        class Client:
            def request(self, action, **arguments):
                calls.append(action)
                if action == "snapshot":
                    reply = desktop_tests.response()
                    reply["result"]["resources"] = {"revision": 4}
                    return reply
                raise ConnectionError("private resource diagnostic")

        poller = desktop.SnapshotPoller("unused", client_factory=lambda root: Client(), interval_seconds=60)
        self.addCleanup(poller.close)
        poller.start()
        update = poller.updates.get(timeout=2)
        poller.close()
        poller.thread.join(timeout=2)
        self.assertEqual(calls, ["snapshot", "resources"])
        self.assertTrue(update["connected"])
        self.assertIsNone(update["snapshot"]["resources"])
        self.assertNotIn("private", repr(update))

    def test_unknown_usage_stays_visible_without_a_quota_configuration_or_private_data(self):
        view = desktop.resource_view(resources())
        self.assertNotIn("experiment", view["observations"][0])
        self.assertNotIn("experiment_configuration", view)
        self.assertEqual(view["observations"][0]["availability"], "unknown")
        self.assertNotIn("private-goal", repr(view))
        self.assertNotIn("secret", repr(view))
        self.assertEqual(desktop.elapsed_label(100, 701_000_000_100), "11m 41s elapsed")

    def test_resource_read_failure_does_not_erase_connected_member_state(self):
        reply = desktop_tests.response()
        reply["result"]["resources"] = None
        view = desktop.snapshot_view(reply)
        self.assertEqual(view["members"][0]["member_id"], "member-one")
        self.assertIsNone(view["resources"])


class ResourceWidgetTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWidgetTests.setUp
    make_app = account_tests.AccountWidgetTests.make_app

    def test_local_capacity_panel_explains_machine_headroom_and_occupied_permits(self):
        app, actions, reply = self.make_app()
        reply["result"]["resources"] = {**resources(), "capacity": {"usable_slots": 1, "available_slots": 0,
            "limiting_reasons": ["host_memory_capacity", "local_capacity_busy", "private detail"]}}
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertIn("Available workers: 0 of 1", app.resource_summary.get())
        self.assertIn("available memory", app.resource_summary.get())
        self.assertNotIn("private detail", app.resource_summary.get())
        self.assertEqual(actions.calls, [])

    def test_urgent_stop_and_account_readback_keep_independent_original_ids(self):
        app, actions, reply = self.make_app()
        reply["result"]["resources"] = resources()
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.member_table.selection_set("member-one")
        app.show_member_activity()
        app.apply_account_result({"action": "account_refresh", "arguments": {"operation_id": "e" * 32},
                                  "reply": {"status": "unknown", "result": None}})
        app.stop_activity()
        self.assertIsNotNone(app.pending_stop)
        args = app.pending_stop
        app.apply_account_result({"action": "activity_stop", "arguments": args,
                                  "reply": {"status": "unknown", "result": None}})
        self.assertEqual(app.pending_lookup, args["operation_id"])
        for _ in range(3):
            app.window.after_cancel(app.after_id)
            app.next_login_poll = 0
            app.schedule_update()
        self.assertEqual([data["operation_id"] for action, data in actions.calls if action == "lookup"],
                         [args["operation_id"], "e" * 32, args["operation_id"]])
        app.apply_account_result({"action": "lookup", "arguments": args,
            "reply": {"status": "known", "result": {"state": "settled", "outcome": {
                "status": "known", "result": {"stop_state": "stopping"}}}}})
        self.assertIsNone(app.pending_stop)
        self.assertEqual(app.pending_lookup, "e" * 32)

    def test_stop_keeps_displayed_original_turn_when_later_snapshot_changes(self):
        app, actions, reply = self.make_app()
        reply["result"]["resources"] = {**resources(), "operation_prefix": "012345abcdef"}
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.member_table.selection_set("member-one")
        app.show_member_activity()
        app.stop_activity()
        action, arguments = actions.calls[-1]
        self.assertEqual(action, "activity_stop")
        self.assertRegex(arguments["operation_id"], r"^012345abcdef[0-9a-f]{20}$")
        self.assertEqual(arguments["target_operation_id"], "c" * 32)
        self.assertEqual(arguments["member_id"], "member-one")
        app.apply_account_result({"action": action, "arguments": arguments,
            "reply": {"status": "unknown", "result": None}})
        reply["result"]["resources"]["activities"][0]["operation_id"] = "d" * 32
        reply["result"]["resources"]["operation_prefix"] = "fedcba543210"
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.stop_activity()
        self.assertEqual(len(actions.calls), 1)
        self.assertEqual(app.pending_lookup, arguments["operation_id"])
        self.assertIn("original", app.activity_notice.get().lower())
        app.apply_account_result({"action": "lookup", "arguments": {"operation_id": arguments["operation_id"]},
            "reply": {"status": "known", "result": {"state": "settled", "outcome": {
                "status": "known", "result": {"stop_state": "stopping"}}}}})
        self.assertIn("Stopping", app.activity_notice.get())
        self.assertIsNone(app.pending_lookup)
        app.show_member_activity()
        app.stop_activity()
        self.assertEqual(len(actions.calls), 2)
        self.assertRegex(actions.calls[-1][1]["operation_id"], r"^fedcba543210[0-9a-f]{20}$")
        self.assertEqual(actions.calls[-1][1]["target_operation_id"], "d" * 32)

    def test_resource_panel_shows_unknown_allowance_without_a_configured_quota(self):
        app, actions, reply = self.make_app()
        reply["result"]["resources"] = resources()
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        summary = app.resource_summary.get()
        self.assertNotIn("15%", summary)
        self.assertNotIn("experiment", summary.lower())
        self.assertNotIn("Included-only", summary)
        self.assertIn("Authorization: unknown", summary)
        self.assertIn("Unknown", summary)
        self.assertNotIn("0/1", app.resource_summary.get())
        self.assertEqual(actions.calls, [])
        app.apply_update({"connected": False, "snapshot": None})
        self.assertEqual(str(app.stop_button["state"]), "disabled")


if __name__ == "__main__":
    unittest.main()
