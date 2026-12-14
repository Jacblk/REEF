"""Exercise read-only desktop polling without provider calls or a Core service."""

import contextlib
import io
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

from tools import reef_desktop as desktop


def response(name="Aster"):
    return {"status": "known", "result": {
        "service": {"state": "ready", "pid": 321, "instance_id": "service-one"},
        "members": [{"member_id": "member-one", "display_name": name,
                     "identity_state": "registered", "brain_state": "resting", "habitat_state": "stopped"}],
        "conversations": [], "conversations_available": False, "operations": [],
    }}


class SnapshotPollingTests(unittest.TestCase):
    def test_member_navigation_separates_visible_registered_and_returned_counts(self):
        version = "b" * 64
        reply = response()
        reply["result"].update(status_pages=1, registered_members=81, member_version=version,
            totals={"members": 99, "operations": 108}, snapshot_unavailable=["accounts", "private note"],
            snapshot_truncated={"members": {"returned": 1, "available": 99}})
        first = desktop.snapshot_view(reply)
        self.assertEqual((first["registered_members"], first["totals"]["members"], first["operation_count"]),
                         (81, 99, 108))
        self.assertEqual(first["member_page"]["next_cursor"], version + ":1")
        self.assertEqual(first["snapshot_unavailable"], ["accounts"])

        class Changed:
            def request(self, *args, **kwargs):
                return {"status": "unknown", "reason": "snapshot_changed"}

        poller = desktop.SnapshotPoller("unused")
        poller.select_members(cursor=version + ":1")
        poller._fill_windows(Changed(), reply["result"])
        after = desktop.snapshot_view(reply)
        self.assertTrue(after["member_page"]["failed"])
        self.assertEqual(after["members"], first["members"])
        self.assertFalse(poller.member_request)

    def test_account_pages_restore_a_bounded_snapshot_without_mutations(self):
        calls = []
        first, second = "a" * 32, "b" * 32

        class Client:
            def request(self, action, **arguments):
                calls.append((action, arguments))
                if action == "snapshot":
                    value = response()
                    value["result"]["snapshot_truncated"] = {
                        "accounts": {"available_in_window": 2, "returned": 0}}
                    return value
                account = first if arguments["cursor"] == "" else second
                return {"status": "known", "result": {
                    "accounts": [{"account_id": account, "alias": "Saved account", "state": "verified"}],
                    "bindings": [], "next_cursor": first if account == first else ""}}

        poller = desktop.SnapshotPoller("unused", client_factory=lambda root: Client(), interval_seconds=60)
        self.addCleanup(poller.close)
        poller.start()
        update = poller.updates.get(timeout=2)
        poller.close()
        poller.thread.join(timeout=2)
        self.assertTrue(update["connected"], update)
        self.assertEqual([item["account_id"] for item in update["snapshot"]["accounts"]], [first, second])
        self.assertEqual(update["snapshot"]["snapshot_truncated"], {})
        self.assertEqual(calls, [("snapshot", {}), ("accounts", {"cursor": ""}),
                                 ("accounts", {"cursor": first})])

    def test_more_than_four_pages_and_an_isolated_failure_preserve_member_status(self):
        for failed in (False, True):
            class Client:
                def request(self, action, **arguments):
                    if action == "snapshot":
                        reply = response()
                        reply["result"].update(status_pages=1, accounts=[],
                            snapshot_truncated={"accounts": {"available": 6, "returned": 0}})
                        return reply
                    if failed:
                        raise ValueError("private account error")
                    page = int(arguments.get("cursor") or 0)
                    return {"status": "known", "result": {"version": "v1", "offset": page,
                        "available": 6, "items": [{"account_id": f"{page:032x}", "alias": "Local",
                                                    "state": "unverified"}],
                        "next_cursor": str(page + 1) if page < 5 else ""}}

            poller = desktop.SnapshotPoller("unused", client_factory=lambda root: Client(), interval_seconds=60)
            self.addCleanup(poller.close)
            poller.start()
            update = poller.updates.get(timeout=2)
            poller.close()
            poller.thread.join(timeout=2)
            self.assertTrue(update["connected"])
            self.assertEqual(update["snapshot"]["members"][0]["display_name"], "Aster")
            self.assertEqual(len(update["snapshot"]["accounts"]), 0 if failed else 6)
            self.assertEqual("accounts" in update["snapshot"]["snapshot_truncated"], failed)

    def test_refilling_a_window_cannot_mix_different_versions(self):
        view = response()["result"]
        view.update(accounts=[], status_pages=1, section_versions={"accounts": "a" * 64},
                    snapshot_truncated={"accounts": {"available": 1, "returned": 0}})

        class Newer:
            def request(self, action, **arguments):
                return {"status": "known", "result": {"version": "b" * 64, "available": 1, "offset": 0,
                    "items": [{"account_id": "b" * 32, "alias": "Changed"}], "next_cursor": ""}}

        desktop.SnapshotPoller("unused")._fill_windows(Newer(), view)
        self.assertEqual(view["accounts"], [])
        self.assertIn("accounts", view["snapshot_truncated"])

    def test_disconnect_reconnect_reads_only_snapshots(self):
        calls = []
        replies = [ConnectionError("private detail must not reach the UI"), response()]

        class Client:
            def request(self, action):
                calls.append(action)
                item = replies.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

        poller = desktop.SnapshotPoller(Path("unused"), client_factory=lambda root: Client(), interval_seconds=60)
        self.addCleanup(poller.close)
        poller.start()
        unavailable = poller.updates.get(timeout=2)
        self.assertEqual(unavailable, {"connected": False, "snapshot": None})
        poller.refresh()
        connected = poller.updates.get(timeout=2)
        self.assertTrue(connected["connected"])
        self.assertEqual(connected["snapshot"]["members"][0]["display_name"], "Aster")
        poller.close()
        poller.thread.join(timeout=2)
        self.assertFalse(poller.thread.is_alive())
        self.assertEqual(calls, ["snapshot", "snapshot"])

    def test_close_during_request_drops_late_result_without_service_command(self):
        entered, release = threading.Event(), threading.Event()
        calls = []

        class Client:
            def request(self, action):
                calls.append(action)
                entered.set()
                release.wait(2)
                return response()

        poller = desktop.SnapshotPoller("unused", client_factory=lambda root: Client())
        self.addCleanup(release.set)
        self.addCleanup(poller.close)
        poller.start()
        self.assertTrue(entered.wait(2))
        poller.close()
        release.set()
        poller.thread.join(timeout=2)
        self.assertFalse(poller.thread.is_alive())
        self.assertIsNone(poller.take_latest())
        self.assertEqual(calls, ["snapshot"])

    def test_bad_or_unconfirmed_snapshot_does_not_look_connected(self):
        for value in ({"status": "unknown"}, {"status": "rejected"},
                      {"status": "known", "result": {"members": []}},
                      {"status": "known", "result": {"service": {}, "members": ["bad"]}}):
            with self.subTest(response=value), self.assertRaises(ValueError):
                desktop.snapshot_view(value)

    def test_snapshot_projection_does_not_expose_unrequested_data(self):
        reply = response("Aster\nSecond line")
        reply["result"]["private"] = "private prompt"
        reply["result"]["service"]["credential"] = "secret"
        reply["result"]["members"][0]["memory"] = "private memory"
        reply["result"]["operations"] = [{"operation_id": "id", "payload": "private body"}]
        view = desktop.snapshot_view(reply)
        self.assertEqual(view["operation_count"], 1)
        self.assertEqual(view["members"][0]["display_name"], "Aster Second line")
        for private in ("private prompt", "secret", "private memory", "private body"):
            self.assertNotIn(private, repr(view))


class DesktopEntryTests(unittest.TestCase):
    def test_remote_and_ssh_displays_are_not_local_desktop_targets(self):
        for display in ("", "example:0", "localhost:10.0", "127.0.0.1:1", ":0; bad"):
            with self.subTest(display=display):
                self.assertIsNone(desktop.local_display({"DISPLAY": display}))
        for ssh_key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
            self.assertIsNone(desktop.local_display({"DISPLAY": ":0", ssh_key: "present"}))
        for display in (":0", ":0.0", "unix:0", "unix:00.1"):
            self.assertEqual(desktop.local_display({"DISPLAY": display}), ":0")

    def test_manual_desktop_accepts_local_and_ssh_forwarded_displays_with_distinct_locks(self):
        self.assertEqual(desktop.desktop_display({"DISPLAY": "unix:10.0"}), ":10")
        for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
            for display in ("localhost:10.0", "127.0.0.1:10", "[::1]:010.1"):
                with self.subTest(key=key, display=display):
                    env = {"DISPLAY": display, key: "present"}
                    self.assertEqual(desktop.desktop_display(env), "localhost:10")
                    self.assertIsNone(desktop.local_display(env))
        self.assertEqual(desktop.desktop_display({"DISPLAY": "localhost:11.0", "SSH_CLIENT": "set"}),
                         "localhost:11")

    def test_ssh_cannot_select_host_desktop_or_arbitrary_network_displays(self):
        for display in ("", ":0", "unix:0.0", "host:10.0", "localhost.example:10", "localhost:10; bad",
                        "localhost:10.0\n", "localhost:59536", "127.0.0.1:-1"):
            with self.subTest(display=display):
                self.assertIsNone(desktop.desktop_display({"SSH_CONNECTION": "set", "DISPLAY": display}))
        self.assertIsNone(desktop.desktop_display({"DISPLAY": "localhost:10.0"}))

    @unittest.skipUnless(sys.platform == "linux", "Linux desktop only")
    def test_ssh_without_forwarding_reports_how_to_open_the_desktop(self):
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, {"SSH_CLIENT": "set"}, clear=True), \
                mock.patch.object(os, "getuid", return_value=1000), \
                mock.patch.object(os, "geteuid", return_value=1000), \
                contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as exit_status:
            desktop.main(["--root", "unused"])
        self.assertEqual(exit_status.exception.code, 2)
        self.assertIn("ssh -X", stderr.getvalue())

    @unittest.skipUnless(sys.platform == "linux", "Linux abstract Unix sockets are required")
    def test_duplicate_session_lock_releases_on_close(self):
        scope = "test-" + str(os.getpid())
        first = desktop.acquire_session_lock(scope)
        self.assertIsNotNone(first)
        try:
            self.assertIsNone(desktop.acquire_session_lock(scope))
        finally:
            first.close()
        replacement = desktop.acquire_session_lock(scope)
        self.assertIsNotNone(replacement)
        replacement.close()


class DesktopWidgetTests(unittest.TestCase):
    def setUp(self):
        if sys.platform == "linux" and not os.environ.get("DISPLAY"):
            self.skipTest("A graphical display is required for the optional Tk smoke test")
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("The optional operating-system Tk package is unavailable")
        try:
            self.window = tk.Tk()
        except tk.TclError:
            self.skipTest("The optional graphical display is unavailable")
        self.window.withdraw()

    def test_home_status_staleness_and_close_do_not_mutate_core(self):
        class Poller:
            closed = False

            def start(self):
                pass

            def refresh(self):
                pass

            def take_latest(self):
                return None

            def close(self):
                self.closed = True

        poller = Poller()
        app = desktop.ReefDesktop(self.window, poller)
        self.addCleanup(app.close)
        self.assertEqual(app.current_page, "Conversations")
        self.assertIn("Messaging is not connected yet", app.conversation_message.get())
        app.apply_update({"connected": True, "snapshot": desktop.snapshot_view(response())})
        self.assertEqual(app.connection.get(), "Connected to Core")
        rows = app.member_table.get_children()
        self.assertEqual(len(rows), 1)
        self.assertEqual(app.member_table.item(rows[0], "values")[0], "Aster")
        app.apply_update({"connected": False, "snapshot": None})
        self.assertIn("last received state", app.connection.get())
        self.assertEqual(len(app.member_table.get_children()), 1)
        app.show_page("Core status")
        self.assertEqual(app.current_page, "Core status")
        app.close()
        app.close()
        self.assertTrue(poller.closed)


class RecoverySummaryTests(unittest.TestCase):
    def test_operator_sees_capacity_and_capture_alerts_without_chat_details(self):
        raw = response()
        raw["result"]["service"]["chat_storage"] = {"alert": True, "admission_closed": True,
                                                    "message": "Private conversation"}
        raw["result"]["recovery"] = {"unconfirmed_exports": 2, "export_blocked": "recovery_staging_capacity"}
        viewed = desktop.snapshot_view(raw)
        alerts = desktop.system_alerts_view(viewed)["alerts"]
        levels = {item["code"]: item["severity"] for item in alerts}
        self.assertEqual(levels["chat_storage_pressure"], "danger")
        self.assertEqual(levels["recovery_export_unconfirmed"], "warning")
        self.assertEqual(levels["recovery_export_blocked"], "warning")
        self.assertNotIn("Private conversation", str(viewed))

    def test_recovery_pressure_shows_occupancy_and_peak_without_a_readiness_claim(self):
        status = {"local_export": "local_staging_only", "external_coverage": "expired",
                  "repository_storage_bytes": 7 << 20, "next_publication_peak_bytes": 20 << 20,
                  "storage_alert": True, "receipt_storage_alert": True, "last_attempt_reason": "capture_busy_timeout"}
        view = desktop.recovery_view(status)
        self.assertIn("7.00 MiB", view["summary"])
        self.assertIn("20.00 MiB", view["summary"])
        self.assertIn("timed out", view["summary"])
        self.assertFalse(view["backup_operational"])
        alerts = desktop.system_alerts_view({"recovery": status})["alerts"]
        self.assertIn("recovery_storage_pressure", {item["code"] for item in alerts})

    def test_summary_separates_export_coverage_and_readiness(self):
        view = desktop.recovery_view({
            "state": "local_staging_only", "local_export": "local_staging_only",
            "external_coverage": "verified", "recovery_readiness": "established",
            "backup_operational": True, "last_local_capture_ns": 5,
        })
        self.assertEqual(view["local_export"], "local_staging_only")
        self.assertEqual(view["external_coverage"], "verified")
        self.assertEqual(view["recovery_readiness"], "not_established")
        self.assertFalse(view["backup_operational"])
        self.assertIn("Local export: local_staging_only", view["summary"])
        self.assertIn("External coverage: verified", view["summary"])
        self.assertIn("Recovery readiness: not established", view["summary"])
        self.assertIn("not operational", view["summary"])
        absent = desktop.recovery_view({"state": "not_configured"})
        self.assertEqual(absent["external_coverage"], "not_attached")
        self.assertEqual(absent["recovery_readiness"], "not_established")
        self.assertIn("Off-host backup is optional", absent["summary"])
        alerts = desktop.system_alerts_view({"recovery": absent})["alerts"]
        self.assertFalse(any(item["code"].startswith("recovery_") for item in alerts))
        for payload in ({}, {"external_coverage": "unrecognized"}, {"external_coverage": []}):
            unknown = desktop.recovery_view(payload)
            self.assertEqual(unknown["external_coverage"], "unknown")
            self.assertNotIn("No repository attached", unknown["summary"])


class ConnectionAndFallbackViewTests(unittest.TestCase):
    def test_empty_snapshot_has_no_default_model_field(self):
        view = desktop.snapshot_view(response())
        self.assertNotIn("default_model", view)
        self.assertEqual(view["connections"], [])
        self.assertIsNone(view["default_connection"])
        self.assertEqual(desktop.connections_summary_label(view), "Model connections: none configured")

    def test_legacy_default_model_payload_key_is_ignored(self):
        payload = response()
        payload["result"]["default_model"] = {"state": "not_configured", "reason": "model_not_configured"}
        view = desktop.snapshot_view(payload)
        self.assertNotIn("default_model", view)
        self.assertEqual(desktop.connections_summary_label(view), "Model connections: none configured")

    def test_configured_connections_summarize_without_default_model_framing(self):
        payload = response()
        payload["result"]["connections"] = [
            {
                "connection_id": "anthropic", "provider": "Anthropic", "protocol": "anthropic",
                "auth_method": "api_credentials", "model": "claude-opus-5-5",
                "credential": {"state": "ready", "source": "saved", "ready": True},
                "api_key": "reef-test-secret-never-exposed",
            },
            {
                "connection_id": "local-ollama", "provider": "Ollama", "protocol": "openai-chat",
                "auth_method": "none", "model": "llama3.2",
                "credential": {"state": "ready", "source": "none", "ready": True},
            },
        ]
        payload["result"]["default_connection"] = "anthropic"
        view = desktop.snapshot_view(payload)
        self.assertEqual(len(view["connections"]), 2)
        self.assertNotIn("api_key", view["connections"][0])
        summary = desktop.connections_summary_label(view)
        self.assertIn("Model connections: 2 configured (2 ready)", summary)
        self.assertIn("anthropic (Anthropic/claude-opus-5-5)", summary)
        self.assertIn("local-ollama (Ollama/llama3.2)", summary)
        self.assertIn("Optional fallback for new members: anthropic", summary)
        self.assertNotIn("Default model", summary)
        self.assertNotIn("reef-test-secret-never-exposed", summary)

    def test_accounts_use_provider_neutral_copy_and_redact_credentials(self):
        self.assertEqual(desktop.OAUTH_SIGN_IN_BUTTON, "Sign in with OpenAI OAuth")
        self.assertEqual(desktop.ACCOUNT_SECTION_NOTICE,
                         "Manage model connections and optional OpenAI OAuth accounts.")
        payload = response()
        payload["result"]["connections"] = [
            {
                "connection_id": "deepseek-flash", "provider": "DeepSeek", "protocol": "deepseek-responses",
                "auth_method": "api_credentials", "model": "deepseek-flash",
                "credential": {"state": "auth_required", "source": "", "ready": False},
            }
        ]
        payload["result"]["members"][0]["connection"] = {
            "connection_id": "paid-route", "provider": "DeepSeek",
            "auth_method": "api_credentials", "model": "deepseek-flash",
            "endpoint": "https://api.deepseek.com/responses", "api_key": "reef-test-api-key-value"}
        view = desktop.snapshot_view(payload)
        self.assertEqual(view["members"][0]["connection"], {
            "connection_id": "paid-route", "provider": "DeepSeek",
            "auth_method": "api_credentials", "model": "deepseek-flash"})
        text = desktop.account_connection_copy(view)
        self.assertIn(desktop.ACCOUNT_SECTION_NOTICE, text)
        self.assertIn("deepseek-flash (DeepSeek, deepseek-flash, api_credentials, auth required)", text)
        self.assertIn("`python -B -m reef.core set-api-key --connection <id>` for deepseek-flash, paid-route", text)
        self.assertNotIn("ChatGPT", text)
        self.assertNotIn("reef-test-api-key-value", text)
        self.assertNotIn("api.deepseek.com", text)
        oauth = desktop.account_connection_copy({"connections": [{
            "connection_id": "openai-sub", "provider": "OpenAI",
            "auth_method": "oauth", "model": "gpt-6.1-sol",
            "credential": {"state": "ready", "source": "oauth", "ready": True}}], "members": []})
        self.assertIn("openai-sub (OpenAI, gpt-6.1-sol, oauth, ready)", oauth)
        self.assertIn("optional OpenAI OAuth", oauth)
        self.assertNotIn("set-api-key", oauth)
        self.assertNotIn("ChatGPT", oauth)


if __name__ == "__main__":
    unittest.main()
