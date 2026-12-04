"""Scheduled OAuth maintenance uses the explicit operator command and exit status."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from reef.brains import RefreshUnknown


class OAuthRefreshCommandTests(unittest.TestCase):
    def invoke(self, *options, result=None, failure=None):
        calls = []

        def refresh(**arguments):
            calls.append(arguments)
            if failure is not None:
                raise failure
            return result or {"state": "ready", "auth_method": "oauth"}

        output, errors = io.StringIO(), io.StringIO()
        with (patch("reef.core._impl.runtime.Core", return_value=SimpleNamespace(
                  models=SimpleNamespace(refresh=refresh))) as core,
              patch("sys.argv", ["reef.core", "--root", "unused-profile", "refresh", *options]),
              redirect_stdout(output), redirect_stderr(errors)):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_module("reef.core", run_name="__main__")
        rendered = output.getvalue()
        return stopped.exception.code, json.loads(rendered) if rendered else None, calls, core

    def test_scheduled_refresh_accepts_a_five_minute_window(self):
        code, result, calls, _ = self.invoke("--refresh-window-seconds", "300")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["state"], "ready")
        self.assertEqual(calls, [{"refresh_window_seconds": 300}])

    def test_default_keeps_thirty_seconds_and_invalid_windows_do_not_open_core(self):
        code, _, calls, _ = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(calls, [{"refresh_window_seconds": 30}])
        for value in ("-1", "301", "1.5"):
            with self.subTest(value=value):
                code, _, calls, core = self.invoke("--refresh-window-seconds", value)
                self.assertEqual(code, 2)
                self.assertEqual(calls, [])
                core.assert_not_called()

    def test_attention_states_and_profile_contention_are_visible_to_scheduler(self):
        for state, reason in (("auth_required", "oauth_invalid_grant"),
                              ("unknown", "credential_exchange_unconfirmed")):
            with self.subTest(state=state):
                code, result, calls, _ = self.invoke(result={"state": state, "reason": reason})
                self.assertEqual(code, 2)
                self.assertEqual(result["result"], {"state": state, "reason": reason})
                self.assertEqual(len(calls), 1)
        code, result, calls, _ = self.invoke(failure=RefreshUnknown("oauth_profile_busy"))
        self.assertEqual(code, 2)
        self.assertEqual(result, {"status": "unknown", "reason": "oauth_profile_busy"})
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
