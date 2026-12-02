"""Two real shells and durable stores; native identity and resource checks substituted.

This fixture demonstrates policy adoption, stopped-period delivery, one reserved
wake, reading the original request, and a terminal decision. It is not KVM,
systemd, actual-account, or host-failure acceptance evidence.
"""

import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_live_terminal import coordinate_terminal, terminal_authority
from experiments.task_lifecycle.task_memory import TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter
from experiments.task_lifecycle.task_opportunity import OpportunityAdapter, OpportunityLedger, build_policy, policy_hash
from experiments.task_lifecycle.task_protocol import GuestSession
from experiments.task_lifecycle.task_rules import FrozenTaskRule, build_rule, canonical, rule_reference
from experiments.task_lifecycle.task_workflow import operation_id
import tests.experiments.task_lifecycle.test_task_controller as controller_tests
import tests.experiments.task_lifecycle.test_task_protocol as protocol_tests
import tests.experiments.task_lifecycle.test_task_terminal_integration as terminal_tests


class OpportunityIntegrationTests(unittest.TestCase):
    def test_stopped_request_wakes_once_and_guest_declines_the_original_with_no_provider(self):
        shell = controller_tests.ControllerTests()
        shell.setUp()
        self.addCleanup(shell.doCleanups)
        fixture = shell.fixture
        document = build_rule("decline", run_id=fixture.run, task_id=fixture.task_id, scope=fixture.scope)
        rule_path = fixture.root / "opportunity-rule.json"
        rule_path.write_bytes(canonical(document))
        rule_binding = {"run_id": fixture.run, "task_id": fixture.task_id, "scope": fixture.scope,
                        "rule_ref": rule_reference(document)}
        fixture.api = FrozenTaskRule(rule_path, rule_binding)
        fixture.binding["rule_ref"] = rule_binding["rule_ref"]
        fixture.binding["controller"] = {"version": 1,
            "operations": controller_tests.operation_catalogue(fixture.task_id)}
        fixture.task_path.unlink()
        TaskLedger.create(fixture.task_path, fixture.binding)

        wall, mono = [time.time_ns()], [100_000_000_000]
        policy = build_policy(run_id=fixture.run, reef_boot=fixture.outer_boot,
            task_id=fixture.task_id, fixture_sha256=fixture.binding["fixture_sha256"],
            source_sha256=fixture.binding["source_sha256"], identities={"A": 1001, "B": 1002},
            request_operation=operation_id(fixture.task_id, "request"),
            arm_operation=uuid4().hex, revoke_operation=uuid4().hex,
            claim_operation=uuid4().hex, launch_operation=uuid4().hex,
            not_before_ns=wall[0] - 1, expires_ns=wall[0] + 300 * 10**9,
            retention_until_ns=wall[0] + 86400 * 10**9, wake_enabled=True)
        database = fixture.root / "opportunities.sqlite"
        clocks = {"clock_ns": lambda: wall[0], "monotonic_ns": lambda: mono[0],
                  "boot_id": lambda: fixture.outer_boot}
        ledger = OpportunityLedger.provision(database, policy, **clocks)
        # Give the existing workflow a new, initially empty source-bound route.
        fixture.messages = fixture.root / "opportunity-messages.sqlite"
        messages = MessageStore.provision(fixture.messages, scope=fixture.scope,
            task_id=fixture.task_id, identities=policy["identities"],
            fixture_sha256=policy["fixture_sha256"], source_sha256=policy["source_sha256"],
            expires_at_ns=policy["expires_ns"], retention_until_ns=policy["retention_until_ns"],
            clock_ns=lambda: wall[0])

        first_trace = []
        harness = protocol_tests.TaskProtocolTests()
        with harness.guest() as first_guest:
            first_boot = first_guest.boot
            first_process = first_guest.process
            context = Context("B", fixture.scope, first_boot)
            backend = Session(context, [OpportunityAdapter(context, ledger,
                authenticated_uid=lambda: 1002, authorize=lambda *args: True)], authorize=lambda *args: True)
            outcome = GuestSession(first_guest, backend, first_trace.append).run_controller(policy["source_sha256"])
            self.assertEqual(outcome, {"state": "resting", "next_opportunity": None, "reason": None})
            self.assertIsNone(fixture.read_task()["decision"])
            first_guest.send("CLOSE " + first_boot)
            self.assertEqual(first_guest.line("G4 POWEROFF ", 5), "G4 POWEROFF " + first_boot)
            self.assertEqual(first_process.wait(5), 0)
        self.assertEqual(ledger.state()["adoption"]["guest_boot"], first_boot)

        current, contact_open = [True], [True]
        def observe():
            return {"reef_boot": fixture.outer_boot, "source_sha256": policy["source_sha256"],
                    "stopped": first_process.poll() == 0, "resources_available": True}
        def lost_receipt(receipt):
            raise TimeoutError("Substituted lost queue reply")
        a_context = Context("A", fixture.scope, str(uuid4()))
        def a_session(after_commit=None):
            endpoint = messages.endpoint(authenticated_uid=lambda: 1001, authorize=lambda *args: current[0],
                admit_new=lambda *args: contact_open[0], after_commit=after_commit)
            return Session(a_context, [MessagingAdapter(a_context, endpoint)], authorize=lambda *args: True)
        command = {"version": 1, "action": "send_request", "operation_id": policy["request_operation"],
            "arguments": {"task_id": fixture.task_id, "fixture_sha256": policy["fixture_sha256"], "non_binding": True}}
        wall[0] += 10**9
        mono[0] += 10**9
        lost = a_session(lost_receipt).execute("messaging", command)
        self.assertEqual(lost["status"], "unknown")
        self.assertEqual(first_process.poll(), 0)
        contact_open[0] = False
        original = a_session().lookup(lost["operation"])
        self.assertEqual(original["status"], "known")
        receipt = original["result"]["receipt"]
        self.assertEqual(a_session().execute("messaging", command), original)
        self.assertEqual(ledger.receive(messages, receipt, authority=lambda: current[0], observe=observe).status, "known")
        self.assertIsNone(ledger.state()["claim"])
        self.assertIsNone(ledger.state()["launch"])
        self.assertEqual(ledger.claim(messages, receipt, authority=lambda: current[0], observe=observe).reason, "not_due")

        wall[0] += 6 * 10**9
        mono[0] += 6 * 10**9
        ledger = OpportunityLedger(database, policy_hash(policy), **clocks)
        claim = ledger.claim(messages, receipt, authority=lambda: current[0], observe=observe)
        self.assertEqual(claim.status, "known")
        reserved = ledger.reserve_launch(policy["claim_operation"], authority=lambda: current[0], observe=observe)
        self.assertEqual(reserved.status, "known")
        self.assertEqual(ledger.reserve_launch(policy["claim_operation"], authority=lambda: current[0],
            observe=observe).reason, "launch_already_reserved")

        outcome = shell.run_visit(2, authorize=terminal_authority(lambda: current[0]), lose_memory_event="decision")
        self.assertEqual(outcome, {"state": "declined", "next_opportunity": None, "reason": None})
        second_boot = shell.boots[0][1]
        self.assertNotEqual(first_boot, second_boot)
        invocation = uuid4().hex  # Explicitly substituted; native systemd is not part of this test.
        complete_args = {"unit": reserved.result["launch"]["unit"], "invocation": invocation,
                         "guest_boot": second_boot, "normal_release": True, "process_absent": True}
        completed = ledger.complete(policy["launch_operation"], **complete_args)
        self.assertEqual(completed.status, "known")
        self.assertEqual(ledger.complete(policy["launch_operation"], **complete_args), completed)
        task = fixture.read_task()
        self.assertEqual(task["decision"]["basis"]["request_operation"], receipt["operation_id"])
        self.assertEqual(task["decision"]["choice"], "decline")
        b_calls = [row for row in shell.trace if row.get("event") == "backend-response"
                   and type(row.get("response")) is dict
                   and (row.get("response", {}).get("result") or {}).get("items") == [receipt]]
        self.assertEqual(len(b_calls), 1)
        self.assertEqual(fixture.calls, [])
        self.assertEqual(fixture.windows.snapshot(), [])
        self.assertEqual(list(fixture.grants.rglob("reservation.json")), [])
        self.assertIsNone(task["result"])
        self.assertIsNone(task["acknowledgement"])

        before = database.read_bytes(), fixture.messages.read_bytes(), fixture.task_path.read_bytes()
        reopened = OpportunityLedger(database, policy_hash(policy), **clocks)
        self.assertEqual(reopened.state()["completion"], completed.result["completion"])
        self.assertEqual(reopened.reserve_launch(policy["claim_operation"], authority=lambda: current[0],
            observe=observe).reason, "launch_already_reserved")
        replay = terminal_tests.PortableTerminal(shell, replay_only=True)
        self.assertEqual(coordinate_terminal(replay), {"state": "declined", "next_opportunity": None,
            "reason": None, "starts": 0, "replayed": True})
        self.assertEqual((replay.requests, replay.starts), (0, 0))
        self.assertEqual(a_session().lookup(lost["operation"]), original)
        self.assertEqual((database.read_bytes(), fixture.messages.read_bytes(), fixture.task_path.read_bytes()), before)


if __name__ == "__main__":
    unittest.main()
