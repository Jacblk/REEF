"""Private chat desktop behavior at the service transport and controller seams."""

import unittest
import time
from pathlib import Path

from tools import reef_desktop as desktop
from tests.tools import test_reef_desktop as desktop_tests


CONVERSATION = "a" * 32
MEMBER = "b" * 32
HUMAN = "c" * 32


def history(*, now=10, body="Hello", expires=20):
    return {"status": "known", "result": {
        "conversation_id": CONVERSATION, "human_id": HUMAN,
        "messages": [{"message_id": "d" * 32, "author_id": HUMAN, "body": body,
                      "accepted_ns": 1, "expires_ns": expires,
                      "wake": {"state": "refused", "reason": "member_busy"}}],
        "next_cursor": 0,
        "usage": {"used_bytes": 512, "limit_bytes": 1073741824, "max_age_seconds": 604800}}}


class ConversationProjectionTests(unittest.TestCase):
    def test_history_projects_authorized_body_and_expires_without_extending_retention(self):
        reply = history()
        reply["result"]["credential"] = "secret"
        reply["result"]["messages"][0]["private_memory"] = "not chat"
        view = desktop.conversation_history_view(reply, CONVERSATION, now_ns=10)
        self.assertEqual(view["messages"][0]["body"], "Hello")
        self.assertNotIn("secret", repr(view))
        self.assertNotIn("not chat", repr(view))
        self.assertEqual(desktop.conversation_history_view(reply, CONVERSATION, now_ns=20)["messages"], [])


class Actions:
    def __init__(self):
        self.calls = []

    def submit(self, action, **arguments):
        self.calls.append((action, arguments))
        return True

    def take_result(self):
        return None

    def close(self):
        pass


class ConversationControllerTests(unittest.TestCase):
    def test_shared_member_chat_disables_send_and_clears_on_withdrawal(self):
        controller = desktop.ConversationController(Actions())
        controller.set_connected(True)
        entry = {"conversation_id": CONVERSATION, "kind": "private", "read_only": True,
                 "participant_ids": [MEMBER, "d" * 32]}
        controller.apply_result({"action": "conversations", "arguments": {"cursor": ""},
            "reply": {"status": "known", "result": {"conversations": [entry]}}})
        self.assertEqual(controller.selected, CONVERSATION)
        self.assertFalse(controller.send("I cannot write here"))
        controller.apply_result({"action": "conversation_history", "arguments": {"conversation_id": CONVERSATION},
            "reply": {"status": "rejected", "reason": "conversation_access_unavailable"}})
        self.assertIsNone(controller.selected)
        self.assertEqual(controller.conversations, [])

    def test_lost_send_ack_uses_original_lookup_and_separates_saved_from_wake_failure(self):
        actions = Actions()
        controller = desktop.ConversationController(actions)
        controller.set_connected(True)
        controller.select(CONVERSATION)
        self.assertTrue(controller.send("Hello"))
        action, arguments = actions.calls[-1]
        operation = arguments["operation_id"]
        self.assertEqual(action, "conversation_send")
        controller.apply_result({"action": action, "arguments": arguments,
                                 "reply": {"status": "unknown", "result": None}})
        self.assertFalse(controller.send("Hello again"))
        controller.tick(now=10)
        self.assertEqual(actions.calls[-1], ("conversation_lookup", {"operation_id": operation}))
        controller.apply_result({"action": "conversation_lookup", "arguments": {"operation_id": operation},
            "reply": {"status": "known", "result": {"conversation_id": CONVERSATION,
                "message_id": "d" * 32, "saved": True, "retention": {},
                "wake": {"state": "refused", "reason": "member_busy", "operation_id": "e" * 32}}}})
        self.assertIsNone(controller.pending)
        self.assertTrue(controller.clear_draft)
        self.assertIn("saved", controller.notice)
        self.assertIn("member busy", controller.notice)
        self.assertEqual([name for name, _ in actions.calls].count("conversation_send"), 1)

    def test_interrupted_draft_does_not_poll_for_an_unsent_publication(self):
        actions = Actions()
        controller = desktop.ConversationController(actions)
        controller.set_connected(True)
        controller.select(CONVERSATION)
        self.assertTrue(controller.send("long" * 20000))
        action, arguments = actions.calls[-1]
        controller.apply_result({"action": action, "arguments": arguments, "reply": {
            "status": "unknown", "reason": "message_part_unconfirmed",
            "result": {"operation_id": arguments["operation_id"], "staging_operation_id": "d" * 32,
                       "publication_requested": False}}})
        self.assertIsNone(controller.pending)
        self.assertFalse(controller.clear_draft)
        self.assertIn("draft", controller.notice.lower())
        controller.tick(now=10)
        self.assertNotIn("conversation_lookup", [call[0] for call in actions.calls])
        self.assertEqual([call[0] for call in actions.calls].count("conversation_send"), 1)

    def test_disconnected_chat_resolves_confirmed_refusal_and_keeps_uncertain_send(self):
        for refusal in (True, False):
            actions = Actions()
            controller = desktop.ConversationController(actions)
            controller.set_connected(True)
            controller.select(CONVERSATION)
            self.assertTrue(controller.send("Hello"))
            action, arguments = actions.calls[-1]
            controller.set_connected(False)
            controller.apply_result({"action": action, "arguments": arguments, "reply":
                                     {"status": "rejected" if refusal else "unknown"}})
            controller.set_connected(True)
            controller.tick()
            if refusal:
                self.assertIsNone(controller.pending)
                self.assertEqual(actions.calls[-1][0], "conversations")
            else:
                self.assertEqual(actions.calls[-1], ("conversation_lookup", {"operation_id": arguments["operation_id"]}))

    def test_switched_chat_discards_late_history_and_disconnect_clears_body(self):
        controller = desktop.ConversationController(Actions())
        controller.set_connected(True)
        controller.select(CONVERSATION)
        now = time.time_ns()
        reply = history(expires=now + 1000000000)
        reply["result"]["messages"][0]["accepted_ns"] = now
        event = {"action": "conversation_history", "arguments": {"conversation_id": CONVERSATION, "before": 0},
                 "reply": reply}
        controller.apply_result(event)
        self.assertEqual(controller.messages[0]["body"], "Hello")
        controller.select("f" * 32)
        controller.apply_result(event)
        self.assertEqual(controller.messages, [])
        controller.select(CONVERSATION)
        controller.apply_result(event)
        controller.set_connected(False)
        self.assertEqual(controller.messages, [])
        controller.apply_result(event)
        self.assertEqual(controller.messages, [])

    def test_empty_or_invalid_text_is_local_but_long_unicode_uses_one_send(self):
        actions = Actions()
        controller = desktop.ConversationController(actions)
        controller.set_connected(True)
        controller.select(CONVERSATION)
        for body in (" ", "a\x00b", "\ud800"):
            with self.subTest(size=len(body)):
                self.assertFalse(controller.send(body))
        self.assertEqual(actions.calls, [])
        self.assertTrue(controller.send("\U0001f642" * 20000))
        self.assertEqual(len(actions.calls), 1)

    def test_expiry_and_close_do_not_send_another_wake(self):
        actions = Actions()
        controller = desktop.ConversationController(actions)
        controller.set_connected(True)
        controller.select(CONVERSATION)
        controller.messages = desktop.conversation_history_view(history(), CONVERSATION, now_ns=10)["messages"]
        controller.tick(now=1, now_ns=20)
        self.assertEqual(controller.messages, [])
        controller.close()
        controller.tick(now=100, now_ns=100)
        self.assertFalse(controller.send("Late message"))
        self.assertEqual([name for name, _ in actions.calls], ["conversations"])

    def test_original_lookup_does_not_turn_into_a_rapid_retry_loop(self):
        actions = Actions()
        controller = desktop.ConversationController(actions)
        controller.set_connected(True)
        controller.select(CONVERSATION)
        controller.send("Hello")
        action, arguments = actions.calls[-1]
        controller.apply_result({"action": action, "arguments": arguments, "reply": {"status": "unknown"}})
        controller.tick(now=10)
        action, arguments = actions.calls[-1]
        controller.apply_result({"action": action, "arguments": arguments, "reply": {"status": "unknown"}})
        controller.tick(now=10.1)
        self.assertEqual(len(actions.calls), 2)
        controller.tick(now=12)
        self.assertEqual(actions.calls[-1][0], "conversation_lookup")
        self.assertEqual(len(actions.calls), 3)

    def test_expired_receipt_finishes_original_lookup_without_replacement_send(self):
        actions = Actions()
        controller = desktop.ConversationController(actions)
        controller.set_connected(True)
        controller.select(CONVERSATION)
        controller.send("Original message")
        _, arguments = actions.calls[-1]
        controller.apply_result({"action": "conversation_lookup", "arguments": arguments,
            "reply": {"status": "known", "result": {"conversation_id": CONVERSATION,
                "message_id": "d" * 32, "expired": True, "wake": {"state": "ended"}}}})
        self.assertIsNone(controller.pending)
        self.assertTrue(controller.clear_draft)
        self.assertIn("expired", controller.notice)
        self.assertIn("has ended", controller.notice)
        self.assertEqual(len(actions.calls), 1)

    def test_current_wake_states_are_not_presented_as_absent_wakes(self):
        for state in ("running", "held", "ended"):
            with self.subTest(state=state):
                actions = Actions()
                controller = desktop.ConversationController(actions)
                controller.set_connected(True)
                controller.select(CONVERSATION)
                controller.send("Hello")
                action, arguments = actions.calls[-1]
                controller.apply_result({"action": action, "arguments": arguments,
                    "reply": {"status": "known", "result": {"conversation_id": CONVERSATION,
                        "message_id": "d" * 32, "saved": True, "wake": {"state": state}}}})
                self.assertIsNone(controller.pending)
                self.assertNotIn("No member wake", controller.notice)


class ConversationActionTests(unittest.TestCase):
    def test_lost_send_ack_keeps_original_id_without_echoing_body(self):
        class Client:
            def request(self, action, **arguments):
                raise ConnectionError("private transport detail")

        actions = desktop.AccountActions(Path("unused"), client_factory=lambda root: Client())
        self.addCleanup(actions.close)
        self.assertTrue(actions.submit("conversation_send", conversation_id=CONVERSATION,
                                       body="private message body", operation_id="e" * 32))
        event = actions.results.get(timeout=2)
        self.assertEqual(event["reply"]["status"], "unknown")
        self.assertEqual(event["arguments"]["operation_id"], "e" * 32)
        self.assertNotIn("private message body", repr(event))
        self.assertNotIn("private transport detail", repr(event))


class ConversationWidgetTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWidgetTests.setUp

    def make_app(self):
        class Poller:
            def start(self):
                pass

            def refresh(self):
                pass

            def take_latest(self):
                return None

            def close(self):
                pass

        actions = Actions()
        app = desktop.ReefDesktop(self.window, Poller(), chat_actions=actions)
        self.addCleanup(app.close)
        reply = desktop_tests.response()
        reply["result"]["conversations_available"] = True
        reply["result"]["members"][0]["member_id"] = MEMBER
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.chat.apply_result({"action": "conversations", "arguments": {"cursor": ""},
            "reply": {"status": "known", "result": {"conversations": [
                {"conversation_id": CONVERSATION, "member_id": MEMBER, "name": "Aster"}], "next_cursor": ""}}})
        app.render_chat()
        return app, actions

    def test_chat_fault_clears_private_views_and_controls_until_recovery(self):
        app, actions = self.make_app()
        app.chat_composer.insert("1.0", "private draft")
        app.chat.messages = history(expires=time.time_ns() + 10**9)["result"]["messages"]
        reply = desktop_tests.response()
        data = reply["result"]
        data["members"][0]["member_id"] = MEMBER
        data["conversations_store"] = {"reason": "conversations_database_malformed", "preserved": True,
                                        "detail": "private detail", "store": "/private/path"}
        view = desktop.snapshot_view(reply)
        self.assertNotIn("private", str(view))
        app.apply_update({"connected": True, "snapshot": view})
        self.assertTrue(app.connected)
        self.assertTrue(app.lifecycle.connected)
        self.assertFalse(app.chat.connected)
        self.assertIn("Chat unavailable", app.system_alerts_var.get())
        self.assertIn("preserved", app.conversation_message.get())
        self.assertFalse(app.chat_table.get_children())
        self.assertEqual(app.chat_composer.get("1.0", "end-1c"), "")
        self.assertNotIn("Hello", app.chat_transcript.get("1.0", "end-1c"))
        for button in (app.chat_open_button, app.member_chat_button, app.chat_create_button,
                       app.chat_invitations_button, app.chat_send_button, app.chat_latest_button):
            self.assertEqual(str(button["state"]), "disabled")
        app.open_selected_member_chat()
        app.chat.tick()
        self.assertFalse(actions.calls)
        data["conversations_available"] = True
        del data["conversations_store"]
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertTrue(app.chat.connected)
        self.assertNotIn("Chat unavailable", app.system_alerts_var.get())
        self.assertNotIn("preserved", app.conversation_message.get())
        self.assertEqual(str(app.chat_open_button["state"]), "normal")
        self.assertEqual(str(app.chat_send_button["state"]), "disabled")

    def test_expired_selection_blocks_keyboard_send_and_refresh_restores_healthy_actions(self):
        app, actions = self.make_app()
        reply = desktop_tests.response()
        data = reply["result"]
        data.update(conversations_available=True, expiring_members=1)
        row = data["members"][0]
        row.update(member_id=MEMBER, availability="expiring", retention_until_ns=time.time_ns() + 10**12)
        data["members"].append(dict(row, member_id="e" * 32, availability="available", retention_until_ns=None))
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertIn("expiring", app.system_alerts_var.get().lower())
        self.assertIn("renewal", app.lifecycle_status_detail.get())
        self.assertEqual(str(app.member_chat_button["state"]), "normal")
        app.chat_composer.insert("1.0", "Unsent")
        data["expiring_members"] = 0
        row.update(availability="expired", retention_until_ns=time.time_ns())
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertNotIn(MEMBER, app.member_choices.values())
        self.assertIn("e" * 32, app.member_choices.values())
        self.assertIn("Expired", app.member_table.set(MEMBER, "lifecycle"))
        self.assertIn("member_remove", app.lifecycle_status_detail.get())
        for button in (app.member_chat_button, app.hardware_button, app.chat_send_button):
            self.assertEqual(str(button["state"]), "disabled")
        app.send_chat()
        app.open_selected_member_chat()
        self.assertFalse(actions.calls)
        data["members"].pop(0)
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertEqual(str(app.chat_send_button["state"]), "disabled")
        app.send_chat()
        self.assertFalse(actions.calls)
        app.member_table.selection_set("e" * 32)
        app.show_member_activity()
        self.assertEqual(str(app.member_chat_button["state"]), "normal")
        self.assertNotIn("Expired", app.member_lifecycle_badge.get())
        app.open_selected_member_chat()
        self.assertEqual(actions.calls[-1][1]["member_id"], "e" * 32)

    def test_registration_changes_refresh_lifecycle_and_clear_stale_choices(self):
        app, actions = self.make_app()
        app.actions = app.lifecycle.actions = actions
        reply = desktop_tests.response()
        data = reply["result"]
        data.update(conversations_available=True, accounts=[{"account_id": "c" * 32, "alias": "Fixture"}])
        row = data["members"][0]
        row.update(member_id=MEMBER, lifecycle={"termination_stage": "stage_a", "stage_a_id": "d" * 32})
        data["members"].append(dict(row, member_id="e" * 32, lifecycle={}))
        app.pending_stop = "a" * 32
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertEqual(str(app.stage_b_button["state"]), "normal")
        self.assertEqual(str(app.bind_button["state"]), "disabled")
        app.bind_account()
        self.assertFalse(actions.calls)
        for identity in ("preparing", "removed"):
            row.update(identity_state=identity, lifecycle={})
            app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
            self.assertIn(identity.capitalize(), app.member_lifecycle_badge.get())
            for button in (app.stage_a_button, app.stage_b_button, app.apply_control_button,
                           app.member_chat_button, app.continue_state_loss_button):
                self.assertEqual(str(button["state"]), "disabled")
            self.assertIsNone(app._displayed_stage_a)
        self.assertIn("e" * 32, app.member_choices.values())
        self.assertFalse(actions.calls)

    def test_saved_message_clears_composer_even_when_wake_is_busy(self):
        app, actions = self.make_app()
        app.chat_composer.insert("1.0", "Hello")
        app.send_chat()
        action, arguments = actions.calls[-1]
        self.assertEqual(str(app.chat_send_button["state"]), "disabled")
        app.chat.apply_result({"action": action, "arguments": arguments, "reply": {
            "status": "known", "result": {"conversation_id": CONVERSATION, "message_id": "d" * 32,
                "saved": True, "retention": {}, "wake": {"state": "refused", "reason": "member_busy"}}}})
        app.render_chat()
        self.assertEqual(app.chat_composer.get("1.0", "end-1c"), "")
        self.assertIn("Message saved", app.conversation_message.get())
        self.assertIn("member busy", app.conversation_message.get())

    def test_opening_another_member_does_not_carry_the_previous_private_draft(self):
        app, actions = self.make_app()
        app.chat_composer.insert("1.0", "A private draft for Aster")
        app.chat.open_member("e" * 32)
        action, arguments = actions.calls[-1]
        app.chat.apply_result({"action": action, "arguments": arguments, "reply": {
            "status": "known", "result": {"conversation_id": "f" * 32, "member_id": "e" * 32}}})
        app.render_chat()
        self.assertEqual(app.chat_composer.get("1.0", "end-1c"), "")


if __name__ == "__main__":
    unittest.main()
