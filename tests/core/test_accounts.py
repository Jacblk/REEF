"""Account aliases and member routes preserve identity through the public Core API."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
from unittest import mock
from uuid import uuid4

from reef.brains import ModelStepError
from tests.core import test_runtime as runtime_fixture


class AccountTests(unittest.TestCase):
    reopen = runtime_fixture.CoreRuntimeTests.reopen
    member = runtime_fixture.CoreRuntimeTests.member
    final = staticmethod(runtime_fixture.CoreRuntimeTests.final)

    def setUp(self):
        runtime_fixture.CoreRuntimeTests.setUp(self)
        self.identities = {}
        original_factory = self.factories["model_access_factory"]

        def models(root, **configuration):
            result = original_factory(root, **configuration)
            result.identity = lambda: self.identities.get(Path(root).name)
            result.host_identity = lambda: "urn:uuid:00000000-0000-4000-8000-000000000001"
            return result

        self.factories["model_access_factory"] = models
        self.core = self.reopen()

    def account(self, alias, identity="a" * 64):
        result = self.core.register_account(alias, uuid4().hex)
        account = result["result"]["account"]
        self.identities[account["account_id"]] = {"provider": "openai", "account_identity": identity}
        verified = self.core.verify_account(account["account_id"])
        from tests.core._resource_fixture import observe
        observe(self.core, account["account_id"])
        return verified

    def test_alias_identity_does_not_inherit_another_registration_spending_evidence(self):
        member = self.member()
        registered = self.core.register_account("Separate issued client", uuid4().hex)["result"]["account"]
        account_id = registered["account_id"]
        self.identities[account_id] = {"provider": "openai", "account_identity": "a" * 64}
        verified = self.core.verify_account(account_id)
        self.assertEqual(verified["account_ref"], self.core.member_account(member)["account_ref"])
        bound = self.core.bind_account(
            member, account_id, self.core.member_account(member)["version"], uuid4().hex
        )
        self.assertEqual(bound["status"], "known", bound)
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Require this registration's own evidence.")
        self.assertEqual(result["reason"], "provider_availability_unknown", result)
        self.assertEqual(self.core.resource_snapshot(member)["observations"], [])
        self.assertEqual(self.model_requests, [])

    @unittest.skipUnless(os.name == "nt", "Windows denies replacement while readers hold the file")
    def test_configuration_and_account_updates_tolerate_short_lived_readers(self):
        self.core.register_account("Existing metadata", uuid4().hex)
        for path, update in (
            (self.root / "core.json", lambda: self.core.configure_compaction(policy=None)),
            (self.root / "accounts.json", lambda: self.core.register_account("Next metadata", uuid4().hex)),
        ):
            with self.subTest(file=path.name):
                reader = path.open("rb")
                release = threading.Timer(.1, reader.close)
                release.start()
                try:
                    update()
                finally:
                    release.join()
                    reader.close()

    def test_registration_and_old_receipts_survive_the_former_account_limits(self):
        original = uuid4().hex
        response = self.core.register_account("Original alias", original)
        for index in range(128):
            result = self.core.register_account("Account " + str(index), uuid4().hex)
            self.assertEqual(result["status"], "known", result)
        self.core = self.reopen()
        self.assertEqual(len(self.core.accounts_snapshot()["accounts"]), 130)
        self.assertEqual(self.core.register_account("Original alias", original), response)
        self.assertEqual(self.core.register_account("Another alias", original)["reason"], "operation_conflict")
        self.assertEqual(self.core.account_lookup(original), response)

    def test_legacy_history_moves_only_after_publication_and_crash_duplicates_fold(self):
        from reef.core._impl.accounts import AccountStore
        from reef._foundation import canonical
        folder = self.folder / "legacy-accounts"
        folder.mkdir(mode=0o700)
        registry = AccountStore(folder)
        original, second, third = (uuid4().hex for _ in range(3))
        value = registry.read()
        value["history"] = [{"version": i, "member_id": "a" * 32, "reason": "x" * 504} for i in range(3530)]
        registry.record(value, original, {"test": 1}, {"status": "known", "result": {"completed": True}})
        with os.fdopen(os.open(registry.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                       encoding="ascii") as stream:
            stream.write(canonical(value))
        self.assertGreater(registry.path.stat().st_size, 2_000_000)
        self.assertLess(registry.path.stat().st_size, 2 * 1024**2)
        registry.record(value, second, {"test": 2}, {"status": "known", "result": {"completed": True}})
        registry.write(value)
        self.assertLess(registry.path.stat().st_size, 4096)
        self.assertTrue(registry.receipt(registry.read(), original)["result"]["completed"])
        value = registry.read()
        registry.record(value, third, {"test": 3}, {"status": "known", "result": {"completed": True}})
        with mock.patch("os.replace", side_effect=OSError("interruption")):
            with self.assertRaises(OSError):
                registry.write(value)
        registry = AccountStore(folder)
        self.assertIsNone(registry.receipt(registry.read(), third))
        self.assertEqual([op for op, _ in registry.operations(registry.read())], sorted([original, second]))
        registry.write(value)
        self.assertEqual([op for op, _ in registry.operations(registry.read())], sorted([original, second, third]))

    def test_missing_live_registry_cannot_reset_a_durable_account_history(self):
        self.core.register_account("One", uuid4().hex)
        self.core.register_account("Two", uuid4().hex)
        registry = self.core._accounts
        self.assertTrue(registry.archive.exists())
        registry.path.rename(self.root / "preserved-registry")
        with self.assertRaises(ValueError):
            self.core.register_account("Three", uuid4().hex)
        self.assertFalse(registry.path.exists())

    def test_registration_is_idempotent_without_changing_existing_route(self):
        from tests.core._resource_fixture import default_account_id
        primary = default_account_id(self.core)
        member = self.member(start=False)
        unbound = self.member("Unbound", start=False, bind_account=False)
        self.assertEqual(self.core.member_account(unbound),
                         {"member_id": unbound, "account_id": None, "account_ref": None,
                          "version": 0, "state": "unbound"})
        operation = uuid4().hex
        first = self.core.register_account("Second account", operation)
        self.assertEqual(first["status"], "known")
        self.assertEqual(first, self.core.register_account("Second account", operation))
        self.assertEqual(self.core.register_account("Different", operation)["reason"], "operation_conflict")
        self.assertEqual(self.core.member_account(member)["account_id"], primary)
        self.core = self.reopen()
        self.assertEqual(self.core.account_lookup(operation), first)
        self.assertEqual(len(self.core.accounts_snapshot()["accounts"]), 2)
        self.assertFalse((self.root / "accounts" / first["result"]["account"]["account_id"]).exists())

    @unittest.skipUnless(os.name == "posix", "POSIX credential-directory permissions")
    def test_new_account_directories_are_private_with_a_permissive_umask(self):
        selected = self.core.register_account("Private", uuid4().hex)["result"]["account"]
        old_umask = os.umask(0o022)
        try:
            self.core.account_access(selected["account_id"])
        finally:
            os.umask(old_umask)
        self.assertEqual((self.root / "accounts").stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.root / "accounts" / selected["account_id"]).stat().st_mode & 0o777, 0o700)

    @unittest.skipUnless(os.name == "posix", "POSIX credential-directory permissions")
    def test_account_access_rejects_an_existing_shared_directory(self):
        selected = self.core.register_account("Private", uuid4().hex)["result"]["account"]
        folder = self.root / "accounts"
        folder.mkdir(mode=0o700, exist_ok=True)
        folder.chmod(0o755)
        with self.assertRaises(PermissionError):
            self.core.account_access(selected["account_id"])
        self.assertEqual(folder.stat().st_mode & 0o777, 0o755)
        self.assertFalse((folder / selected["account_id"]).exists())

    def test_malformed_account_metadata_is_rejected_before_routing(self):
        selected = self.account("Private")
        path = self.root / "accounts.json"
        value = json.loads(path.read_text())
        value["accounts"][selected["account_id"]]["canonical_account_id"] = "../foreign"
        path.write_text(json.dumps(value), encoding="ascii")
        with self.assertRaises(ValueError):
            self.core.account_access(selected["account_id"])

    def test_aliases_share_verified_domain_and_two_members_keep_distinct_bindings(self):
        first, second = self.account("First"), self.account("Same provider account")
        self.assertNotEqual(first["account_id"], second["account_id"])
        self.assertEqual(first["account_ref"], second["account_ref"])
        self.assertEqual(first["canonical_account_id"], second["canonical_account_id"])
        members = [self.member("One", start=False, bind_account=False),
                   self.member("Two", start=False, bind_account=False)]
        for member, account in zip(members, (first, second)):
            result = self.core.bind_account(member, account["account_id"], 0, uuid4().hex)
            self.assertEqual(result["status"], "known", result)
        self.core = self.reopen()
        bindings = [self.core.member_account(member) for member in members]
        self.assertEqual({item["member_id"] for item in bindings}, set(members))
        self.assertEqual({item["account_ref"] for item in bindings}, {first["account_ref"]})
        self.assertEqual({item["version"] for item in bindings}, {1})
        self.assertEqual(self.model_requests, [])

    def test_unverified_or_stale_binding_cannot_replace_a_valid_route(self):
        member = self.member(start=False, bind_account=False)
        verified = self.account("Verified")
        unsigned = self.core.register_account("Unverified", uuid4().hex)["result"]["account"]
        self.assertEqual(self.core.bind_account(member, unsigned["account_id"], 0, uuid4().hex)[
            "reason"], "account_not_verified")
        operation = uuid4().hex
        first = self.core.bind_account(member, verified["account_id"], 0, operation)
        self.assertEqual(self.core.bind_account(member, verified["account_id"], 0, operation), first)
        self.assertEqual(self.core.bind_account(member, verified["account_id"], 0, uuid4().hex)[
            "reason"], "stale_account_binding")
        self.assertEqual(self.core.member_account(member)["account_id"], verified["account_id"])

    def test_rebinding_advances_generation_without_erasing_original_operation(self):
        member = self.member()
        operation = uuid4().hex
        self.steps.append(self.final("Original result"))
        original = self.core.brain(member, "run", operation_id=operation, objective="First task")
        self.assertEqual(original["result"]["operation_state"], "completed", original)
        generation = original["result"]["brain"]["generation"]
        selected = self.account("New account")
        rebound = self.core.bind_account(
            member, selected["account_id"], self.core.member_account(member)["version"], uuid4().hex
        )
        self.assertEqual(rebound["status"], "known", rebound)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], generation + 1)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=operation)["result"]["brain"][
            "generation"], generation)

    def test_pending_binding_blocks_dispatch_and_same_operation_recovers(self):
        member = self.member(start=False, bind_account=False)
        selected = self.account("New account")
        operation = uuid4().hex
        original_write = self.core._accounts.write
        writes = []

        def interrupted_write(value):
            writes.append(True)
            if len(writes) == 2:
                raise OSError("Simulated process loss before final account receipt")
            return original_write(value)

        with mock.patch.object(self.core._accounts, "write", interrupted_write):
            with self.assertRaises(OSError):
                self.core.bind_account(member, selected["account_id"], 0, operation)
        self.core = self.reopen()
        self.assertEqual(self.core.member_account(member)["state"], "pending")
        self.assertEqual(self.core.brain(member, "run", operation_id=uuid4().hex, objective="Blocked")[
            "reason"], "account_binding_unresolved")
        self.assertEqual(self.core.bind_account(member, selected["account_id"], 0, operation)["status"], "known")
        self.assertEqual(self.core.member_account(member)["state"], "bound")

    def test_unknown_original_task_blocks_account_rebinding(self):
        from tests.core._resource_fixture import default_account_id
        primary = default_account_id(self.core)
        member = self.member()
        selected = self.account("Another account")

        def lost_reply(request):
            raise ModelStepError("provider_reply_lost", uncertain=True)

        self.steps.append(lost_reply)
        original = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Uncertain task")
        self.assertEqual(original["result"]["operation_state"], "unknown", original)
        denied = self.core.bind_account(
            member, selected["account_id"], self.core.member_account(member)["version"], uuid4().hex
        )
        self.assertEqual(denied["reason"], "active_brain_unresolved")
        self.assertEqual(self.core.member_account(member)["account_id"], primary)

    def test_dispatch_uses_only_the_members_selected_account(self):
        member = self.member()
        selected = self.account("Selected")
        self.core.bind_account(
            member, selected["account_id"], self.core.member_account(member)["version"], uuid4().hex
        )
        self.steps.append(self.final("From selected account"))
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Bound task")
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual([Path(path).name for path in self.oauth_constructions], [selected["account_id"]])

    def test_live_member_cannot_be_rebound_between_model_requests(self):
        member = self.member()
        version = self.core.member_account(member)["version"]
        selected = self.account("Another account")
        started, release = threading.Event(), threading.Event()

        def blocked_response(request):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Test did not release the model fixture")
            return self.final("Finished original task")

        self.steps.append(blocked_response)
        with ThreadPoolExecutor(max_workers=1) as pool:
            original = pool.submit(self.core.brain, member, "run",
                operation_id=uuid4().hex, objective="Active task")
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.core.bind_account(member, selected["account_id"], version, uuid4().hex)[
                    "reason"], "member_busy")
                self.assertEqual(self.core.member_account(member)["version"], version)
            finally:
                release.set()
            self.assertEqual(original.result(5)["result"]["operation_state"], "completed")

    def test_recovering_final_receipt_loss_does_not_repeat_generation_change(self):
        member = self.member()
        version = self.core.member_account(member)["version"]
        selected = self.account("Another account")
        self.steps.append(self.final("Finished task"))
        original = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Settled task")
        generation = original["result"]["brain"]["generation"]
        operation = uuid4().hex
        original_write = self.core._accounts.write
        writes = []

        def interrupted_write(value):
            writes.append(True)
            if len(writes) == 2:
                raise OSError("Simulated final receipt loss")
            return original_write(value)

        with mock.patch.object(self.core._accounts, "write", interrupted_write):
            with self.assertRaises(OSError):
                self.core.bind_account(member, selected["account_id"], version, operation)
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], generation + 1)
        result = self.core.bind_account(member, selected["account_id"], version, operation)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], generation + 1)
        self.assertEqual(len(self.model_requests), 1)
