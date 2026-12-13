"""The desktop can allocate and edit hardware without any model connection."""

import unittest
from unittest.mock import patch

from tools import reef_desktop, reef_habitat_console as console
from tests.tools import test_reef_desktop_lifecycle as fixtures


INITIAL = {"habitat_state": "unavailable", "defaults": {"vcpus": 1, "memory_mb": 1024, "disk_mb": 20480}}
READY = {"habitat_state": "ready", "vcpus": 1, "memory_mb": 1024,
         "disk_bytes": 20480 * 1048576, "data_disk_bytes": [32 * 1048576]}


class HardwareViewTests(unittest.TestCase):
    def test_only_birth_can_set_boot_size_and_disk_growth_is_explicit(self):
        birth = console.hardware_view(INITIAL)
        self.assertEqual(console.hardware_changes(birth, dict(vcpus="1", memory_mb="1024", disk_mb="20480")),
                         INITIAL["defaults"])
        with self.assertRaises(ValueError):
            console.hardware_changes(birth, dict(vcpus="2", memory_mb="256", disk_mb="32"))
        view = console.hardware_view({**READY, "disk_path": "/private", "pid": 987})
        self.assertNotIn("private", str(view))
        self.assertEqual(view["data_mb"], [32])
        draft = dict(vcpus="3", memory_mb="1024", append_disk_mb="")
        self.assertEqual(console.hardware_changes(view, draft), {"vcpus": 3})
        self.assertEqual(console.hardware_changes(view, dict(draft, append_disk_mb="128")),
                         {"vcpus": 3, "append_disk_mb": 128})
        with self.assertRaises(ValueError):
            console.hardware_changes(view, dict(draft, disk_mb="32"))
        for state in ("running", "unknown"):
            with self.assertRaises(ValueError):
                console.hardware_changes(console.hardware_view(dict(READY, habitat_state=state)), draft)

    def test_host_status_only_exposes_monitor_state_reason_and_count(self):
        status = reef_desktop.host_pressure_label({
            "state": "awaiting_release", "reason": "release_unconfirmed", "pending_stops": 2,
            "member_id": "private", "control_id": "private"})
        self.assertIn("awaiting release", status)
        self.assertIn("release unconfirmed", status)
        self.assertIn("Pending stops: 2", status)
        self.assertNotIn("private", status)


class HardwareWidgetTests(unittest.TestCase):
    setUp = fixtures.LifecycleWidgetTests.setUp
    make_app = fixtures.LifecycleWidgetTests.make_app

    def test_birth_and_member_views_share_one_console_and_lookup_a_lost_reply(self):
        app, _, poller = self.make_app()
        poller.root = "unused"
        member = fixtures.MEMBER_A
        reply = fixtures._lifecycle_snapshot(births_requests=[
            fixtures._birth_item(fixtures.REQ_A, "committed", member_id=member)])
        app.apply_update({"connected": True, "snapshot": reef_desktop.snapshot_view(reply)})
        app.show_page("Births")
        actions = fixtures.RecordingActions()
        with patch.object(reef_desktop, "AccountActions", return_value=actions):
            app.birth_buttons["hardware"].invoke()
            app.show_page("Members")
            app.hardware_button.invoke()
        self.assertEqual(actions.calls, [("habitat", {"member_id": member})])
        editor = app.hardware_consoles[member]

        def deliver(status, result):
            action, arguments = actions.calls[-1]
            editor.window.after_cancel(editor.timer)
            actions.take_result = lambda: {"action": action, "arguments": arguments,
                                            "reply": {"status": status, "result": result}}
            editor._result()

        deliver("known", INITIAL)
        self.assertEqual(editor.inputs["disk"].get(), "20480")
        self.assertEqual(str(editor.advise["state"]), "disabled")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            editor.save.invoke()
        action, args = actions.calls[-1]
        self.assertEqual(action, "allocate")
        operation = args["operation_id"]
        self.assertEqual(args["disk_mb"], 20480)
        deliver("unknown", None)
        self.assertEqual(str(editor.save["state"]), "disabled")
        editor.refresh.invoke()
        self.assertEqual(actions.calls[-1], ("lookup", {"operation_id": operation}))
        deliver("known", {"operation_id": operation, "member_id": member, "state": "settled",
                          "outcome": {"operation_state": "completed"}})
        self.assertEqual(actions.calls[-1][0], "habitat")
        deliver("known", dict(READY, decision_model_configured=True))
        self.assertEqual(editor.inputs["disk"].get(), "")
        editor.advise.invoke()
        self.assertEqual(actions.calls[-1][0], "habitat_suggest")
        deliver("known", {"action": "configure", "settings": {"append_disk_mb": 64}})
        self.assertEqual(editor.inputs["disk"].get(), "64")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            editor.save.invoke()
        action, args = actions.calls[-1]
        self.assertEqual(action, "habitat_configure")
        self.assertEqual(args["append_disk_mb"], 64)
        self.assertNotIn("disk_mb", args)
        self.assertNotEqual(args["operation_id"], operation)
