"""Mixed-group desktop behavior through controller and actual Tk widget seams."""

import time
import unittest
from types import SimpleNamespace

from tools import reef_desktop as desktop
from tests.tools import test_reef_desktop_chat as private


GROUP = "e" * 32
MEMBERSHIP = "f" * 32
INVITATION = "1" * 32
OTHER = "2" * 32


def group(**changes):
    return {"conversation_id": GROUP, "kind": "group", "title": "Workshop", "owner_id": private.HUMAN,
            "state": "open", "version": 1, "role": "owner", "membership_id": MEMBERSHIP,
            "membership_generation": 1, "members": [
                {"member_id": private.HUMAN, "role": "owner"},
                {"member_id": private.MEMBER, "role": "member"}, {"member_id": OTHER, "role": "admin"}],
            "invitations": [], "permitted_actions": ["invite", "revoke", "remove", "promote", "demote",
                "transfer", "rename", "close"], **changes}


def invitation():
    return {"invitation_id": INVITATION, "conversation_id": GROUP, "title": "Workshop",
            "inviter_id": private.MEMBER, "recipient_id": private.HUMAN, "state": "pending"}


def event(action, result=None, **arguments):
    return {"action": action, "arguments": arguments, "reply": {"status": "known", "result": result}}


def controller():
    actions = private.Actions()
    chat = desktop.ConversationController(actions)
    chat.set_connected(True)
    chat.conversations = [desktop.conversation_entry(group())]
    chat.select(GROUP)
    chat.observe_group(group())
    chat.reset_draft = False
    return chat, actions


def group_history(**changes):
    now = time.time_ns()
    result = private.history(expires=now + 1_000_000_000)["result"]
    result["messages"][0]["accepted_ns"] = now
    result.update(conversation_id=GROUP, kind="group", membership_id=MEMBERSHIP, membership_generation=1)
    result.update(changes)
    return result


class GroupControllerTests(unittest.TestCase):
    def test_explicit_mentions_are_bound_to_current_membership_not_body_text(self):
        chat, actions = controller()
        self.assertTrue(chat.send("@Aster is ordinary text"))
        self.assertEqual(actions.calls[-1][1]["mentions"], [])
        self.assertEqual(actions.calls[-1][1]["membership_id"], MEMBERSHIP)
        chat.pending = None
        self.assertTrue(chat.send("Hello", [private.MEMBER, OTHER, private.MEMBER]))
        self.assertEqual(actions.calls[-1][1]["mentions"], sorted([private.MEMBER, OTHER]))
        chat.pending = None
        self.assertFalse(chat.send("Hello", ["3" * 32]))
        self.assertEqual(len(actions.calls), 2)

    def test_private_send_preserves_original_wire_contract(self):
        chat, actions = controller()
        chat.select(private.CONVERSATION)
        self.assertTrue(chat.send("Hello"))
        self.assertNotIn("membership_id", actions.calls[-1][1])
        self.assertNotIn("mentions", actions.calls[-1][1])

    def test_membership_change_clears_history_cursor_draft_and_rejects_late_page(self):
        chat, _ = controller()
        chat.apply_result(event("conversation_history", group_history(), conversation_id=GROUP, before=0))
        self.assertEqual(len(chat.messages), 1)
        chat.before, chat.next_cursor = 17, 8
        chat.history_request_revision = chat.selection_revision
        chat.observe_group(group(version=4, membership_id="4" * 32, membership_generation=2))
        self.assertTrue(chat.reset_draft)
        self.assertEqual((chat.messages, chat.before, chat.next_cursor), ([], 0, 0))
        chat.apply_result(event("conversation_history", group_history(), conversation_id=GROUP, before=0))
        self.assertEqual(chat.messages, [])
        chat.observe_group(group(version=1))
        self.assertEqual(chat.membership, ("4" * 32, 2))

    def test_rejected_history_rechecks_membership_and_disconnect_fences_late_roster(self):
        chat, actions = controller()
        chat.want_list = False
        chat.next_invitation_poll = 100
        reply = event("conversation_history", conversation_id=GROUP, before=0)
        reply["reply"] = {"status": "rejected", "reason": "conversation_access_unavailable"}
        chat.apply_result(reply)
        self.assertIsNone(chat.group)
        self.assertTrue(chat.want_group)
        self.assertFalse(chat.send("Stale membership"))
        chat.tick(now=1)
        self.assertEqual(actions.calls[-1][0], "group_read")
        revision = chat.selection_revision
        chat.set_connected(False)
        self.assertGreater(chat.selection_revision, revision)
        chat.apply_result(event("group_read", group(), conversation_id=GROUP))
        self.assertIsNone(chat.group)

    def test_closed_group_preserves_history_but_disallows_send(self):
        chat, actions = controller()
        chat.apply_result(event("conversation_history", group_history(), conversation_id=GROUP))
        chat.observe_group(group(state="closed", version=2, permitted_actions=[]))
        self.assertEqual(len(chat.messages), 1)
        self.assertFalse(chat.send("After close", [private.MEMBER]))
        self.assertFalse(chat.group_command("group_manage", command="invite", member_id="3" * 32))
        self.assertEqual(actions.calls, [])

    def test_lost_mutation_reply_lookup_refusal_keeps_membership_and_history(self):
        chat, actions = controller()
        chat.observe_group(group(role="member", permitted_actions=["leave"]))
        chat.apply_result(event("conversation_history", group_history(), conversation_id=GROUP))
        self.assertTrue(chat.group_command("group_manage", command="leave"))
        action, arguments = actions.calls[-1]
        self.assertEqual(arguments["expected_version"], 1)
        chat.apply_result({"action": action, "arguments": arguments, "reply": {"status": "unknown"}})
        chat.tick(now=1)
        self.assertEqual(actions.calls[-1], ("conversation_lookup", {"operation_id": arguments["operation_id"]}))
        chat.apply_result(event("conversation_lookup", {"state": "refused", "reason": "group_version_changed"},
                               operation_id=arguments["operation_id"]))
        self.assertIsNone(chat.pending)
        self.assertEqual(chat.selected, GROUP)
        self.assertEqual(chat.membership, (MEMBERSHIP, 1))
        self.assertEqual(len(chat.messages), 1)
        self.assertIn("group version changed", chat.notice)
        self.assertNotIn("confirmed", chat.notice)
        self.assertEqual(len([name for name, _ in actions.calls if name == "group_manage"]), 1)

    def test_group_send_separates_per_target_failure_and_success(self):
        chat, actions = controller()
        chat.send("Team", [private.MEMBER, OTHER])
        _, arguments = actions.calls[-1]
        chat.apply_result(event("conversation_send", {"conversation_id": GROUP, "saved": True, "wakes": [
            {"member_id": private.MEMBER, "state": "admitted"},
            {"member_id": OTHER, "state": "refused", "reason": "account_busy"}]}, **arguments))
        self.assertIsNone(chat.pending)
        self.assertTrue(chat.clear_draft)
        self.assertIn("Message saved", chat.notice)
        self.assertIn("Wake accepted", chat.notice)
        self.assertIn("account busy", chat.notice)
        self.assertEqual(len(actions.calls), 1)

    def test_invitation_accept_and_decline_are_explicit_and_lists_page(self):
        chat, actions = controller()
        chat.apply_result(event("invitations", {"invitations": [invitation()], "next_cursor": INVITATION}))
        self.assertEqual(actions.calls, [])
        chat.invitation_page()
        self.assertEqual(chat.invitation_cursor, INVITATION)
        chat.invitation_page(first=True)
        self.assertEqual(chat.invitation_cursor, "")
        chat.next_list_cursor = GROUP
        chat.more_conversations()
        self.assertEqual(chat.list_cursor, GROUP)
        self.assertTrue(chat.group_command("invitation_respond", invitation_id=INVITATION, decision="accept"))
        _, arguments = actions.calls[-1]
        chat.apply_result(event("invitation_respond", group(membership_generation=2, membership_id="4" * 32), **arguments))
        self.assertEqual(chat.membership, ("4" * 32, 2))
        self.assertTrue(chat.want_group)
        self.assertTrue(chat.group_command("invitation_respond", invitation_id="5" * 32, decision="decline"))
        self.assertEqual(actions.calls[-1][1]["decision"], "decline")


class GroupWidgetTests(unittest.TestCase):
    setUp = private.ConversationWidgetTests.setUp

    def make_app(self):
        app, actions = private.ConversationWidgetTests.make_app(self)
        app.last_snapshot["members"].append({"member_id": OTHER, "display_name": "Aster"})
        app.chat.conversations = [desktop.conversation_entry(group())]
        app.chat.select(GROUP)
        app.chat.observe_group(group())
        app.render_chat()
        return app, actions

    def choose(self, app, index=0):
        app.chat_composer.insert("1.0", "@Aster")
        app.chat_composer.mark_set("insert", "end-1c")
        app.update_mentions()
        app.mention_list.selection_clear(0, "end")
        app.mention_list.selection_set(index)
        app.choose_mention()

    def test_picker_disambiguates_ids_and_selected_tags_only_create_mentions(self):
        app, actions = self.make_app()
        self.choose(app)
        self.assertEqual(actions.calls, [])
        self.assertEqual(app.selected_mentions(), [private.MEMBER])
        app.chat_composer.insert("end-1c", "@Aster")
        app.send_chat()
        self.assertEqual(actions.calls[-1][1]["mentions"], [private.MEMBER])
        self.assertEqual(actions.calls[-1][1]["membership_id"], MEMBERSHIP)

    def test_editing_tag_and_removing_member_invalidates_selected_mention(self):
        app, _ = self.make_app()
        self.choose(app)
        app.chat_composer.delete("1.1", "1.2")
        self.assertEqual(app.selected_mentions(), [])
        app.clear_chat_draft()
        self.choose(app)
        app.chat.observe_group(group(version=2, members=[{"member_id": private.HUMAN, "role": "owner"}]))
        app.render_chat()
        self.assertEqual(app.selected_mentions(), [private.MEMBER])
        app.send_chat()
        self.assertIn("no longer a current member", app.conversation_message.get())
        self.assertEqual(app.chat.pending, None)

    def test_membership_switch_clears_draft_targets_and_closed_group_disables_send(self):
        app, _ = self.make_app()
        self.choose(app)
        app.chat.observe_group(group(version=2, membership_id="4" * 32, membership_generation=2))
        app.render_chat()
        self.assertEqual(app.chat_composer.get("1.0", "end-1c"), "")
        self.assertEqual(app.selected_mentions(), [])
        app.chat.observe_group(group(version=3, state="closed", membership_id="4" * 32, membership_generation=2))
        app.render_chat()
        self.assertEqual(str(app.chat_send_button["state"]), "disabled")

    def test_group_dialog_roles_and_invitation_disclosure_before_accept(self):
        app, actions = self.make_app()
        app.show_group()
        app.group_roster.selection_set(private.MEMBER)
        app.render_group_controls()
        self.assertEqual(str(app.group_buttons["promote"]["state"]), "normal")
        self.assertEqual(str(app.group_buttons["demote"]["state"]), "disabled")
        app.chat.observe_group(group(version=2, role="admin", permitted_actions=["invite", "remove", "leave"]))
        app.render_group_controls()
        app.group_roster.selection_set(OTHER)
        app.render_group_controls()
        self.assertEqual(str(app.group_buttons["remove"]["state"]), "disabled")
        self.assertEqual(str(app.group_buttons["close"]["state"]), "disabled")
        app.chat.invitations = [desktop.invitation_view(invitation())]
        app.show_invitations()
        self.assertIn("7 days", app.invitation_disclosure)
        self.assertIn("at least 30 days", app.invitation_disclosure)
        self.assertEqual(actions.calls, [])
        app.invitation_table.selection_set(INVITATION)
        app.respond_invitation("accept")
        self.assertEqual(actions.calls[-1][0], "invitation_respond")
        self.assertEqual(actions.calls[-1][1]["invitation_id"], INVITATION)

    def test_composer_return_does_not_send_or_select_ime_commit(self):
        app, actions = self.make_app()
        app.chat_composer.insert("1.0", "@Aster")
        app.chat_composer.mark_set("insert", "end-1c")
        app.update_mentions()
        self.assertEqual(set(app.mention_candidates), {private.MEMBER, OTHER})
        self.assertEqual(app.chat_composer.bind("<Return>"), "")
        app.chat_composer.event_generate("<Return>")
        app.window.update_idletasks()
        self.assertEqual(actions.calls, [])
        self.assertEqual(app.selected_mentions(), [])

    def _show_composer(self, app):
        app.window.deiconify()
        app.chat_composer.focus_set()
        app.window.update()

    def _press_arrow(self, app, keysym):
        app.chat_composer.event_generate(f"<{keysym}>")
        app.chat_composer.event_generate("<KeyRelease>", keysym=keysym)
        app.window.update()

    def test_arrow_keys_move_mention_choices_without_leaving_the_composer(self):
        app, actions = self.make_app()
        composer = app.chat_composer
        self._show_composer(app)
        composer.insert("1.0", "@Aster")
        composer.mark_set("insert", "end-1c")
        app.update_mentions()
        app.window.update()
        self.assertEqual(app.mention_list.curselection(), (0,))
        self.assertIs(app.window.focus_get(), composer)
        accent = int(app._composer_frame.cget("highlightthickness"))

        insert_before_arrows = composer.index("insert")
        self._press_arrow(app, "Down")
        self.assertIs(app.window.focus_get(), composer)
        self.assertEqual(int(app._composer_frame.cget("highlightthickness")), accent)
        self.assertIsNotNone(app.mention_popup)
        self.assertEqual(app.mention_list.curselection(), (1,))
        self.assertEqual(composer.index("insert"), insert_before_arrows)
        app.mention_list.focus_set()
        app.window.update()
        self.assertIs(app.window.focus_get(), composer)
        self.assertEqual(int(app._composer_frame.cget("highlightthickness")), accent)
        self._press_arrow(app, "Up")
        self.assertIs(app.window.focus_get(), composer)
        self.assertEqual(app.mention_list.curselection(), (0,))

        app.window.focus_get().event_generate("<Tab>")
        app.window.update()
        self.assertEqual(app.selected_mentions(), [private.MEMBER])
        self.assertIsNone(app.mention_popup)
        self.assertIs(app.window.focus_get(), composer)
        app.window.focus_get().event_generate("<Key>", keysym="z")
        self.assertTrue(composer.get("1.0", "end-1c").endswith("z"))
        self.assertNotIn("conversation_send", [name for name, _ in actions.calls])

        composer.delete("1.0", "end")
        composer.insert("1.0", "@NoSuchMember")
        composer.mark_set("insert", "end-1c")
        app.update_mentions()
        app.window.update()
        composer.event_generate("<Escape>")
        app.window.update()
        self.assertIsNone(app.mention_popup)
        self.assertEqual(app.selected_mentions(), [])
        self.assertIs(app.window.focus_get(), composer)
        app.window.focus_get().event_generate("<Key>", keysym="w")
        self.assertIn("w", composer.get("1.0", "end-1c"))

        composer.delete("1.0", "end")
        composer.insert("1.0", "@Aster")
        composer.mark_set("insert", "end-1c")
        composer.focus_set()
        app.update_mentions()
        app.window.update()
        app.mention_list.event_generate("<Button-1>", x=8, y=8)
        app.window.update()
        self.assertIs(app.window.focus_get(), composer)
        app.mention_list.event_generate("<ButtonRelease-1>", x=8, y=8)
        app.window.update()
        self.assertIs(app.window.focus_get(), composer)
        self.assertEqual(app.selected_mentions(), [private.MEMBER])
        app.window.focus_get().event_generate("<Key>", keysym="k")
        self.assertTrue(composer.get("1.0", "end-1c").endswith("k"))

        app.chat.conversations.append(desktop.conversation_entry({
            "conversation_id": private.CONVERSATION, "member_id": private.MEMBER, "name": "Aster"}))
        self.assertTrue(app.chat.select(private.CONVERSATION))
        app.render_chat()
        self.assertEqual(str(composer.cget("state")), "normal")
        self.assertIs(app.window.focus_get(), composer)
        app.window.focus_get().event_generate("<Key>", keysym="q")
        self.assertEqual(composer.get("1.0", "end-1c"), "q")

    def test_escape_keeps_member_list_closed_until_at_is_typed_again(self):
        app, actions = self.make_app()
        composer = app.chat_composer
        self._show_composer(app)
        composer.event_generate("<Key-at>")
        composer.event_generate("<KeyRelease-at>")
        app.window.update()
        self.assertEqual(composer.get("1.0", "end-1c"), "@")
        self.assertIsNotNone(app.mention_popup)
        self.assertIs(app.window.focus_get(), composer)

        composer.event_generate("<Escape>")
        composer.event_generate("<KeyRelease-Escape>")
        app.window.update()
        self.assertIsNone(app.mention_popup)
        self.assertIs(app.window.focus_get(), composer)
        accent = int(app._composer_frame.cget("highlightthickness"))

        # Keys that leave the cursor in the @ query. Escape is the one that must not reopen it.
        for sequence in ("<KeyPress-Shift_L>", "<KeyRelease-Shift_L>",
                         "<Down>", "<KeyRelease-Down>",
                         "<Key-m>", "<KeyRelease-m>",
                         "<Left>", "<KeyRelease-Left>",
                         "<Right>", "<KeyRelease-Right>",
                         "<KeyPress-Control_L>", "<KeyRelease-Control_L>",
                         "<KeyPress-Alt_L>", "<KeyRelease-Alt_L>",
                         "<Escape>", "<KeyRelease-Escape>"):
            composer.event_generate(sequence)
            app.window.update()
            self.assertIsNone(app.mention_popup, sequence)
            self.assertIs(app.window.focus_get(), composer, sequence)
            self.assertEqual(int(app._composer_frame.cget("highlightthickness")), accent, sequence)

        self.assertEqual(composer.get("1.0", "end-1c"), "@m")
        self.assertNotIn("conversation_send", [name for name, _ in actions.calls])
        self.assertEqual(app.selected_mentions(), [])
        composer.event_generate("<Key-at>")
        composer.event_generate("<KeyRelease-at>")
        app.window.update()
        self.assertEqual(composer.get("1.0", "end-1c"), "@m@")
        self.assertIsNotNone(app.mention_popup)
        self.assertIs(app.window.focus_get(), composer)
        self.assertEqual(app.selected_mentions(), [])
        self.assertNotIn("conversation_send", [name for name, _ in actions.calls])

    def test_composer_selection_and_mention_colors_are_distinct(self):
        app, _ = self.make_app()
        self.choose(app)
        app.selected_mentions()
        tag = next(iter(app.mention_tags))
        selection_bg = app.chat_composer.cget("selectbackground")
        selection_fg = app.chat_composer.cget("selectforeground")
        mention_bg = app.chat_composer.tag_cget(tag, "background")
        mention_fg = app.chat_composer.tag_cget(tag, "foreground")
        self.assertEqual(selection_bg, "#fde68a")
        self.assertEqual(selection_fg, "#141311")
        self.assertEqual(mention_bg, "#ddd6fe")
        self.assertEqual(mention_fg, "#3b0764")
        self.assertNotEqual(selection_bg, mention_bg)

    def test_escape_stays_closed_empty_picker_is_visible_and_unicode_prefix_works(self):
        app, actions = self.make_app()
        app.chat_composer.insert("1.0", "\u8bf7@Aster")
        app.chat_composer.mark_set("insert", "end-1c")
        app.update_mentions()
        self.assertIsNotNone(app.mention_popup)
        app.hide_mentions()
        app.update_mentions(SimpleNamespace(keysym="Escape"))
        self.assertIsNone(app.mention_popup)
        app.clear_chat_draft()
        app.chat_composer.insert("1.0", "@NoSuchMember")
        app.chat_composer.mark_set("insert", "end-1c")
        app.update_mentions()
        self.assertIsNotNone(app.mention_popup)
        self.assertIn("No matching", app.mention_list.get(0))
        app.mention_list.selection_set(0)
        app.choose_mention()
        self.assertEqual(app.selected_mentions(), [])
        self.assertEqual(actions.calls, [])


if __name__ == "__main__":
    unittest.main()
