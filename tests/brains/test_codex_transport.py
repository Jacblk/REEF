"""Transport and operator OAuth checks through real isolated stdio peers."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from reef.brains._impl.codex import AppServerError, AppServerUnavailable, CodexAppServer


class CodexTransportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-codex-transport-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "codex-home"
        self.home.mkdir(mode=0o700)
        self.audit = self.root / "wire.jsonl"

    def client(self, mode="normal", *, url=None, timeout=2):
        command = [sys.executable, "-B", "-u", str(Path(__file__).with_name("_codex_transport_fixture.py")),
                   "--audit", str(self.audit), "--mode", mode]
        if url is not None:
            command.extend(("--url", url))
        client = CodexAppServer(command, str(self.root), str(self.home), timeout_seconds=timeout)
        self.addCleanup(client.close)
        client.start()
        return client

    def wire(self):
        return [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines()]

    def test_initialize_precedes_initialized_and_omits_jsonrpc(self):
        client = self.client()
        self.assertEqual(client.request("fixture/barrier", {}), {"initialized": True})
        messages = self.wire()
        self.assertEqual([message["method"] for message in messages],
                         ["initialize", "initialized", "fixture/barrier"])
        self.assertEqual(messages[0]["params"]["clientInfo"]["name"], "reef")
        self.assertTrue(all("jsonrpc" not in message for message in messages))

    def test_account_returns_only_safe_state_without_refresh(self):
        client = self.client()
        self.assertEqual(client.account(), {"authenticated": True, "auth_type": "chatgpt"})
        request = next(message for message in self.wire() if message.get("method") == "account/read")
        self.assertEqual(request["params"], {"refreshToken": False})

    def test_api_key_is_not_treated_as_oauth(self):
        self.assertEqual(self.client("api-key").account(), {"authenticated": False, "auth_type": None})

    def test_signed_out_account_is_explicit(self):
        self.assertEqual(self.client("signed-out").account(), {"authenticated": False, "auth_type": None})

    def test_login_accepts_early_matching_completion_and_rechecks_account(self):
        client = self.client("signed-out")
        login = client.login_start()
        self.assertEqual(login["login_id"], "fixture-login")
        self.assertEqual(login["auth_url"], "https://auth.openai.com/oauth/authorize?state=fixture")
        self.assertTrue(client.wait_login(login["login_id"], timeout_seconds=.2))
        messages = self.wire()
        login_request = next(message for message in messages if message.get("method") == "account/login/start")
        self.assertEqual(login_request["params"], {"type": "chatgpt"})
        self.assertEqual(messages[-1]["method"], "account/read")

    def test_foreign_login_completion_does_not_complete_current_login(self):
        client = self.client("foreign-only")
        login = client.login_start()
        self.assertFalse(client.wait_login(login["login_id"], timeout_seconds=.1))

    def test_login_success_notification_does_not_override_missing_account(self):
        client = self.client("login-no-account")
        login = client.login_start()
        self.assertFalse(client.wait_login(login["login_id"], timeout_seconds=.1))

    def test_login_cancel_preserves_original_login_identifier(self):
        client = self.client("foreign-only")
        login = client.login_start()
        self.assertEqual(client.login_cancel(login["login_id"]), {"status": "canceled"})
        self.assertEqual(self.wire()[-1]["params"], {"loginId": "fixture-login"})

    def test_untrusted_login_urls_fail_closed(self):
        for url in ("http://auth.openai.com/oauth", "https://example.invalid/oauth",
                    "https://auth.openai.com.evil.invalid/oauth", "https://user@auth.openai.com/oauth",
                    "https://auth.openai.com:444/oauth", "https://auth.openai.com:bad/oauth"):
            with self.subTest(url=url):
                client = self.client(url=url)
                with self.assertRaises(AppServerUnavailable):
                    client.login_start()
                self.assertTrue(client.failed)
                self.assertIsNotNone(client.process.poll())

    def test_rpc_error_retains_code_but_drops_provider_details(self):
        client = self.client()
        with self.assertRaises(AppServerError) as caught:
            client.request("fixture/error", {})
        self.assertEqual(caught.exception.code, -32602)
        self.assertNotIn("fixture-secret", str(caught.exception))
        self.assertNotIn("fixture-secret", repr(caught.exception))
        self.assertEqual(client.request("fixture/barrier", {}), {"initialized": True})

    def test_process_environment_is_filtered_and_home_is_explicit(self):
        environment = {**os.environ, "CODEX_HOME": "inherited-profile-must-not-be-used",
            "OPENAI_API_KEY": "fixture-api-secret", "REEF_SECRET_TEST": "fixture-other-secret",
            "NODE_OPTIONS": "--inspect", "PYTHONPATH": "untrusted-python-path"}
        with patch("reef.brains._impl.codex.os.environ", environment):
            client = self.client()
        self.assertEqual(client.request("fixture/environment", {}), {
            "CODEX_HOME": str(self.home), "OPENAI_API_KEY": None, "REEF_SECRET_TEST": None,
            "NODE_OPTIONS": None, "PYTHONPATH": None})

    def test_server_approvals_are_denied_and_unknown_methods_rejected(self):
        client = self.client()
        replies = client.request("fixture/approvals", {})["replies"]
        self.assertEqual(replies[:2], [
            {"id": "approval-0", "result": {"decision": "decline"}},
            {"id": "approval-1", "result": {"decision": "decline"}}])
        self.assertEqual(replies[2], {"id": "approval-2", "result": {"permissions": {}, "scope": "turn"}})
        self.assertEqual(replies[3]["error"]["code"], -32601)

    def test_guard_refusal_sends_no_request_and_keeps_transport_usable(self):
        client = self.client()
        with self.assertRaises(PermissionError):
            client.request("fixture/forbidden", {}, guard=lambda: False)
        self.assertEqual(client.request("fixture/barrier", {}, guard=lambda: True), {"initialized": True})
        self.assertNotIn("fixture/forbidden", [message.get("method") for message in self.wire()])

    def test_faults_fail_without_retry_or_restart(self):
        for mode in ("eof", "invalid-json", "oversized", "timeout"):
            with self.subTest(mode=mode):
                self.audit = self.root / (mode + ".jsonl")
                client = self.client(mode, timeout=.5)
                with self.assertRaises(AppServerUnavailable):
                    client.request("fixture/fault", {})
                with self.assertRaises(AppServerUnavailable):
                    client.request("fixture/fault", {})
                client.close()
                self.assertIsNotNone(client.process.poll())
                methods = [message.get("method") for message in self.wire()]
                self.assertEqual(methods.count("initialize"), 1)
                self.assertEqual(methods.count("fixture/fault"), 1)

    def test_subscribe_and_unsubscribe_control_notification_delivery(self):
        client = self.client()
        received = []
        def observe(method, params):
            received.append((method, params))
        client.subscribe(observe)
        client.request("fixture/notice", {})
        self.assertEqual(received, [("fixture/update", {"value": "hello"})])
        client.unsubscribe(observe)
        client.request("fixture/notice", {})
        self.assertEqual(len(received), 1)

    def test_close_is_idempotent_and_does_not_restart(self):
        client = self.client()
        client.close()
        client.close()
        self.assertIsNotNone(client.process.poll())
        with self.assertRaises(AppServerUnavailable):
            client.start()


if __name__ == "__main__":
    unittest.main()
