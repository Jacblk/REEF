"""Offline checks at the operator and member routing boundaries."""

import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AnthropicMessagesModel, ChatToolsModel, DeepSeekResponsesModel, OpenAIResponsesModel
from reef.core._impl.api_providers import API_KEY_PROVIDERS, ApiKeyRegistrationError
from tests.core import test_runtime
from tests.core.test_anthropic_provider import _anth_sse
from tests.core.test_freehand_auth_connections import _chat_sse, _responses_sse
from tests.core import test_deepseek_model as cli


class ConnectionTests(unittest.TestCase):
    setUp = cli.DeepSeekModelChoiceTests.setUp
    invoke = cli.DeepSeekModelChoiceTests.invoke
    open = cli.DeepSeekModelChoiceTests.open

    def test_cli_login_conflict_with_current_image_bootstrap(self):
        root = self.folder / "cli"

        def invoke(*args):
            run = subprocess.run([sys.executable, "-B", "-m", "reef.core", "--root", str(root), *args],
                                 capture_output=True, text=True, timeout=12)
            return run.returncode, json.loads(run.stdout)

        self.assertEqual(invoke("init", "--image", str(self.folder / "trixie.raw"), "--disk-mb", "32")[0], 0)
        self.assertEqual(invoke("login", "ollama", "--model", "model-a")[0], 0)
        for service, model in (("ollama", "model-b"), ("lmstudio", "model-a")):
            status, reply = invoke("login", service, "--connection", "ollama", "--model", model)
            self.assertEqual(status, 2, reply)
            self.assertEqual(reply["result"]["model"], "model-a")
            self.assertEqual(reply["result"]["provider"], "Ollama")

    def test_login_compares_explicit_options_before_reading_or_replacing_a_key(self):
        args = ("login", "ollama", "--connection", "local", "--model", "model-a",
                "--reasoning-effort", "low")
        self.assertEqual(self.invoke(*args)[0], 0)
        for again in (args, args[:4]):
            code, reply = self.invoke(*again)
            self.assertEqual(code, 0, reply)
            self.assertEqual(reply["result"]["reasoning_effort"], "low")
        for service, changes in (
            ("ollama", ["--model", "model-b"]), ("lmstudio", []),
            ("ollama", ["--endpoint", "http://localhost:8081/chat/completions"]),
            ("ollama", ["--protocol", "anthropic"]), ("ollama", ["--allow-env"]),
            ("ollama", ["--auth-method", "api_credentials"]),
            ("ollama", ["--reasoning-effort", "max"]),
        ):
            with self.subTest(service=service, changes=changes):
                code, reply = self.invoke("login", service, "--connection", "local", *changes)
                self.assertEqual(code, 2, reply)
                self.assertEqual(reply["reason"], "connection_configuration_conflict")
                self.assertEqual(reply["result"]["model"], "model-a")
                self.assertEqual(reply["result"]["provider"], "Ollama")
                self.assertEqual(reply["result"]["protocol"], "openai-chat")
                self.assertIn("--connection", reply["resolution"])
        for command, provider in (("register-local", "Ollama"), ("register-api-key", "DeepSeek")):
            code, reply = self.invoke(command, "--connection", "local", "--provider", provider, "--model", "model-b")
            self.assertEqual(code, 2, reply)
            self.assertEqual(reply["reason"], "connection_configuration_conflict")
            self.assertEqual(reply["result"]["model"], "model-a")
        core = self.open()
        core.register_deepseek("keyed")
        core.set_api_key("keyed", "original-fixture")
        stream = io.StringIO("replacement-fixture")
        with patch("sys.stdin", stream):
            for connection in ("keyed", "reef-core"):
                code, reply = self.invoke("login", "openai", "--connection", connection, "--stdin")
                self.assertEqual(code, 2, reply)
                self.assertEqual(reply["reason"], "connection_configuration_conflict")
                self.assertNotIn("original-fixture", json.dumps(reply))
        self.assertEqual(stream.tell(), 0)
        self.assertEqual(core.model_access("keyed")._load_key(), "original-fixture")

    def test_custom_validation_precedes_persistence_and_credential_access(self):
        core = self.open()
        before = core.registered_connection_ids()
        for extra, reason in (
            ({"endpoint": "http://localhost:8000/responses", "protocol": "openai-responses"}, "invalid_api_endpoint"),
            ({"endpoint": "https://invalid:bad/v1/messages"}, "invalid_api_endpoint"),
            ({"endpoint": "https://@example.invalid/responses"}, "invalid_api_endpoint"),
            ({"endpoint": "https://[::1]oops/v1/messages"}, "invalid_api_endpoint"),
            ({"endpoint": "https://gateway.invalid/v1/responses", "auth_method": "none"}, "invalid_api_endpoint"),
            ({"protocol": "anthropic", "auth_method": "none"}, "invalid_api_auth"),
            ({"protocol": "deepseek-responses"}, "invalid_api_protocol"),
            ({"protocol": "anthropic", "reasoning_effort": "xhigh"}, "invalid_api_reasoning_effort"),
            ({"allow_env": True}, "invalid_api_auth"),
        ):
            options = {"endpoint": "https://gateway.invalid/v1/messages", "model": "org/model", **extra}
            with self.subTest(extra=extra), self.assertRaises(ApiKeyRegistrationError) as caught:
                core.register_api_key("bad", "Custom", **options)
            self.assertEqual(caught.exception.reason, reason)
            self.assertEqual(core.registered_connection_ids(), before)

    def test_chat_presets_allow_all_explicit_adapter_encodings_unless_restricted(self):
        from dataclasses import replace
        from reef.core._impl.api_providers import effort_choices, validate_api_route

        rows = [row for row in API_KEY_PROVIDERS if row.protocol == "openai-chat"]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(effort_choices(row.protocol, row), ChatToolsModel.reasoning_efforts)
            limited = replace(row, reasoning_efforts=("low",))
            self.assertEqual(effort_choices(row.protocol, limited), ("low",))
            for effort in ChatToolsModel.reasoning_efforts:
                route = dict(provider=row.provider, endpoint=row.endpoint, auth_method=row.auth_method,
                             model=row.default_model or "demo", effort_mode="explicit", reasoning_effort=effort)
                self.assertEqual(validate_api_route(route, API_KEY_PROVIDERS), "openai-chat")

    def test_new_and_legacy_messages_routes_keep_distinct_effort_contracts(self):
        core = self.open()
        core.register_api_key("selected", "Anthropic", reasoning_effort="high")
        data = {**core.profile, "connections": dict(core.profile["connections"])}
        data["connections"]["legacy"] = {"provider": "Anthropic", "model": "claude-opus-5-5",
            "endpoint": "https://api.anthropic.com/v1/messages", "auth_method": "api_credentials",
            "reasoning_effort": "max"}
        core._save_profile(data)
        core = self.open()
        self.assertIsNone(core.model_access("legacy")._model().reasoning_effort)
        status, conflict = self.invoke("login", "anthropic", "--connection", "legacy", "--reasoning-effort", "max")
        self.assertEqual(status, 2, conflict)
        self.assertEqual(conflict["reason"], "connection_configuration_conflict")
        self.assertEqual(core.model_access("selected")._model().reasoning_effort, "high")
        choices = {row["service_id"]: row for row in core.connections_snapshot()["presets"]}
        self.assertNotIn("none", choices["anthropic"]["reasoning_efforts"])
        self.assertEqual(choices["custom"]["efforts_by_protocol"]["anthropic"],
                         choices["anthropic"]["reasoning_efforts"])
        with self.assertRaises(ApiKeyRegistrationError):
            core.register_api_key("invalid", "Anthropic", reasoning_effort="none")

    def test_catalog_capability_is_checked_before_authorization(self):
        core = self.open()
        core.register_api_key("gateway", "Custom", model="org/model", protocol="openai-responses",
                              endpoint="https://example.invalid/infer")
        with patch("reef.brains.CredentialBroker.acquire") as credential, patch("socket.getaddrinfo") as dns:
            code, reply = self.invoke("models", "--connection", "gateway")
            self.assertEqual(code, 2)
            self.assertEqual(reply["reason"], "model_catalog_unsupported")
            credential.assert_not_called()
            dns.assert_not_called()


class RouteIsolationTests(unittest.TestCase):
    setUp = test_runtime.CoreRuntimeTests.setUp
    reopen = test_runtime.CoreRuntimeTests.reopen
    member = test_runtime.CoreRuntimeTests.member

    def test_unrelated_retired_preset_does_not_block_a_valid_turn(self):
        self.core.register_deepseek("retired")
        self.factories["api_key_providers"] = tuple(row for row in API_KEY_PROVIDERS if row.provider != "DeepSeek")
        self.core = self.reopen()
        with self.assertRaises(PermissionError):
            self.core.model_access("retired")
        overview = self.core.connections_snapshot()
        self.assertEqual(overview["unavailable_connections"],
                         [{"connection_id": "retired", "reason": "connection_unavailable"}])
        member = self.member()
        self.steps.append(test_runtime.CoreRuntimeTests.final("Done"))
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Answer.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 1)

    def test_inference_and_catalog_use_the_same_saved_origin_model_and_credential(self):
        member = self.member(start=False, bind_account=False)
        adapters = {"openai-chat": (ChatToolsModel, _chat_sse, "/chat/completions"),
                    "anthropic": (AnthropicMessagesModel, _anth_sse, "/messages"),
                    "openai-responses": (OpenAIResponsesModel, _responses_sse, "/responses"),
                    "deepseek-responses": (DeepSeekResponsesModel, _responses_sse, "/responses")}
        cases = [(row.provider, {"model": row.default_model or "toy", "auth_method": row.auth_method}, row.protocol)
                 for row in API_KEY_PROVIDERS]
        for protocol in ("openai-chat", "anthropic", "openai-responses"):
            for base in ("http://127.0.0.1:1234", "https://example.invalid"):
                for auth in ("api_credentials", "none"):
                    if auth == "none" and (protocol != "openai-chat" or base.startswith("https:")):
                        continue
                    if protocol == "openai-responses" and base.startswith("http:"):
                        continue
                    cases.append(("Custom", {"model": "org/toy", "protocol": protocol, "auth_method": auth,
                                             "endpoint": base + "/v1" + adapters[protocol][2]}, protocol))
        for index, (provider, options, protocol) in enumerate(cases):
            connection = "fixture-" + str(index)
            adapter, wire, suffix = adapters[protocol]
            initialize = adapter.__init__
            sent = []

            def transport(endpoint, body, headers, settings, guard, arguments, *, method="POST", **kwargs):
                self.assertTrue(guard("model_request", arguments))
                sent.append((method, endpoint.geturl(), headers, json.loads(body) if body else None))
                if method == "GET":
                    return 200, json.dumps({"data": [{"id": options["model"]}]}).encode()
                return 200, wire("Done")

            def offline(instance, *args, **kwargs):
                initialize(instance, *args, **kwargs, transport=transport)

            with (self.subTest(provider=provider, options=options), patch.object(adapter, "__init__", offline),
                  patch("reef.core._impl.runtime.linux_identity", return_value=(self.principal, self.host_boot)),
                  patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected network access")) as dns):
                route = self.core.register_api_key(connection, provider, **options)
                if options["auth_method"] != "none":
                    self.core.set_api_key(connection, "offline-only-key")
                current = next(row for row in self.core.connections_snapshot()["connections"]
                               if row["connection_id"] == connection)
                self.assertTrue(current["catalog_supported"])
                access = self.core.model_access(connection)
                proxy = access.for_member(member, lambda *args: True)
                result = proxy.step(model=options["model"], tools=[], input_items=[{"role": "user", "content": "Hi"}],
                                    guard=lambda *args: True)
                self.assertEqual(result["output"][0]["content"][0]["text"], "Done")
                code, listed = cli.DeepSeekModelChoiceTests.invoke(self, "models", "--connection", connection)
                self.assertEqual(code, 0, listed)
                self.assertEqual(listed["result"][0]["slug"], options["model"])
                self.assertEqual([item[0] for item in sent], ["POST", "GET"])
                self.assertEqual(sent[0][1], route["endpoint"])
                self.assertEqual(sent[0][3]["model"], options["model"])
                self.assertEqual(sent[1][1], route["endpoint"].removesuffix(suffix) + "/models")
                for _, _, headers, _ in sent:
                    self.assertEqual(headers.get("Authorization"), "Bearer offline-only-key"
                                     if protocol != "anthropic" and options["auth_method"] != "none" else None)
                    self.assertEqual(headers.get("x-api-key"), "offline-only-key" if protocol == "anthropic" else None)
                dns.assert_not_called()
