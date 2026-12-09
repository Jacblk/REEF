"""A legal local snapshot must fit its transport even at collection limits."""

import json
import time
import unittest
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures


def frame_size(result):
    reply = {"request_id": "a" * 32, "status": "known", "result": result, "reason": None}
    return len((json.dumps(reply, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"))


class ServiceCapacityTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen

    def test_legal_account_and_login_history_keeps_snapshot_transport_available(self):
        with CoreService(self.core) as service:
            for _ in range(127):
                registered = service.request("account_register", alias="\U0001f600" * 80,
                                             operation_id=uuid4().hex)
                self.assertEqual(registered["status"], "known", registered)
            from tests.core._resource_fixture import default_account_id
            account_id = default_account_id(self.core)
            for _ in range(128):
                operation = uuid4().hex
                service.request("login_start", account_id=account_id, operation_id=operation)
                deadline = time.monotonic() + 2
                while service.request("login_status", operation_id=operation)["result"]["state"] in {"starting", "waiting"}:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.001)
            result = service.request("snapshot")["result"]
            self.assertLessEqual(frame_size(result), 131072)
            self.assertTrue(result["snapshot_truncated"])
            self.assertEqual(result["snapshot_truncated"]["login_attempts"]["available_in_window"], 128)
            self.assertTrue(all("outcome" not in item for item in result["operations"]))
            self.assertEqual(service.request("login_status", operation_id=operation)["result"]["operation_id"], operation)
            accounts, cursor = [], ""
            while True:
                page = service.request("accounts", cursor=cursor)
                self.assertEqual(page["status"], "known", page)
                self.assertLessEqual(frame_size(page["result"]), 131072)
                accounts.extend(page["result"]["accounts"])
                cursor = page["result"]["next_cursor"]
                if not cursor:
                    break
            self.assertEqual(len({item["account_id"] for item in accounts}), 128)

    def test_projection_prioritizes_active_attempts_and_discloses_omitted_counts(self):
        accounts = [{"account_id": f"{index:032x}", "alias": "\U0001f600" * 80,
                     "state": "verified", "account_ref": "openai:" + "a" * 64,
                     "canonical_account_id": f"{index:032x}"} for index in range(128)]
        members = [{"member_id": f"{index:032x}", "display_name": "\U0001f600" * 80,
                    "identity_state": "registered", "brain_state": "running", "habitat_state": "running"}
                   for index in range(128)]
        pending = [{"operation_id": f"{index:032x}", "account_id": f"{index:032x}",
                    "state": "waiting", "reason": None, "created_at_ns": 1,
                    "updated_at_ns": 2, "expires_at_ns": 300000000001} for index in range(128)]
        original = {"service": {"state": "ready"}, "members": members,
                    "accounts": accounts, "account_bindings": [], "login_attempts": pending,
                    "operations": [], "conversations": [], "conversations_available": False,
                    "cursor": {"epoch": "b" * 32, "after": 1}}
        projected = CoreService._snapshot_projection(original)
        self.assertLessEqual(frame_size(projected), 131072)
        self.assertEqual(projected["login_attempts"], pending)
        for name, omitted in projected["snapshot_truncated"].items():
            self.assertEqual(omitted["available_in_window"], len(original[name]))
            self.assertEqual(omitted["returned"], len(projected[name]))
            self.assertLess(omitted["returned"], omitted["available_in_window"])
        self.assertEqual(len(original["accounts"]), 128)
