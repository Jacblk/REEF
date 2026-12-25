"""Per-member (credential_ref, model, reasoning_effort) bindings and non-secret catalog projection."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import ContextCompactionPolicy
from reef.core._impl.model_bindings import ModelBindingError
from reef.core._impl.profile_store import validate_routes
from reef.core._impl.service import CoreService
from tests.core import test_runtime as fixtures


class MemberModelTierBindingTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def _register_deepseek_with_key(self, connection_id="ds-parent", *, model="deepseek-flash", effort="high",
                                    actor_human_id=None):
        self.core.register_api_key(
            connection_id, "DeepSeek", model=model, reasoning_effort=effort, actor_human_id=actor_human_id,
        )
        self.core.set_api_key(connection_id, "sk-secret-parent-token-value", actor_human_id=actor_human_id)

    def test_refresh_reports_the_effective_source_even_when_a_variant_lookup_fails(self):
        self._register_deepseek_with_key()
        key = self.core.ensure_member_model_connection(
            credential_ref="ds-parent", model="deepseek-flash", reasoning_effort="low")

        def discover(connection):
            if connection == "ds-parent":
                return {"source": "provider_catalog", "context_window_tokens": 65536}
            raise OSError("Catalog unavailable")

        for previous in (None, 32768):
            if previous:
                self.core.configure_compaction(connection_id="ds-parent", policy=ContextCompactionPolicy(previous))
            with patch.object(self.core, "_discover_context", discover):
                report = self.core.refresh_compaction()
            self.assertIn(key, report["refreshed"])
            saved = self.reopen().compaction_status()["connections"][key]
            self.assertEqual((saved["context_window_tokens"], saved["inherited_from"]), (65536, "ds-parent"))

    def test_effective_policy_follows_an_effort_change_but_respects_an_explicit_choice(self):
        self._register_deepseek_with_key()
        parent = "ds-parent"
        self.core.configure_compaction(connection_id=parent, policy=ContextCompactionPolicy(65536))
        self.core.configure_request(parent, total_seconds=90, max_retries=0, max_response_bytes=2097152)
        changed = self.core.ensure_member_model_connection(
            credential_ref=parent, model="deepseek-flash", reasoning_effort="low")
        other = self.core.ensure_member_model_connection(
            credential_ref=parent, model="deepseek-reasoner", reasoning_effort="low")
        core = self.reopen()
        windows = core.compaction_status()["connections"]
        self.assertEqual(windows[changed]["context_window_tokens"], 65536)
        self.assertNotIn(other, windows)
        policy = core.effective_policy(changed)
        self.assertEqual(policy["connection_id"], changed)
        self.assertEqual(policy["reasoning_effort"], "low")
        self.assertEqual(core.effective_policy(parent)["reasoning_effort"], "high")
        self.assertEqual(policy["sources"], {"context": parent, "request": parent, "output": "adapter"})
        self.assertEqual(policy["request"]["total_seconds"], 90)
        self.assertEqual(policy["request"]["max_retries"], 0)
        self.assertEqual(policy["effective"]["max_output_tokens"], 8192)
        self.assertEqual(policy["effective"]["max_event_bytes"], 2097152)
        self.assertEqual(policy["effective"]["max_result_bytes"], 2097152 + 4096)
        self.assertIsNone(policy["effective"]["max_model_steps"])
        self.assertIn("max_model_steps", policy["legacy_turn_limits"])
        self.assertNotIn("sk-secret-parent", json.dumps(policy))
        core.configure_compaction(connection_id=parent, policy=ContextCompactionPolicy(32768))
        self.assertEqual(core.effective_policy(changed)["context"]["context_window_tokens"], 32768)
        core.configure_request(changed, total_seconds=60)
        core.configure_compaction(connection_id=changed, policy=None)
        core = self.reopen()
        disabled = core.effective_policy(changed)
        self.assertIsNone(disabled["context"])
        self.assertEqual(disabled["sources"]["request"], changed)
        self.assertEqual(disabled["request"]["total_seconds"], 60)
        core.configure_compaction(connection_id=changed, policy=ContextCompactionPolicy(16384))
        self.assertEqual(self.reopen().effective_policy(changed)["sources"]["context"], changed)

    def test_member_model_options_projects_non_secret_catalog_and_hides_credentials(self):
        self.core.register_api_key("ant-main", "Anthropic", model="claude-opus-5-5", reasoning_effort="high")
        created = self.core.create_member("Aria", "Seed", uuid4().hex, connection_id="ant-main")
        self.assertEqual(created["status"], "known", created)
        member_id = created["result"]["member"]["member_id"]

        before_key = self.core.member_model_options(member_id)
        self.assertTrue(before_key["available"])
        self.assertEqual(before_key["provider"], "Anthropic")
        self.assertEqual(before_key["auth_method"], "api_credentials")
        self.assertEqual(before_key["current_model"], "claude-opus-5-5")
        self.assertEqual(before_key["current_reasoning_effort"], "high")
        self.assertTrue(before_key["effort_optional"])
        self.assertTrue(before_key["allow_custom_model"])
        self.assertFalse(before_key["credential_ready"])
        self.assertEqual(before_key["reason"], "auth_required")

        secret = "sk-ant-top-secret-never-expose"
        self.core.set_api_key("ant-main", secret)
        after_key = self.core.member_model_options(member_id)
        self.assertTrue(after_key["available"])
        self.assertTrue(after_key["credential_ready"])
        self.assertIsNone(after_key["reason"])

        serialized = json.dumps(after_key)
        for forbidden in ("ant-main", secret, "api.anthropic.com", str(self.root),
                          "credential_ref", "connection_id", "endpoint", "allow_env", "owner_human_id"):
            self.assertNotIn(forbidden, serialized)

        # Suspended root human makes options unavailable with human_suspended.
        with patch.object(self.core.humans, "activity_paused", return_value=True):
            paused = self.core.member_model_options(member_id)
        self.assertFalse(paused["available"])
        self.assertEqual(paused["reason"], "human_suspended")
        self.assertEqual(paused["models"], [])

    def test_derived_binding_shares_credential_ref_without_duplicating_keys_and_stays_independent(self):
        self._register_deepseek_with_key("ds-parent", model="deepseek-flash", effort="high")
        self.core.register_api_key("alt-route", "Anthropic", model="claude-opus-5-5", reasoning_effort="low")
        self.core.set_api_key("alt-route", "sk-alt-token")
        self.core.configure_request("ds-parent", first_response_seconds=42.0)

        first = self.core.create_member("Parent", "First", uuid4().hex, connection_id="ds-parent")
        self.assertEqual(first["status"], "known", first)
        parent_id = first["result"]["member"]["member_id"]

        # Snapshot selection choosing a different model & reasoning tier on the parent's credential_ref.
        snap = self.core.snapshot_member_model_binding(parent_id, model="deepseek-reasoner", reasoning_effort="low")
        self.assertEqual(snap["credential_ref"], "ds-parent")
        self.assertEqual(snap["model"], "deepseek-reasoner")
        self.assertEqual(snap["reasoning_effort"], "low")
        self.assertTrue(snap["credential_ready"])

        # Same model+effort as base reuses ds-parent directly without creating a derived connection.
        same_id = self.core.ensure_member_model_connection(
            credential_ref="ds-parent", model="deepseek-flash", reasoning_effort="high",
        )
        self.assertEqual(same_id, "ds-parent")

        # Create newborn member and bind it to the derived (credential_ref, model, reasoning_effort).
        derived_id = self.core.ensure_member_model_connection(
            credential_ref="ds-parent", model="deepseek-reasoner", reasoning_effort="low",
        )
        self.assertTrue(derived_id.startswith("mb-"))
        self.assertNotEqual(derived_id, "ds-parent")
        # Idempotent deterministic resolution.
        self.assertEqual(
            self.core.ensure_member_model_connection(
                credential_ref="ds-parent", model="deepseek-reasoner", reasoning_effort="low",
            ),
            derived_id,
        )

        # Credential directory is shared; no duplicate key directory exists for derived_id.
        self.assertTrue((self.root / "credentials" / "ds-parent").exists())
        self.assertFalse((self.root / "credentials" / derived_id).exists())
        with self.assertRaises(ValueError):
            self.core.set_api_key(derived_id, "sk-should-fail")
        with self.assertRaises(ValueError):
            self.core.remove_api_key(derived_id)

        # Derived connection inherits parent request_policy.
        self.assertEqual(self.core.request_policy(derived_id)["first_response_seconds"], 42.0)

        # Derived connection is annotated with credential_ref in connections_snapshot.
        snap_conns = {row["connection_id"]: row for row in self.core.connections_snapshot()["connections"]}
        self.assertEqual(snap_conns[derived_id]["credential_ref"], "ds-parent")
        self.assertNotIn("credential_ref", snap_conns["ds-parent"])
        self.assertTrue(snap_conns[derived_id]["credential"]["ready"])

        second = self.core.create_member("Child", "Independent", uuid4().hex, connection_id=derived_id)
        self.assertEqual(second["status"], "known", second)
        child_id = second["result"]["member"]["member_id"]

        bind_op = uuid4().hex
        bound = self.core.bind_member_model_tier(
            child_id,
            credential_ref="ds-parent",
            model="deepseek-reasoner",
            reasoning_effort="low",
            operation_id=bind_op,
            expected_generation=0,
            expected_version=0,
        )
        self.assertEqual(bound["status"], "known", bound)
        self.assertEqual(bound["result"]["connection_id"], derived_id)
        self.assertEqual(bound["result"]["credential_ref"], "ds-parent")
        self.assertEqual(bound["result"]["model"], "deepseek-reasoner")
        self.assertEqual(bound["result"]["reasoning_effort"], "low")
        self.assertEqual(bound["result"]["generation"], 1)

        # Replay with identical operation_id is idempotent.
        replay = self.core.bind_member_model_tier(
            child_id,
            credential_ref="ds-parent",
            model="deepseek-reasoner",
            reasoning_effort="low",
            operation_id=bind_op,
            expected_generation=0,
            expected_version=0,
        )
        self.assertEqual(replay["status"], "known", replay)
        self.assertEqual(replay["result"]["generation"], 1)

        # Multi-generation single-hop: child snapshotting for grandchild resolves credential_ref back to ds-parent.
        grand_snap = self.core.snapshot_member_model_binding(child_id, model="deepseek-chat", reasoning_effort="none")
        self.assertEqual(grand_snap["credential_ref"], "ds-parent")
        self.assertEqual(grand_snap["source_connection_id"], derived_id)

        # Rebinding parent to alt-route does NOT change child's independent binding.
        rebound_parent = self.core.rebind_model(parent_id, "alt-route", 0, uuid4().hex)
        self.assertEqual(rebound_parent["status"], "known", rebound_parent)
        fresh = self.reopen()
        child_brain = fresh.brain(child_id, "read")["result"]["brain"]
        self.assertEqual(child_brain["connection"]["connection_id"], derived_id)
        self.assertEqual(child_brain["connection"]["model"], "deepseek-reasoner")
        self.assertEqual(child_brain["connection"]["reasoning_effort"], "low")

    def test_selection_validation_enforces_catalog_and_effort_rules(self):
        self._register_deepseek_with_key("ds-parent", model="deepseek-flash", effort="max")
        parent_id = self.core.create_member("Parent", "Seed", uuid4().hex, connection_id="ds-parent")[
            "result"]["member"]["member_id"]

        # DeepSeek requires an explicit effort from (none, low, high, max).
        with self.assertRaises(ModelBindingError) as bad_effort:
            self.core.snapshot_member_model_binding(parent_id, model="deepseek-flash", reasoning_effort="medium")
        self.assertEqual(bad_effort.exception.reason, "invalid_reasoning_effort")

        with self.assertRaises(ModelBindingError) as none_effort:
            self.core.snapshot_member_model_binding(parent_id, model="deepseek-flash", reasoning_effort=None)
        self.assertEqual(none_effort.exception.reason, "invalid_reasoning_effort")

        with self.assertRaises(ModelBindingError) as bad_model:
            self.core.snapshot_member_model_binding(parent_id, model="bad/slash-model", reasoning_effort="low")
        self.assertEqual(bad_model.exception.reason, "unsupported_model")

        # Optional-effort protocol (Anthropic) accepts explicit None.
        self.core.register_api_key("ant-opt", "Anthropic", model="claude-opus-5-5", reasoning_effort="high")
        self.core.set_api_key("ant-opt", "sk-ant-key")
        ant_member = self.core.create_member("Ant", "Seed", uuid4().hex, connection_id="ant-opt")[
            "result"]["member"]["member_id"]
        opt_snap = self.core.snapshot_member_model_binding(ant_member, model="claude-sonnet-5", reasoning_effort=None)
        self.assertEqual(opt_snap["model"], "claude-sonnet-5")
        self.assertIsNone(opt_snap["reasoning_effort"])

    def test_codex_subscription_catalog_projection_and_independent_tier_binding(self):
        self.core.register_openai("codex-main", model="gpt-5.2", reasoning_effort="high")
        reg = self.core.register_account("CodexMain", uuid4().hex)
        account_id = reg["result"]["account"]["account_id"]
        codex_ref = "codex:" + ("a" * 64)
        wrong_ref = "codex:" + ("b" * 64)
        # Mark account verified/linked with a codex account_ref and seed a dated Codex catalog observation.
        accounts = self.core._accounts.read()
        accounts["accounts"][account_id].update(
            state="verified",
            account_ref=codex_ref,
            canonical_account_id=account_id,
            codex_linked=True,
        )
        self.core._accounts.write(accounts)

        parent_id = self.core.create_member("CodexParent", "Seed", uuid4().hex, connection_id="codex-main")[
            "result"]["member"]["member_id"]
        bound_acc = self.core.bind_account(parent_id, account_id, 0, uuid4().hex)
        self.assertEqual(bound_acc["status"], "known", bound_acc)

        fake_summary = {
            "account_id": account_id,
            "eligible": True,
            "linked": True,
            "models": {
                "gpt-5.2": ["low", "medium", "high"],
                "gpt-5.2-mini": ["minimal", "low", "medium"],
            },
            "plan": "pro",
            "reason": None,
        }
        with patch.object(self.core._codex, "enabled", True), \
                patch.object(type(self.core._codex), "available", new=property(lambda _self: True)), \
                patch.object(self.core._codex, "summary", return_value=fake_summary):
            opts = self.core.member_model_options(parent_id)
            self.assertTrue(opts["available"])
            self.assertTrue(opts["credential_ready"])
            self.assertFalse(opts["allow_custom_model"])
            self.assertEqual(
                opts["models"],
                [
                    {"model": "gpt-5.2", "reasoning_efforts": ["low", "medium", "high"]},
                    {"model": "gpt-5.2-mini", "reasoning_efforts": ["minimal", "low", "medium"]},
                ],
            )
            self.assertNotIn(codex_ref, json.dumps(opts))
            self.assertNotIn(account_id, json.dumps(opts))

            # Rejects model outside Codex catalog and effort outside that model's supported tiers.
            with self.assertRaises(ModelBindingError) as out_of_cat:
                self.core.snapshot_member_model_binding(parent_id, model="gpt-99", reasoning_effort="low")
            self.assertEqual(out_of_cat.exception.reason, "unsupported_model")
            with self.assertRaises(ModelBindingError) as out_of_tier:
                self.core.snapshot_member_model_binding(parent_id, model="gpt-5.2-mini", reasoning_effort="high")
            self.assertEqual(out_of_tier.exception.reason, "invalid_reasoning_effort")

            # Valid Codex tier selection snapshots account_id/account_ref and binds newborn independently.
            snap = self.core.snapshot_member_model_binding(parent_id, model="gpt-5.2-mini", reasoning_effort="low")
            self.assertEqual(snap["credential_ref"], "codex-main")
            self.assertEqual(snap["account_id"], account_id)
            self.assertEqual(snap["account_ref"], codex_ref)

            derived = self.core.ensure_member_model_connection(
                credential_ref="codex-main", model="gpt-5.2-mini", reasoning_effort="low",
            )
            child_id = self.core.create_member("CodexChild", "Seed", uuid4().hex, connection_id=derived)[
                "result"]["member"]["member_id"]

            # Mismatched expected_account_ref is rejected before binding.
            mismatch = self.core.bind_member_model_tier(
                child_id,
                credential_ref="codex-main",
                model="gpt-5.2-mini",
                reasoning_effort="low",
                operation_id=uuid4().hex,
                account_id=account_id,
                expected_account_ref=wrong_ref,
            )
            self.assertEqual(mismatch["status"], "rejected")
            self.assertEqual(mismatch["reason"], "account_reference_mismatch")

            # Matching account_ref commits both derived BrainConnection and shared subscription AccountStore binding.
            bound_child = self.core.bind_member_model_tier(
                child_id,
                credential_ref="codex-main",
                model="gpt-5.2-mini",
                reasoning_effort="low",
                operation_id=uuid4().hex,
                account_id=account_id,
                expected_account_ref=codex_ref,
            )
            self.assertEqual(bound_child["status"], "known", bound_child)
            self.assertEqual(bound_child["result"]["binding"]["account_id"], account_id)
            self.assertEqual(bound_child["result"]["model"], "gpt-5.2-mini")
            self.assertEqual(bound_child["result"]["reasoning_effort"], "low")
            child_brain = self.core.brain(child_id, "read")["result"]["brain"]
            self.assertEqual(child_brain["connection"]["model"], "gpt-5.2-mini")
            self.assertEqual(child_brain["connection"]["reasoning_effort"], "low")

    def test_profile_store_validate_routes_rejects_invalid_credential_ref_invariants(self):
        base = {
            "provider": "DeepSeek",
            "auth_method": "api_credentials",
            "model": "deepseek-flash",
            "endpoint": "https://api.deepseek.com/responses",
            "reasoning_effort": "max",
        }
        good_derived = {**base, "model": "deepseek-reasoner", "reasoning_effort": "low", "credential_ref": "ds-main"}
        validate_routes({"connections": {"ds-main": base, "mb-1234": good_derived}})

        # Self-reference rejected.
        with self.assertRaises(ValueError):
            validate_routes({"connections": {"ds-main": {**base, "credential_ref": "ds-main"}}})

        # Missing parent rejected.
        with self.assertRaises(ValueError):
            validate_routes({"connections": {"mb-1234": good_derived}})

        # Two-hop chain rejected.
        hop2 = {**base, "model": "deepseek-chat", "credential_ref": "mb-1234"}
        with self.assertRaises(ValueError):
            validate_routes({"connections": {"ds-main": base, "mb-1234": good_derived, "mb-5678": hop2}})

        # Owner mismatch rejected.
        other_owner = {**good_derived, "owner_human_id": uuid4().hex}
        with self.assertRaises(ValueError):
            validate_routes({"connections": {"ds-main": base, "mb-1234": other_owner}})

        # Provider / endpoint mismatch rejected.
        wrong_endpoint = {**good_derived, "endpoint": "https://evil.example/responses"}
        with self.assertRaises(ValueError):
            validate_routes({"connections": {"ds-main": base, "mb-1234": wrong_endpoint}})

    def test_non_admin_human_owner_isolation_for_derived_connections(self):
        with CoreService(self.core) as service:
            added = service.request("human_add", display_name="Alice", linux_uid=20100, operation_id=uuid4().hex)
            self.assertEqual(added["status"], "known", added)
            alice_id = added["result"]["human"]["human_id"]

        self._register_deepseek_with_key("alice-ds", model="deepseek-flash", effort="high", actor_human_id=alice_id)
        derived = self.core.ensure_member_model_connection(
            credential_ref="alice-ds", model="deepseek-reasoner", reasoning_effort="low", actor_human_id=alice_id,
        )
        # Admin cannot reference Alice's connection as its own credential_ref.
        with self.assertRaises(PermissionError):
            self.core.ensure_member_model_connection(
                credential_ref="alice-ds", model="deepseek-chat", reasoning_effort="low",
            )
        # Alice's derived connection carries owner_human_id=alice_id and shares Alice's credential directory.
        stored = self.core.profile["connections"][derived]
        self.assertEqual(stored["owner_human_id"], alice_id)
        self.assertEqual(stored["credential_ref"], "alice-ds")
        self.assertTrue((self.root / "humans" / alice_id / "credentials" / "alice-ds").exists())
        self.assertFalse((self.root / "humans" / alice_id / "credentials" / derived).exists())

        # Real human_suspend blocks new bind_member_model_tier while preserving replay of an earlier commit.
        created = self.core.create_member("AliceChild", "Seed", uuid4().hex,
                                          connection_id="alice-ds", actor_human_id=alice_id)
        self.assertEqual(created["status"], "known", created)
        alice_member = created["result"]["member"]["member_id"]
        committed_op = uuid4().hex
        committed = self.core.bind_member_model_tier(
            alice_member,
            credential_ref="alice-ds",
            model="deepseek-reasoner",
            reasoning_effort="low",
            operation_id=committed_op,
            expected_generation=0,
            expected_version=0,
            actor_human_id=alice_id,
        )
        self.assertEqual(committed["status"], "known", committed)

        with CoreService(self.core) as service:
            susp = service.request("human_suspend", human_id=alice_id, operation_id=uuid4().hex)
            self.assertEqual(susp["status"], "known", susp)

        # Suspended regular human gets human_suspended on options and new bindings, but replay still succeeds!
        opts = self.core.member_model_options(alice_member)
        self.assertFalse(opts["available"])
        self.assertEqual(opts["reason"], "human_suspended")

        replayed = self.core.bind_member_model_tier(
            alice_member,
            credential_ref="alice-ds",
            model="deepseek-reasoner",
            reasoning_effort="low",
            operation_id=committed_op,
            expected_generation=0,
            expected_version=0,
            actor_human_id=alice_id,
        )
        self.assertEqual(replayed["status"], "known", replayed)

        blocked_new = self.core.bind_member_model_tier(
            alice_member,
            credential_ref="alice-ds",
            model="deepseek-chat",
            reasoning_effort="none",
            operation_id=uuid4().hex,
            expected_generation=1,
            expected_version=1,
            actor_human_id=alice_id,
        )
        self.assertEqual(blocked_new["status"], "rejected", blocked_new)
        self.assertEqual(blocked_new["reason"], "human_suspended")
        # No orphan derived connection persisted for deepseek-chat.
        self.assertFalse(any(c["model"] == "deepseek-chat" for c in self.core.profile["connections"].values()))

        # Departure removes Alice's primary and derived connections atomically across reopen.
        self.core.humans.remove_human(
            self.core.humans.admin_id, human_id=alice_id, member_ids=[alice_member], operation_id=uuid4().hex,
        )
        self.core.execute_departure(alice_id)
        reopened = self.reopen()
        self.assertNotIn("alice-ds", reopened.profile.get("connections", {}))
        self.assertNotIn(derived, reopened.profile.get("connections", {}))

    def test_required_effort_none_rejected_no_orphans_and_replay_conflict(self):
        self._register_deepseek_with_key("ds-parent", model="deepseek-flash", effort="high")
        self.core.register_api_key("oa-api", "OpenAI", model="gpt-5.2", reasoning_effort="high")
        self.core.set_api_key("oa-api", "sk-oa-secret")

        # Required-effort direct routes must reject explicit reasoning_effort=None (never silently coerce to max).
        for cid, model in (("ds-parent", "deepseek-reasoner"), ("oa-api", "gpt-5.2-mini")):
            with self.assertRaises(ModelBindingError) as err:
                self.core.ensure_member_model_connection(credential_ref=cid, model=model, reasoning_effort=None)
            self.assertEqual(err.exception.reason, "invalid_reasoning_effort")

        # Rejected bind_member_model_tier must leave ZERO orphan derived connections in profile.
        before_conns = set(self.core.profile["connections"])
        member_id = self.core.create_member("ZeroOrphan", "Seed", uuid4().hex, connection_id="ds-parent")[
            "result"]["member"]["member_id"]
        # Direct route with expected_account_ref is rejected cleanly with no orphan connection.
        bad_ref = self.core.bind_member_model_tier(
            member_id,
            credential_ref="ds-parent",
            model="deepseek-chat",
            reasoning_effort="low",
            operation_id=uuid4().hex,
            expected_account_ref="codex:" + ("c" * 64),
        )
        self.assertEqual(bad_ref["status"], "rejected", bad_ref)
        self.assertEqual(bad_ref["reason"], "direct_connection_forbids_account")
        self.assertEqual(set(self.core.profile["connections"]), before_conns)

        # Stale generation is also rejected without leaking a derived connection.
        stale = self.core.bind_member_model_tier(
            member_id,
            credential_ref="ds-parent",
            model="deepseek-chat",
            reasoning_effort="low",
            operation_id=uuid4().hex,
            expected_generation=9,
            expected_version=0,
        )
        self.assertEqual(stale["status"], "rejected", stale)
        self.assertEqual(stale["reason"], "stale_generation")
        self.assertEqual(set(self.core.profile["connections"]), before_conns)

        # Direct 2-hop credential_ref is rejected cleanly.
        derived_id = self.core.ensure_member_model_connection(
            credential_ref="ds-parent", model="deepseek-reasoner", reasoning_effort="low",
        )
        with self.assertRaises(ModelBindingError) as hop_err:
            self.core.ensure_member_model_connection(
                credential_ref=derived_id, model="deepseek-chat", reasoning_effort="none",
            )
        self.assertEqual(hop_err.exception.reason, "invalid_credential_reference")

        # BrainConnection fingerprint: non-derived DeepSeek preserves legacy options (no reasoning_effort),
        # while derived DeepSeek pins reasoning_effort.
        base_bc = self.core._brain_connection("ds-parent")
        derived_bc = self.core._brain_connection(derived_id)
        self.assertNotIn("reasoning_effort", base_bc.options)
        self.assertEqual(derived_bc.options.get("reasoning_effort"), "low")

        # Recovery manifest emits credential_ref only on derived connections.
        from reef.core._impl.recovery import _connection_manifest
        manifest = {row["connection_id"]: row for row in _connection_manifest(self.core)}
        self.assertNotIn("credential_ref", manifest["ds-parent"])
        self.assertEqual(manifest[derived_id]["credential_ref"], "ds-parent")

    def test_provider_matrix_three_generation_commit_and_shared_subscription_serial_turns(self):
        self.assertEqual(self.core.expand_capacity(12, uuid4().hex)["status"], "known")
        # 1. Custom HTTPS + local loopback Ollama (auth_method="none") + 3-generation single-hop commit.
        self.core.register_api_key(
            "custom-gw", "Custom", model="org/v1", protocol="openai-chat",
            endpoint="https://gateway.example.com/v1/chat/completions", reasoning_effort="high",
        )
        self.core.set_api_key("custom-gw", "sk-gw-key")
        self.core.register_local("local-ol", model="llama3.2", provider="Ollama")

        m1 = self.core.create_member("Gen1", "Seed", uuid4().hex, connection_id="custom-gw")[
            "result"]["member"]["member_id"]
        # Optional-effort default on new model resolves to None in both snapshot and ensure.
        snap2 = self.core.snapshot_member_model_binding(m1, model="org/v2")
        self.assertIsNone(snap2["reasoning_effort"])
        d2 = self.core.ensure_member_model_connection(credential_ref=snap2["credential_ref"], model="org/v2")
        self.assertNotIn("reasoning_effort", self.core.profile["connections"][d2])
        m2 = self.core.create_member("Gen2", "Seed", uuid4().hex, connection_id=d2)[
            "result"]["member"]["member_id"]
        b2 = self.core.bind_member_model_tier(m2, credential_ref="custom-gw", model="org/v2",
                                              operation_id=uuid4().hex)
        self.assertEqual(b2["status"], "known", b2)
        snap3 = self.core.snapshot_member_model_binding(m2, model="org/v3", reasoning_effort="low")
        self.assertEqual(snap3["credential_ref"], "custom-gw")
        m3_id = self.core.create_member("Gen3", "Seed", uuid4().hex, connection_id="custom-gw")[
            "result"]["member"]["member_id"]
        b3 = self.core.bind_member_model_tier(m3_id, credential_ref=snap3["credential_ref"],
                                              model="org/v3", reasoning_effort="low", operation_id=uuid4().hex)
        self.assertEqual(b3["status"], "known", b3)
        self.assertEqual(b3["result"]["credential_ref"], "custom-gw")

        # Local loopback Ollama options show credential_ready=True without any API key.
        ol_member = self.core.create_member("LocalM", "Seed", uuid4().hex, connection_id="local-ol")[
            "result"]["member"]["member_id"]
        ol_opts = self.core.member_model_options(ol_member)
        self.assertTrue(ol_opts["available"])
        self.assertTrue(ol_opts["credential_ready"])
        self.assertEqual(ol_opts["auth_method"], "none")
        ol_derived = self.core.ensure_member_model_connection(
            credential_ref="local-ol", model="qwen2.5:7b", reasoning_effort=None,
        )
        self.assertEqual(self.core.profile["connections"][ol_derived]["credential_ref"], "local-ol")

        # 2. Coding CLI (Grok) read-only member_model_options must NOT create accounts/<id> on disk,
        #    and rejects unsupported model / non-None reasoning_effort.
        with patch.object(self.core, "_coding_clients", {"Grok": self.root / "fake-grok"}):
            self.core.register_coding_cli("grok-main", provider="Grok", model="grok-4.7")
            grok_acc = self.core.register_account("GrokAcc", uuid4().hex, provider="Grok")[
                "result"]["account"]["account_id"]
            grok_ref = "grok:" + ("d" * 64)
            acc_state = self.core._accounts.read()
            acc_state["accounts"][grok_acc].update(state="verified", account_ref=grok_ref, canonical_account_id=grok_acc)
            self.core._accounts.write(acc_state)
            grok_member = self.core.create_member("GrokM", "Seed", uuid4().hex, connection_id="grok-main")[
                "result"]["member"]["member_id"]
            self.assertEqual(self.core.bind_account(grok_member, grok_acc, 0, uuid4().hex)["status"], "known")
            acc_dir = self.root / "accounts" / grok_acc
            self.assertFalse(acc_dir.exists())
            grok_opts = self.core.member_model_options(grok_member)
            self.assertTrue(grok_opts["available"])
            self.assertFalse(grok_opts["credential_ready"])
            self.assertFalse(acc_dir.exists())
            with self.assertRaises(ModelBindingError) as grok_effort:
                self.core.snapshot_member_model_binding(grok_member, model="grok-4.7", reasoning_effort="high")
            self.assertEqual(grok_effort.exception.reason, "invalid_reasoning_effort")

        # 3. GitHub-Copilot catalog projection and derived connection.
        with patch.object(self.core, "_copilot_python", "/usr/bin/python3"):
            self.core.register_copilot("cop-main", model="gpt-5")
            cop_acc = self.core.register_account("CopAcc", uuid4().hex, provider="GitHub-Copilot")[
                "result"]["account"]["account_id"]
            cop_ref = "github-copilot:" + ("e" * 64)
            acc_state = self.core._accounts.read()
            acc_state["accounts"][cop_acc].update(state="verified", account_ref=cop_ref, canonical_account_id=cop_acc)
            self.core._accounts.write(acc_state)
            cop_member = self.core.create_member("CopM", "Seed", uuid4().hex, connection_id="cop-main")[
                "result"]["member"]["member_id"]
            self.assertEqual(self.core.bind_account(cop_member, cop_acc, 0, uuid4().hex)["status"], "known")
            cop_opts = self.core.member_model_options(cop_member)
            self.assertTrue(cop_opts["available"])
            self.assertTrue(cop_opts["credential_ready"])
            self.assertEqual(cop_opts["reasoning_efforts"], [])
            cop_derived = self.core.ensure_member_model_connection(
                credential_ref="cop-main", model="claude-sonnet-4", reasoning_effort=None,
            )
            self.assertEqual(self.core.profile["connections"][cop_derived]["credential_ref"], "cop-main")

        # 4. Shared subscription account retains whole-turn serial ownership across base + derived members
        #    and detects conflicting expected_account_ref on operation_id replay.
        self.core.register_openai("codex-s", model="gpt-5.2", reasoning_effort="high")
        s_acc = self.core.register_account("CodexSerial", uuid4().hex)["result"]["account"]["account_id"]
        s_ref = "codex:" + ("f" * 64)
        acc_state = self.core._accounts.read()
        acc_state["accounts"][s_acc].update(
            state="verified", account_ref=s_ref, canonical_account_id=s_acc, codex_linked=True,
        )
        self.core._accounts.write(acc_state)
        sm1 = self.core.create_member("Serial1", "Seed", uuid4().hex, connection_id="codex-s")[
            "result"]["member"]["member_id"]
        sm2 = self.core.create_member("Serial2", "Seed", uuid4().hex, connection_id="codex-s")[
            "result"]["member"]["member_id"]
        self.assertEqual(self.core.bind_account(sm1, s_acc, 0, uuid4().hex)["status"], "known")
        op_serial = uuid4().hex
        res_sm2 = self.core.bind_member_model_tier(
            sm2, credential_ref="codex-s", model="gpt-5.2-mini", reasoning_effort="low",
            operation_id=op_serial, account_id=s_acc, expected_account_ref=s_ref,
        )
        self.assertEqual(res_sm2["status"], "known", res_sm2)
        # Replaying same operation_id with a different expected_account_ref is rejected as operation_conflict.
        conflict = self.core.bind_member_model_tier(
            sm2, credential_ref="codex-s", model="gpt-5.2-mini", reasoning_effort="low",
            operation_id=op_serial, account_id=s_acc, expected_account_ref="codex:" + ("1" * 64),
        )
        self.assertEqual(conflict["status"], "rejected", conflict)
        self.assertEqual(conflict["reason"], "operation_conflict")

        # While sm1 holds a live turn on shared s_ref, sm2 (on its derived connection) cannot concurrently
        # acquire the same subscription account turn slot (whole-turn serial ownership).
        import time
        self.core._resources.measure({"worker_slots": 4, "reserve_slots": 1}, uuid4().hex)
        obs = self.core._resources.observe(
            s_ref,
            {"source": "operator_evidence", "observed_at_ns": time.time_ns(), "valid_for_seconds": 600,
             "authorization": "authorized", "availability": "available", "included_only": "unverified"},
            uuid4().hex,
            route_id=s_acc,
        )
        self.assertEqual(obs["status"], "known", obs)
        op1, op2 = uuid4().hex, uuid4().hex
        b1 = self.core.member_account(sm1)
        b2 = self.core.member_account(sm2)
        grant1 = self.core._resources.admit(
            sm1, b1["account_ref"], op1, binding_version=b1["version"], route_id=b1["account_id"],
        )
        self.assertEqual(grant1["status"], "known", grant1)
        self.assertEqual(grant1["result"]["state"], "active", grant1)
        grant2 = self.core._resources.admit(
            sm2, b2["account_ref"], op2, binding_version=b2["version"], route_id=b2["account_id"],
        )
        self.assertEqual(grant2["status"], "rejected", grant2)
        self.assertEqual(grant2["reason"], "account_busy")


if __name__ == "__main__":
    unittest.main()
