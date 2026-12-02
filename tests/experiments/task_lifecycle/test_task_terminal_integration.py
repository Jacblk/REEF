"""Real shell and durable stores under the native terminal authorization policy.

These are portable controls, not UID, Habitat, or provider acceptance evidence.
"""

import unittest
from uuid import uuid4

import tests.experiments.task_lifecycle.test_task_rules as independent
from experiments.task_lifecycle.task_live_terminal import TerminalAdapter, coordinate_terminal, terminal_authority
from experiments.task_lifecycle.task_workflow import a_worker


class PortableTerminal:
    """Supply local transport to the production coordinator and recovery read."""

    recover_terminal = TerminalAdapter.recover_terminal

    def __init__(self, shell, *, current_authority=lambda: True, replay_only=False):
        self.shell = shell
        self.scope = shell.fixture.scope
        self.manifest = {"task_id": shell.fixture.task_id,
                         "rule_document": shell.fixture.api.open()}
        self.memory_binding = shell.fixture.binding
        self.authority = current_authority
        self.policy = terminal_authority(self.authority)
        self.replay_only = replay_only
        self.requests, self.starts, self.sessions = 0, 0, []

    def session(self, context):
        session = self.shell.fixture.session(boot=context.guest_boot, authorize=self.policy)
        self.sessions.append(session)
        return session

    def a_worker(self, phase):
        if self.replay_only:
            raise AssertionError("Terminal replay must not create an A request")
        self.requests += 1
        fixture = self.shell.fixture
        return a_worker(fixture.session("A"), fixture.task_id, fixture.binding["fixture_sha256"], phase)

    def visit(self, number):
        if self.replay_only:
            raise AssertionError("Terminal replay must not create another guest")
        self.starts += 1
        return self.shell.run_visit(number, authorize=self.policy, lose_memory_event="decision")


class TerminalIntegrationTests(unittest.TestCase):
    def fixture(self, choice):
        helper = independent.IndependentGuestRuleTests()
        self.addCleanup(helper.doCleanups)
        shell, _, _ = helper.fixture(choice)
        return shell

    def assert_no_downstream_effect(self, shell):
        self.assertEqual(shell.fixture.calls, [])
        self.assertEqual(shell.fixture.windows.snapshot(), [])
        self.assertEqual(list(shell.fixture.grants.rglob("reservation.json")), [])
        self.assertIsNone(shell.fixture.read_task()["result"])
        self.assertIsNone(shell.fixture.read_task()["acknowledgement"])

    def test_production_policy_preserves_discovery_and_guest_terminal_choice_with_lost_reply(self):
        for choice, state in (("defer", "deferred"), ("decline", "declined")):
            with self.subTest(choice=choice):
                shell = self.fixture(choice)
                adapter = PortableTerminal(shell)
                outcome = coordinate_terminal(adapter)
                self.assertEqual(outcome, {"state": state, "next_opportunity": None,
                    "reason": None, "starts": 1, "replayed": False})
                self.assertEqual((adapter.requests, adapter.starts), (1, 1))
                task = shell.fixture.read_task()
                self.assertEqual(task["decision"]["choice"], choice)
                self.assertEqual(task["version"], 1)
                requests = [row["request"] for row in shell.trace if row.get("event") == "guest-request"]
                self.assertEqual(requests[0], {"method": "describe"})
                self.assertTrue(any(row["method"] == "lookup" for row in requests))
                self.assert_no_downstream_effect(shell)

    def test_discoverable_cognition_and_wakeup_remain_denied_before_reservation_or_registration(self):
        shell = self.fixture("defer")
        fixture = shell.fixture
        session = fixture.session(authorize=terminal_authority(lambda: True))
        self.assertEqual({row["name"] for row in session.describe()},
                         {"memory", "rules", "messaging", "cognition", "wakeup"})
        cognition = {"version": 1, "action": "submit", "operation_id": uuid4().hex,
            "arguments": {"task_id": fixture.task_id, "fixture_sha256": fixture.binding["fixture_sha256"],
                          "source_sha256": fixture.binding["source_sha256"],
                          "rule_sha256": fixture.binding["rule_ref"]["rule_sha256"],
                          "projection": fixture.binding["fixture"]}}
        wakeup = {"version": 1, "action": "register", "operation_id": uuid4().hex,
                  "arguments": {"delay_seconds": 5, "width_seconds": 10, "purpose": "visit-2"}}
        for capability, command in (("cognition", cognition), ("wakeup", wakeup)):
            with self.subTest(capability=capability):
                observed = session.execute(capability, command)
                self.assertEqual((observed["status"], observed["reason"]), ("rejected", "not_authorized"))
                lookup = session.lookup({"principal": "B", "scope": fixture.scope, "capability": capability,
                                         "version": 1, "operation_id": command["operation_id"]})
                self.assertEqual((lookup["status"], lookup["reason"]), ("rejected", "not_authorized"))
        self.assert_no_downstream_effect(shell)

    def test_reopened_coordinator_reads_durable_terminal_state_without_another_request_or_start(self):
        for choice, state in (("defer", "deferred"), ("decline", "declined")):
            with self.subTest(choice=choice):
                shell = self.fixture(choice)
                first = PortableTerminal(shell)
                self.assertEqual(coordinate_terminal(first)["state"], state)
                before = shell.fixture.read_task()
                reopened = PortableTerminal(shell, replay_only=True)
                replay = coordinate_terminal(reopened)
                self.assertEqual(replay, {"state": state, "next_opportunity": None,
                    "reason": None, "starts": 0, "replayed": True})
                self.assertEqual((reopened.requests, reopened.starts), (0, 0))
                self.assertNotEqual(first.sessions[-1].context.guest_boot,
                                    reopened.sessions[-1].context.guest_boot)
                self.assertEqual(shell.fixture.read_task(), before)
                self.assert_no_downstream_effect(shell)

    def test_coordinator_refuses_a_persisted_choice_that_contradicts_the_bound_rule(self):
        shell = self.fixture("defer")
        fixture = shell.fixture
        decision = {"choice": "decline", "reason": "Contradictory retained decision.",
                    "basis": {"task_id": fixture.task_id,
                              "fixture_sha256": fixture.binding["fixture_sha256"],
                              "request_operation": fixture.binding["request_ref"]["operation_id"],
                              "rule_ref": fixture.binding["rule_ref"]}}
        written = fixture.session(authorize=terminal_authority(lambda: True)).execute("memory", {
            "version": 1, "action": "transition",
            "operation_id": fixture.binding["controller"]["operations"]["op:memory:decision"],
            "arguments": {"task_id": fixture.task_id, "expected_version": 0,
                          "event": "decision", "data": decision}})
        self.assertEqual(written["status"], "known")
        before = fixture.read_task()
        reopened = PortableTerminal(shell, replay_only=True)
        result = coordinate_terminal(reopened)
        self.assertEqual(result, {"state": "unknown", "next_opportunity": None,
            "reason": "private_state_unconfirmed", "starts": 0, "replayed": False})
        self.assertEqual(fixture.read_task(), before)
        self.assert_no_downstream_effect(shell)

    def test_authority_revoked_after_rule_read_prevents_decision_and_other_effects(self):
        shell = self.fixture("decline")
        active = [True]
        policy = terminal_authority(lambda: active[0])

        def revoke_after_read(context, capability, action, args, operation=None):
            permitted = policy(context, capability, action, args, operation)
            if capability == "rules" and action == "read" and args is not None:
                active[0] = False
            return permitted

        outcome = shell.run_visit(1, authorize=revoke_after_read)
        self.assertEqual(outcome["state"], "unknown")
        self.assertFalse(active[0])
        self.assertIsNone(shell.fixture.read_task()["decision"])
        self.assertEqual(shell.fixture.read_task()["history"], [])
        self.assert_no_downstream_effect(shell)
        coordinator = coordinate_terminal(PortableTerminal(shell, current_authority=lambda: False,
                                                          replay_only=True))
        self.assertEqual((coordinator["state"], coordinator["starts"]), ("unknown", 0))


if __name__ == "__main__":
    unittest.main()
