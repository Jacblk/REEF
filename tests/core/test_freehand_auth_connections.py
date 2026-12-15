"""Tests for FreeHand-adapted multi-provider auth, local loopback routes, and legacy cleanup."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs
from uuid import uuid4

from reef.brains import (
    AuthRequired,
    ChatToolsModel,
    CredentialBroker,
    OpenAIPlanOAuth,
    OpenAIResponsesModel,
)
from reef.core import Core, CoreService
from reef.core._impl.api_providers import (
    API_KEY_PROVIDERS,
    ApiKeyProvider,
    ApiKeyRegistrationError,
    find_service,
)
from reef.habitats import QemuManager
from tests.habitats._image import raw_image


def _responses_sse(text: str) -> bytes:
    events = [
        {
            "type": "response.output_item.done",
            "output_index": 0,
            "item": {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            },
        },
        {
            "type": "response.completed",
            "response": {
                "id": "resp_api_1",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": text}],
                    }
                ],
                "usage": {"input_tokens": 6, "output_tokens": 4, "total_tokens": 10},
            },
        },
    ]
    return "".join(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n" for ev in events).encode("utf-8")


def _chat_sse(text: str) -> bytes:
    chunks = [
        {"id": "chatcmpl_local_1", "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}}]},
        {"id": "chatcmpl_local_1", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}},
    ]
    return ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode("utf-8")


class TestOpenAIResponsesApiKeyMode(unittest.TestCase):
    def test_openai_responses_api_key_step_and_data_catalog(self) -> None:
        broker = CredentialBroker()
        broker.register_api("reef-core-openai-api-key", lambda: "sk-openai-synthetic-test")
        seen: list[dict] = []

        def transport(endpoint, body, headers, settings, guard, guard_args, **kwargs):
            seen.append({"url": endpoint.geturl(), "method": kwargs.get("method", "POST"),
                         "headers": dict(headers), "body": json.loads(body.decode("utf-8")) if body else None})
            if kwargs.get("method") == "GET":
                return 200, json.dumps({"data": [{"id": "gpt-6.1-sol"}, {"id": "gpt-6.1-terra"}]}).encode("utf-8")
            return 200, _responses_sse("openai api ok")

        model = OpenAIResponsesModel(
            broker,
            auth_method="api_credentials",
            credential_ref="reef-core-openai-api-key",
            reasoning_effort="medium",
            transport=transport,
        )
        listed = model.catalog()
        self.assertEqual([item["slug"] for item in listed], ["gpt-6.1-sol", "gpt-6.1-terra"])
        result = model.step(
            model="gpt-6.1-sol",
            input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}],
            tools=[],
            credential_ref=None,
            guard=lambda *args: True,
            max_output_tokens=256,
        )
        self.assertEqual(result["response_id"], "resp_api_1")
        self.assertEqual(seen[0]["url"], "https://api.openai.com/v1/models")
        self.assertEqual(seen[1]["headers"]["Authorization"], "Bearer sk-openai-synthetic-test")
        self.assertEqual(seen[1]["body"]["max_output_tokens"], 256)
        self.assertEqual(seen[1]["body"]["reasoning"], {"effort": "medium"})


class TestChatToolsLoopbackNoAuth(unittest.TestCase):
    def test_auth_method_none_allows_loopback_and_omits_auth_header(self) -> None:
        broker = CredentialBroker()
        seen = {}

        def transport(endpoint, body, headers, settings, guard, guard_args, **kwargs):
            seen["url"] = endpoint.geturl()
            seen["headers"] = dict(headers)
            return 200, _chat_sse("local ok")

        model = ChatToolsModel(
            broker,
            endpoint="http://localhost:11434/v1/chat/completions",
            auth_method="none",
            transport=transport,
        )
        result = model.step(
            model="llama3.2:latest",
            input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ping"}]}],
            tools=[],
            guard=lambda *args: True,
        )
        self.assertEqual(result["response_id"], "chatcmpl_local_1")
        self.assertEqual(seen["url"], "http://localhost:11434/v1/chat/completions")
        self.assertNotIn("Authorization", seen["headers"])

    def test_auth_method_none_rejects_remote_endpoint(self) -> None:
        with self.assertRaisesRegex(ValueError, "loopback"):
            ChatToolsModel(
                CredentialBroker(),
                endpoint="https://api.example.com/v1/chat/completions",
                auth_method="none",
            )


class TestOpenAIOAuthLogout(unittest.TestCase):
    def test_logout_revokes_refresh_token_and_preserves_registration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reef-oauth-logout-") as tmp:
            root = Path(tmp) / "oauth"
            calls: list[tuple[str, str, dict]] = []

            def fake_request(method, url, body=None, headers=None):
                parsed_body = parse_qs(body.decode("ascii")) if body else {}
                calls.append((method, url, parsed_body))
                if url.endswith("/.well-known/openid-configuration"):
                    return {"revocation_endpoint": "https://auth.openai.com/oauth/revoke"}
                if url == "https://auth.openai.com/oauth/revoke":
                    return {}
                raise AssertionError(f"Unexpected OAuth call: {method} {url}")

            oauth = OpenAIPlanOAuth(root, request=fake_request)
            host_id = oauth.host_identity()
            oauth._write({
                "schema": 1,
                "issuer": "https://auth.openai.com",
                "subject": "user-123",
                "email": "user@example.test",
                "client_id": "client-abc",
                "ext_agent_host_id": host_id,
                "id_token": "id-tok",
                "access_token": "access-tok",
                "refresh_token": "refresh-tok",
                "token_type": "Bearer",
                "scopes": ["openid", "offline_access"],
                "expires_ns": 9_999_999_999_999_999_999,
            })

            result = oauth.logout()
            self.assertEqual(result, {"state": "auth_required", "revoked": True})
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1][0], "POST")
            self.assertEqual(calls[1][1], "https://auth.openai.com/oauth/revoke")
            self.assertEqual(calls[1][2]["token"], ["refresh-tok"])
            self.assertEqual(calls[1][2]["client_id"], ["client-abc"])

            saved = oauth._read()
            self.assertEqual(saved["client_id"], "client-abc")
            self.assertEqual(saved["ext_agent_host_id"], host_id)
            for secret_key in ("access_token", "refresh_token", "id_token", "expires_ns"):
                self.assertNotIn(secret_key, saved)
            self.assertEqual(oauth.status()["state"], "auth_required")


class TestCoreMultiProviderAndService(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="reef-freehand-auth-")
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.image = raw_image(self.folder)
        self.root = self.folder / "core"
        Core.provision(self.root, image=self.image, disk_mb=32, max_members=4)

    def open_core(self) -> Core:
        return Core(self.root, habitat_factory=QemuManager)

    def test_desktop_can_choose_and_clear_a_default_without_overwriting_another_operator(self):
        with CoreService(self.open_core()) as service:
            catalog = service.request("connections")["result"]["presets"]
            rows = {item["service_id"]: item for item in catalog}
            self.assertIn("medium", rows["openai"]["reasoning_efforts"])
            self.assertNotIn("medium", rows["deepseek"]["reasoning_efforts"])
            for name in ("local-a", "local-b"):
                reply = service.request("connection_register", provider="Ollama",
                                        connection_id=name, model="llama3.2")
                self.assertEqual(reply["status"], "known", reply)
            choose = service.request("connection_set_default", connection_id="local-a", expected_default=None)
            self.assertEqual(choose["status"], "known", choose)
            stale = service.request("connection_set_default", connection_id="local-b", expected_default=None)
            self.assertEqual(stale["reason"], "stale_default_connection")
            self.assertEqual(service.request("snapshot")["result"]["default_connection"], "local-a")
            for extra in ({}, {"clear": False}, {"connection_id": "local-b", "clear": True}):
                self.assertEqual(service.request("connection_set_default", expected_default="local-a",
                                                 **extra)["status"], "rejected")
            cleared = service.request("connection_set_default", expected_default="local-a", clear=True)
            self.assertEqual(cleared["status"], "known", cleared)
            self.assertIsNone(service.request("connections")["result"]["default_connection"])

    def test_creation_never_replaces_a_concurrently_registered_connection_or_key(self):
        core = self.open_core()
        options = {"connection_id": "shared", "model": "fixture", "provider": "Custom",
                   "auth_method": "api_credentials", "endpoint": "https://gateway.example.test/v1/chat/completions",
                   "protocol": "openai-chat"}
        with CoreService(core) as service:
            first = service.request("connection_register", **options, create_only=True)
            self.assertEqual(first["status"], "known", first)
            self.assertEqual(service.request("connection_register", **options, create_only=True)["reason"],
                             "connection_already_registered")
            self.assertEqual(service.request("connection_register", **options)["status"], "known")
            self.assertEqual(service.request("connection_set_key", connection_id="shared", api_key="sample-one",
                                             create_only=True)["status"], "known")
            stale = service.request("connection_set_key", connection_id="shared", api_key="sample-two",
                                    create_only=True)
            self.assertEqual(stale["reason"], "connection_key_changed")
            self.assertEqual(core.model_access("shared")._load_key(), "sample-one")
            public = service.request("connections")["result"]["connections"][0]
            self.assertNotIn("endpoint", public)
            self.assertNotIn("gateway.example.test", json.dumps(public))
            observed = service.request("connection_origin", connection_id="shared")["result"]
            self.assertEqual(observed, {"connection_id": "shared", "origin": "https://gateway.example.test"})
            self.assertNotIn("sample-", json.dumps([stale, observed, public]))
            self.assertEqual(service.request("connection_set_key", connection_id="shared", api_key="sample-three")
                             ["status"], "known")
            self.assertEqual(core.model_access("shared")._load_key(), "sample-three")

    def test_presets_have_optional_default_model_and_local_routes(self) -> None:
        row = ApiKeyProvider("NoDefault", "https://api.nodefault.test/v1/chat/completions", protocol="openai-chat")
        self.assertIsNone(row.default_model)
        self.assertIsNotNone(find_service("openai", API_KEY_PROVIDERS))
        self.assertIsNotNone(find_service("anthropic", API_KEY_PROVIDERS))
        self.assertIsNotNone(find_service("openrouter", API_KEY_PROVIDERS))
        self.assertIsNotNone(find_service("ollama", API_KEY_PROVIDERS))
        self.assertIsNotNone(find_service("lmstudio", API_KEY_PROVIDERS))

        core = self.open_core()
        # OpenAI preset has no forced default_model; omitting model fails clearly.
        with self.assertRaises(ApiKeyRegistrationError) as missing:
            core.register_api_key("openai-api", "openai")
        self.assertEqual(missing.exception.reason, "invalid_api_model")

        # Registering OpenAI API key with explicit model & medium effort succeeds.
        openai_conn = core.register_api_key("openai-api", "openai", model="gpt-6.1-sol", reasoning_effort="medium")
        self.assertEqual(openai_conn["provider"], "OpenAI")
        self.assertEqual(openai_conn["auth_method"], "api_credentials")
        self.assertEqual(core.model_access("openai-api").status(), {"state": "auth_required"})

        # Registering OpenRouter with slash-qualified model succeeds.
        or_conn = core.register_api_key("or-route", "openrouter", model="anthropic/claude-opus-5.5")
        self.assertEqual(or_conn["model"], "anthropic/claude-opus-5.5")

        # Registering local Ollama (auth_method=none) is immediately ready and creates a local BrainConnection.
        local_conn = core.register_local("local-ollama", model="llama3.2:latest")
        self.assertEqual(local_conn["provider"], "Ollama")
        self.assertEqual(local_conn["auth_method"], "none")
        self.assertEqual(core.model_access("local-ollama").status(), {"state": "ready"})
        bc = core._brain_connection("local-ollama")
        self.assertEqual(bc.auth_method, "none")
        self.assertIsNone(bc.credential_ref)
        self.assertEqual(bc.location, "local")

        # Custom HTTPS and Custom loopback auth_method=none work; remote auth_method=none is rejected.
        custom_https = core.register_api_key(
            "custom-gw", "Custom", model="my-org/model-1",
            endpoint="https://gateway.example.test/v1/chat/completions", protocol="openai-chat",
        )
        self.assertEqual(custom_https["provider"], "Custom")
        with self.assertRaises(ApiKeyRegistrationError) as bad_local:
            core.register_api_key(
                "bad-none", "Custom", model="m1",
                endpoint="https://gateway.example.test/v1/chat/completions",
                protocol="openai-chat", auth_method="none",
            )
        self.assertEqual(bad_local.exception.reason, "invalid_api_endpoint")

    def test_core_only_key_storage_ignores_env_unless_opted_in(self) -> None:
        core = self.open_core()
        core.register_api_key("anth-core", "anthropic", model="claude-opus-5-5")
        core.register_api_key("anth-env", "anthropic", model="claude-opus-5-5", allow_env=True)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-host-env-key"}):
            # Core-only connection ignores host env var by default.
            core_status = core.model_access("anth-core").credential_status()
            self.assertEqual(core_status["state"], "auth_required")
            self.assertFalse(core_status["ready"])
            self.assertEqual(core_status["source"], "")

            # Opt-in connection reads host env var cleanly.
            env_status = core.model_access("anth-env").credential_status()
            self.assertEqual(env_status["state"], "ready")
            self.assertTrue(env_status["ready"])
            self.assertEqual(env_status["source"], "environment")
            self.assertEqual(env_status["variable"], "ANTHROPIC_API_KEY")

        # Saved key set/remove lifecycle on Core-private store.
        self.assertEqual(core.set_api_key("anth-core", "sk-ant-saved-key")["state"], "ready")
        self.assertEqual(core.model_access("anth-core").credential_status()["source"], "saved")
        removed = core.remove_api_key("anth-core")
        self.assertTrue(removed["removed"])
        self.assertEqual(removed["state"], "auth_required")

    def test_clean_slate_json_and_service_connection_rpcs(self) -> None:
        profile = json.loads((self.root / "core.json").read_text(encoding="ascii"))
        self.assertNotIn("model", profile)
        core = self.open_core()
        self.assertEqual(core.accounts_snapshot()["accounts"], [])
        self.assertEqual(core.connections_snapshot()["connections"], [])
        self.assertIsNone(core.default_connection())

        # Legacy top-level core.json["model"] is explicitly rejected.
        legacy_root = self.folder / "legacy-model-core"
        Core.provision(legacy_root, image=self.image, disk_mb=32, max_members=2)
        legacy_profile = json.loads((legacy_root / "core.json").read_text(encoding="ascii"))
        legacy_profile["model"] = "gpt-6.1-sol"
        (legacy_root / "core.json").write_text(json.dumps(legacy_profile), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "Legacy top-level model"):
            Core(legacy_root, habitat_factory=QemuManager)

        secret = "sk-service-secret-never-logged"
        with CoreService(core) as service:
            reg = service.request(
                "connection_register",
                connection_id="anth-svc",
                provider="anthropic",
                model="claude-opus-5-5",
            )
            self.assertEqual(reg["status"], "known", reg)
            loc = service.request(
                "connection_register",
                connection_id="ollama-svc",
                provider="ollama",
                model="llama3.2",
            )
            self.assertEqual(loc["status"], "known", loc)

            installed = service.request("connection_set_key", connection_id="anth-svc", api_key=secret)
            self.assertEqual(installed["status"], "known", installed)
            self.assertEqual(installed["result"]["state"], "ready")
            self.assertNotIn(secret, json.dumps(installed))

            overview = service.request("connections")
            self.assertEqual(overview["status"], "known")
            by_id = {item["connection_id"]: item for item in overview["result"]["connections"]}
            self.assertTrue(by_id["anth-svc"]["credential"]["ready"])
            self.assertEqual(by_id["anth-svc"]["credential"]["source"], "saved")
            self.assertTrue(by_id["ollama-svc"]["credential"]["ready"])
            self.assertEqual(by_id["ollama-svc"]["credential"]["source"], "none")
            self.assertNotIn(secret, json.dumps(overview))

            snap = service.request("snapshot")
            self.assertEqual(snap["status"], "known")
            self.assertNotIn("default_model", snap["result"])
            self.assertNotIn(secret, json.dumps(snap))
            snap_ids = {item["connection_id"] for item in snap["result"]["connections"]}
            self.assertEqual(snap_ids, {"anth-svc", "ollama-svc"})

            # Ensure raw secret never entered service sqlite ledger.
            with sqlite3.connect(self.root / "service" / "state.sqlite3") as db:
                dump = "\n".join(db.iterdump())
            self.assertNotIn(secret, dump)

            removed = service.request("connection_remove_key", connection_id="anth-svc")
            self.assertEqual(removed["status"], "known")
            self.assertTrue(removed["result"]["removed"])
            self.assertEqual(removed["result"]["state"], "auth_required")

    def test_cli_unified_login_dynamic_prompt_and_logout(self) -> None:
        def invoke(*args, stdin_text="", isatty=False, getpass_fn=None):
            stream = io.StringIO(stdin_text)
            if isatty:
                stream.isatty = lambda: True  # type: ignore[method-assign]
            out, err = io.StringIO(), io.StringIO()
            with (
                patch("sys.argv", ["reef.core", "--root", str(self.root), *args]),
                patch("sys.stdin", stream),
                patch("getpass.getpass", side_effect=getpass_fn) if getpass_fn else patch("getpass.getpass"),
                redirect_stdout(out),
                redirect_stderr(err),
            ):
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_module("reef.core", run_name="__main__")
            return stopped.exception.code, json.loads(out.getvalue())

        prompts: list[str] = []

        def fake_prompt(text: str) -> str:
            prompts.append(text)
            return "sk-ant-cli-hidden-key"

        code, res = invoke("login", "anthropic", "--model", "claude-opus-5-5", isatty=True, getpass_fn=fake_prompt)
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "known")
        self.assertEqual(res["result"]["state"], "ready")
        self.assertEqual(prompts, ["Anthropic API key (hidden): "])

        code, res = invoke("login", "ollama", "--model", "llama3.2")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["result"]["auth_method"], "none")
        self.assertEqual(res["result"]["state"], "ready")

        code, listed = invoke("connections")
        self.assertEqual(code, 0, listed)
        by_id = {item["connection_id"]: item for item in listed["result"]["connections"]}
        self.assertIn("anthropic", by_id)
        self.assertIn("ollama", by_id)
        self.assertTrue(by_id["anthropic"]["credential"]["ready"])
        self.assertTrue(by_id["ollama"]["credential"]["ready"])

        code, logged_out = invoke("logout", "--connection", "anthropic")
        self.assertEqual(code, 0, logged_out)
        self.assertTrue(logged_out["result"]["removed"])
        self.assertEqual(logged_out["result"]["state"], "auth_required")


if __name__ == "__main__":
    unittest.main()
