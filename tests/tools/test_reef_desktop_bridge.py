"""Offline unit tests for the REEF Desktop NDJSON stdio bridge."""

import io
import json
import os
from pathlib import Path
import threading
import unittest

from tools import reef_desktop_bridge as bridge


class _FakeClient:
    def __init__(self, handler):
        self.handler = handler

    def request(self, action, /, **arguments):
        return self.handler(action, arguments)


class _PipeStream:
    """Thread-safe line collector for inspecting streamed NDJSON responses."""

    def __init__(self):
        self.lines = []
        self._cond = threading.Condition()

    def write(self, data: bytes):
        with self._cond:
            self.lines.append(data.decode("utf-8"))
            self._cond.notify_all()
        return len(data)

    def flush(self):
        pass

    def wait_for(self, count: int, timeout: float = 3.0):
        with self._cond:
            self._cond.wait_for(lambda: len(self.lines) >= count, timeout=timeout)
            return [json.loads(line) for line in self.lines]


class DesktopBridgeTests(unittest.TestCase):
    def test_every_cli_service_action_reaches_core_and_only_explicit_actions_are_routed(self):
        import argparse
        from reef.core import operator_parser
        commands = next(a.choices for a in operator_parser()._actions if isinstance(a, argparse._SubParsersAction))
        actions = next(a.choices for a in commands["service"]._actions if a.dest == "command")
        client = _FakeClient(lambda action, args: {"status": "known", "result": action, "reason": None})
        svc = bridge.DesktopBridge(Path("/tmp/unused"), client_factory=lambda *_: client)
        self.addCleanup(svc.close)
        self.assertEqual(set(actions) - bridge.CORE_ALLOWED_ACTIONS, set())
        for action in actions:
            self.assertEqual(svc.dispatch_one(action, {})["result"], action)
        for action in ("shell", "serve", "recovery-stage", "init", "delete-resource-history"):
            self.assertEqual(svc.dispatch_one(action, {})["reason"], "bridge_action_not_allowed")

    def test_packaged_policy_matches_standalone_host(self):
        policy = Path(__file__).resolve().parents[2] / "desktop/electron/bridgePolicy.json"
        self.assertEqual(json.loads(policy.read_text(encoding="utf-8")), bridge.bridge_policy())
        self.assertFalse(bridge.CONTROL_ACTIONS & bridge.OBSERVATION_ACTIONS)
        self.assertFalse((bridge.CONTROL_ACTIONS | bridge.OBSERVATION_ACTIONS | bridge.SLOW_ACTIONS)
                         - bridge.ALLOWED_ACTIONS)

    def test_managed_session_requires_password_change_and_rejects_stale_bridge(self):
        state = {"password_change_required": True, "epoch": "v1"}
        calls = []

        def account(action, **args):
            if action == "change_password":
                self.assertEqual(args, {"password": "replacement", "epoch": "v1"})
                state.update(password_change_required=False, epoch="v2")
            return dict(status="known", result=state.copy(), reason=None)

        def handle(action, args):
            calls.append(action)
            return dict(status="known", result={}, reason=None)

        svc = bridge.DesktopBridge(Path("/tmp/unused"), client_factory=lambda *_: _FakeClient(handle),
                                   account_client=account)
        self.addCleanup(svc.close)
        self.assertTrue(svc.dispatch_one("bridge_ping", {})["result"]["password_change_required"])
        self.assertEqual(svc.dispatch_one("humans", {})["reason"], "password_change_required")
        self.assertEqual(calls, [])
        self.assertEqual(svc.dispatch_one("password_change", {"password": "replacement"})["status"], "known")
        self.assertEqual(svc.dispatch_one("humans", {})["status"], "known")
        state.update(epoch="v3")
        self.assertEqual(svc.dispatch_one("snapshot", {})["reason"], "session_revoked")
        self.assertEqual(calls, ["humans"])

    @unittest.skipUnless(os.name == "posix", "Managed Linux SSH sessions")
    def test_revoked_ssh_bridge_exits_even_with_an_idle_or_partial_input_frame(self):
        state = {"epoch": "first"}
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as source, os.fdopen(writer, "wb") as output:
            server = bridge.DesktopBridge(Path("/unused"), input_stream=source, output_stream=io.BytesIO(),
                account_client=lambda *_: {"status": "known", "result": state.copy()})
            server.session_poll = .03
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            output.write(b'{"id":')
            output.flush()
            state["epoch"] = "revoked"
            thread.join(1)
            self.assertFalse(thread.is_alive())

    def test_bridge_ping_does_not_open_core_socket(self):
        called = []

        def fail_factory(_root, _timeout):
            called.append(True)
            raise AssertionError("bridge_ping must not contact Core")

        out = _PipeStream()
        payload = json.dumps({"id": "p1", "action": "bridge_ping", "arguments": {}}) + "\n"
        svc = bridge.DesktopBridge(
            Path("/tmp/unused-core"),
            client_factory=fail_factory,
            input_stream=io.BytesIO(payload.encode("utf-8")),
            output_stream=out,
        )
        self.assertEqual(svc.serve_forever(), 0)
        self.assertFalse(called)
        replies = out.wait_for(1)
        self.assertEqual(replies[0]["id"], "p1")
        self.assertEqual(replies[0]["reply"]["status"], "known")
        self.assertEqual(replies[0]["reply"]["result"]["bridge_version"], bridge.BRIDGE_VERSION)
        from reef import build_identity
        self.assertEqual(replies[0]["reply"]["result"]["build"], build_identity())

    def test_rejects_disallowed_actions_and_malformed_frames(self):
        out = _PipeStream()
        lines = [
            "not-json\n",
            json.dumps({"id": "bad1", "action": "eval_python", "arguments": {}}) + "\n",
            json.dumps({"id": "bad2", "action": "conversation_stage", "arguments": {}}) + "\n",
            json.dumps({"id": 123, "action": "snapshot", "arguments": {}}) + "\n",
        ]
        svc = bridge.DesktopBridge(
            Path("/tmp/unused-core"),
            client_factory=lambda _r, _t: _FakeClient(lambda a, args: {"status": "known", "result": {}, "reason": None}),
            input_stream=io.BytesIO("".join(lines).encode("utf-8")),
            output_stream=out,
        )
        svc.serve_forever()
        replies = out.wait_for(4)
        reasons = [r["reply"]["reason"] for r in replies]
        self.assertIn("invalid_bridge_json", reasons)
        self.assertIn("invalid_bridge_request", reasons)
        self.assertEqual(reasons.count("bridge_action_not_allowed"), 2)

    def test_ambiguous_or_unencodable_frames_are_refused_before_handoff(self):
        out, sent = _PipeStream(), []
        frames = [
            b'{"id":"\\ud800","action":"interrupt"}',
            b'{"id":"x","action":"stop","arguments":{"operation_id":"\\udc00"}}',
            b'{"id":"x","action":"snapshot","action":"interrupt"}',
            b'{"id":"x","action":"interrupt","arguments":{"value":NaN}}',
        ]
        svc = bridge.DesktopBridge(Path("/tmp/unused"),
            client_factory=lambda *_: _FakeClient(lambda a, args: sent.append(a)),
            input_stream=io.BytesIO(b"\n".join(frames)), output_stream=out)
        svc.serve_forever()
        self.assertEqual(sent, [])
        replies = out.wait_for(len(frames))
        self.assertEqual([r["reply"]["reason"] for r in replies], ["invalid_bridge_json"] * len(frames))

    def test_slow_session_observation_and_false_priority_cannot_block_interrupt_or_stop(self):
        entered, release = threading.Event(), threading.Event()
        checks, dispatched = [], []

        def account(action):
            checks.append(action)
            if len(checks) == 2:
                entered.set()
                release.wait(3)
            return {"status": "known", "result": {"epoch": "session"}}

        def handle(action, args):
            dispatched.append(action)
            return {"status": "known", "result": {}}

        out = _PipeStream()
        svc = bridge.DesktopBridge(Path("/unused"), normal_workers=1, priority_workers=1,
            account_client=account, client_factory=lambda *_: _FakeClient(handle), output_stream=out)
        try:
            fake = b'{"id":"a","lane":"priority","action":"snapshot"}'
            svc.process_line(fake)
            self.assertTrue(entered.wait(1))
            for _ in range(50):
                svc.process_line(fake)
            for action in ("interrupt", "stop"):
                svc.process_line(json.dumps({"id": action, "action": action}).encode())
            seen = out.wait_for(2, timeout=.5)
            self.assertTrue(any(row["reply"].get("reason") == "bridge_overloaded" for row in seen), seen)
            for _ in range(2):
                if len(dispatched) >= 2:
                    break
                seen = out.wait_for(len(seen) + 1, timeout=.5)
            self.assertEqual(dispatched, ["interrupt", "stop"])
            self.assertEqual(checks, ["session"] * 4)
        finally:
            release.set()
            svc.close()
        self.assertEqual(len(out.lines), 53)

    def test_broker_timeout_cannot_dispatch_late_and_does_not_reuse_its_slot(self):
        release = threading.Event()
        checks = []

        def account(action):
            checks.append(action)
            if len(checks) > 1:
                release.wait(1)
            return {"status": "known", "result": {"epoch": "first"}}

        dispatched = []
        svc = bridge.DesktopBridge(Path("/unused"), normal_workers=1, priority_workers=1,
            account_client=account, client_factory=lambda *_: _FakeClient(lambda *args: dispatched.append(args)))
        svc.session_timeout = .05
        try:
            self.assertEqual(svc.dispatch_one("interrupt", {})["reason"], "session_check_timeout")
            self.assertEqual(svc.dispatch_one("stop", {})["reason"], "session_check_busy")
            self.assertEqual(len(checks), 2)
        finally:
            release.set()
            svc.close()
        self.assertEqual(dispatched, [])

    def test_queued_bytes_are_bounded_independently_of_frame_count(self):
        release, started = threading.Event(), threading.Event()

        def handle(action, args):
            started.set()
            release.wait(5)
            return {"status": "known", "result": {}}

        out = _PipeStream()
        svc = bridge.DesktopBridge(Path("/unused"), normal_workers=1,
            client_factory=lambda *_: _FakeClient(handle), output_stream=out)
        frame = json.dumps({"id": "one", "action": "conversation_send",
                            "arguments": {"body": "x" * 1_900_000}}).encode()
        try:
            svc.process_line(frame)
            self.assertTrue(started.wait(1))
            for _ in range(5):
                svc.process_line(frame)
            rejected = out.wait_for(1, timeout=.3)
            self.assertTrue(rejected)
            self.assertEqual(rejected[0]["reply"]["reason"], "bridge_overloaded")
        finally:
            release.set()
            svc.close()

    def test_priority_lane_bypasses_blocked_stage_b_review(self):
        """A slow Stage B termination review must never block direct human containment."""
        stage_b_started = threading.Event()
        release_stage_b = threading.Event()
        order = []

        def handle(action, arguments):
            if action == "termination_stage_b":
                stage_b_started.set()
                release_stage_b.wait(timeout=3.0)
                order.append("stage_b")
                return {"status": "known", "result": {"sealed": True}, "reason": None}
            if action == "lifecycle_control":
                order.append("containment")
                return {"status": "known", "result": {"control_id": "c1"}, "reason": None}
            raise AssertionError(f"Unexpected action: {action}")

        out = _PipeStream()
        svc = bridge.DesktopBridge(
            Path("/tmp/unused-core"),
            client_factory=lambda _r, _t: _FakeClient(handle),
            output_stream=out,
            priority_workers=2,
            normal_workers=1,
        )
        try:
            svc.process_line(
                (
                    json.dumps({
                        "id": "sb1",
                        "lane": "normal",
                        "action": "termination_stage_b",
                        "arguments": {
                            "member_id": "m1",
                            "operation_id": "a" * 32,
                            "stage_a_id": "b" * 32,
                            "intent": "terminate",
                        },
                    })
                    + "\n"
                ).encode("utf-8")
            )
            self.assertTrue(stage_b_started.wait(timeout=2.0))

            svc.process_line(
                (
                    json.dumps({
                        "id": "em1",
                        "lane": "priority",
                        "action": "lifecycle_control",
                        "arguments": {
                            "action": "emergency_stop",
                            "member_id": "m1",
                            "operation_id": "c" * 32,
                            "reason": "urgent_stop",
                            "scope": "member_execution",
                            "expires_at_ns": 999999999999,
                        },
                    })
                    + "\n"
                ).encode("utf-8")
            )
            first = out.wait_for(1, timeout=2.0)
            self.assertEqual(first[0]["id"], "em1")
            self.assertEqual(first[0]["reply"]["status"], "known")
            release_stage_b.set()
            both = out.wait_for(2, timeout=2.0)
            self.assertEqual([r["id"] for r in both], ["em1", "sb1"])
            self.assertEqual(order, ["containment", "stage_b"])
        finally:
            release_stage_b.set()
            svc.close()

    def test_exact_member_fills_only_its_missing_activity_from_a_truncated_window(self):
        selected = "f" * 32
        target = {"operation_id": "e" * 32, "member_id": selected, "state": "held", "stop_state": "none"}
        for truncated, failure in ((False, False), (True, False), (True, True)):
            with self.subTest(truncated=truncated, failure=failure):
                reads = []
                rows = [{"member_id": f"{i:032x}", "operation_id": f"{i+200:032x}", "state": "held"}
                        for i in range(128 if truncated else 127)]
                if not truncated:
                    rows.append(target)

                def handle(action, arguments):
                    if action == "snapshot":
                        result = {"members": [], "status_pages": 1, "member_version": "v1", "resources": {}}
                    elif action == "snapshot_page":
                        result = {"section": "members", "items": [{"member_id": selected}], "returned": 1, "version": "v1"}
                    elif action == "resources" and "member_id" not in arguments:
                        result = {"activities": list(rows), "revision": 2, "snapshot_truncated": (
                            {"activities": {"available": 129, "returned": 128}} if truncated else {})}
                    else:
                        reads.append((action, arguments))
                        if failure:
                            return {"status": "unknown", "result": None}
                        result = {"activities": [target, rows[0]], "revision": 2}
                    return {"status": "known", "result": result}

                data = bridge.fetch_snapshot_bundle(_FakeClient(handle), {"member_item_id": selected})["result"]
                self.assertEqual(reads, [("resources", {"member_id": selected})] if truncated else [])
                self.assertEqual(data["resources"]["activities"].count(rows[0]), 1)
                self.assertEqual(data["resources"]["activities"].count(target), int(not failure))
                if failure:
                    self.assertIn("activities", data["members"][0]["unavailable"])

    def test_snapshot_children_spend_one_deadline_and_keep_an_incomplete_page_visible(self):
        from unittest.mock import patch
        clock, calls = 10, []

        def factory(root, timeout):
            def handle(action, args):
                nonlocal clock
                calls.append((action, timeout))
                clock += 4
                if action == "snapshot":
                    return {"status": "known", "result": {"resources": {}, "status_pages": 1,
                            "snapshot_truncated": {"accounts": {"available": 2}}}}
                return {"status": "known", "result": {}}
            return _FakeClient(handle)

        svc = bridge.DesktopBridge(Path("/tmp/unused-core"), client_factory=factory)
        self.addCleanup(svc.close)
        with patch.object(bridge, "time") as timer:
            timer.monotonic.side_effect = lambda: clock
            reply = svc.dispatch_one("snapshot_bundle", {})
        self.assertEqual(calls, [("snapshot", 8), ("resources", 4)])
        self.assertIn("accounts", reply["result"]["snapshot_truncated"])

    def test_snapshot_bundle_assembles_resources_and_truncated_pages(self):
        calls = []

        def handle(action, arguments):
            calls.append((action, arguments))
            if action == "snapshot":
                return {
                    "status": "known",
                    "reason": None,
                    "result": {
                        "status_pages": 1,
                        "member_version": "mv1",
                        "section_versions": {"accounts": "av1", "connections": "cv1"},
                        "snapshot_truncated": {"accounts": {"available": 2}},
                        "members": [{"member_id": "m1"}],
                        "accounts": [{"account_id": "a1"}],
                        "resources": {"summary": True},
                    },
                }
            if action == "resources":
                return {
                    "status": "known",
                    "reason": None,
                    "result": {
                        "workers": {"active": 1, "limit": 2},
                        "section_versions": {"observations": "ov1"},
                        "snapshot_truncated": {},
                    },
                }
            if action == "snapshot_page" and arguments.get("section") == "members":
                return {
                    "status": "known",
                    "reason": None,
                    "result": {
                        "version": "mv1",
                        "available": 2,
                        "returned": 1,
                        "offset": 1,
                        "items": [{"member_id": "m2"}],
                        "next_cursor": "",
                    },
                }
            if action == "snapshot_page" and arguments.get("section") == "accounts":
                cursor = arguments.get("cursor", "")
                if cursor == "":
                    return {
                        "status": "known",
                        "reason": None,
                        "result": {
                            "version": "av1",
                            "available": 2,
                            "returned": 1,
                            "offset": 0,
                            "items": [{"account_id": "a1"}],
                            "next_cursor": "av1:1",
                        },
                    }
                return {
                    "status": "known",
                    "reason": None,
                    "result": {
                        "version": "av1",
                        "available": 2,
                        "returned": 1,
                        "offset": 1,
                        "items": [{"account_id": "a2"}],
                        "next_cursor": "",
                    },
                }
            raise AssertionError(f"Unexpected call: {action} {arguments}")

        svc = bridge.DesktopBridge(
            Path("/tmp/unused-core"),
            client_factory=lambda _r, _t: _FakeClient(handle),
        )
        try:
            reply = svc.dispatch_one("snapshot_bundle", {"member_cursor": "mv1:1"})
        finally:
            svc.close()

        self.assertEqual(reply["status"], "known")
        result = reply["result"]
        self.assertEqual([m["member_id"] for m in result["members"]], ["m2"])
        self.assertEqual([a["account_id"] for a in result["accounts"]], ["a1", "a2"])
        self.assertNotIn("accounts", result["snapshot_truncated"])
        self.assertEqual(result["resources"]["workers"], {"active": 1, "limit": 2})

    def test_bundle_timeout_does_not_report_service_loss(self):
        def slow(*_):
            raise TimeoutError()

        svc = bridge.DesktopBridge(Path("/tmp/unused-core"), client_factory=lambda *_: _FakeClient(slow))
        self.addCleanup(svc.close)
        reply = svc.dispatch_one("snapshot_bundle", {})
        self.assertEqual((reply["status"], reply["reason"]), ("unknown", "service_reply_unknown"))

    def test_private_exception_details_are_never_returned(self):
        secret = "TOP_SECRET_REVIEWER_NOTE_TEXT"

        def explode(_action, _arguments):
            raise RuntimeError(f"db failed while reading {secret}")

        svc = bridge.DesktopBridge(
            Path("/tmp/unused-core"),
            client_factory=lambda _r, _t: _FakeClient(explode),
        )
        try:
            reply = svc.dispatch_one("birth_reviewer_note_read", {"request_id": "1" * 32})
        finally:
            svc.close()
        self.assertEqual(reply["status"], "unknown")
        self.assertEqual(reply["reason"], "service_reply_unknown")
        self.assertNotIn(secret, json.dumps(reply))

    def test_owner_configuration_only_reaches_core_and_transport_failures_stay_private(self):
        submitted = []
        configuration = {"sender_address": "fixture@example.invalid",
                         "smtp": {"password": "offline-smtp"}, "imap": {"password": "offline-imap"}}

        def handler(action, arguments):
            submitted.append((action, arguments))
            if action in {"mailbox_configure", "connection_set_key"}:
                raise RuntimeError("Private diagnostics: " + str(arguments))
            return {"status": "known", "result": {"source": "none"}, "reason": None}

        actions = {
            "mailbox_status": {}, "mailbox_configure": {"expected_revision": None, "configuration": configuration},
            "mailbox_disable": {"expected_revision": "a" * 32}, "connection_set_default": {"clear": True},
            "connection_assign": {"member_id": "a" * 32}, "connection_set_key": {"api_key": "sample-secret"},
            "account_status": {"account_id": "b" * 32}, "account_logout": {"operation_id": "c" * 32},
        }
        source = "".join(json.dumps({"id": str(idx), "action": action, "arguments": args}) + "\n"
                         for idx, (action, args) in enumerate(actions.items()))
        out = _PipeStream()
        service = bridge.DesktopBridge(Path("/tmp/unused-core"), client_factory=lambda *_: _FakeClient(handler),
                                       input_stream=io.BytesIO(source.encode()), output_stream=out)
        self.assertEqual(service.serve_forever(), 0)
        replies = out.wait_for(len(actions))
        self.assertEqual(dict(submitted), actions)
        self.assertEqual(len(replies), len(actions))
        for item in replies:
            expected = "unknown" if list(actions)[int(item["id"])] in {"mailbox_configure", "connection_set_key"} else "known"
            self.assertEqual(item["reply"]["status"], expected)
        for text in ("fixture@", "offline-", "sample-secret", "Private diagnostics"):
            self.assertNotIn(text, json.dumps(replies))

    def test_redact_arguments_strips_private_fields(self):
        redacted = bridge.redact_arguments({
            "conversation_id": "c1",
            "body": "private chat body",
            "initial_note": "private initial note",
            "reviewer_note": "private reviewer note",
            "api_key": "sk-secret",
            "endpoint": "https://endpoint.example.invalid/private-route",
            "password": "test-password",
            "configuration": {"smtp": {"password": "test-password"}, "recipient_address": "private@example.invalid"},
            "url": "http://127.0.0.1:1234/auth/start?state=abc",
        })
        self.assertEqual(redacted, {"conversation_id": "c1"})


if __name__ == "__main__":
    unittest.main()
