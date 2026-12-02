"""Fresh-binding and actual launch-boundary controls without native effects."""

import copy
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

from reef.capabilities.contracts import Outcome
from reef.capabilities import Context
from experiments.task_lifecycle.task_live_opportunity import draft_manifest, validate_manifest, run, OpportunityLaunchGrant, ScopedOpportunityEndpoint
from experiments.task_lifecycle.task_opportunity import OpportunityLedger, policy_hash
from tests.experiments.task_lifecycle.test_task_live import manifest as inspection


def manifest(enabled=False):
    return draft_manifest(inspection(), choice="decline", run_id=uuid4().hex,
        task_id=uuid4().hex, bootstrap_id=uuid4().hex, not_before_ns=100_000_000_000,
        expires_ns=400_000_000_000, retain_until_ns=86500_000_000_000, wake_enabled=enabled)


class OpportunityNativeAdmissionTests(unittest.TestCase):
    def test_draft_defaults_to_queued_only_and_does_not_authorize_execution(self):
        row = manifest()
        self.assertFalse(row["wake_policy"]["wake_enabled"])
        self.assertFalse(row["authorization"]["authorized"])
        self.assertEqual(row["limits"]["starts"], 2)
        self.assertEqual(row["limits"]["provider_calls"], 0)
        self.assertEqual(validate_manifest(row, require_live=False), row)
        with self.assertRaises(ValueError):
            validate_manifest(row, now_ns=150_000_000_000)

    def test_positive_execution_needs_fresh_approval_and_enabled_bound_policy(self):
        row = manifest(True)
        row["authorization"].update(authorized=True, reference="fresh-opportunity-loop")
        row["bootstrap"]["approval_ref"] = "fresh-opportunity-loop"
        self.assertEqual(validate_manifest(row, now_ns=150_000_000_000), row)
        for mutate in (lambda r: r["wake_policy"].update(wake_enabled=False),
                       lambda r: r["wake_policy"].update(source_sha256="ab" * 32),
                       lambda r: r["wake_policy"].update(task_id=uuid4().hex),
                       lambda r: r["wake_policy"].update(request_operation=uuid4().hex),
                       lambda r: r["wake_policy"].update(delay_seconds=6),
                       lambda r: r["wake_policy"]["identities"].update(B=12345),
                       lambda r: r["bootstrap"].update(grant_id=r["wake_policy"]["request_operation"]),
                       lambda r: r["bootstrap"].update(grant_id=r["wake_policy"]["claim_operation"]),
                       lambda r: r["limits"].update(starts=3),
                       lambda r: r["limits"].update(provider_calls=1),
                       lambda r: r["authorization"].update(scope="native-terminal-task")):
            changed = copy.deepcopy(row)
            mutate(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_manifest(changed, now_ns=150_000_000_000)

    def test_unapproved_execution_creates_no_state_or_runtime(self):
        with tempfile.TemporaryDirectory(prefix="reef-opportunity-admission-") as scratch:
            root = Path(scratch)
            path = root / "draft.json"
            path.write_text(json.dumps(manifest(True)), encoding="ascii")
            with self.assertRaises(ValueError):
                run(path, root / "proof", root / "state", root / "grants", root / "runtime")
            self.assertEqual([p.name for p in root.iterdir()], ["draft.json"])

    def test_launch_boundary_consumes_the_original_claim_with_fresh_observations(self):
        seen = []
        claim = {"operation_id": "ab" * 16, "unit": "original.service"}
        def reserve(operation, *, authority, observe):
            seen.append((operation, authority(), observe()))
            return Outcome("known", {"launch": {"unit": "original.service"}})
        adapter = SimpleNamespace(opportunities=SimpleNamespace(reserve_launch=reserve),
            authority=lambda: True, observe=lambda label: {"label": label},
            record=lambda *args, **kwargs: None)
        grant = OpportunityLaunchGrant(adapter, SimpleNamespace(unit="original.service"), claim)
        grant.consume(2)
        self.assertEqual(seen, [(claim["operation_id"], True, {"label": "launch-boundary"})])
        with self.assertRaises(ValueError):
            grant.consume(1)
        self.assertEqual(len(seen), 1)

    def test_consumed_or_revoked_launch_does_not_become_a_second_start_grant(self):
        for result in (Outcome("unknown", reason="launch_already_reserved"),
                       Outcome("rejected", reason="not_authorized"),
                       Outcome("rejected", reason="habitat_not_confirmed_stopped")):
            adapter = SimpleNamespace(opportunities=SimpleNamespace(reserve_launch=lambda *a, **k: result),
                authority=lambda: False, observe=lambda label: {}, record=lambda *a, **k: None)
            grant = OpportunityLaunchGrant(adapter, SimpleNamespace(unit="original.service"),
                {"operation_id": "ab" * 16, "unit": "original.service"})
            with self.subTest(reason=result.reason), self.assertRaises(ValueError):
                grant.consume(2)

    def test_actual_endpoint_session_preserves_denied_adoption_reference(self):
        policy = manifest(True)["wake_policy"]
        with tempfile.TemporaryDirectory(prefix="reef-opportunity-policy-endpoint-") as scratch:
            root = Path(scratch)
            ledger = OpportunityLedger.provision(root / "policy.sqlite", policy,
                clock_ns=lambda: 150_000_000_000, boot_id=lambda: policy["reef_boot"])
            contexts = {name: Context(name, policy["scope"], str(uuid4())) for name in ("A", "B")}
            endpoint = ScopedOpportunityEndpoint(root / "policy.sock", ledger, contexts, authorize=lambda *args: True)
            command = {"version": 1, "action": "arm", "operation_id": policy["arm_operation"],
                       "arguments": {"expected_policy_sha256": policy_hash(policy)}}
            result = endpoint.session(contexts["A"], policy["identities"]["A"]).execute("opportunities", command)
            self.assertEqual(result, {"status": "rejected", "reason": "identity_denied", "result": None,
                "operation": {"principal": "A", "scope": policy["scope"], "capability": "opportunities",
                              "version": 1, "operation_id": policy["arm_operation"]}})
            self.assertFalse(ledger.state()["adopted"])


@unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                     "Requires Linux root and actual unprivileged policy peers")
class NativeOpportunityEndpointTests(unittest.TestCase):
    def test_actual_policy_peers_cannot_forge_b_or_adopt_its_rule(self):
        from tests.experiments.task_lifecycle.test_task_endpoint import NativeEndpointTests
        fixture = NativeEndpointTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        policy = manifest(True)["wake_policy"]
        now = time.time_ns()
        policy.update(not_before_ns=now - 10 ** 9, expires_ns=now + 60 * 10 ** 9,
            retention_until_ns=now + 120 * 10 ** 9,
            reef_boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            identities={name: fixture.uids[name] for name in ("A", "B")})
        policy["scope"] = policy["run_id"] + ":" + policy["reef_boot"]
        ledger = OpportunityLedger.provision(fixture.root / "opportunities.sqlite", policy)
        contexts = {name: Context(name, policy["scope"], str(uuid4())) for name in ("A", "B")}
        path = fixture.root / "opportunities.sock"
        command = {"method": "execute", "command": {"version": 1, "action": "arm",
            "operation_id": policy["arm_operation"], "arguments": {"expected_policy_sha256": policy_hash(policy)}}}
        with ScopedOpportunityEndpoint(path, ledger, contexts, authorize=lambda *args: True):
            for role in ("A", "Core"):
                worker = fixture.worker(role)
                context = contexts["A" if role == "A" else "B"]
                result = worker.messaging(path, context, command)
                self.assertEqual((result["status"], result["reason"]), ("rejected", "identity_denied"))
                self.assertEqual(result["operation"], None if role == "Core" else {
                    "principal": "A", "scope": policy["scope"], "capability": "opportunities",
                    "version": 1, "operation_id": policy["arm_operation"]})
                observed = worker.observations[-1]
                self.assertEqual(observed["returncode"], 0)
                self.assertEqual(observed["observed_identity"]["uid"], fixture.uids[role])
                self.assertEqual(observed["observed_identity"]["groups"], [])
                self.assertFalse(ledger.state()["adopted"])
            accepted = fixture.worker("B").messaging(path, contexts["B"], command)
            self.assertEqual(accepted["status"], "known")
            self.assertEqual(accepted["result"]["receipt"]["guest_boot"], contexts["B"].guest_boot)
            self.assertIsNone(ledger.state()["claim"])


if __name__ == "__main__":
    unittest.main()
