"""DeepSeek steps preserve stateless context and release only completed output."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from reef.brains import (AuthRequired, BackendCall, BrainConnection, ContextCompactionPolicy, CredentialBroker,
                         DeepSeekResponsesModel, ModelStepError, ReefAgentBackend)
from reef.brains._impl.model import _exchange
from reef.capabilities import Context, Session, WorkspaceAdapter


def stream(response):
    return ("event: response.completed\ndata: " + json.dumps({"type": "response.completed",
            "response": response}) + "\n\n").encode()


class DeepSeekResponsesTests(unittest.TestCase):
    def test_connect_guard_failure_precedes_http_handoff(self):
        self.model = DeepSeekResponsesModel(self.broker)
        with (patch("reef.brains._impl.model._connect", side_effect=AssertionError("private")) as connect,
              patch("http.client.HTTPConnection.request") as request,
              self.assertRaises(ModelStepError) as caught):
            self.step()
        connect.assert_called_once()
        request.assert_not_called()
        error = caught.exception
        self.assertEqual(error.delivery, "not_sent")
        self.assertFalse(error.uncertain)
        self.assertEqual(error.stream_observation["received_bytes"], 0)
        self.assertFalse(error.stream_observation["usage_unknown"])
        self.assertEqual(error.stream_observation["error_type"], "AssertionError")
        self.assertNotIn("private", str(error.stream_observation))

    def test_custom_transport_assertion_has_no_proof_of_non_delivery(self):
        def failed(*args, **kwargs):
            raise AssertionError("private")

        self.model = DeepSeekResponsesModel(self.broker, transport=failed)
        with self.assertRaises(ModelStepError) as caught:
            self.step()
        self.assertEqual(caught.exception.delivery, "possibly_sent")
        self.assertTrue(caught.exception.uncertain)

    def setUp(self):
        self.broker = CredentialBroker()
        self.broker.register_api("reef-core-deepseek-api-key", lambda: "private-deepseek-fixture-key")
        self.requests = []
        self.response = {"id": "resp_deepseek_one", "status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": "Done"}]}],
            "usage": {"input_tokens": 9, "output_tokens": 3, "total_tokens": 12}}
        self.status, self.data = 200, None
        self.model = DeepSeekResponsesModel(self.broker, transport=self.transport)

    def transport(self, endpoint, body, headers, settings, guard, arguments, **options):
        self.requests.append({"url": endpoint.geturl(), "payload": json.loads(body) if body else None,
                              "headers": headers, "settings": settings, "options": options,
                              "body_bytes": len(body or b"")})
        return self.status, stream(self.response) if self.data is None else self.data

    def step(self, **options):
        return self.model.step(**{"model": "deepseek-flash", "credential_ref": "untrusted-selection",
            "input_items": [{"role": "user", "content": "Use the delegated workspace."}],
            "tools": [{"type": "function", "name": "workspace_read", "description": "Read a file",
                       "parameters": {"type": "object", "properties": {}}}],
            "guard": lambda *args: True, **options})

    def test_native_responses_uses_fixed_api_credential_flat_functions_and_explicit_max_reasoning(self):
        result = self.step()
        request = self.requests[0]
        self.assertEqual(request["url"], "https://api.deepseek.com/responses")
        self.assertEqual(request["headers"]["Authorization"], "Bearer private-deepseek-fixture-key")
        self.assertEqual(set(request["payload"]), {"model", "input", "tools", "stream", "reasoning", "max_output_tokens"})
        self.assertEqual(request["payload"]["reasoning"], {"effort": "max"})
        self.assertEqual(request["payload"]["max_output_tokens"], 8192)
        self.assertEqual(request["payload"]["tools"][0]["type"], "function")
        self.assertNotIn("namespace", request["payload"]["tools"][0])
        self.assertTrue(request["payload"]["stream"])
        self.assertEqual(result["usage"], {"input_tokens": 9, "output_tokens": 3})
        self.assertEqual(result["output"], self.response["output"])
        self.assertNotIn("private-deepseek-fixture-key", repr(result))

    def test_reasoning_effort_is_validated_trusted_configuration(self):
        for effort in ("none", "low", "high", "max"):
            with self.subTest(effort=effort):
                self.model = DeepSeekResponsesModel(self.broker, reasoning_effort=effort, transport=self.transport)
                self.step()
                self.assertEqual(self.requests[-1]["payload"]["reasoning"], {"effort": effort})
        for invalid in (None, "", "ultra", [], True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                DeepSeekResponsesModel(self.broker, reasoning_effort=invalid, transport=self.transport)

    def test_output_token_budget_is_validated_and_sent_by_trusted_constructor(self):
        self.response["usage"].update(output_tokens=1, total_tokens=10)
        for limit in (1, 8192, 32768, 393216):
            with self.subTest(limit=limit):
                self.model = DeepSeekResponsesModel(self.broker, max_output_tokens=limit, transport=self.transport)
                self.step()
                self.assertEqual(self.requests[-1]["payload"]["max_output_tokens"], limit)
        for invalid in (None, True, 0, 393217, 8192.0, "8192"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                DeepSeekResponsesModel(self.broker, max_output_tokens=invalid, transport=self.transport)

    def test_direct_step_sizes_the_stream_from_the_output_actually_requested(self):
        mib = 1024**2
        for tokens, options, body, event in (
                (None, {}, 4, 2), (32768, {}, 16, 8), (65536, {}, 32, 8),
                (8192, {"max_response_bytes": 64 * mib}, 64, 2),
                (8192, {"max_response_bytes": 64 * mib, "max_event_bytes": 12 * mib}, 64, 12)):
            with self.subTest(tokens=tokens, options=options):
                self.step(max_output_tokens=tokens, **options)
                request = self.requests[-1]
                self.assertEqual(request["settings"]["max_response_bytes"], body * mib)
                self.assertEqual(request["options"]["stop_body"].max_event_bytes, event * mib)
                self.assertNotIn("attempt", request["settings"])

    def test_direct_result_limit_retains_usage_and_invalid_limits_never_reach_transport(self):
        for field in ("max_response_bytes", "max_event_bytes", "max_result_bytes"):
            with self.subTest(field=field), self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
                self.step(**{field: True})
        self.assertEqual(self.requests, [])
        self.response["output"][0]["content"][0]["text"] = "a" * 1024
        with self.assertRaisesRegex(ModelStepError, "model_result_too_large") as caught:
            self.step(max_result_bytes=1024)
        self.assertEqual(caught.exception.confirmed_usage, {"input_tokens": 9, "output_tokens": 3})
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.step(max_result_bytes=2048)["output"], self.response["output"])

    def test_context_metadata_uses_fixed_key_and_reserves_configured_output(self):
        self.data = json.dumps({"object": "list", "data": [{"id": "deepseek-flash",
            "context_window": 1048576, "max_output_tokens": 393216}]}).encode()
        for budget in (8192, 393216):
            with self.subTest(output_budget=budget):
                self.model = DeepSeekResponsesModel(self.broker, max_output_tokens=budget, transport=self.transport)
                limits = self.model.context_limits("deepseek-flash", credential_ref="untrusted-reference")
                self.assertEqual(limits, {"context_window_tokens": 1048576,
                    "max_input_tokens": 1048576 - budget, "max_output_tokens": 393216,
                    "auto_compact_token_limit": None, "effective_context_window_percent": 95,
                    "source": "provider_catalog"})
                request = self.requests[-1]
                self.assertEqual(request["url"], "https://api.deepseek.com/models")
                self.assertEqual(request["options"]["method"], "GET")
                self.assertIsNone(request["payload"])
                self.assertEqual(request["headers"]["Authorization"], "Bearer private-deepseek-fixture-key")
                self.assertNotIn("private-deepseek-fixture-key", repr(limits))

    def test_context_metadata_respects_independent_input_limit_and_output_reservation(self):
        for declared_input, expected_input in ((400000, 400000), (1048576, 1040384), (None, 1040384)):
            with self.subTest(declared_input=declared_input):
                self.data = json.dumps({"data": [{"id": "deepseek-flash", "context_window": 1048576,
                    "max_input_tokens": declared_input, "max_output_tokens": 393216}]}).encode()
                limits = self.model.context_limits("deepseek-flash")
                self.assertEqual(limits["max_input_tokens"], expected_input)
                self.assertEqual(self.model.max_output_tokens, 8192)
                if declared_input == 400000:
                    policy = ContextCompactionPolicy(context_window_tokens=limits["context_window_tokens"],
                        max_input_tokens=limits["max_input_tokens"])
                    self.assertEqual(policy.usable_tokens, 400000)
                    self.assertEqual(policy.trigger_tokens, 380000)

    def test_context_metadata_missing_invalid_or_conflicting_is_rejected(self):
        invalid = ({}, {"context_window": True, "max_output_tokens": 393216},
                   {"context_window": 1048576, "max_output_tokens": "393216"},
                   {"context_window": 1048576, "max_output_tokens": 4096},
                   {"context_window": 8192, "max_output_tokens": 8192},
                   {"context_window": 1048576, "max_output_tokens": 393216, "max_input_tokens": 1048577},
                   {"context_window": 1048576, "max_output_tokens": 393216,
                    "effective_context_window_percent": 0})
        for metadata in invalid:
            with self.subTest(metadata=metadata):
                self.data = json.dumps({"data": [{"id": "deepseek-flash", **metadata}]}).encode()
                before = len(self.requests)
                with self.assertRaises(ModelStepError) as caught:
                    self.model.context_limits("deepseek-flash")
                self.assertIn(caught.exception.reason, {"model_catalog_unavailable", "model_context_metadata_unavailable"})
                self.assertEqual(len(self.requests), before + 1)

    def test_context_metadata_malformed_model_and_missing_key_do_not_contact_provider(self):
        for model in ("not a model", "", "deepseek/flash", "x" * 201):
            with self.subTest(model=model), self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
                self.model.context_limits(model)
        self.model = DeepSeekResponsesModel(CredentialBroker(), transport=self.transport)
        with self.assertRaises(AuthRequired):
            self.model.context_limits("deepseek-flash")
        self.assertEqual(self.requests, [])

    def test_context_metadata_uses_the_requested_model_and_does_not_substitute(self):
        self.data = json.dumps({"data": [
            {"id": "deepseek-flash", "context_window": 1048576, "max_output_tokens": 393216},
            {"id": "deepseek-reasoner", "context_window": 65536, "max_output_tokens": 16384}]}).encode()
        limits = self.model.context_limits("deepseek-reasoner")
        self.assertEqual(limits["context_window_tokens"], 65536)
        self.assertEqual(limits["max_output_tokens"], 16384)
        self.data = json.dumps({"data": [{"id": "deepseek-flash", "context_window": 1048576,
            "max_output_tokens": 393216}]}).encode()
        with self.assertRaisesRegex(ModelStepError, "model_context_metadata_unavailable"):
            self.model.context_limits("deepseek-chat")
        self.assertEqual(self.requests[-1]["url"], "https://api.deepseek.com/models")

    def test_context_metadata_cannot_return_a_credential_echo(self):
        self.data = json.dumps({"data": [{"id": "deepseek-flash", "context_window": 1048576,
            "max_output_tokens": 393216, "name": "private-deepseek-fixture-key"}]}).encode()
        self.data = self.data.replace(b"private-deepseek-fixture-key", b"\\u0070rivate-deepseek-fixture-key")
        with self.assertRaisesRegex(ModelStepError, "model_catalog_credential_rejected") as caught:
            self.model.context_limits("deepseek-flash")
        self.assertNotIn("private-deepseek-fixture-key", str(caught.exception))

    def test_large_utf8_input_passes_transport_above_the_old_one_mib_limit(self):
        text = "Checked input 界🙂 " * 70000
        result = self.step(input_items=[{"role": "user", "content": text}], tools=[])
        self.assertEqual(result["response_id"], "resp_deepseek_one")
        self.assertGreater(self.requests[-1]["body_bytes"], 1048576)
        self.assertEqual(self.requests[-1]["payload"]["input"][0]["content"], text)

    def test_reasoning_and_function_call_are_passed_back_in_full_with_original_identifiers(self):
        self.response["output"] = [
            {"type": "reasoning", "id": "rs_one", "content": [
                {"type": "reasoning_text", "text": "Fixture reasoning content."}]},
            {"type": "function_call", "id": "fc_one", "call_id": "call_one", "status": "completed",
             "name": "workspace_read", "arguments": '{"path":"result.txt"}'}]
        first = self.step()
        history = [{"role": "user", "content": "Read the result."}, *first["output"],
                   {"type": "function_call_output", "call_id": "call_one", "output": "42"}]
        self.response["output"] = [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "The result is 42."}]}]
        second = self.step(input_items=history)
        self.assertEqual(self.requests[1]["payload"]["input"], history)
        self.assertEqual(second["output"], self.response["output"])
        self.assertNotIn("namespace", first["output"][1])

    def test_no_tool_completion_omits_tools_and_normalizes_harness_strict_flag(self):
        self.step(tools=[])
        self.assertNotIn("tools", self.requests[-1]["payload"])
        tool = {"type": "function", "name": "workspace_list", "strict": False,
                "parameters": {"type": "object", "properties": {}}}
        self.step(tools=[tool])
        self.assertNotIn("strict", self.requests[-1]["payload"]["tools"][0])
        self.assertIn("strict", tool)

    def test_missing_usage_is_distinct_from_invalid_falsy_usage(self):
        for usage in (None, {}, {"output_tokens": 0}):
            with self.subTest(usage=usage):
                self.response["usage"] = usage
                self.assertEqual(self.step()["usage"], {} if usage is None else usage)
        for usage in (False, 0, "", [], {"input_tokens": False}):
            with self.subTest(usage=usage):
                self.response["usage"] = usage
                before = len(self.requests)
                with self.assertRaises(ModelStepError):
                    self.step()
                self.assertEqual(len(self.requests), before + 1)

    def test_partial_malformed_and_failed_streams_never_release_calls_or_retry(self):
        self.response["output"] = [{"type": "function_call", "name": "effect", "call_id": "effect_one",
                                    "arguments": "{}", "status": "completed"}]
        variants = [b'data: {"type":"response.output_item.done","item":{"type":"function_call"}}\n\n',
                    b'data: {"type":"response.failed","response":{"error":{"message":"private-deepseek-fixture-key"}}}\n\n',
                    b'data: {"type":"response.incomplete","response":{"status":"incomplete"}}\n\n',
                    b'data: [DONE]\n\n', b'data: not-json\n\n',
                    stream(self.response) + stream(self.response)]
        for data in variants:
            with self.subTest(data=data):
                self.data = data
                before = len(self.requests)
                with self.assertRaises(ModelStepError) as caught:
                    self.step()
                self.assertEqual(len(self.requests), before + 1)
                self.assertNotIn("private-deepseek-fixture-key", str(caught.exception))

    def test_chatgpt_stream_code_is_not_treated_as_subscription_evidence(self):
        self.data = (b'data: {"type":"response.failed","response":{"error":'
                     b'{"code":"subscription_sharing_usage_limit_exceeded",'
                     b'"message":"private-deepseek-fixture-key"}}}\n\n')
        with self.assertRaises(ModelStepError) as caught:
            self.step()
        self.assertEqual(caught.exception.reason, "model_response_failed")
        self.assertFalse(caught.exception.uncertain)
        self.assertFalse(hasattr(caught.exception, "provider_observation"))
        self.assertNotIn("private-deepseek-fixture-key", str(caught.exception))

    def test_http_and_socket_failures_are_safe_and_never_retried(self):
        self.data = b'{"error":{"message":"private-deepseek-fixture-key"}}'
        for status, reason in ((400, "model_http_400"), (402, "model_http_402"),
                               (403, "model_access_denied"), (429, "model_rate_limited"),
                               (503, "model_http_503")):
            with self.subTest(status=status):
                self.status = status
                before = len(self.requests)
                with self.assertRaisesRegex(ModelStepError, reason) as caught:
                    self.step()
                self.assertEqual(caught.exception.uncertain, status >= 500)
                self.assertEqual(len(self.requests), before + 1)
        self.status = 401
        with self.assertRaisesRegex(AuthRequired, "model_credential_rejected"):
            self.step()
        attempts = []
        def interrupted_transport(*args, **kwargs):
            attempts.append(True)
            raise OSError("private-deepseek-fixture-key")
        self.model = DeepSeekResponsesModel(self.broker, transport=interrupted_transport)
        with self.assertRaisesRegex(ModelStepError, "model_stream_unconfirmed") as caught:
            self.step()
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(attempts, [True])

    def test_revoked_missing_and_interrupted_requests_never_access_network(self):
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked"):
            self.step(guard=lambda *args: False)
        with self.assertRaisesRegex(ModelStepError, "model_interrupted"):
            self.step(interrupted=lambda: True)
        self.model = DeepSeekResponsesModel(CredentialBroker(), transport=self.transport)
        with self.assertRaisesRegex(AuthRequired, "credential_not_registered"):
            self.step()
        self.assertEqual(self.requests, [])

    def test_chosen_model_is_sent_without_substitution(self):
        self.step(model="deepseek-reasoner")
        request = self.requests[-1]
        self.assertEqual(request["url"], "https://api.deepseek.com/responses")
        self.assertEqual(request["payload"]["model"], "deepseek-reasoner")
        self.assertEqual(request["payload"]["reasoning"], {"effort": "max"})

    def test_malformed_models_builtins_namespace_and_duplicate_tools_fail_before_dispatch(self):
        for options in ({"model": "bad model"}, {"tools": [{"type": "namespace", "name": "reef"}]},
                        {"tools": [{"type": "web_search"}]}, {"tools": [
                            {"type": "function", "name": "duplicate"}, {"type": "function", "name": "duplicate"}]}):
            with self.subTest(options=options), self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
                self.step(**options)
        self.assertEqual(self.requests, [])

    def test_successful_response_cannot_echo_key_into_context_even_with_json_escapes(self):
        self.response["output"] = [{"type": "reasoning", "content": [
            {"type": "reasoning_text", "text": "Unexpected private-deepseek-fixture-key"}]}]
        for escaped in (False, True):
            self.data = stream(self.response)
            if escaped:
                self.data = self.data.replace(b"private-deepseek-fixture-key", b"\\u0070rivate-deepseek-fixture-key")
            with self.subTest(escaped=escaped), self.assertRaisesRegex(
                    ModelStepError, "model_response_credential_rejected") as caught:
                self.step()
            self.assertTrue(caught.exception.uncertain)
            self.assertNotIn("private-deepseek-fixture-key", str(caught.exception))

    def test_completed_sse_returns_without_waiting_for_connection_close(self):
        release = threading.Event()
        completed = stream(self.response).replace(b"\n", b"\r\n")
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for part in (completed[:-3], completed[-3:-1], completed[-1:]):
                    self.wfile.write(part)
                    self.wfile.flush()
                release.wait(3)
                # The client has finished the one response this peer serves.
                self.close_connection = True
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        def transport(endpoint, *args, **kwargs):
            return _exchange(urlsplit("http://127.0.0.1:%s/responses" % server.server_port), *args, **kwargs)
        self.model = DeepSeekResponsesModel(self.broker, transport=transport)
        try:
            started = time.monotonic()
            result = self.step(timeout_seconds=1)
            self.assertEqual(result["response_id"], "resp_deepseek_one")
            self.assertLess(time.monotonic() - started, .9)
        finally:
            release.set()
            server.shutdown()
            server.server_close()

    def test_existing_harness_executes_flat_function_and_preserves_reasoning_until_completion(self):
        with tempfile.TemporaryDirectory(prefix="reef-deepseek-harness-") as folder:
            root = Path(folder)
            workspace, journal = root / "workspace", root / "journal"
            workspace.mkdir(mode=0o700)
            journal.mkdir(mode=0o700)
            ReefAgentBackend.provision(root / "harness")
            operator = Context("operator", "delegated", str(uuid4()))
            member = Context("member-deepseek", operator.scope, operator.guest_boot)
            adapter = WorkspaceAdapter(member, workspace, journal_root=journal)
            session = Session(member, [adapter], authorize=lambda *args: True)
            requests = []
            reasoning = {"type": "reasoning", "id": "rs_fixture", "content": [
                {"type": "reasoning_text", "text": "Use the authorized file capability."}]}
            def transport(endpoint, body, *args, **kwargs):
                payload = json.loads(body)
                requests.append(payload)
                if len(requests) == 1:
                    chosen = next(tool for tool in payload["tools"]
                                  if tool["description"].startswith("workspace.write:"))
                    output = [reasoning, {"type": "function_call", "call_id": "write_once",
                        "name": chosen["name"], "status": "completed",
                        "arguments": json.dumps({"path": "result.txt", "content": "42"})}]
                else:
                    self.assertEqual(len(requests), 2)
                    output = [{"type": "message", "role": "assistant", "content": [
                        {"type": "output_text", "text": "Saved 42."}]}]
                return 200, stream({"id": "response_" + str(len(requests)), "status": "completed",
                                    "output": output, "usage": {"input_tokens": 10, "output_tokens": 5}})
            model = DeepSeekResponsesModel(self.broker, transport=transport)
            backend = ReefAgentBackend(root / "harness", model=model, sessions=lambda call: session)
            connection = BrainConnection("deepseek", 1, "DeepSeek", "api_credentials",
                "reef-core-deepseek-api-key", "reef_agent", "1", "reef_loop", "remote",
                model="deepseek-flash", capabilities=("resume", "interrupt", "usage"))
            call = BackendCall(connection, member.principal, 1, "session-deepseek", "a" * 32,
                               "a" * 32, context=operator)
            events = []
            result = backend.submit(call, "Save the answer using the available workspace.",
                                    events.append, lambda *args: True)
            self.assertEqual(result.state, "completed")
            self.assertEqual((workspace / "result.txt").read_text(), "42")
            self.assertIn(reasoning, requests[1]["input"])
            self.assertEqual(requests[1]["input"][-1]["type"], "function_call_output")
            self.assertEqual(requests[1]["input"][-1]["call_id"], "write_once")
            self.assertEqual("".join(item["text"] for item in events), "Saved 42.")


if __name__ == "__main__":
    unittest.main()
