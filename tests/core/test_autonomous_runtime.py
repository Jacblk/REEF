"""Autonomy consumes current member-owned facts through ordinary admission."""

from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core._impl.chat import store
from tests.core import test_runtime as fixtures


class AutonomousRuntimeTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def known(self, value):
        self.assertEqual("known", value["status"], value)
        return value["result"]

    def group(self, members):
        group = self.known(self.core.create_group("Shared observations", uuid4().hex))
        conversations = store(self.core)
        for member in members:
            invitation = self.known(conversations.manage_group(conversations.human_id,
                group["conversation_id"], "invite", uuid4().hex, member_id=member))
            self.known(conversations.respond_invitation(member, invitation["invitation_id"],
                "accept", uuid4().hex))
        return group

    def policy(self, member, *, wake_on=(), wake_at=None):
        previous = self.known(self.core._autonomy.read(member))
        return self.known(self.core._autonomy.configure(member,
            {"wake_on": list(wake_on), "not_before_ns": 0, "wake_at_ns": wake_at},
            previous["version"], uuid4().hex))

    def candidates(self):
        return self.known(self.core.autonomous_candidates())["candidates"]

    def test_only_the_original_claim_can_continue_a_pending_opportunity_after_migration(self):
        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        pending, = self.candidates()
        with closing(sqlite3.connect(self.core._resources.path)) as db:
            db.execute("INSERT INTO settings VALUES ('admission_closed','true')")
            db.commit()
        self.core = self.reopen()
        self.known(self.core.recover_ledger_capacity("resources", actor={"kind": "human"}))
        original = pending["operation_id"]
        self.assertEqual(self.candidates()[0]["operation_id"], original)
        changed = self.core.allocate_activities([{"member_id": member, "operation_id": original,
            "objective": "A different purpose."}], self.core.resource_operation_id())
        self.assertEqual(changed["result"]["excluded"][0]["reason"], "operation_retired")
        selected = self.known(self.core.select_autonomous([pending], self.core.resource_operation_id()))
        self.assertEqual(selected["selected"]["operation_id"], original)
        self.assertEqual(self.model_requests, [])

    def test_new_chat_and_autonomous_wakes_after_legacy_admission_closure(self):
        member = self.member()
        with closing(sqlite3.connect(self.core._resources.path)) as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('admission_closed','true')")
            db.commit()
        self.core = self.reopen()
        self.known(self.core.recover_ledger_capacity("resources", actor={"kind": "human"}))
        prefix = self.core.resource_snapshot()["operation_prefix"]
        self.assertTrue(prefix)
        conversation = self.known(self.core.open_private(member, uuid4().hex))
        conversations = store(self.core)
        message = self.known(conversations.send(conversations.human_id, conversation["conversation_id"],
                                                "A new request", uuid4().hex))
        wake = message["wake"]["operation_id"]
        self.assertTrue(wake.startswith(prefix))
        self.assertTrue(self.known(conversations.claim_wake(message["message_id"], wake))["claimed"])
        self.steps.append(self.final("Read the message."))
        activity = self.core.brain(member, "run", operation_id=wake, objective="Read the new message.")
        self.assertEqual(self.known(activity)["operation_state"], "completed")
        self.policy(member, wake_at=time.time_ns())
        candidates = self.candidates()
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0]["operation_id"].startswith(prefix))
        allocation = self.known(self.core.select_autonomous(candidates, self.core._resources.fresh_id()))
        self.assertEqual(allocation["selected"]["operation_id"], candidates[0]["operation_id"])
        self.assertEqual(len(self.model_requests), 1)

    def test_source_feed_excludes_own_and_direct_wakes_without_disclosing_body(self):
        first, second = self.member(), self.member("Moss")
        group = self.group((first, second))
        conversations = store(self.core)
        own = self.known(conversations.send(first, group["conversation_id"],
            "Private text must not enter the allocator", uuid4().hex,
            membership_id=self.known(conversations.group(first, group["conversation_id"]))["membership_id"]))
        mentioned = self.known(conversations.send(conversations.human_id, group["conversation_id"],
            "Human request", uuid4().hex, mentions=[second], membership_id=group["membership_id"]))
        self.assertEqual([own["message_id"]], [item["source_id"]
            for item in conversations.autonomous_sources(second)["messages"]])
        sources = conversations.autonomous_sources(first)["messages"]
        self.assertEqual([mentioned["message_id"]], [item["source_id"] for item in sources])
        self.assertNotIn(own["message_id"], str(sources))
        self.assertNotIn("Human request", str(sources))
        self.assertTrue(conversations.autonomous_source_valid(first, sources[0]))
        self.known(conversations.manage_group(conversations.human_id, group["conversation_id"],
            "remove", uuid4().hex, member_id=first))
        self.assertFalse(conversations.autonomous_source_valid(first, sources[0]))

    def test_selection_does_not_execute_and_external_guard_precedes_resource_writer(self):
        member = self.member()
        request = {"member_id": member, "operation_id": uuid4().hex, "objective": "Independent work"}
        observations = []

        @contextmanager
        def guard(chosen):
            observations.append(self.core._resources.owner(chosen["member_id"]))
            yield True
            observations.append(self.core._resources.owner(chosen["member_id"]))

        command = uuid4().hex
        allocation, selected = self.core._select_activities([request], command, commit_guard=guard)
        self.known(allocation)
        self.assertEqual(request, selected)
        self.assertEqual([None, request["operation_id"]],
            [item["operation_id"] if item else None for item in observations])
        self.assertEqual([], self.model_requests)
        duplicate, selected = self.core._select_activities([request], command, commit_guard=guard)
        self.assertEqual(allocation, duplicate)
        self.assertIsNone(selected)
        self.assertEqual(2, len(observations))

    def test_default_rest_and_old_sources_do_not_start_work_but_new_group_message_can(self):
        member = self.member()
        group = self.group((member,))
        conversations = store(self.core)
        self.assertEqual([], self.candidates())
        old = self.known(conversations.send(conversations.human_id, group["conversation_id"],
            "Old text", uuid4().hex, membership_id=group["membership_id"]))
        self.policy(member, wake_on=("message",))
        self.assertEqual([], self.candidates())
        saved = self.known(conversations.send(conversations.human_id, group["conversation_id"],
            "A new ordinary observation", uuid4().hex, membership_id=group["membership_id"]))
        candidates = self.candidates()
        self.assertEqual([saved["message_id"]], [item["source"]["source_id"] for item in candidates])
        self.assertNotIn(old["message_id"], str(candidates))
        decision = self.known(self.core.select_autonomous(candidates, uuid4().hex))
        selected = decision["selected"]
        self.assertEqual([], self.model_requests)
        self.assertNotIn("A new ordinary observation", selected["objective"])
        self.steps.append(self.final("I choose to remain silent."))
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertEqual("completed", self.known(result)["operation_state"])
        self.core.recover_autonomy()
        self.assertEqual([], self.candidates())
        history = self.known(conversations.history(conversations.human_id, group["conversation_id"]))
        self.assertEqual(2, len(history["messages"]))

    def test_selected_activity_can_change_future_rules_and_finish_its_original_turn(self):
        member = self.member()
        self.core.enable_conversations()
        self.policy(member, wake_at=time.time_ns())
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]
        later = time.time_ns() + 60_000_000_000
        self.steps.extend((self.choose("tools.connect", {"capability": "autonomy"}, "connect-autonomy"),
            self.choose("autonomy.configure", {"policy": {"wake_on": [], "not_before_ns": 0,
                "wake_at_ns": later}, "expected_version": 1}, "rest-until-later"),
            self.final("I will rest until the time I selected.")))
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertEqual("completed", self.known(result)["operation_state"])
        self.assertEqual(3, len(self.model_requests))
        self.assertEqual(later, self.known(self.core._autonomy.read(member))["policy"]["wake_at_ns"])
        self.core.recover_autonomy()
        self.assertEqual([], self.candidates())

    def test_membership_loss_after_grant_prevents_first_dispatch(self):
        member = self.member()
        group = self.group((member,))
        conversations = store(self.core)
        self.policy(member, wake_on=("message",))
        self.known(conversations.send(conversations.human_id, group["conversation_id"],
            "Transient observation", uuid4().hex, membership_id=group["membership_id"]))
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]
        self.known(conversations.manage_group(conversations.human_id, group["conversation_id"],
            "remove", uuid4().hex, member_id=member))
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertNotEqual("completed", (result.get("result") or {}).get("operation_state"))
        self.assertEqual([], self.model_requests)

    def test_one_unreadable_observation_keeps_the_original_timer_and_allows_others(self):
        members = sorted((self.member(), self.member("Moss")))
        for member in members:
            self.policy(member, wake_at=time.time_ns())
        existing = {item["member_id"]: item["operation_id"] for item in self.candidates()}
        connect, failures = sqlite3.connect, []

        def interrupted(path, *args, **options):
            if "brains.sqlite" in str(path) and not failures:
                failures.append(True)
                raise sqlite3.OperationalError("unavailable")
            return connect(path, *args, **options)

        with patch("sqlite3.connect", interrupted):
            available = self.candidates()
        self.assertTrue(failures)
        self.assertEqual([item["member_id"] for item in available], members[1:])
        self.assertEqual(self.core.autonomous_snapshot(members[0])["reason"], "member_observation_unavailable")
        self.assertEqual({item["member_id"]: item["operation_id"] for item in self.candidates()}, existing)
        self.assertFalse(self.model_requests)

    def test_busy_polls_preserve_other_members_waiting_for_the_same_resource(self):
        class PreferLast:
            def evaluate(self, projection, candidates, **binding):
                return {"status": "selected", "candidate_id": candidates[-2]["id"], "reason": "selected"}

        self.factories["decision_model"] = PreferLast()
        self.core = self.reopen()
        members = (self.member(), self.member("Moss"))
        for member in members:
            self.policy(member, wake_at=time.time_ns())
        choices = []
        for _ in range(4):
            candidates = self.candidates()
            self.assertEqual(len(candidates), 2)
            selected = self.known(self.core.select_autonomous(candidates, uuid4().hex))["selected"]
            winner, op = selected["member_id"], selected["operation_id"]
            choices.append(winner)
            self.assertEqual(self.candidates(), [])
            self.known(self.core._resources.finish(op, "ended"))
            self.known(self.core._autonomy.reconcile(winner, op, "ended"))
            self.policy(winner, wake_at=time.time_ns())
        self.assertEqual(len(set(choices)), 2)
        self.assertFalse(self.model_requests)

    def test_shared_account_filters_unselected_work_without_consuming_or_reallocating_it(self):
        first, second = self.member(), self.member("Moss")
        for member in (first, second):
            self.policy(member, wake_at=time.time_ns())
        candidates = self.candidates()
        self.assertEqual(2, len(candidates))
        selected = self.known(self.core.select_autonomous(candidates, uuid4().hex))["selected"]
        other = next(item for item in candidates if item["member_id"] != selected["member_id"])
        before = self.core._resources.snapshot()["revision"]
        for _ in range(3):
            self.assertEqual([], self.candidates())
        self.assertEqual(before, self.core._resources.snapshot()["revision"])
        self.assertEqual("pending", self.known(self.core._autonomy.lookup(
            other["member_id"], other["operation_id"]))["state"])
        self.assertEqual("blocked", self.core.autonomous_snapshot(other["member_id"])["state"])
        self.assertEqual("account_busy", self.core.autonomous_snapshot(other["member_id"])["reason"])
        self.assertEqual([], self.model_requests)

    def test_policy_change_during_laya_selection_cannot_claim_stale_opportunity(self):
        members = (self.member(), self.member("Moss"))
        owner = self

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                self_projection = str((projection, candidates))
                owner.assertNotIn("source_id", self_projection)
                for member in members:
                    owner.policy(member)
                return {"status": "selected", "candidate_id": "admit_0"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        for member in members:
            self.policy(member, wake_at=time.time_ns())
        candidates = self.candidates()
        decision = self.core.select_autonomous(candidates, uuid4().hex)
        self.assertEqual("allocation_authority_changed", decision["reason"])
        self.assertEqual([], self.core.resource_snapshot()["activities"])
        self.assertEqual([], self.model_requests)
        self.assertEqual([], self.candidates())

    def test_unknown_handoff_survives_restart_without_new_worker_or_operation(self):
        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]
        self.core = self.reopen()
        self.core.recover_autonomy()
        original = self.known(self.core._autonomy.lookup(member, selected["operation_id"]))
        self.assertEqual("unknown", original["state"])
        self.assertEqual([], self.candidates())
        self.assertEqual([], self.model_requests)
        self.assertEqual("recovery_needed", self.core.autonomous_snapshot(member)["state"])

    def test_original_unknown_tool_recovers_only_on_explicit_resume_without_replaying(self):
        member = self.member()
        self.core.enable_conversations()
        self.policy(member, wake_at=time.time_ns())
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]
        self.steps.extend((self.choose("tools.connect", {"capability": "autonomy"}, "connect-autonomy"),
            self.choose("autonomy.configure", {"policy": {"wake_on": [], "not_before_ns": 0,
                "wake_at_ns": None}, "expected_version": 1}, "sleep-once"),
            self.final("The original policy change was recovered.")))
        original_configure = self.core._autonomy.configure
        committed = []

        def lose_reply(*args, **kwargs):
            value = original_configure(*args, **kwargs)
            committed.append(value)
            raise TimeoutError("Injected original configure reply loss")

        self.core._autonomy.configure = lose_reply
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertEqual("unknown", self.known(result)["operation_state"])
        self.assertEqual(1, len(committed))
        self.assertEqual(2, len(self.model_requests))
        self.core = self.reopen()
        self.core.recover_autonomy()
        self.assertEqual([], self.candidates())
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex)
        self.assertEqual("completed", self.known(resumed)["operation_state"])
        self.assertEqual(3, len(self.model_requests))
        self.assertEqual(2, self.known(self.core._autonomy.read(member))["version"])
        self.assertEqual(selected["operation_id"], self.core.resource_snapshot(member)["activities"][0]["operation_id"])

    def test_declined_invitation_cannot_start_a_new_activity(self):
        member = self.member()
        group = self.group(())
        conversations = store(self.core)
        self.policy(member, wake_on=("invitation",))
        invitation = self.known(conversations.manage_group(conversations.human_id,
            group["conversation_id"], "invite", uuid4().hex, member_id=member))
        pending, = self.candidates()
        self.known(conversations.respond_invitation(member, invitation["invitation_id"], "decline", uuid4().hex))
        self.assertEqual(self.candidates(), [])
        self.assertEqual("refused", self.known(self.core._autonomy.lookup(member, pending["operation_id"]))["state"])

    def test_invitation_decision_does_not_invalidate_original_activity_before_expiry(self):
        member = self.member()
        group = self.group(())
        conversations = store(self.core)
        self.policy(member, wake_on=("invitation",))
        invitation = self.known(conversations.manage_group(conversations.human_id,
            group["conversation_id"], "invite", uuid4().hex, member_id=member))
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]
        self.steps.extend((self.choose("tools.connect", {"capability": "conversations"}, "connect-chat"),
            self.choose("conversations.invitation_respond", {"invitation_id": invitation["invitation_id"],
                "decision": "accept"}, "accept-invitation"), self.final("I joined without sending a message.")))
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertEqual("completed", self.known(result)["operation_state"])
        self.assertEqual(3, len(self.model_requests))
        self.assertEqual([], self.known(conversations.history(member, group["conversation_id"]))["messages"])

    def grow_supply(self):
        supply = self.core.resource_snapshot()["supply"]
        self.known(self.core.configure_resources({
            "worker_slots": supply["worker_slots"] + 1, "reserve_slots": supply["reserve_slots"],
            "source": supply["source"], "observed_at_ns": time.time_ns()}, uuid4().hex))

    def test_reenabled_resource_rule_ignores_changes_while_disabled(self):
        member = self.member()
        self.policy(member, wake_on=("resource",))
        self.assertEqual([], self.candidates())
        self.policy(member)
        self.grow_supply()
        self.policy(member, wake_on=("resource",))
        self.assertEqual([], self.candidates())
        self.core = self.reopen()
        self.grow_supply()
        candidates = self.candidates()
        self.assertEqual([row["source"]["kind"] for row in candidates], ["resource"])

    def test_direct_route_observes_supply_without_subscription_evidence(self):
        self.core.register_api_key("local", "Ollama", model="local-fixture")
        self.core.set_default_connection("local")
        member = self.member(bind_account=False)
        self.policy(member, wake_on=("resource",))
        self.assertEqual([], self.candidates())
        self.core = self.reopen()
        self.grow_supply()
        candidate, = self.candidates()
        self.assertTrue(self.core._autonomous_source_valid(member, candidate["source"]))
        self.grow_supply()
        self.assertFalse(self.core._autonomous_source_valid(member, candidate["source"]))
        self.assertEqual([], self.model_requests)

    def test_resource_baseline_refresh_and_activity_events_do_not_form_a_wake_loop(self):
        from tests.core._resource_fixture import observe

        member = self.member()
        self.policy(member, wake_on=("resource",))
        self.assertEqual([], self.candidates())
        self.known(observe(self.core))
        self.assertEqual([], self.candidates())
        self.steps.append(self.final("An unrelated human activity completed."))
        self.known(self.core.brain(member, "run", operation_id=uuid4().hex, objective="Independent request"))
        self.assertEqual([], self.candidates())
        observation = self.core.resource_snapshot(member)["observations"][0]
        supply = self.core.resource_snapshot()["supply"]
        self.known(self.core.configure_resources({
            "worker_slots": supply["worker_slots"] + 1, "reserve_slots": supply["reserve_slots"],
            "source": supply["source"], "observed_at_ns": time.time_ns()}, uuid4().hex))
        candidates = self.candidates()
        self.assertEqual(1, len(candidates))
        self.assertEqual("resource", candidates[0]["source"]["kind"])
        selected = self.known(self.core.select_autonomous(candidates, uuid4().hex))["selected"]
        self.steps.append(self.final("I took the current allowance into account."))
        self.known(self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")}))
        self.core.recover_autonomy()
        self.assertEqual([], self.candidates())

    def test_effective_stop_cannot_be_bypassed_by_explicit_resume(self):
        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]
        original = selected["operation_id"]
        self.known(self.core._resources.attach_turn(original, original))
        self.known(self.core._resources.finish(original, "held", worker_quiescent=True))
        self.known(self.core._autonomy.reconcile(member, original, "held"))
        self.known(self.core._resources.stop(uuid4().hex, original, member))
        refused = self.core.brain(member, "resume", operation_id=uuid4().hex)
        self.assertEqual("activity_stopped", refused["reason"])
        self.assertEqual("held", self.known(self.core._autonomy.lookup(member, original))["state"])
        self.assertEqual([], self.model_requests)

    def test_changed_resource_snapshot_does_not_consume_a_one_time_candidate(self):
        from tests.core._resource_fixture import observe

        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        candidates = self.candidates()
        original = candidates[0]["operation_id"]

        @contextmanager
        def changed_resource_snapshot(chosen):
            self.known(observe(self.core))
            yield True

        refused = self.core.select_autonomous(candidates, uuid4().hex,
                                             commit_guard=changed_resource_snapshot)
        self.assertEqual("allocation_snapshot_changed", refused["reason"])
        self.assertEqual([], self.core.resource_snapshot()["activities"])
        self.assertEqual("pending", self.known(self.core._autonomy.lookup(member, original))["state"])
        later = self.candidates()
        self.assertEqual([original], [item["operation_id"] for item in later])
        selected = self.known(self.core.select_autonomous(later, uuid4().hex))["selected"]
        self.assertEqual(original, selected["operation_id"])
        self.assertEqual([], self.model_requests)

    def test_admitted_resource_activity_can_observe_new_available_allowance(self):
        member = self.member()
        self.policy(member, wake_on=("resource",))
        self.assertEqual([], self.candidates())
        supply = self.core.resource_snapshot()["supply"]
        self.known(self.core.configure_resources({
            "worker_slots": supply["worker_slots"] + 1, "reserve_slots": supply["reserve_slots"],
            "source": supply["source"], "observed_at_ns": time.time_ns()}, uuid4().hex))
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]

        def allowance_changed(request):
            observation = self.core.resource_snapshot(member)["observations"][0]
            fields = {key: observation[key] for key in ("source", "observed_at_ns", "valid_for_seconds",
                "authorization", "availability", "included_only")}
            fields.update(observed_at_ns=time.time_ns(), valid_for_seconds=1800)
            self.known(self.core.observe_resources(self.core.accounts_snapshot()["accounts"][0]["account_id"], fields, uuid4().hex))
            return self.choose("tools.connect", {"capability": "resources"}, "inspect-current-allowance")(request)

        self.steps.extend((allowance_changed, self.choose("resources.read", {}, "read-current-allowance"),
                           self.final("I can adjust my work to the available allowance.")))
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertEqual("completed", self.known(result)["operation_state"])
        self.assertEqual(3, len(self.model_requests))

    def test_a_grant_is_eligible_until_its_executor_has_started(self):
        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))
        self.assertEqual("eligible", self.core.autonomous_snapshot(member)["state"])
        self.assertEqual([], self.model_requests)

    def test_failed_allocation_commit_rolls_back_grant_and_keeps_original_uncertainty(self):
        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        candidates = self.candidates()
        original = candidates[0]["operation_id"]
        record = self.core._resources._record

        def fail_allocation(db, operation_id, request, response):
            if request["action"] == "allocate":
                raise RuntimeError("Injected failure after original claim, before commit")
            return record(db, operation_id, request, response)

        with patch.object(self.core._resources, "_record", fail_allocation):
            with self.assertRaisesRegex(RuntimeError, "Injected failure"):
                self.core.select_autonomous(candidates, uuid4().hex)
        self.assertEqual([], self.core.resource_snapshot()["activities"])
        self.assertEqual("unknown", self.known(self.core._autonomy.lookup(member, original))["state"])
        self.assertEqual([], self.candidates())
        self.assertEqual([], self.model_requests)

    def test_admitted_activity_still_stops_when_current_provider_allowance_is_limited(self):
        member = self.member()
        self.policy(member, wake_at=time.time_ns())
        selected = self.known(self.core.select_autonomous(self.candidates(), uuid4().hex))["selected"]

        def allowance_exhausted(request):
            observation = self.core.resource_snapshot(member)["observations"][0]
            fields = {key: observation[key] for key in ("source", "observed_at_ns", "valid_for_seconds",
                "authorization", "availability", "included_only")}
            fields.update(availability="limited", observed_at_ns=time.time_ns())
            self.known(self.core.observe_resources(self.core.accounts_snapshot()["accounts"][0]["account_id"], fields, uuid4().hex))
            return self.choose("tools.connect", {"capability": "resources"}, "observe-hard-limit")(request)

        self.steps.extend((allowance_exhausted, self.final("Continued without a balance.")))
        result = self.core.brain(member, "run", **{key: selected[key] for key in ("operation_id", "objective")})
        self.assertEqual("completed", self.known(result)["operation_state"])
        self.assertEqual(2, len(self.model_requests))

    def test_resource_reader_tolerates_committed_writer_removing_optional_journal(self):
        ledger = self.core._resources
        revision = ledger.revision() + 1
        journal = Path(str(ledger.path) + "-journal")
        inspecting, committed = threading.Event(), threading.Event()
        original_lstat = Path.lstat

        def inspect_after_commit(path, *args, **kwargs):
            if path == journal and not inspecting.is_set():
                inspecting.set()
                self.assertTrue(committed.wait(3), "The writer did not commit")
            return original_lstat(path, *args, **kwargs)

        with closing(sqlite3.connect(ledger.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE settings SET value=? WHERE key='revision'", (str(revision),))
            self.assertTrue(journal.exists())
            with patch.object(Path, "lstat", inspect_after_commit), ThreadPoolExecutor(max_workers=1) as workers:
                reading = workers.submit(ledger.snapshot)
                try:
                    self.assertTrue(inspecting.wait(3), "The reader did not inspect the active journal")
                    writer.commit()
                    self.assertFalse(journal.exists())
                finally:
                    committed.set()
                self.assertEqual(revision, reading.result(timeout=3)["revision"])

    def test_resource_optional_sidecar_fix_keeps_storage_authority_checks(self):
        ledger = self.core._resources
        marker = self.folder / "private-marker"
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(ledger.path) + suffix)
            with self.subTest(suffix=suffix, kind="directory"):
                sidecar.mkdir(mode=0o700)
                try:
                    with self.assertRaises(PermissionError):
                        ledger.snapshot()
                finally:
                    sidecar.rmdir()
            with self.subTest(suffix=suffix, kind="hardlink"):
                os.link(marker, sidecar)
                try:
                    with self.assertRaises(PermissionError):
                        ledger.snapshot()
                finally:
                    sidecar.unlink()
            if os.name == "posix":
                with self.subTest(suffix=suffix, kind="dangling_symlink"):
                    sidecar.symlink_to(self.folder / "absent")
                    try:
                        with self.assertRaises(PermissionError):
                            ledger.snapshot()
                    finally:
                        sidecar.unlink()
                with self.subTest(suffix=suffix, kind="public_mode"):
                    descriptor = os.open(sidecar, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    os.close(descriptor)
                    sidecar.chmod(0o644)
                    try:
                        with self.assertRaises(PermissionError):
                            ledger.snapshot()
                    finally:
                        sidecar.unlink()
        saved = ledger.path.with_name("original.sqlite3")
        ledger.path.rename(saved)
        try:
            with self.assertRaises(FileNotFoundError):
                ledger.snapshot()
        finally:
            saved.rename(ledger.path)

    def test_api_key_timer_ignores_the_subscription_ledger(self):
        paid, oauth = self.member("Paid"), self.member("OAuth")
        self.core.register_deepseek("paid-route")
        self.core.bind_model(paid, "paid-route")
        self.policy(paid, wake_at=1)
        self.policy(oauth, wake_at=1)
        observation = self.core.resource_snapshot()["observations"][0]
        fields = {key: observation[key] for key in (
            "source", "observed_at_ns", "valid_for_seconds", "authorization",
            "availability", "included_only")}
        fields["observed_at_ns"] = time.time_ns()
        fields["included_only"] = "unverified"
        self.known(self.core.observe_resources(self.core.accounts_snapshot()["accounts"][0]["account_id"], fields, uuid4().hex))
        self.assertEqual([oauth], [item["member_id"] for item in self.candidates()])
        self.assertEqual("auth_required", self.core.autonomous_snapshot(paid)["reason"])
        self.assertIsNone(self.core.autonomous_snapshot(oauth).get("reason"))
        self.core.model_access("paid-route").set_key("reef-test-api-key-value")
        found = self.candidates()
        self.assertCountEqual([paid, oauth], [item["member_id"] for item in found])
        self.assertNotIn("reef-test-api-key-value", str(found))
        self.assertIsNone(self.core.autonomous_snapshot(oauth).get("reason"))


if __name__ == "__main__":
    unittest.main()
