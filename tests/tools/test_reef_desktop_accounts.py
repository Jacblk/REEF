"""Desktop account actions stay explicit and recover original operations."""

import os
from pathlib import Path
import threading
import unittest
from unittest import mock

from tools import reef_desktop as desktop
from tests.tools import test_reef_desktop as desktop_tests


URL = "http://127.0.0.1:43210/auth/start?state=" + "a" * 43


class AccountActionTests(unittest.TestCase):
    def test_browser_accepts_only_the_core_public_entry_link(self):
        self.assertEqual(desktop.public_login_url(URL), URL)
        for value in (
            URL.replace("127.0.0.1", "localhost"),
            URL.replace("127.0.0.1", "127.0.0.1.example.org"),
            URL.replace("127.0.0.1", "operator@127.0.0.1"),
            URL.replace("http:", "file:"), URL + "#fragment", URL + "&state=duplicate",
            URL + "&id_token_hint=private", URL + "&state=", URL + "&extra=",
            URL.replace("auth/start", "auth/callback"),
            URL.replace("43210", "0"), "https://auth.openai.com/api/accounts/authorize?state=abc",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                desktop.public_login_url(value)

    def test_browser_requires_local_graphics_and_does_not_report_login_success(self):
        opened = []
        with mock.patch.object(os, "environ", {"DISPLAY": ":0"}):
            self.assertTrue(desktop.open_login_browser(URL, opener=lambda url: opened.append(url) or True))
        self.assertEqual(opened, [URL])
        for display in (":0", "localhost:10.0"):
            with mock.patch.object(os, "environ", {"DISPLAY": display, "SSH_CONNECTION": "present"}):
                self.assertFalse(desktop.open_login_browser(URL, opener=lambda url: self.fail("SSH launch")))

    def test_lost_reply_does_not_resubmit_and_close_does_not_cancel(self):
        calls = []
        entered, release = threading.Event(), threading.Event()

        class Client:
            def request(self, action, **arguments):
                calls.append((action, arguments))
                entered.set()
                release.wait(2)
                raise ConnectionError("private connection failure")

        actions = desktop.AccountActions(Path("unused"), client_factory=lambda root: Client())
        self.addCleanup(actions.close)
        self.addCleanup(release.set)
        self.assertTrue(actions.submit("login_start", account_id="a" * 32, operation_id="b" * 32))
        self.assertTrue(entered.wait(2))
        self.assertFalse(actions.submit("login_start", account_id="a" * 32, operation_id="c" * 32))
        release.set()
        event = actions.results.get(timeout=2)
        self.assertEqual(event["reply"]["status"], "unknown")
        self.assertEqual(event["arguments"]["operation_id"], "b" * 32)
        self.assertNotIn("private", repr(event))
        actions.close()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "login_start")

    def test_snapshot_keeps_safe_account_state_without_sign_in_links_or_tokens(self):
        reply = desktop_tests.response()
        reply["result"]["accounts"] = [{"account_id": "a" * 32, "alias": "ChatGPT",
            "state": "ready", "account_ref": "verified-domain", "access_token": "secret-token"}]
        reply["result"]["login_attempts"] = [{"operation_id": "b" * 32, "account_id": "a" * 32,
            "state": "waiting", "public_url": URL, "refresh_token": "secret-refresh"}]
        view = desktop.snapshot_view(reply)
        self.assertEqual(view["accounts"][0]["alias"], "ChatGPT")
        self.assertEqual(view["login_attempts"][0]["state"], "waiting")
        for private in (URL, "secret-token", "secret-refresh"):
            self.assertNotIn(private, repr(view))


class AccountWidgetTests(unittest.TestCase):
    setUp = desktop_tests.DesktopWidgetTests.setUp

    def make_app(self, *, forwarded=False):
        class Poller:
            def start(self):
                pass

            def refresh(self):
                pass

            def take_latest(self):
                return None

            def close(self):
                pass

        class Actions:
            def __init__(self):
                self.calls = []

            def submit(self, action, **arguments):
                self.calls.append((action, arguments))
                return True

            def take_result(self):
                return None

            def close(self):
                self.calls.append(("close", {}))

        actions = Actions()
        app = desktop.ReefDesktop(self.window, Poller(), actions=actions, forwarded=forwarded)
        self.addCleanup(app.close)
        reply = desktop_tests.response()
        reply["result"]["accounts"] = [{"account_id": "a" * 32, "alias": "ChatGPT",
                                         "state": "auth_required", "account_ref": "Unknown"}]
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        return app, actions, reply

    def test_explicit_sign_in_launches_once_and_browser_result_stays_waiting(self):
        app, actions, _ = self.make_app()
        app.start_login()
        action, arguments = actions.calls.pop()
        self.assertEqual(action, "login_start")
        operation = arguments["operation_id"]
        attempt = {"account_id": "a" * 32, "operation_id": operation, "state": "waiting", "public_url": URL}
        app.apply_account_result({"action": action, "arguments": arguments,
                                  "reply": {"status": "known", "result": attempt}})
        self.assertEqual(actions.calls, [("open_browser", {"url": URL})])
        app.apply_account_result({"action": "open_browser", "arguments": {},
                                  "reply": {"status": "known", "result": {"opened": True}}})
        self.assertEqual(app.attempts[operation]["state"], "waiting")
        app.apply_account_result({"action": "login_status", "arguments": {"operation_id": operation},
                                  "reply": {"status": "known", "result": attempt}})
        self.assertEqual(len(actions.calls), 1)
        app.close()
        self.assertEqual(actions.calls[-1], ("close", {}))

    def test_forwarded_window_offers_the_link_without_launching_a_host_browser(self):
        app, actions, _ = self.make_app(forwarded=True)
        app.start_login()
        action, arguments = actions.calls.pop()
        attempt = {"account_id": "a" * 32, "operation_id": arguments["operation_id"],
                   "state": "waiting", "public_url": URL}
        app.apply_account_result({"action": action, "arguments": arguments,
                                  "reply": {"status": "known", "result": attempt}})
        self.assertEqual(actions.calls, [])
        self.assertEqual(str(app.browser_button.cget("state")), "disabled")
        self.assertEqual(str(app.copy_button.cget("state")), "normal")
        self.assertIn("Reef host", app.account_notice.get())

    def test_reconnect_discovers_attempt_without_opening_browser(self):
        app, actions, reply = self.make_app()
        attempt = {"account_id": "a" * 32, "operation_id": "b" * 32, "state": "waiting", "public_url": URL}
        reply["result"]["login_attempts"] = [attempt]
        app.apply_update({"connected": False, "snapshot": None})
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        self.assertEqual(app.login_operation, "b" * 32)
        app.apply_account_result({"action": "login_status", "arguments": {"operation_id": "b" * 32},
                                  "reply": {"status": "known", "result": attempt}})
        self.assertEqual(actions.calls, [])
        app.copy_login_link()
        self.assertEqual(self.window.clipboard_get(), URL)
        self.assertIn("Waiting", app.login_message.get())

    def test_binding_uses_the_observed_member_version(self):
        app, actions, reply = self.make_app()
        reply["result"]["account_bindings"] = [{"member_id": "member-one", "account_id": "c" * 32,
                                                "state": "bound", "version": 7}]
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(reply)})
        app.bind_account()
        action, arguments = actions.calls[-1]
        self.assertEqual(action, "account_bind")
        self.assertEqual(arguments["member_id"], "member-one")
        self.assertEqual(arguments["account_id"], "a" * 32)
        self.assertEqual(arguments["expected_version"], 7)

    def test_saved_account_check_and_refresh_never_open_browser(self):
        app, actions, _ = self.make_app()
        app.maintain_account("account_verify")
        action, arguments = actions.calls[-1]
        self.assertEqual(action, "account_verify")
        self.assertEqual(arguments["account_id"], "a" * 32)
        app.apply_account_result({"action": action, "arguments": arguments,
                                  "reply": {"status": "known", "result": {"state": "accepted"}}})
        app.apply_account_result({"action": "lookup", "arguments": {"operation_id": arguments["operation_id"]},
            "reply": {"status": "known", "result": {"state": "settled", "outcome": {
                "status": "known", "result": {"account": {}}}}}})
        app.maintain_account("account_refresh")
        action, arguments = actions.calls[-1]
        self.assertEqual(action, "account_refresh")
        app.apply_account_result({"action": action, "arguments": arguments,
                                  "reply": {"status": "known", "result": {"state": "accepted"}}})
        self.assertEqual(app.pending_lookup, arguments["operation_id"])
        self.assertEqual([action for action, _ in actions.calls], ["account_verify", "account_refresh"])
        self.assertEqual(str(app.register_button.cget("state")), "disabled")
        app.apply_account_result({"action": "lookup", "arguments": {"operation_id": arguments["operation_id"]},
            "reply": {"status": "known", "result": {"state": "settled", "outcome": {
                "status": "known", "result": {"authorization": {"state": "auth_required", "reason": "session_expired"}}}}}})
        self.assertIn("auth_required", app.account_notice.get())
        self.assertIn("session_expired", app.account_notice.get())
        self.assertIsNone(app.pending_lookup)


if __name__ == "__main__":
    unittest.main()
