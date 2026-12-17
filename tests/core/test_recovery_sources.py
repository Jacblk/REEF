"""Core recovery projections preserve control evidence without private payloads."""

import json
import sqlite3
import time
import unittest
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError
from reef.core import CoreService
from reef.core._impl.recovery_sources import capture_sources
from tests.core import test_runtime as fixtures


class RecoverySourceTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_capture_does_not_enable_optional_stores_or_open_credentials(self):
        before = list(self.oauth_constructions)
        with capture_sources(self.core) as captured:
            self.assertEqual(captured["version"], 1)
            self.assertEqual(captured["conversations"], {"state": "not_enabled"})
            self.assertEqual(captured["service"], {"state": "not_enabled"})
            self.assertEqual(captured["accounts"]["accounts"][0]["account_ref"], "codex:" + "a" * 64)
            self.assertEqual(captured["resources"]["state"], "captured")
            self.assertEqual(captured["autonomy"]["policies"], [])
        self.assertFalse((self.root / "conversations").exists())
        self.assertFalse((self.root / "service").exists())
        self.assertEqual(self.oauth_constructions, before)
        self.assertEqual(self.model_requests, [])

    def test_streamed_core_sections_match_the_original_projection_without_private_payloads(self):
        member = self.member(start=False)
        self.core.open_private(member, uuid4().hex)
        with CoreService(self.core):
            pass
        with capture_sources(self.core) as original:
            expected = {f"{domain}.{name}": rows for domain, data in original.items()
                        if isinstance(data, dict) for name, rows in data.items() if isinstance(rows, list)}
        observed = {}
        def emit(name, row):
            observed.setdefault(name, []).append(row)
        with capture_sources(self.core, emit=emit) as summary:
            for key, rows in expected.items():
                domain, section = key.split(".")
                self.assertEqual(summary[domain][section], len(rows))
                self.assertEqual(observed.get(key, []), rows)
        self.assertNotIn("private-core-refresh", json.dumps(observed))

    def test_unknown_activity_and_autonomy_evidence_remain_attributed(self):
        member = self.member()
        configure = uuid4().hex
        configured = self.core._autonomy.configure(member, {"wake_on": ["message"],
            "not_before_ns": 0, "wake_at_ns": time.time_ns() + 1_000_000_000_000}, 0, configure)
        self.assertEqual(configured["status"], "known")

        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(uncertain)
        original = uuid4().hex
        result = self.core.brain(member, "run", operation_id=original, objective="PRIVATE OBJECTIVE")
        self.assertEqual(result["status"], "known", result)
        before = self.core._resources.lookup(original)["result"]
        with capture_sources(self.core) as captured:
            grant = next(row for row in captured["resources"]["grants"] if row["operation_id"] == original)
            self.assertEqual(grant["state"], "unknown")
            self.assertEqual(grant["member_id"], member)
            self.assertEqual(grant["account_ref"], "codex:" + "a" * 64)
            self.assertEqual(grant["execution_id"], before["execution_id"])
            self.assertEqual(grant["turn_id"], before["turn_id"])
            dispatches = captured["resources"]["dispatches"]
            self.assertTrue(any(row["operation_id"] == original and row["state"] == "unknown"
                                for row in dispatches))
            self.assertTrue(all(row["member_id"] == member for row in dispatches))
            self.assertEqual([row["dispatch_id"] for row in dispatches],
                             [row["dispatch_id"] for row in self.core._resources.dispatches(original)])
            policy = captured["autonomy"]["policies"][0]
            self.assertEqual(policy["policy"]["wake_on"], ["message"])
            self.assertEqual(policy["version"], 1)
            self.assertEqual(captured["autonomy"]["operations"][0]["operation_id"], configure)
            self.assertNotIn("PRIVATE OBJECTIVE", json.dumps(captured))
        self.assertEqual(self.core._resources.lookup(original)["result"], before)

    def test_service_controls_keep_the_exact_original_target(self):
        member = self.member()

        def need_authorization(request):
            raise AuthRequired("credential_required")

        self.steps.append(need_authorization)
        original, stop = uuid4().hex, uuid4().hex
        self.core.brain(member, "run", operation_id=original, objective="PRIVATE CONTROL OBJECTIVE")
        with CoreService(self.core) as service:
            result = service.request("activity_stop", member_id=member, operation_id=stop,
                                     target_operation_id=original)
            self.assertEqual(result["status"], "known", result)
            deadline = time.monotonic() + 3
            while service.request("lookup", operation_id=stop)["result"]["state"] != "settled":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
        with capture_sources(self.core) as captured:
            receipt = next(row for row in captured["service"]["operations"] if row["operation_id"] == stop)
            self.assertEqual(receipt["action"], "activity_stop")
            self.assertEqual(receipt["member_id"], member)
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertNotIn("PRIVATE CONTROL OBJECTIVE", json.dumps(captured))

    def test_pending_account_rebind_keeps_its_brain_operation_but_not_private_claims(self):
        from tests.core._resource_fixture import default_account_id
        account_id = default_account_id(self.core)
        member = self.member(start=False)
        command, brain_operation = uuid4().hex, uuid4().hex
        previous = {"member_id": member, "account_id": account_id, "version": 1, "state": "bound"}
        registry = self.core._accounts.read()
        registry["accounts"][account_id].update(alias="PRIVATE ACCOUNT ALIAS", claims={"email": "PRIVATE EMAIL"})
        registry["bindings"][member] = {**previous, "state": "pending", "pending_operation_id": command}
        # This is the durable shape left by a crash after the binding intent.
        registry["receipts"][command] = {"hash": "b" * 64, "response": {"status": "unknown",
            "reason": "account_binding_unresolved", "result": {"intent": {"previous": previous,
                "generation": 2, "connection_id": "original-connection", "brain_operation_id": brain_operation,
                "future_private_field": "PRIVATE INTENT"}}}}
        self.core._accounts.write(registry)
        with capture_sources(self.core) as captured:
            receipt = next(row for row in captured["accounts"]["operations"] if row["operation_id"] == command)
            self.assertEqual(receipt["member_id"], member)
            self.assertEqual(receipt["response"]["result"]["intent"]["brain_operation_id"], brain_operation)
            self.assertEqual(receipt["response"]["result"]["intent"]["previous"], previous)
            self.assertNotIn("default_account_id", captured["accounts"])
            encoded = json.dumps(captured)
            for secret in ("PRIVATE ACCOUNT ALIAS", "PRIVATE EMAIL", "PRIVATE INTENT"):
                self.assertNotIn(secret, encoded)

    def test_existing_store_loss_is_not_reported_as_not_enabled(self):
        folder = self.root / "autonomy"
        saved = self.root / "autonomy-interrupted"
        folder.rename(saved)
        try:
            with self.assertRaises((ValueError, FileNotFoundError)):
                with capture_sources(self.core):
                    self.fail("Lost enabled custody cannot become an empty snapshot")
        finally:
            saved.rename(folder)

    def test_completed_rebind_keeps_previous_account_and_generation_attribution(self):
        from tests.core._resource_fixture import default_account_id
        member = self.member(start=False)
        account = default_account_id(self.core)
        operation = uuid4().hex
        rebound = self.core.bind_account(
            member, account, self.core.member_account(member)["version"], operation
        )
        self.assertEqual(rebound["status"], "known", rebound)
        with capture_sources(self.core) as captured:
            receipt = next(row for row in captured["accounts"]["operations"] if row["operation_id"] == operation)
            self.assertEqual(receipt["member_id"], member)
            result = receipt["response"]["result"]
            self.assertEqual(result["previous_binding"]["account_id"], account)
            self.assertEqual(result["binding"]["account_id"], account)
            self.assertEqual(result["previous_generation"], rebound["result"]["previous_generation"])
            self.assertEqual(result["generation"], rebound["result"]["generation"])
            self.assertNotIn("PRIVATE ACCOUNT ALIAS", json.dumps(captured))

    def test_all_store_barriers_are_held_until_capture_exits(self):
        self.core.create_group("Private group", uuid4().hex)
        self.core.humans._ensure()
        self.core._decisions._ensure()
        with CoreService(self.core):
            pass
        paths = [self.core.humans.path, self.core._decisions.path,
                 self.core._conversations.path, self.core._autonomy.path,
                 self.core._resources.path, self.root / "service" / "receipts.sqlite3"]
        before = {path: path.read_bytes() for path in paths}
        with capture_sources(self.core):
            for path in paths:
                with self.subTest(path=path.name):
                    db = sqlite3.connect(path, timeout=0)
                    try:
                        with self.assertRaises(sqlite3.OperationalError):
                            db.execute("BEGIN IMMEDIATE")
                    finally:
                        db.close()
        for path in paths:
            self.assertEqual(path.read_bytes(), before[path])
            db = sqlite3.connect(path, timeout=0)
            try:
                db.execute("BEGIN IMMEDIATE")
                db.rollback()
            finally:
                db.close()

    def test_busy_late_source_fails_promptly_and_releases_earlier_barriers(self):
        with CoreService(self.core):
            pass
        writer = sqlite3.connect(self.root / "service" / "receipts.sqlite3", timeout=0)
        writer.execute("BEGIN IMMEDIATE")
        try:
            start = time.monotonic()
            with self.assertRaises(sqlite3.OperationalError):
                with capture_sources(self.core):
                    self.fail("A busy source must not produce a partial capture")
            self.assertLess(time.monotonic() - start, 1)
            db = sqlite3.connect(self.core._resources.path, timeout=0)
            try:
                db.execute("BEGIN IMMEDIATE")
                db.rollback()
            finally:
                db.close()
        finally:
            writer.rollback()
            writer.close()

    def test_message_receipt_and_target_wake_have_separate_explicit_owners(self):
        member = self.member(start=False)
        opened = self.core.open_private(member, uuid4().hex)
        store = self.core._conversations
        original = uuid4().hex
        sent = store.send(store.human_id, opened["result"]["conversation_id"],
                          "PRIVATE PENDING MESSAGE", original)
        self.assertEqual(sent["status"], "known", sent)
        with capture_sources(self.core) as captured:
            conversation = captured["conversations"]
            receipt = next(row for row in conversation["operations"] if row["operation_id"] == original)
            self.assertEqual(receipt["member_id"], store.human_id)
            wake = next(row for row in conversation["wakes"] if row["send_operation_id"] == original)
            self.assertEqual(wake["member_id"], member)
            self.assertEqual(wake["operation_id"], sent["result"]["wake"]["operation_id"])
            self.assertEqual(wake["state"], "pending")
            self.assertNotEqual(receipt["member_id"], wake["member_id"])
            self.assertNotIn("PRIVATE PENDING MESSAGE", json.dumps(captured))

    def test_conflicting_rebind_attribution_fails_closed(self):
        member, other = self.member(start=False), self.member("Other", start=False)
        registry = self.core._accounts.read()
        registry["receipts"][uuid4().hex] = {"hash": "b" * 64, "response": {"status": "known",
            "result": {"binding": {"member_id": member}, "previous_binding": {"member_id": other}}}}
        self.core._accounts.write(registry)
        with self.assertRaises(ValueError):
            with capture_sources(self.core):
                self.fail("A receipt cannot acquire an ambiguous recovery owner")

    def test_dispatch_without_original_grant_fails_closed(self):
        database = sqlite3.connect(self.core._resources.path)
        try:
            database.execute("INSERT INTO dispatches VALUES (?,?,?,?)",
                             (uuid4().hex, uuid4().hex, "model", "unknown"))
            database.commit()
        finally:
            database.close()
        with self.assertRaises(ValueError):
            with capture_sources(self.core):
                self.fail("An orphan dispatch cannot be omitted or assigned a guessed owner")

    def test_group_access_and_original_receipts_survive_without_chat_or_titles(self):
        member = self.member()
        with CoreService(self.core) as service:
            created = service.request("group_create", title="PRIVATE GROUP TITLE", operation_id=uuid4().hex)
            self.assertEqual(created["status"], "known", created)
            group = created["result"]["conversation_id"]
            human_membership = created["result"]["membership_id"]
            invited = service.request("group_manage", conversation_id=group, command="invite",
                                     member_id=member, operation_id=uuid4().hex)
            invitation = invited["result"]["invitation_id"]
            session = self.core.workspace(member, discover=False)
            joined = session.execute("conversations", {"version": 1, "action": "invitation_respond",
                "arguments": {"invitation_id": invitation, "decision": "accept"},
                "operation_id": uuid4().hex})
            self.assertEqual(joined["status"], "known", joined)
            operation = uuid4().hex
            sent = service.request("conversation_send", conversation_id=group,
                membership_id=human_membership, body="PRIVATE MESSAGE PAYLOAD", operation_id=operation)
            self.assertEqual(sent["status"], "known", sent)
            removed = service.request("group_manage", conversation_id=group, command="remove",
                                      member_id=member, operation_id=uuid4().hex)
            self.assertEqual(removed["status"], "known", removed)
            with capture_sources(self.core) as captured:
                metadata = captured["conversations"]
                self.assertEqual(metadata["groups"][0]["conversation_id"], group)
                interval = next(row for row in metadata["memberships"] if row["member_id"] == member)
                self.assertIsNotNone(interval["left_ns"])
                self.assertEqual(interval["membership_id"], joined["result"]["membership_id"])
                self.assertEqual(metadata["invitations"][0]["invitation_id"], invitation)
                original = next(row for row in metadata["operations"] if row["operation_id"] == operation)
                self.assertEqual(original["response"]["result"]["message_id"], sent["result"]["message_id"])
                self.assertEqual(original["response"]["result"]["expires_ns"], sent["result"]["expires_ns"])
                encoded = json.dumps(captured)
                for secret in ("PRIVATE GROUP TITLE", "PRIVATE MESSAGE PAYLOAD", "Private member note",
                               "private-core-credential", "private-core-refresh"):
                    self.assertNotIn(secret, encoded)
                self.assertNotIn("body", metadata)
        self.assertEqual(self.model_requests, [])


if __name__ == "__main__":
    unittest.main()
