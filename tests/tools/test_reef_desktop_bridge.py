"""Offline unit tests for the REEF Desktop NDJSON stdio bridge."""

import io
import json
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
