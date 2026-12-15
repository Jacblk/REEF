"""Old browser and scheduled OpenAI refresh commands are no longer available."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import runpy
import unittest
from unittest.mock import patch


class SubscriptionCommandTests(unittest.TestCase):
    def invoke(self, *options):
        output, errors = io.StringIO(), io.StringIO()
        with (patch("reef.core._impl.runtime.Core") as core,
              patch("sys.argv", ["reef.core", "--root", "unused-profile", *options]),
              redirect_stdout(output), redirect_stderr(errors)):
            core.return_value.check_codex.return_value = {"status": "known", "result": {"eligible": True}}
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module("reef.core", run_name="__main__")
        rendered = output.getvalue()
        return stopped.exception.code, json.loads(rendered) if rendered else None, core

    def test_retired_browser_and_refresh_commands_have_no_side_effects(self):
        for options in (("login",), ("login", "openai-oauth", "--port", "9000"),
                        ("refresh", "--refresh-window-seconds", "300"), ("refresh",)):
            with self.subTest(options=options):
                code, _, core = self.invoke(*options)
                self.assertEqual(code, 2)
                core.assert_not_called()
        code, result, core = self.invoke("login", "openai-oauth")
        self.assertEqual(code, 2)
        self.assertEqual(result["reason"], "unknown_api_provider")
        self.assertEqual(core.return_value.mock_calls, [])

    def test_login_links_only_the_requested_registered_account(self):
        account = "a" * 32
        code, result, core = self.invoke("login", "codex", "--account", account)
        self.assertEqual(code, 0)
        self.assertTrue(result["result"]["eligible"])
        core.return_value.check_codex.assert_called_once_with(account, link=True)
        for options in ((), ("--account", account, "--stdin"), ("--account", account, "--endpoint", "https://invalid")):
            code, _, core = self.invoke("login", "codex", *options)
            self.assertEqual(code, 2)
            core.return_value.check_codex.assert_not_called()
