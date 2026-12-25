"""Operator connection policy and registration survive clean and interrupted restarts."""

import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from reef.brains import ContextCompactionPolicy, ModelStepError
from reef.core import Core
from tests.core._resource_fixture import offline_host
from tests.habitats._image import raw_image


class ConnectionStateTests(TestCase):
    def setUp(self):
        self.enterContext(offline_host())
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = Core.provision(folder / "core", image=raw_image(folder), disk_mb=32, principal="operator")
        self.boot = str(uuid4())
        self.core = self.open()

    def open(self, **options):
        return Core(self.root, principal="operator", host_boot=self.boot, **options)

    def test_slash_qualified_models_round_trip_in_policies_and_operator_windows(self):
        for route, provider in (("local", "Ollama"), ("studio", "LMStudio"),
                                ("cloud", "OpenRouter"), ("api", "Groq")):
            model = route + "/example"
            self.core.register_api_key(route, provider, model=model)
            result = self.core.configure_compaction(
                policy=ContextCompactionPolicy(8192), context_window_overrides={model: 4096})
            self.assertEqual(result["models"][model]["context_window_tokens"], 4096)
            self.core = self.open()
            self.assertEqual(self.core.compaction_status(), result)

    def test_registered_models_and_policies_outgrow_the_original_profile_together(self):
        for i in range(140):
            self.core.register_local("local-" + str(i), model="lab/variant-" + str(i))
        windows = {"lab/variant-" + str(i): 4096 + i for i in range(140)}
        selected = self.core.configure_compaction(policy=ContextCompactionPolicy(8192),
                                                  context_window_overrides=windows)
        self.assertEqual(len(selected["models"]), 140)
        reopened = self.open()
        self.assertEqual(reopened.compaction_status(), selected)
        self.assertEqual(selected["context_window_overrides"], windows)
        self.assertEqual(len(reopened.registered_connection_ids()), 140)
        bootstrap = json.loads((self.root / "core.json").read_bytes())
        self.assertNotIn("connections", bootstrap)
        self.assertNotIn("context_compaction", bootstrap)

    def test_isolated_refresh_and_manual_selection_do_not_reuse_a_namesake_window(self):
        for key, port in (("fast", 18201), ("small", 18202)):
            self.core.register_local(key, model="same", provider="Custom",
                                     endpoint=f"http://localhost:{port}/v1")
        broad = self.core.configure_compaction(connection_id="fast", policy=ContextCompactionPolicy(65536))
        self.assertEqual(set(broad["connections"]), {"fast"})
        self.assertNotIn("same", broad["models"])
        with self.assertRaises(ValueError):
            self.core.configure_compaction(policy=ContextCompactionPolicy(8192),
                                           context_window_overrides={"same": 4096})
        smaller = self.core.configure_compaction(connection_id="small", policy=ContextCompactionPolicy(8192))
        self.assertEqual(smaller["connections"]["fast"]["context_window_tokens"], 65536)
        self.assertEqual(smaller["connections"]["small"]["context_window_tokens"], 8192)
        with self.assertRaises(ModelStepError):
            self.core.configure_compaction(connection_id="small")
        self.assertEqual(self.open().compaction_status(), smaller)
        disabled = self.core.configure_compaction(connection_id="fast", policy=None)
        self.assertEqual(set(disabled["connections"]), {"small"})

    def test_offline_import_recovers_old_policies_and_does_not_guess_ambiguous_values(self):
        path = self.root / "core.json"
        legacy = json.loads(path.read_bytes())
        for i in range(131):
            self.core.register_local(f"route-{i}", model=f"private/model-{min(i, 129)}")
        legacy["connections"] = self.core.profile["connections"]
        entry = {"policy": {"context_window_tokens": 8192}, "metadata": {"source": "trusted_operator"}}
        legacy["context_compaction"] = {"version": 2, "models": {
            f"private/model-{i}": entry for i in range(130)}}
        legacy["context_compaction_overrides"] = {f"private/model-{i}": 8192 for i in range(130)}
        path.write_text(json.dumps(legacy), encoding="ascii")
        before = path.read_bytes()
        legacy_core = self.open()
        self.assertEqual(path.read_bytes(), before)
        status = legacy_core.compaction_status()
        self.assertEqual(len(status["connections"]), 129)
        self.assertEqual(status["unresolved_legacy_models"], ["private/model-129"])
        files = set(self.root.glob("connections-*.sqlite"))
        with patch("os.replace", side_effect=OSError("publication unavailable")):
            with self.assertRaises(OSError):
                legacy_core.migrate_connections()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.open().compaction_status(), status)
        self.assertEqual(set(self.root.glob("connections-*.sqlite")), files)
        report = legacy_core.migrate_connections()
        self.assertEqual(report["connections"], 131)
        self.assertEqual(self.open().compaction_status(), status)
        self.assertEqual(self.open().migrate_connections(), report)
        first = legacy_core.configure_compaction(connection_id="route-129", policy=ContextCompactionPolicy(4096))
        self.assertEqual(first["unresolved_legacy_models"], ["private/model-129"])
        legacy_core.configure_compaction(connection_id="route-130", policy=ContextCompactionPolicy(16384))
        resolved = self.open().compaction_status()
        self.assertNotIn("unresolved_legacy_models", resolved)
        self.assertEqual(resolved["legacy_windows"]["private/model-129"],
                         {"policy_tokens": 8192, "override_tokens": 8192})
        self.assertEqual(resolved["connections"]["route-129"]["context_window_tokens"], 4096)
        self.assertEqual(resolved["connections"]["route-130"]["context_window_tokens"], 16384)

    def test_missing_or_foreign_connection_store_cannot_fall_back_to_a_default(self):
        self.core.register_local("original", model="private")
        self.core.set_default_connection("original")
        store, = self.root.glob("connections-*.sqlite")
        if os.name == "posix":
            self.assertEqual(store.stat().st_mode & 0o777, 0o600)
        moved = store.with_suffix(".saved")
        store.rename(moved)
        with self.assertRaises(OSError):
            self.open()
        self.assertFalse(store.exists())
        self.assertFalse((self.root / "credentials").exists())
        other = self.root.parent / "second"
        Core.provision(other, image=Path(self.core.profile["image"]), disk_mb=32, principal="operator")
        second = Core(other, principal="operator", host_boot=self.boot)
        second.register_local("original", model="other")
        other_store, = other.glob("connections-*.sqlite")
        other_store.rename(store)
        with self.assertRaises(PermissionError):
            self.open()
        with self.assertRaises(PermissionError):
            self.core.connection("original")

    def test_retry_after_registration_finishes_the_original_binding_despite_a_new_default(self):
        from reef._foundation import digest

        path = self.root / "core.json"
        original = uuid4().hex
        legacy = json.loads(path.read_bytes())
        self.core.register_local("first", model="a")
        self.core.register_local("next", model="b")
        args = {"name": "Independent", "initial_note": "Initial", "storage_bytes": 1048576}
        legacy.update(connections=self.core.profile["connections"], default_connection="first",
                      creation_intents={original: {"connection_id": "first", "arguments_hash": digest(args)}})
        path.write_text(json.dumps(legacy), encoding="ascii")
        self.core = self.open()
        self.assertEqual(self.core.execute("members", "create", args, original)["status"], "known")
        member = self.core.members.lookup(self.core.context, original).result["member"]["member_id"]
        self.core.set_default_connection("next")
        reopened = self.open()
        restored = reopened.create_member("Independent", "Initial", original)
        self.assertEqual(restored["status"], "known", restored)
        self.assertEqual(restored["result"]["member"]["member_id"], member)
        self.assertEqual(restored["result"]["model_connection"]["connection_id"], "first")
        self.assertEqual(self.open().profile["member_connections"][member], "first")
        self.assertEqual(reopened.members.inspect_admission(reopened.context).result["occupied_members"], 1)
        self.assertEqual(reopened.create_member("Independent", "Initial", original,
                                              connection_id="next")["reason"], "operation_conflict")

    def test_inference_policy_is_selected_by_connection_and_validated_before_replacement(self):
        self.core.register_local("local", model="example")
        self.core.register_deepseek("remote")
        initial = self.core.request_policy("remote")
        self.assertEqual(initial["first_response_seconds"], 90)
        self.assertIsNone(initial["total_seconds"])
        self.assertEqual(initial["max_retries"], 2)
        custom = self.core.configure_request("local", first_response_seconds=600, idle_seconds=75,
            total_seconds=1200, max_request_bytes=48 * 1024**2, max_response_bytes=64 * 1024**2,
            max_event_bytes=12 * 1024**2, max_result_bytes=24 * 1024**2, max_retries=0, backoff_seconds=2)
        self.assertEqual(self.open().request_policy("local"), custom)
        effective = self.open().effective_policy("local")["effective"]
        for name in ("max_response_bytes", "max_event_bytes", "max_result_bytes"):
            self.assertEqual(effective[name], custom[name])
        self.assertEqual(self.open().request_policy("remote"), initial)
        for invalid in ({"idle_seconds": False}, {"total_seconds": float("inf")}, {"max_retries": -1},
                        {"first_response_seconds": 0}, {"backoff_seconds": 0},
                        {"max_request_bytes": "2048"}, {"max_response_bytes": 0}, {"model": "other"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.core.configure_request("local", **invalid)
        self.assertEqual(self.open().request_policy("local"), custom)
        changed = self.core.configure_request("local", total_seconds=None)
        self.assertIsNone(changed["total_seconds"])
        self.assertEqual(changed["max_retries"], 0)
        self.assertEqual(self.open().request_policy("local"), changed)
        self.core.configure_request("local", max_response_bytes=None, max_event_bytes=None, max_result_bytes=None)
        automatic = self.open().effective_policy("local")["effective"]
        self.assertEqual(automatic["max_response_bytes"], 4 * 1024**2)
        self.assertEqual(automatic["max_event_bytes"], 2 * 1024**2)
        self.assertEqual(automatic["max_result_bytes"], 2 * 1024**2 + 4096)

    def test_registration_order_survives_policies_and_restarts(self):
        keys = ["west", "east", "central"]
        for key in keys:
            self.core.register_local(key, model="shared")
        self.core.configure_request("west", max_retries=0)
        self.assertEqual(self.open().registered_connection_ids(), keys)

    def test_numeric_one_mib_body_stays_pinned_until_cleared_separately(self):
        self.core.register_local("fixed", model="lab")
        self.core.configure_request("fixed", max_response_bytes=1024**2, max_event_bytes=3 * 1024**2)
        self.open().configure_request("fixed", idle_seconds=120)
        report = self.open().effective_policy("fixed")
        self.assertEqual(report["effective"]["max_response_bytes"], 1024**2)
        self.assertEqual(report["effective"]["max_event_bytes"], 1024**2)
        self.assertEqual(report["request"]["max_event_bytes"], 3 * 1024**2)
        self.open().configure_request("fixed", max_response_bytes=None)
        restored = self.open().effective_policy("fixed")["effective"]
        self.assertEqual(restored["max_response_bytes"], 4 * 1024**2)
        self.assertEqual(restored["max_event_bytes"], 3 * 1024**2)

    def test_catalog_sizes_new_responses_without_setting_a_provider_token_limit(self):
        class Catalog:
            # A pre-existing custom factory can implement the original keyword-only interface.
            def __init__(self, root, *, members, context, models, timeout_seconds, reasoning_effort,
                         max_context_bytes=33554432, max_response_bytes=1048576):
                pass

            def context_limits(self, model):
                return {"source": "provider_catalog", "context_window_tokens": 65536, "max_output_tokens": 16384}

        self.core.register_local("local", model="sample")
        self.core.configure_request("local", idle_seconds=45, max_event_bytes=65536)
        self.open(api_model_access_factory=Catalog).configure_compaction(
            connection_id="local", context_window_overrides={"sample": 32768})
        core = self.open()
        policy = core.effective_policy("local")
        self.assertIsNone(policy["effective"]["max_output_tokens"])
        self.assertEqual(policy["sources"]["output"], "provider")
        self.assertEqual(policy["effective"]["max_response_bytes"], 8 * 1024**2)
        self.assertEqual(policy["effective"]["max_event_bytes"], 65536)
        self.assertEqual(policy["effective"]["max_result_bytes"], 4 * 1024**2 + 4096)
        core.configure_compaction(connection_id="local", policy=None)
        changed = self.open().effective_policy("local")
        self.assertIsNone(changed["request"]["max_response_bytes"])
        self.assertEqual(changed["effective"]["max_response_bytes"], 4 * 1024**2)
        self.assertEqual(changed["effective"]["max_event_bytes"], 65536)

    def test_catalog_output_cannot_consume_the_whole_synthetic_window_or_grow_on_override(self):
        from reef.memories import SyntheticMemoryProfile

        class Catalog:
            def __init__(self, root, **options):
                pass

            def context_limits(self, model):
                return {"source": "provider_catalog", "context_window_tokens": 32768,
                        "max_output_tokens": {"full": 32768, "near": 16383, "small": 1024}[model]}

        self.root = Core.provision(self.root.parent / "synthetic", image=self.root.parent / "trixie.raw",
            disk_mb=32, principal="operator", memory_profile=SyntheticMemoryProfile(
                expires_ns=2**62, cleanup_owner="local-policy-test"))
        options = {"api_model_access_factory": Catalog, "memory_disclosure": lambda *args: False}
        core = self.open(**options)
        for model, window, expected in (("full", None, 4096), ("near", 16384, 4096), ("small", 16384, 1024)):
            core.register_api_key(model, "OpenAI", model=model)
            core.configure_compaction(connection_id=model, context_window_overrides={model: window} if window else None)
            effective = self.open(**options).effective_policy(model)["effective"]
            self.assertEqual(effective["max_output_tokens"], expected)
            self.assertEqual(effective["max_response_bytes"], 2 * 1024**2)

    def test_independent_catalog_refresh_keeps_only_that_routes_previous_good_window(self):
        for key, port in (("one", 18201), ("two", 18202), ("unknown", 18203)):
            self.core.register_local(key, model="same", provider="Custom", endpoint=f"http://localhost:{port}/v1")
        self.core.configure_compaction(connection_id="two", policy=ContextCompactionPolicy(8096))
        visits = []

        class Catalog:
            def __init__(self, root, **options):
                self.key = root.name

            def context_limits(self, model):
                visits.append((self.key, model))
                if self.key != "one":
                    raise ModelStepError("model_catalog_unavailable")
                return {"context_window_tokens": 65536, "source": "provider_catalog"}

        result = self.open(api_model_access_factory=Catalog).refresh_compaction()
        self.assertCountEqual(visits, [(key, "same") for key in ("one", "two", "unknown")])
        self.assertEqual(result["refreshed"], ["one"])
        self.assertEqual(result["retained"], ["two"])
        self.assertEqual(result["unavailable"], ["unknown"])
        status = self.open().compaction_status()
        self.assertEqual(status["connections"]["two"]["context_window_tokens"], 8096)
        self.assertEqual(status["connections"]["one"]["context_window_tokens"], 65536)
        self.assertNotIn("unknown", status["connections"])
        self.assertNotIn("same", status["models"])

    def test_storage_pressure_prevents_registration_before_writing_the_binding(self):
        from shutil import disk_usage

        self.core.register_local("bound", model="base")
        op = uuid4().hex

        def space(path):
            result = disk_usage(path)
            return result._replace(free=1) if Path(path) == self.root else result

        with patch("shutil.disk_usage", side_effect=space):
            refused = self.core.create_member("Pat", "Initial", op, connection_id="bound")
        self.assertEqual(refused["reason"], "connection_storage_unavailable", refused)
        self.assertNotEqual(self.core.members.lookup(self.core.context, op).status, "known")
        self.assertNotIn(op, self.open().profile.get("creation_intents", {}))
        self.assertEqual(self.core.create_member("Pat", "Initial", op, connection_id="bound")["status"], "known")

    def test_a_missing_route_or_wrong_operation_hash_cannot_be_published_by_legacy_import(self):
        path = self.root / "core.json"
        legacy = json.loads(path.read_bytes())
        self.core.register_local("original", model="sample")
        legacy["connections"] = self.core.profile["connections"]
        for section, value in (("member_connections", "missing"),
                               ("creation_intents", {"connection_id": "original", "arguments_hash": "bad"})):
            with self.subTest(section=section):
                path.write_text(json.dumps({**legacy, section: {uuid4().hex: value}}), encoding="ascii")
                before = path.read_bytes()
                with self.assertRaises(ValueError):
                    self.open().migrate_connections()
                self.assertEqual(path.read_bytes(), before)

    def test_custom_context_discovery_cannot_fall_back_to_another_provider(self):
        self.core.register_api_key("gateway", "Custom", protocol="openai-responses",
            model="shared", endpoint="https://example.invalid/v1/infer")
        self.core.model_access("gateway").set_key("test-placeholder-gateway-key")
        with patch("reef.brains.CredentialBroker.acquire") as credential, patch("socket.getaddrinfo") as dns:
            with self.assertRaises(ModelStepError):
                self.core.configure_compaction(connection_id="gateway")
            result = self.core.refresh_compaction()
            self.assertEqual(result["unavailable"], ["gateway"])
            credential.assert_not_called()
            dns.assert_not_called()

    def test_incomplete_legacy_route_is_never_published(self):
        original = self.root / "core.json"
        profile = json.loads(original.read_text())
        profile["connections"] = {"bad": {}}
        original.write_text(json.dumps(profile), encoding="ascii")
        before = original.read_bytes()
        with self.assertRaises(ValueError):
            self.open().migrate_connections()
        self.assertEqual(original.read_bytes(), before)
        self.assertFalse(list(self.root.glob("connections-*.sqlite")))

    def test_generic_create_cannot_claim_an_interrupted_registration_with_different_arguments(self):
        from reef._foundation import digest

        path = self.root / "core.json"
        legacy = json.loads(path.read_bytes())
        self.core.register_local("bound", model="base")
        operation = uuid4().hex
        original = {"name": "First", "initial_note": "Initial", "storage_bytes": 1048576}
        legacy["connections"] = self.core.profile["connections"]
        legacy["creation_intents"] = {operation: {"arguments_hash": digest(original), "connection_id": "bound"}}
        path.write_text(json.dumps(legacy), encoding="ascii")
        self.core = self.open()
        wrong = self.core.execute("members", "create", {**original, "name": "Other"}, operation)
        self.assertEqual(wrong["reason"], "operation_conflict", wrong)
        self.assertNotEqual(self.core.members.lookup(self.core.context, operation).status, "known")
        created = self.core.create_member("First", "Initial", operation)
        self.assertEqual(created["result"]["model_connection"]["connection_id"], "bound")

    def test_early_operations_survive_turnover_and_default_changes(self):
        for route in ("first", "second"):
            self.core.register_local(route, model=route)
        self.core.set_default_connection("first")
        operations = {}
        for index in range(12):
            operation = uuid4().hex
            result = self.core.create_member("Example", "Initial", operation)
            member = result["result"]["member"]["member_id"]
            operations[operation] = member
            self.assertEqual(self.core.remove_member(member, uuid4().hex)["status"], "known")
            if index % 3 == 0:
                self.core = self.open()
        self.core.set_default_connection("second")
        core = self.open()
        for operation, member in operations.items():
            result = core.create_member("Example", "Initial", operation)
            self.assertEqual(result["result"]["member"]["member_id"], member)
            self.assertEqual(result["result"]["member"]["identity_state"], "removed")
            self.assertEqual(core.create_member("Example", "Initial", operation,
                                                connection_id="second")["reason"], "operation_conflict")
        admission = core.members.inspect_admission(core.context).result
        self.assertEqual(admission["occupied_members"], 0)
        self.assertEqual(admission["historical_members"], len(operations))
