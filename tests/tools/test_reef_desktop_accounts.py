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
    def test_readback_and_stop_have_capacity_while_an_account_waits(self):
        entered, release = threading.Event(), threading.Event()

        class Client:
            def request(self, name, **arguments):
                if name == "account_refresh":
                    entered.set()
                    release.wait(5)
                return {"status": "known"}

        actions = desktop.AccountActions("unused", client_factory=lambda root: Client())
        self.addCleanup(actions.close)
        self.addCleanup(release.set)
        self.assertTrue(actions.submit("account_refresh", operation_id="a" * 32))
        self.assertTrue(entered.wait(2))
        self.assertTrue(actions.submit("lookup", operation_id="b" * 32))
        self.assertTrue(actions.submit("activity_stop", operation_id="c" * 32))
        self.assertFalse(actions.submit("account_refresh", operation_id="d" * 32))
        self.assertEqual({actions.results.get(timeout=2)["action"] for _ in range(2)}, {"lookup", "activity_stop"})

    def test_missing_socket_is_a_safe_refusal_and_slow_actions_use_the_bridge_budget(self):
        from tools import reef_desktop_bridge as bridge
        with mock.patch("reef.core.CoreServiceClient") as factory:
            factory.return_value.request.side_effect = FileNotFoundError("private socket name")
            for action, bound in (("lookup", bridge.DEFAULT_TIMEOUT_SECONDS),
                                  ("account_refresh", bridge.SLOW_TIMEOUT_SECONDS)):
                actions = desktop.AccountActions("unused")
                self.addCleanup(actions.close)
                self.assertTrue(actions.submit(action, operation_id="a" * 32))
                reply = actions.results.get(timeout=2)["reply"]
                self.assertEqual(reply["status"], "rejected")
                self.assertEqual(reply["reason"], "service_unavailable")
                self.assertNotIn("private", str(reply))
                self.assertAlmostEqual(factory.call_args.kwargs["timeout_seconds"], bound, delta=.5)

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
        self.assertTrue(actions.submit("account_verify", account_id="a" * 32, operation_id="b" * 32))
        self.assertTrue(entered.wait(2))
        self.assertFalse(actions.submit("account_verify", account_id="a" * 32, operation_id="c" * 32))
        release.set()
        event = actions.results.get(timeout=2)
        self.assertEqual(event["reply"]["status"], "unknown")
        self.assertEqual(event["arguments"]["operation_id"], "b" * 32)
        self.assertNotIn("private", repr(event))
        actions.close()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "account_verify")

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

    def test_forwarded_window_links_only_the_core_cli(self):
        app, actions, _ = self.make_app(forwarded=True)
        self.assertIn("codex login", app.login_message.get())
        app.verify_account_button.invoke()
        self.assertEqual([name for name, _ in actions.calls], ["account_verify"])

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
