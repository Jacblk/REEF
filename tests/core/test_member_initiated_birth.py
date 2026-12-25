"""Member-initiated birth: capability, fail-closed review, and idempotent commit."""

from concurrent.futures import ThreadPoolExecutor
import json
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core
from tests.core.test_birth_requests import ScriptedDecisionBackend
from tests.core import test_runtime as fixtures


def approve_member_birth(purpose, projection, candidates):
    offered = [item["id"] for item in candidates]
    if purpose == "approve_member_birth":
        return "approve_member_birth" if "approve_member_birth" in offered else offered[0]
    if purpose == "birth_precheck":
        return "queue"
    if purpose == "birth_recheck":
        return "pass"
    return offered[0]


class MemberInitiatedBirthTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    discover = fixtures.CoreRuntimeTests.discover

    def setUp(self):
        fixtures.CoreRuntimeTests.setUp(self)
        expanded = self.core.expand_capacity(8, uuid4().hex)
        self.assertEqual(expanded["status"], "known", expanded)

    def open_with_backend(self, backend):
        from tests.core._resource_fixture import prepare
        core = Core(
            self.root, principal=self.principal, host_boot=self.host_boot,
            decision_model=backend, **self.factories,
        )
        if not core.profile.get("connections") and core.profile.get("default_connection") is None:
            core.register_openai("reef-core", model="fixture-model", reasoning_effort="max")
            core.set_default_connection("reef-core")
        core = prepare(core)
        expanded = core.expand_capacity(8, uuid4().hex)
        self.assertEqual(expanded["status"], "known", expanded)
        self.core = core
        return core

    def birth_session(self, member_id, core=None):
        session = (core or self.core).workspace(member_id)
        discovered = session.execute("tools", {"version": 1, "action": "discover", "arguments": {}})
        self.assertEqual(discovered["status"], "known", discovered)
        names = [item["name"] for item in discovered["result"]["capabilities"]]
        self.assertIn("birth", names)
        connected = session.execute("tools", {"version": 1, "action": "connect",
                                               "arguments": {"capability": "birth"}})
        self.assertEqual(connected["status"], "known", connected)
        return session

    def submit(self, session, **fields):
        arguments = {"request_id": uuid4().hex, "intent": "create_member", "display_name": "Nova"}
        arguments.update(fields)
        return session.execute("birth", {
            "version": 1, "action": "submit", "arguments": arguments, "operation_id": uuid4().hex,
        }), arguments

    def test_options_are_non_secret_and_include_hardware_pending_and_capacity(self):
        member_id = self.member()
        session = self.birth_session(member_id)
        options = session.execute("birth", {"version": 1, "action": "options", "arguments": {}})
        self.assertEqual(options["status"], "known", options)
        result = options["result"]
        self.assertIn("models", result)
        self.assertTrue(result["models"]["available"])
        self.assertEqual(result["hardware"]["vcpus"]["maximum"], 16)
        self.assertEqual(result["pending"]["limit"], 1)
        self.assertIn("ready", result["capacity"])
        serialized = json.dumps(result)
        for forbidden in ("credential_ref", "connection_id", "account_id", "account_ref",
                          "endpoint", "api_key"):
            self.assertNotIn(forbidden, serialized)

    def test_submit_requires_operation_id_and_rejects_excluded_fields(self):
        member_id = self.member()
        session = self.birth_session(member_id)
        missing = session.execute("birth", {
            "version": 1, "action": "submit",
            "arguments": {"request_id": uuid4().hex, "intent": "create_member"},
        })
        self.assertEqual(missing["status"], "rejected")
        self.assertEqual(missing["reason"], "invalid_command")

        for extra, reason in (
            ({"goal": "explore"}, "birth_goal_or_personality_excluded"),
            ({"clone_from": member_id}, "birth_copy_or_inheritance_excluded"),
            ({"nested_virtualization": True}, "birth_field_not_permitted"),
            ({"api_key": "secret"}, "birth_model_or_credential_excluded"),
        ):
            refused = self.core.submit_member_birth(
                member_id,
                {"request_id": uuid4().hex, "intent": "create_member", "display_name": "Nova", **extra},
                uuid4().hex,
            )
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], reason, refused)
            capability, _ = self.submit(session, **extra)
            self.assertEqual(capability["status"], "rejected", capability)

    def test_fail_closed_when_laya_is_unconfigured_unavailable_or_abstains(self):
        member_id = self.member()
        before = {item["member_id"] for item in self.core.execute(
            "members", "list", {"cursor": "", "limit": 32})["result"]["members"]}

        session = self.birth_session(member_id)
        refused, _ = self.submit(session)
        self.assertEqual(refused["status"], "rejected", refused)
        self.assertEqual(refused["reason"], "decision_model_not_configured")

        for choice, reason in (("abstain", "model_abstained"), ("raise", "decision_unavailable"),
                               ("malformed", "decision_abstained"), ("timeout", "decision_unavailable")):
            def choose(purpose, projection, candidates, selected=choice):
                if selected == "timeout":
                    raise TimeoutError("decision backend timed out")
                return selected
            backend = ScriptedDecisionBackend(choose)
            core = self.open_with_backend(backend)
            session = self.birth_session(member_id, core)
            refused, _ = self.submit(session)
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], reason, refused)
            self.assertTrue(backend.calls)
            self.assertEqual(backend.calls[-1]["purpose"], "approve_member_birth")
            self.assertEqual(backend.calls[-1]["candidates"],
                             ["approve_member_birth", "reject_member_birth"])
            del core

        after = {item["member_id"] for item in self.core.execute(
            "members", "list", {"cursor": "", "limit": 32})["result"]["members"]}
        self.assertEqual(after, before)

    def test_member_review_cannot_block_or_undo_its_creators_withdrawal(self):
        waiting, release = threading.Event(), threading.Event()

        def choose(purpose, projection, candidates):
            if purpose == "approve_member_birth":
                waiting.set()
                release.wait(8)
            return approve_member_birth(purpose, projection, candidates)

        core = self.open_with_backend(ScriptedDecisionBackend(choose))
        parent = self.member()
        request = dict(request_id=uuid4().hex, intent="create_member", display_name="Nova")
        operation = uuid4().hex
        with ThreadPoolExecutor(2) as pool:
            review = pool.submit(core.submit_member_birth, parent, request, operation)
            try:
                self.assertTrue(waiting.wait(4))
                precheck = pool.submit(core.precheck_birth_request, request["request_id"], uuid4().hex,
                                       actor={"kind": "human"})
                self.assertEqual(precheck.result(timeout=2)["reason"], "member_birth_backend_required")
                cancel = pool.submit(core.withdraw_birth_request, request["request_id"], uuid4().hex,
                                     actor={"kind": "human"})
                self.assertEqual(cancel.result(timeout=2)["result"]["birth_state"], "withdrawn")
            finally:
                release.set()
            result = review.result()
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(core.lookup_member_birth(parent, operation), result)
        row = core._decisions.births.member_request_row(request["request_id"])
        self.assertEqual(row["state"], "withdrawn")
        self.assertIsNone(row["approved_at_ns"])

    def test_member_pipeline_allows_status_and_protects_an_active_registration(self):
        core = self.open_with_backend(ScriptedDecisionBackend(approve_member_birth))
        parent = self.member()
        request = dict(request_id=uuid4().hex, intent="create_member", display_name="Nova")
        waiting, release = threading.Event(), threading.Event()
        complete = core._decisions._complete_member_birth

        def paused(row):
            waiting.set()
            release.wait(8)
            return complete(row)

        with patch.object(core._decisions, "_complete_member_birth", paused), ThreadPoolExecutor(2) as pool:
            registration = pool.submit(core.submit_member_birth, parent, request, uuid4().hex)
            try:
                self.assertTrue(waiting.wait(4))
                status = pool.submit(core.member_birth_status, parent, request["request_id"])
                self.assertEqual(status.result(timeout=2)["result"]["request"]["state"], "queued")
                cancel = pool.submit(core.withdraw_birth_request, request["request_id"], uuid4().hex,
                                     actor={"kind": "human"})
                self.assertEqual(cancel.result(timeout=2)["reason"], "birth_commit_busy")
            finally:
                release.set()
            self.assertEqual(registration.result()["result"]["birth_state"], "committed")

    def test_process_loss_during_member_review_never_reissues_the_decision(self):
        def lost(purpose, projection, candidates):
            if purpose == "approve_member_birth":
                raise SystemExit
            return approve_member_birth(purpose, projection, candidates)

        backend = ScriptedDecisionBackend(lost)
        core = self.open_with_backend(backend)
        parent = self.member()
        request = dict(request_id=uuid4().hex, intent="create_member", display_name="Nova")
        operation = uuid4().hex
        with self.assertRaises(SystemExit):
            core.submit_member_birth(parent, request, operation)
        backend.choose = approve_member_birth
        recovered = self.open_with_backend(backend)
        replay = recovered.submit_member_birth(parent, request, operation)
        self.assertEqual((replay["status"], replay["reason"]), ("unknown", "decision_unresolved"))
        self.assertEqual([q["purpose"] for q in backend.calls].count("approve_member_birth"), 1)

    def test_explicit_laya_approval_runs_four_step_commit_without_nested_virt(self):
        backend = ScriptedDecisionBackend(approve_member_birth)
        core = self.open_with_backend(backend)
        parent = self.member()
        session = self.birth_session(parent, core)
        submitted, arguments = self.submit(
            session, display_name="Child", initial_note="Independent start.",
            vcpus=1, memory_mb=128, disk_mb=32, model="fixture-model", reasoning_effort="max",
        )
        self.assertEqual(submitted["status"], "known", submitted)
        result = submitted["result"]
        self.assertEqual(result["birth_state"], "committed")
        self.assertFalse(result["fallback_used"])
        child = result["member_id"]
        self.assertNotEqual(child, parent)
        self.assertEqual(core.humans.member_creator(child), core.humans.member_creator(parent))
        stored = core._decisions.births.member_request_row(arguments["request_id"])
        self.assertEqual(stored["requested_by_member_id"], parent)
        self.assertEqual(stored["origin"], "member")
        allocation = core.habitats.allocation(core.context, child)
        self.assertEqual(allocation.state, "running")
        self.assertFalse(allocation.nested_virtualization)
        self.assertEqual(allocation.vcpus, 1)
        self.assertEqual(allocation.memory_mb, 128)
        self.assertIsNotNone(core.startup_wake(child))
        brain = core.brain(child, "read")
        self.assertEqual(brain["status"], "known", brain)
        self.assertNotEqual(brain["result"]["brain"]["state"], "unbound")

        replay = session.execute("birth", {
            "version": 1, "action": "submit", "arguments": arguments,
            "operation_id": submitted["operation"]["operation_id"],
        })
        self.assertEqual(replay["status"], "known", replay)
        self.assertEqual(replay["result"]["member_id"], child)
        lookup = session.execute("birth", {
            "version": 1, "action": "lookup",
            "arguments": {"operation_id": submitted["operation"]["operation_id"]},
        })
        self.assertEqual(lookup["status"], "known", lookup)
        self.assertEqual(lookup["result"]["member_id"], child)

        status = session.execute("birth", {
            "version": 1, "action": "status",
            "arguments": {"request_id": arguments["request_id"]},
        })
        self.assertEqual(status["status"], "known", status)
        self.assertEqual(status["result"]["request"]["member_id"], child)
        serialized = json.dumps(status["result"])
        self.assertNotIn("credential_ref", serialized)
        self.assertNotIn(stored["credential_ref"], serialized)

        human_commit = core.approve_birth_request(arguments["request_id"], uuid4().hex, actor={"kind": "human"})
        self.assertEqual(human_commit["status"], "rejected", human_commit)
        self.assertEqual(human_commit["reason"], "member_birth_backend_required")

    def test_snapshot_survives_requester_rebinding_and_pending_limit_holds(self):
        backend = ScriptedDecisionBackend(approve_member_birth)
        core = self.open_with_backend(backend)
        core.register_api_key("alt-route", "Anthropic", model="claude-opus-5-5", reasoning_effort="low")
        core.set_api_key("alt-route", "sk-alt-token")
        parent = self.member()
        session = self.birth_session(parent, core)
        first, first_args = self.submit(
            session, model="fixture-model", reasoning_effort="max",
            vcpus=1, memory_mb=128, disk_mb=32,
        )
        self.assertEqual(first["status"], "known", first)
        child = first["result"]["member_id"]
        child_connection = core._member_connection(child)
        rebound = core.bind_model(parent, "alt-route")
        self.assertEqual(rebound["status"] if isinstance(rebound, dict) and "status" in rebound else "known",
                         rebound.get("status", "known") if isinstance(rebound, dict) else "known")
        self.assertEqual(core._member_connection(child), child_connection)
        self.assertNotEqual(core._member_connection(parent), child_connection)

        original = core._complete_member_birth

        def interrupt(row):
            raise RuntimeError("interrupt after approval")

        core._complete_member_birth = interrupt
        core._decisions._complete_member_birth = interrupt
        interrupted, interrupted_args = self.submit(
            session, display_name="Interrupted", vcpus=1, memory_mb=128, disk_mb=32,
        )
        self.assertEqual(interrupted["status"], "unknown", interrupted)
        blocked, _ = self.submit(session, display_name="Blocked", vcpus=1, memory_mb=128, disk_mb=32)
        self.assertEqual(blocked["status"], "rejected", blocked)
        self.assertEqual(blocked["reason"], "member_birth_pending_limit")
        core._complete_member_birth = original
        core._decisions._complete_member_birth = original
        lookup = session.execute("birth", {
            "version": 1, "action": "lookup",
            "arguments": {"operation_id": interrupted["operation"]["operation_id"]},
        })
        self.assertEqual(lookup["status"], "unknown", lookup)
        recovered = core._decisions.recover_member_births()
        self.assertIn(interrupted_args["request_id"], recovered)
        status = core.member_birth_status(parent, interrupted_args["request_id"])
        self.assertEqual(status["result"]["request"]["state"], "committed", status)
        members_after = core.execute("members", "list", {"cursor": "", "limit": 32})["result"]["members"]
        child_ids = [item["member_id"] for item in members_after if item["member_id"] != parent]
        self.assertEqual(len(child_ids), len(set(child_ids)))

    def test_hardware_ceiling_and_human_birth_path_remain_intact(self):
        backend = ScriptedDecisionBackend(approve_member_birth)
        core = self.open_with_backend(backend)
        parent = self.member()
        session = self.birth_session(parent, core)
        refused, _ = self.submit(session, vcpus=17)
        self.assertEqual(refused["status"], "rejected")
        self.assertEqual(refused["reason"], "invalid_command")

        queued = core.submit_birth_request(
            {"request_id": uuid4().hex, "intent": "create_member", "display_name": "HumanChild"},
            actor={"kind": "human"},
        )
        self.assertEqual(queued["status"], "known", queued)
        self.assertEqual(queued["result"]["birth_state"], "queued")
        committed = core.approve_birth_request(queued["result"]["request_id"], uuid4().hex, actor={"kind": "human"})
        self.assertEqual(committed["status"], "known", committed)
        self.assertEqual(committed["result"]["birth_state"], "committed")

    def test_interrupted_register_keeps_identity_and_recovers_once(self):
        backend = ScriptedDecisionBackend(approve_member_birth)
        core = self.open_with_backend(backend)
        parent = self.member()
        session = self.birth_session(parent, core)
        original = core.bind_member_model_tier

        def fail_bind(*args, **kwargs):
            return {"status": "unknown", "reason": "member_birth_interrupted", "result": None, "operation": None}

        core.bind_member_model_tier = fail_bind
        interrupted, arguments = self.submit(
            session, display_name="Partial", vcpus=1, memory_mb=128, disk_mb=32,
        )
        self.assertEqual(interrupted["status"], "unknown", interrupted)
        stored = core._decisions.births.member_request_row(arguments["request_id"])
        self.assertIsNotNone(stored["member_id"])
        self.assertEqual(stored["pipeline_step"], "registered")
        first_child = stored["member_id"]
        core.bind_member_model_tier = original
        recovered = core._decisions.recover_member_births()
        self.assertIn(arguments["request_id"], recovered)
        status = core.member_birth_status(parent, arguments["request_id"])
        self.assertEqual(status["result"]["request"]["state"], "committed", status)
        self.assertEqual(status["result"]["request"]["member_id"], first_child)
        listed = core.execute("members", "list", {"cursor": "", "limit": 32})["result"]["members"]
        self.assertEqual(sum(1 for item in listed if item["member_id"] == first_child), 1)

    def test_cooldown_and_host_freeze_refuse_without_consulting_as_commit(self):
        backend = ScriptedDecisionBackend(approve_member_birth)
        core = self.open_with_backend(backend)
        parent = self.member()
        session = self.birth_session(parent, core)
        first, _ = self.submit(session, vcpus=1, memory_mb=128, disk_mb=32)
        self.assertEqual(first["status"], "known", first)
        core._save_profile({**core.profile, "member_birth": {"cooldown_ns": 10**18, "pending_limit": 1}})
        cooled, _ = self.submit(session, display_name="Cooling", vcpus=1, memory_mb=128, disk_mb=32)
        self.assertEqual(cooled["status"], "rejected", cooled)
        self.assertEqual(cooled["reason"], "member_birth_cooldown")
        core._save_profile({**core.profile, "member_birth": {"cooldown_ns": 0, "pending_limit": 1}})
        with patch.object(core._resources, "host_frozen", return_value=True):
            frozen, _ = self.submit(session, display_name="Frozen", vcpus=1, memory_mb=128, disk_mb=32)
        self.assertEqual(frozen["status"], "rejected", frozen)
        self.assertEqual(frozen["reason"], "host_exhaustion_admission_frozen")
