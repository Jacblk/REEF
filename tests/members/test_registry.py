"""Member lifecycle behavior through the public capability Session."""

from contextlib import closing
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.members import MembersAdapter
from reef.members import MemberRegistry
from reef.members import LocalRuntime


class MemberRegistryTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="reef-members-")
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name) / "registry"
        MemberRegistry.provision(self.root, max_members=2, capacity_bytes=4 * 1024 * 1024)
        self.context = Context("operator", "members-local", str(uuid4()))
        self.allowed = True
        self.authorize = lambda *args: self.allowed
        self.session = self.open_session()
        self.arguments = {"name": "Fern", "initial_note": "A private beginning.",
                          "storage_bytes": 1024 * 1024, "retention_seconds": 3600}
        self.operation = uuid4().hex

    def open_session(self, context=None, **options):
        context = context or self.context
        backend = MemberRegistry(self.root, authorize=self.authorize, **options)
        return Session(context, [MembersAdapter(context, backend)], authorize=self.authorize)

    def create(self, session=None, operation=None, arguments=None):
        return (session or self.session).execute("members", {
            "version": 1, "action": "create", "operation_id": operation or self.operation,
            "arguments": self.arguments if arguments is None else arguments})

    def test_create_is_durable_and_read_does_not_disclose_initial_state(self):
        created = self.create()
        self.assertEqual(created["status"], "known", created)
        self.assertTrue(self.session.operation_complete(created["operation"], created))
        member = created["result"]["member"]
        self.assertEqual(member["identity_state"], "registered")
        self.assertEqual(member["activity_state"], "not_started")
        fresh = self.open_session(Context("operator", "members-local", str(uuid4())))
        read = fresh.execute("members", {"version": 1, "action": "read",
            "arguments": {"member_id": member["member_id"]}})
        self.assertEqual(read["result"]["member"], member)
        self.assertNotIn("A private beginning.", str(read))
        self.assertEqual(fresh.lookup(created["operation"])["result"]["member"], member)
        self.assertEqual(self.create(fresh)["result"]["member"]["member_id"], member["member_id"])

    def test_private_purge_needs_verified_directory_removal_and_can_be_retried(self):
        member = self.create()["result"]["member"]["member_id"]
        registry = MemberRegistry(self.root, authorize=self.authorize)
        host = Context("operator", "members:" + registry.config["registry_id"], str(uuid4()))
        with patch("shutil.rmtree"):
            self.assertEqual(registry.purge_member_private_state(host, member).status, "unknown")
        self.assertTrue((self.root / "private" / member).is_dir())
        for _ in range(2):
            result = registry.purge_member_private_state(host, member)
            self.assertEqual((result.status, result.result["identity_state"]), ("known", "removed"))
            self.assertFalse((self.root / "private" / member).exists())

    def test_list_pages_only_visible_metadata_without_private_initial_materials(self):
        first = self.create()["result"]["member"]["member_id"]
        second = self.create(operation=uuid4().hex)["result"]["member"]["member_id"]
        def page(session, cursor=""):
            return session.execute("members", {"version": 1, "action": "list",
                "arguments": {"cursor": cursor, "limit": 1}})
        result = page(self.session)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["members"][0]["member_id"], min(first, second))
        following = page(self.session, result["result"]["next_cursor"])
        self.assertEqual(following["result"]["members"][0]["member_id"], max(first, second))
        self.assertEqual(following["result"]["next_cursor"], "")
        self.assertNotIn("A private beginning.", str(result) + str(following))
        foreign = self.open_session(Context("other", "members-local", str(uuid4())))
        self.assertEqual(page(foreign)["result"]["members"], [])
        self.allowed = False
        self.assertEqual(page(self.session)["status"], "rejected")

    def test_conflicting_replay_cannot_change_initial_materials(self):
        first = self.create()
        conflict = self.create(arguments={**self.arguments, "initial_note": "Replacement history"})
        self.assertEqual(conflict["reason"], "operation_conflict")
        self.assertEqual(self.session.lookup(first["operation"])["result"], first["result"])

    def test_other_principal_and_scope_cannot_read_or_claim_original_operations(self):
        first = self.create()
        member_id = first["result"]["member"]["member_id"]
        for context in (Context("other", "members-local", str(uuid4())),
                        Context("operator", "other-scope", str(uuid4()))):
            with self.subTest(context=context):
                foreign = self.open_session(context)
                self.assertEqual(foreign.lookup(first["operation"])["status"], "rejected")
                for action in ("read", "activate"):
                    command = {"version": 1, "action": action, "arguments": {"member_id": member_id}}
                    if action == "activate":
                        command["operation_id"] = uuid4().hex
                    self.assertEqual(foreign.execute("members", command)["reason"], "member_unavailable")

    def test_same_operation_id_in_another_caller_namespace_creates_a_different_member(self):
        first = self.create()
        other = self.open_session(Context("other", "members-local", str(uuid4())))
        second = self.create(other)
        self.assertEqual(second["status"], "known")
        self.assertNotEqual(first["result"]["member"]["member_id"], second["result"]["member"]["member_id"])

    def test_create_replay_does_not_consume_another_slot_and_capacity_is_serialized(self):
        self.create()
        self.create()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.create(self.open_session(), operation=uuid4().hex), range(2)))
        self.assertEqual(sorted(item["status"] for item in results), ["known", "rejected"])
        self.assertEqual(next(item for item in results if item["status"] == "rejected")["reason"],
                         "capacity_unavailable")

    def test_revocation_after_preparation_blocks_commit_and_recovery_rechecks_it(self):
        def checkpoint(event):
            if event == "create_prepared":
                self.allowed = False
        denied = self.create(self.open_session(checkpoint=checkpoint))
        self.assertEqual(denied["status"], "rejected")
        self.assertEqual(self.create()["status"], "rejected")
        self.allowed = True
        pending = self.session.lookup(denied["operation"])
        self.assertEqual(pending["result"]["member"]["identity_state"], "preparing")
        complete = self.create()
        self.assertEqual(complete["result"]["member"]["member_id"], pending["result"]["member"]["member_id"])
        self.assertEqual(complete["result"]["member"]["identity_state"], "registered")

    def test_expired_retention_blocks_first_start_without_erasing_identity(self):
        created = self.create()
        member = created["result"]["member"]
        expired = self.open_session(clock=lambda: member["retention_until_ns"] + 1)
        reply = expired.execute("members", {"version": 1, "action": "activate",
            "operation_id": uuid4().hex, "arguments": {"member_id": member["member_id"]}})
        self.assertEqual(reply["reason"], "retention_expired")
        self.assertEqual(expired.lookup(created["operation"])["result"]["member"]["identity_state"], "registered")

    def test_activity_eligibility_requires_a_live_scoped_read_and_unexpired_identity(self):
        member = self.create()["result"]["member"]
        target, deadline = member["member_id"], member["retention_until_ns"]
        registry = MemberRegistry(self.root, authorize=self.authorize, clock=lambda: deadline - 1)
        self.assertTrue(registry.activity_eligible(self.context, target))
        self.assertFalse(registry.activity_eligible(self.context, target, clock=lambda: deadline))
        stranger = Context("other", self.context.scope, str(uuid4()))
        self.assertFalse(registry.activity_eligible(stranger, target))
        self.assertFalse(registry.activity_eligible(self.context, uuid4().hex))
        self.allowed = False
        self.assertFalse(registry.activity_eligible(self.context, target))
        with patch.object(registry, "authorize", side_effect=OSError("Store offline")) as check:
            with self.assertRaises(OSError):
                registry.activity_eligible(self.context, target)
            check.assert_called_once_with(self.context, "members", "read", {"member_id": target}, None)

    def test_legacy_managed_registration_can_resume_and_activate_after_a_year(self):
        root = self.root.parent / "old-profile"
        MemberRegistry.provision(root, max_retention_seconds=2678400)
        old_time = time.time_ns() - 365 * 86400 * 10**9

        def interrupt(event):
            if event == "create_prepared":
                raise RuntimeError("Lost registration reply")

        old = MemberRegistry(root, authorize=self.authorize, clock=lambda: old_time, checkpoint=interrupt)
        context = Context("operator", "members:" + old.config["registry_id"], str(uuid4()))
        arguments = {**self.arguments, "retention_seconds": 2678400}
        with self.assertRaisesRegex(RuntimeError, "Lost registration reply"):
            old.execute(context, "create", arguments, self.operation)
        standalone = MemberRegistry(root, authorize=self.authorize)
        self.assertEqual(standalone.execute(context, "create", arguments, self.operation).reason, "retention_expired")
        original = standalone.lookup(context, self.operation).result["member"]
        self.assertEqual(original["identity_state"], "preparing")
        managed = MemberRegistry(root, authorize=self.authorize, legacy_managed=True)
        self.assertFalse(managed.activity_eligible(context, original["member_id"]))
        self.assertTrue(managed.inspect_admission(context).result["admissible"])
        del arguments["retention_seconds"]
        created = managed.execute(context, "create", arguments, self.operation)
        member = created.result["member"]
        self.assertEqual(member["member_id"], original["member_id"])
        self.assertIsNone(member["retention_until_ns"])
        operation = uuid4().hex
        result = managed.execute(context, "activate", {"member_id": member["member_id"]}, operation)
        self.assertEqual(result.status, "known")
        deadline = time.monotonic() + 10
        while result.result["operation_state"] != "completed" and time.monotonic() < deadline:
            time.sleep(.02)
            result = managed.lookup(context, operation)
        self.assertEqual(result.result["operation_state"], "completed")
        with patch.object(managed.runtime, "observe", side_effect=AssertionError("Unexpected runtime read")):
            self.assertTrue(managed.activity_eligible(context, member["member_id"]))
        self.assertFalse(standalone.activity_eligible(context, member["member_id"]))
        with managed.recovery_snapshot(context) as backup:
            self.assertEqual(backup["members"][0]["definition"]["retention_until_ns"], original["retention_until_ns"])

    def test_revocation_at_runtime_dispatch_prevents_the_actual_process_start(self):
        created = self.create()
        member_id = created["result"]["member"]["member_id"]
        def revoke(event):
            if event == "reserved":
                self.allowed = False
        runtime = LocalRuntime(self.root / "private", hook=revoke)
        command = {"version": 1, "action": "activate", "operation_id": uuid4().hex,
                   "arguments": {"member_id": member_id}}
        reply = self.open_session(runtime=runtime).execute("members", command)
        self.assertEqual(reply["reason"], "not_authorized", reply)
        self.allowed = True
        original = self.session.lookup(reply["operation"])
        observation = runtime.observe(member_id, original["result"]["member"]["activation_id"])
        self.assertNotIn("process", observation)
        self.assertNotEqual(observation["state"], "completed")

    def test_first_activity_completes_once_and_preserves_member_identity(self):
        created = self.create()
        member_id = created["result"]["member"]["member_id"]
        command = {"version": 1, "action": "activate", "operation_id": uuid4().hex,
                   "arguments": {"member_id": member_id}}
        launched = self.session.execute("members", command)
        self.assertEqual(launched["status"], "known", launched)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            observed = self.open_session().lookup(launched["operation"])
            if observed["result"]["member"]["activity_state"] == "completed":
                break
            time.sleep(0.03)
        self.assertEqual(observed["result"]["member"]["activity_state"], "completed", observed)
        self.assertTrue(self.session.operation_complete(observed["operation"], observed))
        self.assertEqual(self.open_session().execute("members", command)["result"], observed["result"])
        rejected = self.session.execute("members", {**command, "operation_id": uuid4().hex})
        self.assertEqual(rejected["reason"], "first_activity_already_reserved")
        self.assertNotIn(self.arguments["initial_note"], json.dumps(observed))

    def test_active_capacity_is_released_only_by_a_confirmed_completion(self):
        first = self.create()["result"]["member"]["member_id"]
        second = self.create(operation=uuid4().hex)["result"]["member"]["member_id"]
        runtime = LocalRuntime(self.root / "private", worker_delay_seconds=.5)
        session = self.open_session(runtime=runtime)
        def activation(member_id):
            return {"version": 1, "action": "activate", "operation_id": uuid4().hex,
                    "arguments": {"member_id": member_id}}
        original = session.execute("members", activation(first))
        self.assertFalse(session.operation_complete(original["operation"], original))
        other = activation(second)
        self.assertEqual(session.execute("members", other)["reason"], "activity_capacity_unavailable")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if session.lookup(original["operation"])["result"]["member"]["activity_state"] == "completed":
                break
            time.sleep(.02)
        admitted = self.session.execute("members", other)
        self.assertEqual(admitted["status"], "known", admitted)
        while time.monotonic() < deadline:
            observed = self.session.lookup(admitted["operation"])
            if observed["result"]["member"]["activity_state"] == "completed":
                break
            time.sleep(.02)
        self.assertEqual(observed["result"]["member"]["activity_state"], "completed")

    def test_read_with_operation_id_and_caller_supplied_identity_are_rejected(self):
        for arguments in ({**self.arguments, "member_id": uuid4().hex},
                          {**self.arguments, "path": "elsewhere"}):
            self.assertEqual(self.create(arguments=arguments)["reason"], "invalid_command")
        reply = self.session.execute("members", {"version": 1, "action": "read",
            "operation_id": uuid4().hex, "arguments": {"member_id": uuid4().hex}})
        self.assertEqual(reply["reason"], "invalid_command")

    def test_first_activity_accepts_utf8_seed_beyond_the_ascii_escape_budget(self):
        arguments = {**self.arguments, "initial_note": "🙂" * 4000}
        created = self.create(arguments=arguments)
        self.assertEqual(created["status"], "known", created)
        member_id = created["result"]["member"]["member_id"]
        launched = self.session.execute("members", {"version": 1, "action": "activate",
            "operation_id": uuid4().hex, "arguments": {"member_id": member_id}})
        self.assertEqual(launched["status"], "known", launched)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            observed = self.session.lookup(launched["operation"])
            if observed["result"]["operation_state"] == "completed":
                break
            time.sleep(.03)
        self.assertEqual(observed["result"]["operation_state"], "completed")
        with closing(sqlite3.connect(self.root / "private" / member_id / "private.sqlite")) as db:
            observation = json.loads(db.execute("SELECT value FROM observations").fetchone()[0])
        self.assertEqual(observation["initial_state"]["note"], arguments["initial_note"])

    def test_empty_display_name_and_initial_note_carry_non_binding_provenance(self):
        for invalid in ("   ", "bad\nname", "\x00"):
            with self.subTest(invalid=invalid):
                refused = self.create(operation=uuid4().hex, arguments={**self.arguments, "name": invalid})
                self.assertEqual(refused["status"], "rejected")
                self.assertEqual(refused["reason"], "invalid_name")
        created = self.create(operation=uuid4().hex, arguments={
            "name": "", "initial_note": "", "storage_bytes": 1024 * 1024, "retention_seconds": 3600})
        self.assertEqual(created["status"], "known", created)
        member = created["result"]["member"]
        self.assertEqual(member["name"], "")
        self.assertRegex(member["member_id"], r"[0-9a-f]{32}\Z")
        with closing(sqlite3.connect(self.root / "private" / member["member_id"] / "private.sqlite")) as db:
            row = db.execute("SELECT seed FROM meta").fetchone()
        seed = json.loads(row[0])
        self.assertEqual(seed, {
            "note": "",
            "provenance": {
                "source": "creator_initial_note",
                "personal_experience": False,
                "binding": "non_binding",
                "implicit_inheritance": "none",
            },
        })
        self.assertNotIn("operator", json.dumps(seed))


if __name__ == "__main__":
    unittest.main()
