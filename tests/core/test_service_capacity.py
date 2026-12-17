"""A legal local snapshot must fit its transport even at collection limits."""

from contextlib import closing
import json
import sqlite3
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef._foundation import digest
from reef.core import CoreService
from tests.core import test_runtime as fixtures


def frame_size(result):
    reply = {"request_id": "a" * 32, "status": "known", "result": result, "reason": None}
    return len((json.dumps(reply, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"))


class ServiceCapacityTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen

    def _directory(self, count):
        """Load a large authorized inventory without creating any guest or identity files."""
        directory = [{"member_id": f"{i:032x}", "name": "Visible " + str(i),
                      "created_at_ns": 1, "retention_until_ns": None, "storage_bytes": 1048576,
                      "runtime_profile": "fixture"} for i in range(1, count + 1)]
        # The service verifies the immutable original creation before
        # selecting a route, including for unbound synthetic directory rows.
        principal, scope = self.core.context.principal, self.core.context.scope
        receipts = []
        for row in directory:
            op = uuid4().hex
            row["creation_key"] = key = digest([principal, scope, op])
            arguments = {"name": row["name"], "initial_note": "", "storage_bytes": row["storage_bytes"]}
            receipts.append((key, principal, scope, op, "create", digest(arguments), row["member_id"]))
        with closing(sqlite3.connect(self.core.members.path)) as db:
            db.executemany("INSERT INTO members VALUES (?,?,?,?,'registered',NULL)",
                ((row["member_id"], self.core.context.principal, self.core.context.scope,
                  json.dumps(row)) for row in directory))
            db.executemany("INSERT INTO operations VALUES (?,?,?,?,?,?,?,'completed',NULL)", receipts)
            db.commit()
        return directory

    def test_sections_are_independent_and_never_return_private_registration_fields(self):
        registry = self.core._accounts.read()
        next(iter(registry["accounts"].values()))["claims"] = "private proof"
        self.core._accounts.write(registry)
        connect = sqlite3.connect

        def interrupted(path, *args, **kwargs):
            if str(path).endswith("attempts.sqlite3"):
                raise sqlite3.OperationalError("private detail")
            return connect(path, *args, **kwargs)

        with CoreService(self.core) as service, patch("sqlite3.connect", interrupted):
            for action, params in (("snapshot", {}), ("accounts", {}), ("snapshot_page", {"section": "accounts"})):
                view = service.request(action, **params)
                self.assertEqual(view["status"], "known", view.get("reason"))
                self.assertNotIn("private", str(view))
                if action == "snapshot":
                    self.assertIn("login_attempts", view["result"]["snapshot_unavailable"])
                    self.assertTrue(view["result"]["accounts"])

    def test_resource_window_gap_survives_a_second_projection(self):
        source = {"activities": [{"state": "ended"}] * 128, "observations": [],
                  "snapshot_truncated": {"activities": {"available": 129, "returned": 128}}}
        view = CoreService._resource_projection(source)
        self.assertEqual(view["snapshot_truncated"]["activities"]["available"], 129)
        self.assertEqual(view["snapshot_truncated"]["activities"]["returned"], 128)

    def test_a_failed_directory_page_keeps_independent_status_without_partial_member_counts(self):
        from tools.reef_desktop import snapshot_view

        with CoreService(self.core) as service:
            self._directory(33)
            with closing(sqlite3.connect(self.core.members.path)) as db:
                db.execute("UPDATE members SET definition='invalid' WHERE member_id=?", (f"{33:032x}",))
                db.commit()
            view = service.request("snapshot")
            self.assertEqual(view["status"], "known")
            self.assertNotIn("Visible 1", str(view))
            result = view["result"]
            self.assertTrue({"members", "account_bindings", "lifecycle"} <= set(result["snapshot_unavailable"]))
            self.assertNotIn("connections", result["snapshot_unavailable"])
            self.assertIsNone(result["registered_members"])
            self.assertIsNone(snapshot_view(view)["registered_members"])
            self.assertTrue(result["accounts"])
            self.assertEqual(service.request("snapshot_page", section="accounts")["status"], "known")
            self.assertEqual(service.request("snapshot_page", section="members")["status"], "unknown")
            self.assertEqual(service.request("snapshot_page", section="operations")["status"], "known")

    def test_member_pages_disclose_unavailable_lifecycle_and_operation_status(self):
        from tools.reef_desktop import snapshot_view, member_lifecycle_view

        member = fixtures.CoreRuntimeTests.member(self, start=False)
        self.core._decisions._ensure()
        connect = sqlite3.connect

        def unavailable(path, *args, **kwargs):
            if path in {self.core._decisions.path, self.core._decisions.path.as_uri() + "?mode=rw", service._path}:
                raise sqlite3.OperationalError("private detail")
            return connect(path, *args, **kwargs)

        with CoreService(self.core) as service, patch("sqlite3.connect", unavailable):
            summary = service.request("snapshot")
            self.assertEqual(summary["status"], "known", summary.get("reason"))
            self.assertNotIn("private detail", str(summary))
            self.assertIn("operations", summary["result"]["snapshot_unavailable"])
            self.assertIsNone(summary["result"]["cursor"])
            page = service.request("snapshot_page", section="members", item_id=member)
            self.assertEqual(page["status"], "known", page.get("reason"))
            record = page["result"]["items"][0]
            self.assertIn("lifecycle", record["unavailable"])
            self.assertIsNone(record["lifecycle"])
            projected = member_lifecycle_view(snapshot_view(summary)["members"][0])
            self.assertEqual(projected["badge"], "unavailable")
            self.assertIsNone(projected["admissions_closed"])

    def test_resource_observations_warn_beyond_the_first_window_and_preserve_other_gaps(self):
        from tools.reef_desktop import SnapshotPoller, resource_view

        proof = self.core.resource_snapshot()["observations"][0]
        fields = {key: proof[key] for key in ("observed_at_ns", "source", "authorization", "availability",
                                              "valid_for_seconds", "included_only")}
        for index in range(129):
            route = f"{index + 1:032x}"
            if index == 128:
                fields.update(observed_at_ns=time.time_ns() - 95 * 10**9, valid_for_seconds=100)
            self.core._resources.observe("openai:" + "f" * 64, fields, uuid4().hex, route_id=route)
        with CoreService(self.core) as service:
            result = service.request("snapshot")["result"]
            data = result["resources"] = service.request("resources")["result"]
            self.assertEqual(data["snapshot_truncated"]["observations"]["available"], 130)
            page = service.request("snapshot_page", section="observations", item_id=route)["result"]
            self.assertEqual(page["version"], data["section_versions"]["observations"])
            self.assertTrue(page["items"][0]["renewal_due"])
            gap = {"available": 192, "available_in_window": 128, "returned": 78}
            data["snapshot_truncated"]["activities"] = gap
            SnapshotPoller("unused")._fill_windows(service, result)
            projected = resource_view(data)
            self.assertEqual(len(projected["observations"]), 130)
            self.assertTrue(any(row["renewal_due"] and row["route_id"] == route for row in projected["observations"]))
            self.assertEqual(projected["snapshot_truncated"], {"activities": gap})
            self.assertFalse(self.model_requests)

    def test_page_offsets_must_be_valid_for_the_current_section(self):
        with CoreService(self.core) as service:
            version = service.request("accounts")["result"]["version"]
            for cursor in (version + ":900", version + ":" + str(2**63), "malformed"):
                self.assertEqual(service.request("accounts", cursor=cursor)["status"], "rejected")
            page = service.request("snapshot_page", section="accounts")["result"]
            self.assertEqual(service.request("snapshot_page", section="operations",
                                             cursor=page["version"] + ":0")["reason"], "snapshot_changed")

    def test_sections_have_the_same_version_as_their_overview_window(self):
        with CoreService(self.core) as service:
            result = service.request("snapshot")["result"]
            for section in ("accounts", "account_bindings", "connections"):
                page = service.request("snapshot_page", section=section)
                self.assertEqual(page["result"]["version"], result["section_versions"][section])

    def test_visible_member_pages_continue_after_1024_and_reject_changed_order(self):
        with CoreService(self.core) as service:
            directory = self._directory(1025)
            full = service.request("snapshot")
            self.assertEqual(full["status"], "known", full["reason"])
            self.assertLessEqual(frame_size(full["result"]), 131072)
            self.assertEqual(full["result"]["snapshot_truncated"]["members"]["available"], 1025)
            first = service.request("snapshot_page", section="members", limit=2)["result"]
            self.assertEqual(first["available"], 1025)
            self.assertEqual(first["returned"], 2)
            cursor = first["next_cursor"]
            next_page = service.request("snapshot_page", section="members", cursor=cursor, limit=2)
            self.assertEqual(next_page["result"]["items"][0]["member_id"], directory[2]["member_id"])
            last = service.request("snapshot_page", section="members", item_id=directory[-1]["member_id"])
            self.assertEqual(last["result"]["items"][0]["display_name"], "Visible 1025")
            hidden = service.request("snapshot_page", section="members", item_id="f" * 32)
            self.assertEqual(hidden["status"], "rejected")
            with closing(sqlite3.connect(self.core.members.path)) as db:
                db.execute("UPDATE members SET identity_state='removed' WHERE member_id=?",
                           (directory[-1]["member_id"],))
                db.commit()
            self.assertEqual(service.request("snapshot_page", section="members", cursor=cursor)["reason"],
                             "snapshot_changed")

    def _device_registration(self):
        self.core._copilot_python = "unavailable-fixture"
        route = self.core.register_account("Device", uuid4().hex, provider="GitHub-Copilot")
        return route["result"]["account"]["account_id"]

    def test_activity_and_login_pages_include_older_records_by_original_id(self):
        account = self._device_registration()
        with CoreService(self.core) as service:
            for i in range(129):
                op = f"{i + 1:032x}"
                grant = self.core._resources.admit_api_key("e" * 32, op, connection_id="local")
                self.assertEqual(grant["status"], "known", grant)
                self.core._resources.finish(op, "ended")
            result = service.request("resources")["result"]
            self.assertEqual(result["snapshot_truncated"]["activities"]["available"], 129)
            oldest = service.request("snapshot_page", section="activities", item_id=f"{1:032x}")
            self.assertEqual(oldest["result"]["items"][0]["operation_id"], f"{1:032x}")
            attempt = uuid4().hex
            service.request("login_start", allow_plaintext=True, account_id=account, operation_id=attempt)
            for section in ("login_attempts", "operations"):
                page = service.request("snapshot_page", section=section, item_id=attempt)
                self.assertEqual(page["result"]["items"][0]["operation_id"], attempt)
                self.assertNotIn("public_url", str(page))
                self.assertNotIn("outcome", str(page))

    def test_legal_account_and_login_history_keeps_snapshot_transport_available(self):
        account_id = self._device_registration()
        with CoreService(self.core) as service:
            for _ in range(126):
                registered = service.request("account_register", alias="\U0001f600" * 80,
                                             operation_id=uuid4().hex)
                self.assertEqual(registered["status"], "known", registered)
            for _ in range(128):
                operation = uuid4().hex
                service.request("login_start", allow_plaintext=True, account_id=account_id, operation_id=operation)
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

    def test_many_members_sharing_one_registration_have_bounded_complete_binding_pages(self):
        account = self.core.accounts_snapshot()["accounts"][0]
        observed = []
        with CoreService(self.core) as service:
            directory = self._directory(1100)
            current = self.core._accounts.read()
            current["bindings"] = {row["member_id"]: dict(member_id=row["member_id"],
                account_id=account["account_id"], version=1, state="bound") for row in directory}
            self.core._accounts.write(current)
            bindings = self.core.accounts_snapshot()["bindings"]
            self.assertEqual(len(bindings), 1100)
            cursor = ""
            while True:
                result = service.request("accounts", cursor=cursor)["result"]
                self.assertLessEqual(frame_size(result), 131072)
                observed.extend(result["bindings"])
                cursor = result["next_cursor"]
                if not cursor:
                    break
            self.assertEqual(observed, bindings)
        self.assertFalse(self.model_requests)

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
