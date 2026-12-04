"""Display-name changes preserve member identity and private initialization."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.members import LocalRuntime, MemberRegistry, MembersAdapter


class MemberRenameTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-rename-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "members"
        MemberRegistry.provision(self.root, max_members=3, max_active=3, capacity_bytes=3145728)
        self.allowed, self.now = True, time.time_ns()
        self.runtime = LocalRuntime(self.root / "private")
        self.registry = self.open_registry()
        self.context = Context("operator", "members:" + self.registry.config["registry_id"], str(uuid4()))
        self.session = self.open_session()
        self.arguments = {"name": "Original member", "initial_note": "Keep this private note unchanged",
                          "storage_bytes": 1048576, "retention_seconds": 3600}
        self.creation_id = uuid4().hex
        created = self.session.execute("members", {"version": 1, "action": "create",
            "arguments": self.arguments, "operation_id": self.creation_id})
        self.assertEqual(created["status"], "known")
        self.original = created["result"]["member"]
        self.member_id = self.original["member_id"]

    def open_registry(self, **options):
        return MemberRegistry(self.root, authorize=lambda *args: self.allowed, runtime=self.runtime,
                              clock=lambda: self.now, **options)

    def open_session(self, context=None, registry=None):
        context = context or self.context
        return Session(context, [MembersAdapter(context, registry or self.registry)], authorize=lambda *args: True)

    def rename(self, name="gpt-6-astra", *, operation_id=None, session=None, member_id=None):
        return (session or self.session).execute("members", {"version": 1, "action": "rename",
            "arguments": {"member_id": member_id or self.member_id, "name": name},
            "operation_id": operation_id or uuid4().hex})

    def read(self):
        return self.session.execute("members", {"version": 1, "action": "read",
                                               "arguments": {"member_id": self.member_id}})["result"]["member"]

    def test_rename_changes_only_display_metadata_and_never_rewrites_private_binding(self):
        private = self.root / "private" / self.member_id / "private.sqlite"
        original_bytes = private.read_bytes()
        renamed = self.rename()
        self.assertEqual(renamed["status"], "known", renamed)
        self.assertTrue(self.session.operation_complete(renamed["operation"], renamed))
        self.assertEqual(renamed["result"]["member"], {**self.original, "name": "gpt-6-astra"})
        self.assertEqual(self.read(), {**self.original, "name": "gpt-6-astra"})
        self.assertEqual(private.read_bytes(), original_bytes)
        self.assertNotIn(self.arguments["initial_note"], str(renamed))
        fresh = self.open_session(registry=self.open_registry())
        self.assertEqual(fresh.lookup(renamed["operation"])["result"], renamed["result"])

    def test_original_rename_replay_cannot_restore_a_superseded_name(self):
        operation = uuid4().hex
        first = self.rename(operation_id=operation)
        self.rename("gpt-6.1-sol")
        replayed = self.rename(operation_id=operation, session=self.open_session(registry=self.open_registry()))
        self.assertEqual(replayed["result"]["member"]["name"], "gpt-6.1-sol")
        self.assertEqual(self.read()["name"], "gpt-6.1-sol")
        self.assertTrue(self.session.operation_complete(first["operation"], self.session.lookup(first["operation"])))
        self.assertEqual(self.rename("Another name", operation_id=operation)["reason"], "operation_conflict")

    def test_foreign_scope_nonowner_and_member_self_cannot_rename(self):
        for context in (Context("other", self.context.scope, str(uuid4())),
                        Context("operator", "other-scope", str(uuid4())),
                        Context(self.member_id, self.context.scope, str(uuid4()))):
            with self.subTest(context=context):
                self.assertEqual(self.rename(session=self.open_session(context))["status"], "rejected")
        self.allowed = False
        self.assertEqual(self.rename()["reason"], "not_authorized")
        self.allowed = True
        self.assertEqual(self.read(), self.original)

    def test_invalid_names_never_change_member_metadata(self):
        for name in ("", " ", "bad\nname", "bad\x00name", "x" * 81):
            with self.subTest(name=name):
                self.assertEqual(self.rename(name)["status"], "rejected")
                self.assertEqual(self.read(), self.original)

    def test_new_rename_requires_retention_but_old_observation_does_not_extend_it(self):
        operation = uuid4().hex
        original = self.rename(operation_id=operation)
        self.now = self.original["retention_until_ns"]
        self.assertEqual(self.rename("Too late")["reason"], "retention_expired")
        replayed = self.rename(operation_id=operation)
        self.assertEqual(replayed["result"], original["result"])
        self.assertEqual(self.read()["retention_until_ns"], self.original["retention_until_ns"])

    def test_revocation_or_expiration_before_commit_leaves_no_name_change(self):
        for condition in ("permission", "retention"):
            with self.subTest(condition=condition):
                def changed(event):
                    if event == "rename_prepared":
                        if condition == "permission":
                            self.allowed = False
                        else:
                            self.now = self.original["retention_until_ns"]
                session = self.open_session(registry=self.open_registry(checkpoint=changed))
                self.assertEqual(self.rename(session=session)["status"], "rejected")
                self.allowed = True
                self.assertEqual(self.read(), self.original)

    def test_lost_commit_ack_is_recovered_by_the_original_operation(self):
        class Interrupted(BaseException):
            pass

        def interrupted(event):
            if event == "rename_committed":
                raise Interrupted()
        operation = uuid4().hex
        session = self.open_session(registry=self.open_registry(checkpoint=interrupted))
        with self.assertRaises(Interrupted):
            self.rename(operation_id=operation, session=session)
        recovered = self.rename(operation_id=operation, session=self.open_session(registry=self.open_registry()))
        self.assertEqual(recovered["status"], "known")
        self.assertEqual(recovered["result"]["member"]["name"], "gpt-6-astra")
        self.assertTrue(self.session.operation_complete(recovered["operation"], self.session.lookup(recovered["operation"])))

    def test_member_and_capacity_operation_id_conflicts_are_bidirectional(self):
        self.assertEqual(self.rename(operation_id=self.creation_id)["reason"], "operation_conflict")
        operation = uuid4().hex
        self.rename(operation_id=operation)
        for action, arguments in (("create", self.arguments), ("activate", {"member_id": self.member_id})):
            value = self.session.execute("members", {"version": 1, "action": action,
                "arguments": arguments, "operation_id": operation})
            self.assertEqual(value["reason"], "operation_conflict")
        limits = {"max_members": 3, "max_active": 3, "capacity_bytes": 3145728}
        self.assertEqual(self.registry.expand_capacity(self.context, operation_id=operation, **limits).reason,
                         "operation_conflict")
        capacity_operation = uuid4().hex
        self.assertEqual(self.registry.expand_capacity(self.context, operation_id=capacity_operation, **limits).status,
                         "known")
        self.assertEqual(self.rename(operation_id=capacity_operation)["reason"], "operation_conflict")

    def test_renamed_member_can_still_validate_its_original_private_runtime_binding(self):
        local = self.runtime

        class Runtime:
            inspect_prepared = local.inspect_prepared
            started = False

            def start(self, *args, **kwargs):
                self.started = True

            def observe(self, *args):
                return {"state": "completed" if self.started else "not_started"}

        self.rename()
        runtime = Runtime()
        registry = MemberRegistry(self.root, authorize=lambda *args: True, runtime=runtime,
                                  clock=lambda: self.now)
        session = self.open_session(registry=registry)
        activated = session.execute("members", {"version": 1, "action": "activate",
            "arguments": {"member_id": self.member_id}, "operation_id": uuid4().hex})
        self.assertEqual(activated["status"], "known", activated)
        self.assertEqual(activated["result"]["operation_state"], "completed")
        self.assertTrue(runtime.started)
        self.assertEqual(self.rename(operation_id=activated["operation"]["operation_id"])["reason"], "operation_conflict")

    def test_same_operation_with_two_names_has_one_atomic_winner(self):
        operation = uuid4().hex
        def rename(name):
            return self.rename(name, operation_id=operation, session=self.open_session(registry=self.open_registry()))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(rename, ("gpt-6-astra", "gpt-6.1-sol")))
        self.assertEqual(sorted(result["status"] for result in results), ["known", "rejected"])
        accepted = next(result for result in results if result["status"] == "known")
        self.assertEqual(self.read()["name"], accepted["result"]["member"]["name"])


if __name__ == "__main__":
    unittest.main()
