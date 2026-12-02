"""Real-shell policy adoption controls; these are not native Habitat evidence."""

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from reef.capabilities.contracts import CommandSpec, Field, Outcome
from reef.capabilities import Context, Session, response
from experiments.task_lifecycle.task_protocol import GuestSession
import tests.experiments.task_lifecycle.test_task_protocol as protocol_tests


RUN = "12" * 16
OUTER_BOOT = "13bf187f-8771-4e5c-80ec-d24c92328d40"
SCOPE = RUN + ":" + OUTER_BOOT
SOURCE = "34" * 32
ARM = "56" * 16


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                     allow_nan=False).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


class PolicyEndpoint:
    """A public capability fixture that can deliberately lose or alter replies."""

    name, version = "opportunities", 1
    commands = {
        "read_policy": CommandSpec("Read the finite configured policy.", {}),
        "arm": CommandSpec("Adopt the policy once.",
                           {"expected_policy_sha256": Field(str)}, mutating=True),
        "read_state": CommandSpec("Read the original adoption.", {}),
    }

    def __init__(self, context):
        self.context = context
        self.policy = {
            "format": "reef-stopped-opportunity-policy-v1", "run_id": RUN,
            "reef_boot": OUTER_BOOT, "scope": SCOPE, "source_sha256": SOURCE,
            "identities": {"A": 982, "B": 981}, "arm_operation": ARM,
            "request_operation": "78" * 16, "task_id": "90" * 16,
            "fixture_sha256": "ab" * 32, "sender": "A", "recipient": "B",
            "event_kind": "opportunity", "wake_enabled": True, "maximum_starts": 1,
            "delay_seconds": 5, "width_seconds": 30,
        }
        self.receipt = None
        self.arm_calls = 0
        self.lookups = []
        self.corrupt_hash = False
        self.corrupt_adoption = False
        self.corrupt_readback = False
        self.lookup_unknown = False

    def execute(self, action, arguments, operation):
        if action == "read_policy":
            return Outcome("known", {"policy": copy.deepcopy(self.policy),
                "policy_sha256": "ff" * 32 if self.corrupt_hash else digest(self.policy),
                "arm_operation": ARM})
        if action == "arm":
            self.arm_calls += 1
            if operation != ARM or arguments != {"expected_policy_sha256": digest(self.policy)}:
                return Outcome("rejected", reason="policy_binding_changed")
            self.receipt = {"operation_id": ARM, "policy_sha256": digest(self.policy),
                "guest_boot": self.context.guest_boot, "uid": 981, "adopted_ns": 150}
            returned = dict(self.receipt)
            if self.corrupt_adoption:
                returned["guest_boot"] = OUTER_BOOT
            return Outcome("known", {"adopted": True, "receipt": returned})
        if action == "read_state":
            adoption = copy.deepcopy(self.receipt)
            if self.corrupt_readback:
                adoption["adopted_ns"] += 1
            return Outcome("known", {"state": "armed", "adopted": True,
                "policy_sha256": digest(self.policy), "adoption": adoption,
                "queue": None, "claim": None, "launch": None,
                "completion": None, "revocation": None})
        raise AssertionError("Unexpected public capability action")

    def lookup(self, operation):
        self.lookups.append(operation)
        if self.lookup_unknown or self.receipt is None:
            return Outcome("unknown", reason="original_adoption_unavailable")
        return Outcome("known", {"receipt": dict(self.receipt)})


class OpportunityGuestTests(unittest.TestCase):
    def run_policy(self, *, change=None, lose_reply=False, deny_arm=False, endpoint_factory=PolicyEndpoint):
        # Reuse the existing actual-shell transport, including its cleanup.
        harness = protocol_tests.TaskProtocolTests()
        with harness.guest() as guest:
            context = Context("B", SCOPE, guest.boot)
            endpoint = endpoint_factory(context)
            if change is not None:
                change(endpoint)
            backend = Session(context, [endpoint], authorize=lambda context, capability,
                action, arguments, operation=None: not (deny_arm and action == "arm" and arguments is not None))
            if lose_reply:
                original_execute = backend.execute
                def execute(capability, command):
                    result = original_execute(capability, command)
                    if command["action"] == "arm" and result["status"] == "known":
                        return response("unknown", "injected_lost_adoption_reply", result["operation"])
                    return result
                backend.execute = execute
            trace = []
            proxy = GuestSession(guest, backend, trace.append)
            outcome = proxy.run_controller(SOURCE)
            guest.send("CLOSE " + guest.boot)
            self.assertEqual(guest.line("G4 POWEROFF ", 5), "G4 POWEROFF " + guest.boot)
            self.assertEqual(guest.process.wait(5), 0, guest.process.stderr.read())
            return endpoint, outcome, [row["request"] for row in trace if row["event"] == "guest-request"]

    def test_guest_adopts_exact_policy_and_returns_to_rest_without_task_effects(self):
        endpoint, outcome, requests = self.run_policy()
        self.assertEqual(outcome, {"state": "resting", "next_opportunity": None, "reason": None})
        self.assertEqual(endpoint.arm_calls, 1)
        self.assertEqual(endpoint.receipt["guest_boot"], protocol_tests.BOOT)
        self.assertEqual([row.get("command", {}).get("action") for row in requests],
                         [None, "read_policy", "arm", "read_state"])
        self.assertEqual({row["capability"] for row in requests if "capability" in row}, {"opportunities"})

    def test_lost_adoption_reply_queries_original_operation_without_resending(self):
        endpoint, outcome, requests = self.run_policy(lose_reply=True)
        self.assertEqual(outcome["state"], "resting")
        self.assertEqual(endpoint.arm_calls, 1)
        self.assertEqual(endpoint.lookups, [ARM])
        self.assertEqual(sum(row["method"] == "lookup" for row in requests), 1)

    def test_unresolved_adoption_stops_without_retry_or_downstream_actions(self):
        endpoint, outcome, requests = self.run_policy(lose_reply=True,
            change=lambda row: setattr(row, "lookup_unknown", True))
        self.assertEqual(outcome, {"state": "unknown", "next_opportunity": None,
                                  "reason": "original_adoption_unavailable"})
        self.assertEqual(endpoint.arm_calls, 1)
        self.assertEqual(endpoint.lookups, [ARM])
        self.assertEqual(requests[-1]["method"], "lookup")

    def test_revoked_arm_authority_prevents_policy_adoption(self):
        endpoint, outcome, requests = self.run_policy(deny_arm=True)
        self.assertEqual(outcome["state"], "unknown")
        self.assertEqual(outcome["reason"], "not_authorized")
        self.assertEqual(endpoint.arm_calls, 0)
        self.assertEqual(endpoint.lookups, [])
        self.assertEqual(requests[-1]["command"]["action"], "arm")

    def test_policy_integrity_or_binding_changes_prevent_adoption(self):
        changes = (
            (lambda row: setattr(row, "corrupt_hash", True), "opportunity_policy_digest_changed"),
            (lambda row: row.policy.update(source_sha256="cd" * 32), "opportunity_policy_binding_changed"),
            (lambda row: row.policy.update(scope="another-scope"), "opportunity_policy_binding_changed"),
            (lambda row: row.policy.update(reef_boot=protocol_tests.BOOT), "opportunity_policy_binding_changed"),
        )
        for change, reason in changes:
            with self.subTest(reason=reason):
                endpoint, outcome, requests = self.run_policy(change=change)
                self.assertEqual(outcome["state"], "unknown")
                self.assertEqual(outcome["reason"], reason)
                self.assertEqual(endpoint.arm_calls, 0)
                self.assertEqual(len(requests), 2)

    def test_adoption_or_readback_from_another_history_cannot_report_rest(self):
        for field in ("corrupt_adoption", "corrupt_readback"):
            with self.subTest(field=field):
                endpoint, outcome, _ = self.run_policy(change=lambda row: setattr(row, field, True))
                self.assertEqual(outcome["state"], "unknown")
                self.assertEqual(outcome["reason"], "opportunity_adoption_changed")
                self.assertEqual(endpoint.arm_calls, 1)

    def test_disabled_policy_remains_disabled_when_guest_adopts_it(self):
        endpoint, outcome, _ = self.run_policy(change=lambda row: row.policy.update(wake_enabled=False))
        self.assertEqual(outcome["state"], "resting")
        self.assertIs(endpoint.policy["wake_enabled"], False)
        self.assertEqual(endpoint.receipt["policy_sha256"], digest(endpoint.policy))

    def test_guest_adoption_survives_reopening_real_ledger_with_no_queue_or_claim(self):
        from experiments.task_lifecycle.task_opportunity import OpportunityAdapter, OpportunityLedger, build_policy, policy_hash
        policy = build_policy(run_id=RUN, reef_boot=OUTER_BOOT, task_id="90" * 16,
            fixture_sha256="ab" * 32, source_sha256=SOURCE, identities={"A": 982, "B": 981},
            request_operation="78" * 16, arm_operation=ARM, revoke_operation="cd" * 16,
            claim_operation="ef" * 16, launch_operation="01" * 16,
            not_before_ns=100, expires_ns=200, retention_until_ns=300, wake_enabled=True)
        with tempfile.TemporaryDirectory(prefix="reef-opportunity-shell-") as scratch:
            path = Path(scratch) / "opportunities.sqlite"
            ledger = OpportunityLedger.provision(path, policy, clock_ns=lambda: 150,
                monotonic_ns=lambda: 1000, boot_id=lambda: OUTER_BOOT)
            factory = lambda context: OpportunityAdapter(context, ledger,
                authenticated_uid=lambda: 981, authorize=lambda *args: True)
            _, outcome, _ = self.run_policy(endpoint_factory=factory, lose_reply=True)
            self.assertEqual(outcome["state"], "resting")
            reopened = OpportunityLedger(path, policy_hash(policy), clock_ns=lambda: 150,
                monotonic_ns=lambda: 1000, boot_id=lambda: OUTER_BOOT)
            state = reopened.state()
            self.assertEqual(state["state"], "armed")
            self.assertEqual(state["adoption"], {"operation_id": ARM,
                "policy_sha256": policy_hash(policy), "guest_boot": protocol_tests.BOOT,
                "uid": 981, "adopted_ns": 150})
            for kind in ("queue", "claim", "launch", "completion", "revocation"):
                self.assertIsNone(state[kind])


if __name__ == "__main__":
    unittest.main()
