"""Brain lifecycle integration checks through the public capability Session."""

from pathlib import Path
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import json
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.brains import BrainsAdapter
from reef.members import MembersAdapter
from reef.brains.contracts import BackendResult, BrainConnection, ProtocolRegistry
from reef.brains import AuthRequired, BrainManager
from reef.brains._impl.harness import ReefAgentBackend
from reef.members import MemberRegistry


class ControlledProtocol:
    """A controlled external protocol endpoint, not a fake member registry."""

    capabilities = ("streaming", "usage", "interrupt", "resume", "permissions")

    def __init__(self):
        self.calls = []
        self.mode = "complete"
        self.resume_state = "ready"
        self.auth_checks = 0
        self.respond_output = None
        self.event_count = 1
        self.block = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def open(self, call, emit, guard):
        if not guard("open", {}):
            raise PermissionError("Not authorized")
        self.calls.append(("open", call))
        return BackendResult("ready", session_id="session-" + call.member_id)

    def submit(self, call, prompt, emit, guard):
        self.entered.set()
        if self.block and not self.release.wait(10):
            raise TimeoutError("Controlled endpoint barrier expired")
        if not guard("submit", {"prompt": prompt}):
            raise PermissionError("Not authorized")
        if self.mode == "auth_required":
            self.auth_checks += 1
            return BackendResult("auth_required", session_id=call.session_id, turn_id=call.turn_id)
        self.calls.append(("submit", call, prompt))
        if self.mode == "unknown":
            raise TimeoutError("Sensitive provider diagnostic secret-value")
        if self.mode == "permission":
            emit({"kind": "permission", "request_id": "permission-1", "description": "Read a scoped file",
                  "options": [{"option_id": "allow-once", "kind": "allow_once", "label": "Allow once"},
                              {"option_id": "deny-once", "kind": "reject_once", "label": "Deny"}]})
            return BackendResult("waiting_permission", session_id=call.session_id, turn_id=call.turn_id)
        for index in range(self.event_count):
            emit({"kind": "output", "text": "Reply " + str(index)})
        return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id,
                             usage={"input_tokens": 3, "output_tokens": 2})

    def interrupt(self, call, emit, guard):
        if not guard("interrupt", {}):
            raise PermissionError("Not authorized")
        self.calls.append(("interrupt", call))
        return BackendResult("cancelled", session_id=call.session_id, turn_id=call.turn_id,
                             confirms_turn=True)

    def respond(self, call, request_id, response, emit, guard):
        if not guard("respond", {"request_id": request_id, "response": response}):
            raise PermissionError("Not authorized")
        self.calls.append(("respond", call, request_id, response))
        if self.respond_output is not None:
            emit({"kind": "output", "text": self.respond_output})
        return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id,
                             confirms_turn=True)

    def resume(self, call, emit, guard):
        if not guard("resume", {}):
            raise PermissionError("Not authorized")
        self.calls.append(("resume", call))
        return BackendResult(self.resume_state, session_id=call.session_id, turn_id=call.turn_id,
                             confirms_turn=True)

    def validate(self, connection):
        if connection.protocol != "controlled":
            raise ValueError("Unsupported test protocol")


class BrainManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-brains-manager-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.member_root = self.folder / "members"
        self.brain_root = self.folder / "brains"
        MemberRegistry.provision(self.member_root)
        BrainManager.provision(self.brain_root)
        self.context = Context("operator", "members-local", str(uuid4()))
        self.allowed = True
        self.authorize = lambda *args: self.allowed
        self.members = MemberRegistry(self.member_root, authorize=self.authorize)
        member_session = Session(self.context, [MembersAdapter(self.context, self.members)], authorize=self.authorize)
        created = member_session.execute("members", {"version": 1, "action": "create",
            "operation_id": uuid4().hex, "arguments": {"name": "Fern", "initial_note": "Private seed",
            "storage_bytes": 1048576, "retention_seconds": 3600}})
        self.assertEqual(created["status"], "known", created)
        self.member_id = created["result"]["member"]["member_id"]
        self.backend = ControlledProtocol()
        self.protocols = ProtocolRegistry()
        self.protocols.register("controlled", "1", "reef_loop", self.backend)
        self.connection = BrainConnection("primary", 1, "Example", "api_credentials", "private-credential-reference",
            "controlled", "1", "reef_loop", "remote", model="example-model",
            capabilities=self.backend.capabilities)
        self.managers = []
        self.addCleanup(self.close_managers)
        self.session = self.open_session()

    def close_managers(self):
        self.backend.release.set()
        for manager in self.managers:
            manager.close(wait=True)

    def open_session(self, context=None, connections=None, **options):
        context = context or self.context
        manager = BrainManager(self.brain_root, members=self.members, connections=connections or [self.connection],
            protocols=self.protocols, authorize=self.authorize, **options)
        self.managers.append(manager)
        return Session(context, [BrainsAdapter(context, manager)], authorize=self.authorize)

    def command(self, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if action not in ("read", "events"):
            command["operation_id"] = operation_id or uuid4().hex
        return command

    def bind(self, session=None, **changes):
        return (session or self.session).execute("brains", self.command("bind", {
            "member_id": self.member_id, "connection_id": "primary", "revision": 1,
            "expected_generation": 0, **changes}))

    def wait_state(self, session, expected, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            reply = session.execute("brains", self.command("read", {"member_id": self.member_id}))
            if reply.get("result", {}).get("brain", {}).get("state") in expected:
                return reply
            time.sleep(.01)
        self.fail("Expected brain state " + str(expected) + "; got " + str(reply))

    def open_brain(self, session=None):
        session = session or self.session
        self.assertEqual(self.bind(session)["status"], "known")
        opened = session.execute("brains", self.command("open", {"member_id": self.member_id, "generation": 1}))
        self.assertEqual(opened["status"], "known", opened)
        return self.wait_state(session, {"ready"})

    def test_created_member_binds_once_and_fresh_session_reads_the_same_generation(self):
        bound = self.bind()
        self.assertEqual(bound["status"], "known", bound)
        brain = bound["result"]["brain"]
        self.assertEqual(brain["member_id"], self.member_id)
        self.assertEqual(brain["generation"], 1)
        fresh = self.open_session(Context("operator", "members-local", str(uuid4())))
        read = fresh.execute("brains", self.command("read", {"member_id": self.member_id}))
        self.assertEqual(read["result"]["brain"], brain)
        self.assertEqual(fresh.lookup(bound["operation"])["result"]["brain"], brain)
        self.assertNotIn("private-credential-reference", str(read))
        self.assertNotIn("Private seed", str(read))

    def test_events_require_a_bound_generation_while_member_metadata_remains_readable(self):
        read = self.session.execute("brains", self.command("read", {"member_id": self.member_id}))
        self.assertEqual(read["result"]["brain"]["state"], "unbound")
        events = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 1}))
        self.assertEqual(events["status"], "rejected")
        self.assertEqual(events["reason"], "brain_unbound")

    def test_open_and_submit_complete_then_reconstruct_without_repeating_provider_work(self):
        self.open_brain()
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Hello"})
        submitted = self.session.execute("brains", command)
        self.assertEqual(submitted["status"], "known", submitted)
        completed = self.wait_state(self.session, {"completed"})
        self.assertEqual(completed["result"]["brain"]["usage"], {"input_tokens": 3, "output_tokens": 2})
        before = len(self.backend.calls)
        fresh = self.open_session(Context("operator", "members-local", str(uuid4())))
        self.assertEqual(fresh.lookup(submitted["operation"])["status"], "known")
        self.assertEqual(fresh.execute("brains", command)["status"], "known")
        self.assertEqual(len(self.backend.calls), before)
        events = fresh.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 32}))
        self.assertEqual(events["status"], "known", events)
        self.assertIn("Reply 0", json.dumps(events))
        self.assertNotIn("private-credential-reference", json.dumps(events))

    def test_completed_operation_keeps_its_original_generation_after_rebinding(self):
        self.open_brain()
        submitted = self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "First generation"}))
        self.wait_state(self.session, {"completed"})
        original = self.session.lookup(submitted["operation"])
        rebound = self.bind(expected_generation=1)
        self.assertEqual(rebound["status"], "known", rebound)
        self.assertEqual(rebound["result"]["brain"]["generation"], 2)
        fresh = self.open_session()
        self.assertEqual(fresh.lookup(submitted["operation"])["result"], original["result"])
        stale = fresh.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Old generation"}))
        self.assertEqual(stale["reason"], "stale_generation", stale)

    def test_completed_operation_keeps_its_original_turn_after_a_later_submission(self):
        self.open_brain()
        first = self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "First turn"}))
        self.wait_state(self.session, {"completed"})
        original = self.session.lookup(first["operation"])["result"]
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Second turn"}))
        self.wait_state(self.session, {"completed"})
        self.assertEqual(self.session.lookup(first["operation"])["result"], original)

    def test_unknown_turn_never_resubmits_or_rebinds_to_hide_the_original(self):
        self.open_brain()
        self.backend.mode = "unknown"
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Uncertain"})
        submitted = self.session.execute("brains", command)
        unknown = self.wait_state(self.session, {"unknown"})
        self.assertNotIn("secret-value", json.dumps(unknown))
        before = len(self.backend.calls)
        fresh = self.open_session()
        looked_up = fresh.lookup(submitted["operation"])
        replayed = fresh.execute("brains", command)
        rebound = self.bind(fresh, expected_generation=1)
        self.assertEqual(rebound["status"], "rejected", rebound)
        self.assertEqual(len(self.backend.calls), before)
        self.assertNotIn("secret-value", json.dumps([looked_up, replayed]))
        self.assertEqual(self.wait_state(fresh, {"unknown"})["result"]["brain"]["generation"], 1)

    def test_restart_after_dispatch_keeps_unknown_until_resume_confirms_the_original_turn(self):
        self.open_brain()

        def lose_process(checkpoint):
            if checkpoint == "dispatch_intent":
                raise RuntimeError("Simulated process loss after durable dispatch intent")

        interrupted_session = self.open_session(checkpoint=lose_process)
        command = self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Possibly sent"})
        accepted = interrupted_session.execute("brains", command)
        self.assertEqual(accepted["status"], "known", accepted)
        self.managers[-1].close(wait=True)
        fresh = self.open_session()
        uncertain = self.wait_state(fresh, {"unknown"})
        self.assertEqual(uncertain["result"]["brain"]["turn_id"], command["operation_id"])
        self.assertEqual(fresh.lookup(accepted["operation"])["result"]["operation_state"], "unknown")
        fresh.execute("brains", command)
        self.assertEqual([call[0] for call in self.backend.calls], ["open"])
        resumed = fresh.execute("brains", self.command("resume", {
            "member_id": self.member_id, "generation": 1}))
        self.assertEqual(resumed["status"], "known", resumed)
        self.managers[-1].close(wait=True)
        self.assertEqual(fresh.lookup(resumed["operation"])["result"]["operation_state"], "unknown")
        self.wait_state(fresh, {"unknown"})
        self.assertEqual(fresh.lookup(accepted["operation"])["result"]["operation_state"], "unknown")
        self.backend.resume_state = "completed"
        reconciler = self.open_session()
        recovered = reconciler.execute("brains", self.command("resume", {
            "member_id": self.member_id, "generation": 1}))
        self.assertEqual(recovered["status"], "known", recovered)
        self.wait_state(reconciler, {"completed"})
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "resume", "resume"])
        self.assertEqual(reconciler.lookup(accepted["operation"])["result"]["operation_state"], "completed")

    def test_active_turn_excludes_other_submissions_and_operation_ids_cannot_change_arguments(self):
        self.open_brain()
        self.backend.block = True
        command = self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Only this turn"})
        submitted = self.session.execute("brains", command)
        self.assertEqual(submitted["status"], "known", submitted)
        self.assertTrue(self.backend.entered.wait(3))
        competing = self.open_session()
        duplicate = competing.execute("brains", command)
        self.assertEqual(duplicate["status"], "known", duplicate)
        conflicting = competing.execute("brains", {
            **command, "arguments": {**command["arguments"], "prompt": "Different request"}})
        self.assertEqual(conflicting["reason"], "operation_conflict", conflicting)
        second = competing.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Concurrent turn"}))
        self.assertEqual(second["status"], "rejected", second)
        self.backend.release.set()
        self.wait_state(self.session, {"completed"})
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_explicit_resume_retains_confirmed_running_evidence_after_manager_reconstruction(self):
        self.open_brain()
        self.backend.block = True
        submitted = self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Original held turn"}))
        self.assertTrue(self.backend.entered.wait(3))
        self.backend.resume_state = "running"
        fresh = self.open_session()
        self.wait_state(fresh, {"unknown"})
        resumed = fresh.execute("brains", self.command("resume", {
            "member_id": self.member_id, "generation": 1}))
        self.assertEqual(resumed["status"], "known", resumed)
        self.managers[-1].close(wait=True)
        self.assertEqual(fresh.lookup(resumed["operation"])["result"]["operation_state"], "running")
        read = fresh.execute("brains", self.command("read", {"member_id": self.member_id}))
        self.assertEqual(read["result"]["brain"]["state"], "running")
        self.assertEqual(fresh.lookup(submitted["operation"])["result"]["operation_state"], "running")
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "resume"])

    def test_authentication_required_only_retries_the_original_operation_on_explicit_replay(self):
        self.open_brain()
        self.backend.mode = "auth_required"
        command = self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "After authentication"})
        submitted = self.session.execute("brains", command)
        self.assertEqual(submitted["status"], "known", submitted)
        self.wait_state(self.session, {"auth_required"})
        self.assertEqual(self.backend.auth_checks, 1)
        fresh = self.open_session()
        self.assertEqual(fresh.lookup(submitted["operation"])["result"]["operation_state"], "auth_required")
        fresh.execute("brains", self.command("read", {"member_id": self.member_id}))
        self.assertEqual(self.backend.auth_checks, 1)
        self.assertEqual([call[0] for call in self.backend.calls], ["open"])
        competing = fresh.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Replacement operation"}))
        self.assertEqual(competing["status"], "rejected", competing)
        self.backend.mode = "complete"
        replayed = fresh.execute("brains", command)
        self.assertEqual(replayed["status"], "known", replayed)
        self.wait_state(fresh, {"completed"})
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])
        self.assertEqual(fresh.lookup(submitted["operation"])["result"]["operation_state"], "completed")

    def test_concurrent_sessions_accept_only_one_turn_for_a_member(self):
        self.open_brain()
        self.backend.block = True
        sessions = [self.open_session() for _ in range(4)]
        ready = threading.Barrier(len(sessions))

        def submit(session):
            ready.wait(3)
            return session.execute("brains", self.command("submit", {
                "member_id": self.member_id, "generation": 1, "prompt": "Concurrent request"}))

        with ThreadPoolExecutor(max_workers=len(sessions)) as workers:
            outcomes = list(workers.map(submit, sessions))
        self.assertEqual([item["status"] for item in outcomes].count("known"), 1, outcomes)
        self.assertEqual([item["status"] for item in outcomes].count("rejected"), 3, outcomes)
        self.assertTrue(self.backend.entered.wait(3))
        self.backend.release.set()
        self.wait_state(self.session, {"completed"})
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_capability_absence_rejects_optional_operations_before_dispatch(self):
        limited = replace(self.connection, capabilities=())
        session = self.open_session(connections=[limited])
        self.open_brain(session)
        before = len(self.backend.calls)
        for action, extra in (("resume", {}), ("interrupt", {}),
                              ("respond", {"request_id": "absent", "response": {"cancelled": True}})):
            with self.subTest(action=action):
                reply = session.execute("brains", self.command(action, {
                    "member_id": self.member_id, "generation": 1, **extra}))
                self.assertEqual(reply["status"], "rejected", reply)
        self.assertEqual(len(self.backend.calls), before)

    def test_changed_configuration_cannot_reuse_a_pinned_connection_revision(self):
        self.open_brain()
        drifted = replace(self.connection, model="different-model")
        fresh = self.open_session(connections=[drifted])
        observed = fresh.execute("brains", self.command("read", {"member_id": self.member_id}))
        self.assertEqual(observed["result"]["brain"]["connection"]["model"], "example-model")
        rejected = fresh.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Pinned configuration only"}))
        self.assertEqual(rejected["reason"], "connection_unavailable", rejected)
        self.assertEqual([call[0] for call in self.backend.calls], ["open"])

    def test_stale_binding_generation_and_foreign_member_cannot_dispatch(self):
        self.assertEqual(self.bind()["status"], "known")
        self.assertEqual(self.bind()["status"], "rejected")
        before = len(self.backend.calls)
        future = self.session.execute("brains", self.command("open", {
            "member_id": self.member_id, "generation": 2}))
        self.assertEqual(future["status"], "rejected", future)
        foreign = self.open_session(Context("other-operator", self.context.scope, str(uuid4())))
        for action, arguments in (("read", {"member_id": self.member_id}),
                                  ("open", {"member_id": self.member_id, "generation": 1})):
            self.assertEqual(foreign.execute("brains", self.command(action, arguments))["status"], "rejected")
        self.assertEqual(len(self.backend.calls), before)

    def test_other_scope_cannot_read_member_events_or_operation_references(self):
        self.open_brain()
        submitted = self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Scope private"}))
        self.wait_state(self.session, {"completed"})
        foreign = self.open_session(Context("operator", "other-scope", str(uuid4())))
        for action, arguments in (("read", {"member_id": self.member_id}),
                                  ("events", {"member_id": self.member_id, "generation": 1,
                                              "cursor": 0, "limit": 32})):
            reply = foreign.execute("brains", self.command(action, arguments))
            self.assertEqual(reply["status"], "rejected", reply)
            self.assertIsNone(reply["result"])
        looked_up = foreign.lookup(submitted["operation"])
        self.assertEqual(looked_up["status"], "rejected", looked_up)
        self.assertIsNone(looked_up["result"])
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_member_principal_cannot_grant_itself_a_connection_binding(self):
        member = self.open_session(Context(self.member_id, self.context.scope, str(uuid4())))
        rejected = self.bind(member)
        self.assertEqual(rejected["status"], "rejected", rejected)
        self.assertEqual(self.backend.calls, [])

    def test_api_credentials_and_oauth_use_the_same_protocol_contract(self):
        oauth = replace(self.connection, connection_id="oauth", auth_method="oauth",
                        credential_ref="private-oauth-reference")
        session = self.open_session(connections=[self.connection, oauth])
        bound = self.bind(session, connection_id="oauth")
        self.assertEqual(bound["status"], "known", bound)
        self.assertEqual(bound["result"]["brain"]["connection"]["auth_method"], "oauth")
        opened = session.execute("brains", self.command("open", {"member_id": self.member_id, "generation": 1}))
        self.assertEqual(opened["status"], "known", opened)
        self.wait_state(session, {"ready"})
        submitted = session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Same interface"}))
        self.assertEqual(submitted["status"], "known", submitted)
        completed = self.wait_state(session, {"completed"})
        self.assertNotIn("private-oauth-reference", json.dumps(completed))
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_single_unicode_event_advances_the_bounded_page_cursor(self):
        self.open_brain()
        output = "\U0001f30a" * 2000

        def submit(call, prompt, emit, guard):
            emit({"kind": "output", "text": output})
            return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id)

        self.backend.submit = submit
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "A bounded Unicode event"}))
        self.wait_state(self.session, {"completed"})
        page = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 32}))["result"]
        self.assertEqual(len(page["events"]), 1)
        self.assertEqual(page["events"][0]["text"], output)
        self.assertGreater(page["next_cursor"], 0)
        self.assertFalse(page["has_more"])
        self.assertLess(len(json.dumps(page, ensure_ascii=False).encode("utf-8")), 32768)
        next_page = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": page["next_cursor"], "limit": 32}))["result"]
        self.assertEqual(next_page, {"events": [], "next_cursor": page["next_cursor"], "has_more": False})

    def test_events_are_bounded_pages_and_reads_never_call_the_backend(self):
        self.open_brain()
        self.backend.event_count = 40
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Many events"}))
        self.wait_state(self.session, {"completed"})
        before = len(self.backend.calls)
        cursor = 0
        observed = []
        for _ in range(30):
            page = self.session.execute("brains", self.command("events", {
                "member_id": self.member_id, "generation": 1, "cursor": cursor, "limit": 3}))
            self.assertEqual(page["status"], "known", page)
            value = page["result"]
            self.assertLessEqual(len(value["events"]), 3)
            self.assertGreaterEqual(value["next_cursor"], cursor)
            observed.extend(value["events"])
            cursor = value["next_cursor"]
            if not value["has_more"]:
                break
        else:
            self.fail("Event pagination did not terminate")
        self.assertIn("Reply 39", json.dumps(observed))
        self.assertEqual(len(self.backend.calls), before)
        invalid = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 33}))
        self.assertEqual(invalid["reason"], "invalid_command")

    def test_permission_response_must_match_current_generation_request_and_option(self):
        self.open_brain()
        self.backend.mode = "permission"
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Scoped work"}))
        self.wait_state(self.session, {"waiting_permission"})
        before = len(self.backend.calls)
        base = {"member_id": self.member_id, "generation": 1,
                "request_id": "permission-1", "response": {"option_id": "allow-once"}}
        for change in ({"generation": 2}, {"request_id": "foreign-request"},
                       {"response": {"option_id": "unoffered"}}):
            rejected = self.session.execute("brains", self.command("respond", {**base, **change}))
            self.assertEqual(rejected["status"], "rejected", rejected)
        self.assertEqual(len(self.backend.calls), before)
        command = self.command("respond", base)
        accepted = self.session.execute("brains", command)
        self.assertEqual(accepted["status"], "known", accepted)
        self.wait_state(self.session, {"completed"})
        before = len(self.backend.calls)
        self.assertEqual(self.session.execute("brains", command)["status"], "known")
        stale = self.session.execute("brains", self.command("respond", base))
        self.assertEqual(stale["status"], "rejected", stale)
        self.assertEqual(len(self.backend.calls), before)

    def test_output_after_permission_response_belongs_to_the_original_turn_and_history(self):
        self.open_brain()
        self.backend.mode = "permission"
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Approved task"}))
        self.wait_state(self.session, {"waiting_permission"})
        self.backend.respond_output = "Approved task complete"
        response = self.session.execute("brains", self.command("respond", {
            "member_id": self.member_id, "generation": 1,
            "request_id": "permission-1", "response": {"option_id": "allow-once"}}))
        self.assertEqual(response["status"], "known", response)
        self.wait_state(self.session, {"completed"})
        events = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 32}))
        self.assertIn("Approved task complete", json.dumps(events))
        self.backend.mode = "complete"
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Follow up"}))
        self.wait_state(self.session, {"completed"})
        self.assertEqual(self.backend.calls[-1][1].history, (
            {"role": "user", "content": "Approved task"},
            {"role": "assistant", "content": "Approved task complete"}))

    def test_revoked_authority_is_checked_again_before_external_dispatch(self):
        self.open_brain()
        self.backend.block = True
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Wait"})
        accepted = self.session.execute("brains", command)
        self.assertEqual(accepted["status"], "known", accepted)
        self.assertTrue(self.backend.entered.wait(3))
        self.allowed = False
        self.backend.release.set()
        self.managers[0].close(wait=True)
        self.assertEqual([call[0] for call in self.backend.calls], ["open"])
        denied = self.session.lookup(accepted["operation"])
        self.assertEqual(denied["status"], "rejected")

    def test_interrupt_fences_a_paused_submit_before_its_external_effect(self):
        self.open_brain()
        self.backend.block = True
        submitted = self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Pause before sending"}))
        self.assertTrue(self.backend.entered.wait(3))
        interrupted = self.session.execute("brains", self.command("interrupt", {
            "member_id": self.member_id, "generation": 1}))
        self.assertEqual(interrupted["status"], "known", interrupted)
        self.wait_state(self.session, {"cancelled"})
        self.backend.release.set()
        self.managers[0].close(wait=True)
        observed = self.session.execute("brains", self.command("read", {"member_id": self.member_id}))
        self.assertEqual(observed["result"]["brain"]["state"], "cancelled", observed)
        self.assertEqual(self.session.lookup(submitted["operation"])["result"]["operation_state"], "cancelled")
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "interrupt"])

    def test_revoked_interrupt_does_not_claim_that_the_original_turn_finished(self):
        self.open_brain()
        self.backend.block = True
        submitted = self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Still active"}))
        self.assertTrue(self.backend.entered.wait(3))

        def revoke_before_dispatch(checkpoint):
            if checkpoint == "dispatch_intent":
                self.allowed = False

        controller = self.open_session(checkpoint=revoke_before_dispatch)
        controller.execute("brains", self.command("interrupt", {
            "member_id": self.member_id, "generation": 1}))
        self.managers[-1].close(wait=True)
        self.allowed = True
        original = self.session.lookup(submitted["operation"])
        self.assertEqual(original["result"]["operation_state"], "running", original)
        self.assertEqual(self.bind(expected_generation=1)["status"], "rejected")
        self.backend.release.set()
        self.wait_state(self.session, {"completed"})
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_backend_receives_trusted_context_and_output_replay_is_idempotent(self):
        self.open_brain()

        def submit(call, prompt, emit, guard):
            self.assertEqual(call.context, self.context)
            item = {"kind": "output", "text": "One durable answer", "item_id": "answer-1"}
            emit(item)
            emit(item)
            return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id)

        self.backend.submit = submit
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Produce an answer"}))
        self.wait_state(self.session, {"completed"})
        events = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 32}))
        self.assertEqual([event["text"] for event in events["result"]["events"]], ["One durable answer"])

    def test_conflicting_output_replay_cannot_rewrite_durable_output(self):
        self.open_brain()

        def submit(call, prompt, emit, guard):
            emit({"kind": "output", "text": "Original", "item_id": "answer-1"})
            emit({"kind": "output", "text": "Changed", "item_id": "answer-1"})
            return BackendResult("completed")

        self.backend.submit = submit
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Produce an answer"}))
        self.wait_state(self.session, {"unknown"})
        events = self.session.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 32}))
        self.assertEqual([event["text"] for event in events["result"]["events"]], ["Original"])

    def agent_session(self, model, checkpoint=None):
        root = self.folder / "harness"
        if not root.exists():
            ReefAgentBackend.provision(root)
        backend = ReefAgentBackend(root, model=model, checkpoint=checkpoint,
            sessions=lambda call: Session(Context(call.member_id, call.context.scope,
                call.context.guest_boot), [], authorize=self.authorize))
        protocols = ProtocolRegistry()
        protocols.register("reef_agent", "1", "reef_loop", backend)
        self.protocols = protocols
        self.connection = BrainConnection("primary", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture",
            capabilities=("resume", "interrupt", "usage"))
        return self.open_session()

    def test_agent_resume_after_login_keeps_original_reef_operation(self):
        class Model:
            def __init__(self):
                self.ready = False
            def step(self, **request):
                if not self.ready:
                    raise AuthRequired("credential_expired")
                return {"output": [{"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "Resumed original task"}]}]}
        model = Model()
        session = self.agent_session(model)
        self.open_brain(session)
        submitted = session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Complete my task"}))
        self.wait_state(session, {"auth_required"})
        model.ready = True
        resumed = session.execute("brains", self.command("resume", {
            "member_id": self.member_id, "generation": 1}))
        self.assertEqual(resumed["status"], "known")
        self.wait_state(session, {"completed"})
        self.assertEqual(session.lookup(submitted["operation"])["result"]["operation_state"], "completed")

    def test_agent_restart_after_output_emit_does_not_duplicate_manager_history(self):
        class Model:
            calls = 0
            def step(self, **request):
                self.calls += 1
                return {"output": [{"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "Exactly once"}]}]}
        model = Model()
        def fail_after_emit(event):
            if event == "output_emitted":
                raise RuntimeError("Simulated return-path loss")
        session = self.agent_session(model, fail_after_emit)
        self.open_brain(session)
        submitted = session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "One durable reply"}))
        self.wait_state(session, {"unknown"})
        self.managers[-1].close()
        fresh = self.agent_session(model)
        fresh.execute("brains", self.command("resume", {"member_id": self.member_id, "generation": 1}))
        self.wait_state(fresh, {"completed"})
        events = fresh.execute("brains", self.command("events", {
            "member_id": self.member_id, "generation": 1, "cursor": 0, "limit": 32}))
        self.assertEqual([event["text"] for event in events["result"]["events"]], ["Exactly once"])
        self.assertEqual(model.calls, 1)
        self.assertEqual(fresh.lookup(submitted["operation"])["result"]["operation_state"], "completed")

    def test_agent_interrupt_before_first_backend_journal_blocks_inference(self):
        class Model:
            calls = 0

            def step(self, **request):
                self.calls += 1
                return {"output": [{"type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "Must not run"}]}]}

        model = Model()
        session = self.agent_session(model)
        self.open_brain(session)
        backend = self.protocols.resolve(self.connection)
        submit = backend.submit
        entered, release = threading.Event(), threading.Event()

        def pause_before_journal(call, prompt, emit, guard):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Test barrier expired")
            return submit(call, prompt, emit, guard)

        backend.submit = pause_before_journal
        submitted = session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Cancel before first journal"}))
        try:
            self.assertTrue(entered.wait(5))
            interrupted = session.execute("brains", self.command("interrupt", {
                "member_id": self.member_id, "generation": 1}))
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                observed = session.lookup(interrupted["operation"])
                if observed.get("result", {}).get("operation_state") == "unknown":
                    break
                time.sleep(.01)
            self.assertEqual(observed["result"]["operation_state"], "unknown")
        finally:
            release.set()
        self.wait_state(session, {"cancelled"})
        self.assertEqual(model.calls, 0)
        self.assertEqual(session.lookup(submitted["operation"])["result"]["operation_state"], "cancelled")


if __name__ == "__main__":
    unittest.main()
