"""Exercise terminal evidence at the public DeepSeek step and durable turn interfaces."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import uuid4

from reef.brains import (BackendCall, BrainConnection, CredentialBroker, DeepSeekResponsesModel,
                         ModelStepError, ReefAgentBackend)
from reef.capabilities import Context, Session
from tests.brains._tls_peer import TLSPeer


def frame(kind, **response):
    value = {"type": kind, "response": {"id": "private-id", "model": "deepseek-flash", "output": [],
            "usage": {"input_tokens": 11, "output_tokens": 8, "total_tokens": 19,
                      "input_tokens_details": {"cached_tokens": 3}}, **response}}
    return b"data: " + json.dumps(value).encode() + b"\n\n"


class TerminalObservationTests(unittest.TestCase):
    def setUp(self):
        self.posts = 0
        self.rows = []
        self.broker = CredentialBroker()
        self.broker.register_api("fixture", lambda: "local-synthetic-credential")

    def transport(self, *args, **options):
        self.posts += 1
        options["response_info"].update(status=200)
        return 200, self.body

    def step(self, data):
        self.body = data
        model = DeepSeekResponsesModel(self.broker, credential_ref="fixture", transport=self.transport,
                                       response_observer=self.rows.append, max_output_tokens=8)
        return model.step(model="deepseek-flash", input_items=[{"role": "user", "content": "test"}],
                          tools=[], guard=lambda *args: True)

    def test_limit_is_identified_by_the_validated_terminal_across_sse_lines(self):
        raw = frame("response.incomplete", status="incomplete", incomplete_details={"reason": "max_output_tokens"},
                    output=[{"type": "function_call", "arguments": "private-argument"}])
        data = b"\xef\xbb\xbf" + raw.replace(b', "response"', b',\r\ndata: "response"')
        result = self.step(data)
        self.assertEqual((result["status"], result["stop_reason"], result["output"]),
                         ("incomplete", "max_output_tokens", []))
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.rows, [{"terminal": "response.incomplete", "terminal_reason": "max_output_tokens",
            "counter_state": "verified", "input_tokens": 11, "output_tokens": 8, "cached_tokens": 3,
            "response_hash": hashlib.sha256(b"private-id").hexdigest(),
            "model_hash": hashlib.sha256(b"deepseek-flash").hexdigest()}])

    def test_concurrent_equal_size_tls_bodies_only_release_the_verified_terminal(self):
        # Same byte count and frame count as the synthetic reproduction. Neither proves the outcome.
        size = 1_811_352
        delta = b'data: {"type":"response.output_text.delta","delta":"' + b"x" * 1080 + b'"}\n\n'
        prefix = b"\xef\xbb\xbf" + delta * 1573
        end = frame("response.incomplete", status="incomplete", incomplete_details={"reason": "max_output_tokens"},
                    output=[{"type": "function_call", "arguments": "{"}],
                    usage={"input_tokens": 137, "output_tokens": 8192, "total_tokens": 8329,
                           "output_tokens_details": {"reasoning_tokens": 8192}})
        both = Barrier(2)

        def respond(request):
            last = end if request["input"][0]["content"] == "limit" else delta
            both.wait(timeout=10)
            return prefix + b":" + b" " * (size - len(prefix) - len(last) - 3) + b"\n\n" + last

        peer = TLSPeer(self, respond, drops=0)

        def ask(label):
            rows = []
            model = DeepSeekResponsesModel(self.broker, credential_ref="fixture",
                                           response_observer=rows.append, max_output_tokens=8192)
            model.endpoint = peer.endpoint
            try:
                value = model.step(model="deepseek-flash", input_items=[{"role": "user", "content": label}],
                                   tools=[], guard=lambda *args: True)
            except ModelStepError as error:
                value = error
            return value, rows

        with ThreadPoolExecutor(max_workers=2) as pool:
            (result, verified), (issue, unresolved) = pool.map(ask, ("limit", "missing"))
        self.assertEqual((len(peer.connections), peer.errors), (2, []))
        self.assertCountEqual([p["input"][0]["content"] for p in peer.posts], ["limit", "missing"])
        self.assertEqual((result["stop_reason"], result["output"]), ("max_output_tokens", []))
        self.assertEqual((len(verified), verified[0]["reasoning_tokens"]), (1, 8192))
        self.assertIsInstance(issue, ModelStepError)
        self.assertTrue(issue.uncertain and issue.stream_observation["usage_unknown"])
        self.assertEqual(issue.stream_observation["received_bytes"], size)
        self.assertEqual(unresolved, [{"terminal": "missing", "counter_state": "unverified"}])

    def test_malformed_or_contradictory_billing_counters_withhold_the_whole_result(self):
        output = [{"type": "function_call", "name": "write", "arguments": "{}"}]
        for change in ({"total_tokens": 20}, {"total_tokens": True}, {"input_tokens": -1},
                       {"output_tokens": 2**63}, {"input_tokens_details": []},
                       {"input_tokens_details": {"cached_tokens": 12}},
                       {"input_tokens_details": {"cached_tokens": False}}):
            with self.subTest(fields=change):
                with self.assertRaises(ModelStepError) as caught:
                    usage = {"input_tokens": 11, "output_tokens": 8, **change}
                    self.step(frame("response.completed", status="completed", output=output, usage=usage))
                error = caught.exception
                self.assertEqual((error.reason, error.uncertain), ("model_stream_invalid", True))
                self.assertEqual(self.rows[-1], {"terminal": "response.completed", "counter_state": "invalid"})
                self.assertTrue(error.stream_observation["usage_unknown"])
                self.assertEqual(error.stream_observation["counter_state"], "invalid")
                self.assertFalse(hasattr(error, "confirmed_usage"))
        self.assertEqual((len(self.rows), self.posts), (7, 7))

    def test_invalid_usage_says_which_check_failed_without_recording_values(self):
        for fields, issue in (({"total_tokens": 18}, "token_total_mismatch"),
                              ({"input_tokens": -1}, "invalid_token_count"),
                              ({"output_tokens": 9}, "output_over_budget"),
                              ({"input_tokens_details": {"cached_tokens": 12}}, "invalid_cached_tokens"),
                              ({"output_tokens_details": {"reasoning_tokens": 9}}, "invalid_reasoning_tokens"),
                              ({"output_tokens_details": {"safety_tokens": 10}}, "invalid_safety_tokens")):
            with self.subTest(issue=issue):
                usage = {"input_tokens": 11, "output_tokens": 8, **fields}
                with self.assertRaises(ModelStepError) as caught:
                    self.step(frame("response.incomplete", status="incomplete", usage=usage,
                                    incomplete_details={"reason": "max_output_tokens"}))
                diagnostic = caught.exception.stream_observation
                self.assertEqual(diagnostic.get("stream_issue"), issue)
                self.assertEqual(diagnostic["counter_state"], "invalid")
                self.assertNotIn("terminal_reason", diagnostic)
                self.assertFalse(usage.keys() & diagnostic.keys())
        self.assertEqual((len(self.rows), self.posts), (6, 6))

    def test_output_and_reasoning_counters_fit_the_actual_request(self):
        for override in ({"output_tokens": 9}, {"output_tokens_details": {"reasoning_tokens": 9}},
                         {"output_tokens_details": {"reasoning_tokens": True}}, {"output_tokens_details": []}):
            with self.subTest(override=override):
                usage = {"input_tokens": 11, "output_tokens": 8, **override}
                with self.assertRaises(ModelStepError) as caught:
                    self.step(frame("response.incomplete", status="incomplete", usage=usage,
                                    incomplete_details={"reason": "max_output_tokens"}))
                self.assertTrue(caught.exception.uncertain)
                self.assertEqual(self.rows[-1], {"terminal": "response.incomplete", "counter_state": "invalid"})
                self.assertFalse(hasattr(caught.exception, "confirmed_usage"))
        self.assertEqual((len(self.rows), self.posts), (4, 4))
        result = self.step(frame("response.incomplete", status="incomplete",
                                 incomplete_details={"reason": "max_output_tokens"},
                                 usage={"input_tokens": 11, "output_tokens": 8,
                                        "output_tokens_details": {"reasoning_tokens": 8}}))
        self.assertEqual(self.rows[-1]["reasoning_tokens"], 8)
        self.assertEqual(result["usage"], {"input_tokens": 11, "output_tokens": 8})

    def test_included_safety_tokens_never_add_a_second_charge(self):
        usage = {"input_tokens": 11, "output_tokens": 8, "total_tokens": 19,
                 "server_tool_use": {"tool_search": 0, "tool_fetch": 0}}
        for count in (0, 3, 8, -1, True, 9):
            with self.subTest(count=count):
                usage["output_tokens_details"] = {"safety_tokens": count}
                data = frame("response.incomplete", status="incomplete", usage=usage,
                             incomplete_details={"reason": "max_output_tokens"})
                if type(count) is int and 0 <= count <= 8:
                    self.assertEqual(self.step(data)["usage"], {"input_tokens": 11, "output_tokens": 8})
                    self.assertEqual(self.rows[-1].get("safety_tokens"), count)
                else:
                    with self.assertRaisesRegex(ModelStepError, "model_stream_invalid"):
                        self.step(data)
                    self.assertEqual(self.rows[-1]["counter_state"], "invalid")

    def test_unrequested_provider_tools_prevent_output_and_token_only_settlement(self):
        for charges in ({"tool_search": 2, "tool_fetch": 0}, {"tool_fetch": 1},
                        {"tool_image_search": 1}, {"tool_fetch": False}, {"unrecognized": 1}, "private"):
            with self.subTest(case=self.posts):
                data = frame("response.completed", status="completed", output=[{"type": "message"}],
                             usage={"input_tokens": 11, "output_tokens": 8, "server_tool_use": charges})
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                error = caught.exception
                self.assertEqual((error.reason, error.uncertain, error.delivery),
                                 ("model_unexpected_server_tool", True, "response_received"))
                self.assertTrue(error.stream_observation["usage_unknown"])
                self.assertNotIn("private", repr(vars(error)))
                self.assertFalse(hasattr(error, "confirmed_usage"))
        self.assertEqual((self.posts, self.rows), (6, []))

    def test_server_search_is_unauthorized_even_when_its_counter_is_missing(self):
        hosted = {"type": "web_search_call", "status": "completed"}
        normal = frame("response.completed", status="completed", output=[{"type": "reasoning"}])
        event = b'data: {"type":"response.output_item.done","item":{"type":"web_search_call"}}\n\n'
        for body in (frame("response.completed", status="completed", output=[hosted]),
                     frame("response.incomplete", status="incomplete", output=[hosted],
                           incomplete_details={"reason": "max_tokens"}),
                     event + normal, event):
            with self.subTest(case=self.posts):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(body)
                error = caught.exception
                self.assertEqual(error.reason, "model_unexpected_server_tool")
                self.assertTrue(error.uncertain and error.stream_observation["usage_unknown"])
                self.assertNotIn("tool_side_effects", error.stream_observation)
                self.assertFalse(hasattr(error, "confirmed_usage"))
        self.assertEqual((self.posts, self.rows), (4, []))

    def test_unusable_responses_preserve_safe_transport_measurements(self):
        info = {"elapsed_ms": 19868, "event_count": 1574, "received_bytes": 1811352,
                "last_progress_ms": 19865, "first_byte_ms": 32, "timeout_ms": 90000}

        def receive(*args, **options):
            options["response_info"].update(info, request_id=request_id, extra="private-text")
            return self.transport(*args, **options)

        model = DeepSeekResponsesModel(self.broker, credential_ref="fixture", transport=receive)
        for request_id in ("req-123", "local-synthetic-credential", "bad id"):
            for self.body in (frame("response.completed", status="completed"),
                              frame("response.failed", status="failed", error={"code": "server_error"}),
                              frame("response.incomplete", status="incomplete",
                                    incomplete_details={"reason": "content_filter"})):
                with self.subTest(case=self.posts):
                    with self.assertRaises(ModelStepError) as caught:
                        model.step(model="deepseek-flash", input_items=[], tools=[], guard=lambda *args: True)
                    diagnostic = caught.exception.stream_observation
                    self.assertEqual({k: diagnostic.get(k) for k in info}, info)
                    self.assertEqual(diagnostic.get("request_id"), "req-123" if request_id == "req-123" else None)
                    self.assertFalse(diagnostic["usage_unknown"])
                    self.assertNotIn("private-text", repr(vars(caught.exception)))
        self.assertEqual(self.posts, 9)

    def test_explicit_filter_and_provider_failure_keep_confirmed_usage_and_release_no_calls(self):
        for kind, fields, detail in (
                ("response.failed", {"status": "failed", "error": {"code": "server_error",
                                                                    "message": "private-error"}}, {}),
                ("response.incomplete", {"status": "incomplete",
                                         "incomplete_details": {"reason": "content_filter"}},
                 {"terminal_reason": "content_filter"})):
            with self.subTest(kind=kind):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(frame(kind, output=[{"type": "function_call", "arguments": "private-call"}], **fields))
                error = caught.exception
                self.assertEqual((error.reason, error.uncertain, error.delivery),
                                 ("model_response_failed", False, "response_received"))
                self.assertEqual(error.confirmed_usage, {"input_tokens": 11, "output_tokens": 8})
                self.assertEqual(self.rows[-1]["terminal"], kind)
                self.assertEqual(self.rows[-1]["cached_tokens"], 3)
                self.assertEqual(error.stream_observation, {"code": "model_response_failed", "phase": "parse",
                    "http_status": 200, "delivery": "response_received", "terminal": kind, "counter_state": "verified",
                    "usage_unknown": False, "tool_side_effects": False, **detail})
                self.assertNotIn("private-", repr([self.rows, vars(error)]))
        self.assertEqual((len(self.rows), self.posts), (2, 2))

    def test_ambiguous_or_unrecognized_provider_refusals_cannot_settle_usage(self):
        for error in ({"code": "invalid_api_key", "type": "rate_limit_exceeded"},
                      {"code": "unknown_provider_category"}, {"status": "invalid_configuration"}):
            with self.subTest(fields=list(error)):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(frame("response.failed", status="failed", error=error))
                self.assertEqual(caught.exception.reason, "model_response_failed")
                self.assertFalse(hasattr(caught.exception, "confirmed_usage"))
                self.assertTrue(caught.exception.stream_observation["usage_unknown"])
                self.assertNotIn(next(iter(error.values())), repr(vars(caught.exception)))
        self.assertEqual((self.posts, self.rows), (3, []))

    def test_malformed_terminals_do_not_become_confirmed_rejections(self):
        for data in (frame("response.failed", status="failed"),
                     frame("response.failed", status="failed", error={"message": "private-error"}),
                     frame("response.failed", id=None, status="failed", error={"code": "server_error"}),
                     frame("response.incomplete", status="incomplete"),
                     frame("response.incomplete", status="incomplete", incomplete_details={"reason": "other"})):
            with self.subTest(case=self.posts):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                issue = caught.exception
                self.assertEqual((issue.reason, issue.uncertain), ("model_stream_invalid", True))
                self.assertFalse(hasattr(issue, "confirmed_usage"))
                self.assertTrue(issue.stream_observation["usage_unknown"])
                self.assertEqual(self.rows[-1], {"terminal": "invalid", "counter_state": "unverified"})
        self.assertEqual((self.posts, len(self.rows)), (5, 5))

    def test_missing_partial_invalid_and_conflicting_terminals_keep_distinct_safe_evidence(self):
        end = frame("response.incomplete", status="incomplete", incomplete_details={"reason": "max_tokens"})
        failure = frame("response.failed", status="failed", error={"code": "server_error"})
        for data, diagnostic in (
                (b'data: {"type":"response.created"}\n\n', "missing"),
                (b"data: [DONE]\n\n", "missing"),
                (end[:-1], "partial"),
                (b"data: {malformed}\n\n", "invalid"),
                (frame("response.completed", status="completed", output=[1]), "invalid"),
                (frame("response.completed", status="completed", id=9), "invalid"),
                (end + end, "conflict"),
                (failure + end, "conflict"),
                (end + b"data: {", "partial")):
            with self.subTest(expected=diagnostic, length=len(data)):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                self.assertTrue(caught.exception.uncertain)
                self.assertEqual(caught.exception.stream_observation["terminal"], diagnostic)
                self.assertEqual(self.rows[-1], {"terminal": diagnostic, "counter_state": "unverified"})
                self.assertFalse(hasattr(caught.exception, "confirmed_usage"))
        self.assertEqual((len(self.rows), self.posts), (9, 9))

    def test_limit_hint_with_unverified_usage_is_not_a_truncation_receipt(self):
        event = frame("response.incomplete", status="incomplete",
                      incomplete_details={"reason": "max_output_tokens"})
        for data, category in ((event + b"data: {", "partial"), (event * 2, "conflict"),
                               (event.replace(b'"total_tokens": 19', b'"total_tokens": 20'), "response.incomplete")):
            with self.subTest(category=category):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                error = caught.exception
                evidence = error.stream_observation
                self.assertTrue(error.uncertain and evidence["usage_unknown"])
                self.assertEqual((evidence["terminal"], evidence.get("terminal_seen"), evidence.get("reason_seen")),
                                 (category, "response.incomplete", "max_output_tokens"))
                self.assertNotIn("terminal_reason", evidence)
                self.assertFalse(hasattr(error, "confirmed_usage"))
                self.assertFalse({"input_tokens", "output_tokens", "response_hash"} & self.rows[-1].keys())
        self.assertEqual((self.posts, len(self.rows)), (3, 3))

    def test_conflicting_sse_and_json_event_names_cannot_release_an_action(self):
        action = {"type": "function_call", "name": "write", "arguments": "{}"}
        complete = frame("response.completed", status="completed", output=[action])
        for label in (b"response.incomplete", b"response.failed", b"error", b"response.output_item.done"):
            with self.subTest(label=label):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(b"event: " + label + b"\r\n" + complete)
                error = caught.exception
                self.assertEqual(error.stream_observation["terminal"], "conflict")
                self.assertEqual(error.stream_observation.get("stream_issue"), "event_name_mismatch")
                self.assertTrue(error.uncertain and error.stream_observation["usage_unknown"])
                self.assertFalse(hasattr(error, "confirmed_usage"))
        prefix = b"event: response.created\r\ndata: {\"type\":\"response.created\"}\r\n\r\n"
        for head in (b"", b"event:response.completed\n", b"event: response.completed\r\n"):
            self.assertEqual(self.step(prefix + head + complete)["output"], [action])
        self.assertEqual((self.posts, len(self.rows)), (7, 7))

    def test_mismatched_response_identity_and_reordered_frames_cannot_release_tools(self):
        start = frame("response.created", id="start", status="in_progress")
        end = frame("response.completed", id="finish", status="completed",
                    output=[{"type": "function_call", "name": "write", "arguments": "{}"}])
        numbered = start.replace(b'"start"', b'"finish"').replace(b'{"type"', b'{"sequence_number": 3, "type"')
        for data in (start + end,
                     numbered + end.replace(b'{"type"', b'{"sequence_number": 2, "type"', 1),
                     numbered + end.replace(b'{"type"', b'{"sequence_number": 3, "type"', 1)):
            with self.subTest(case=self.posts):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                issue = caught.exception
                self.assertTrue(issue.uncertain and issue.stream_observation["usage_unknown"])
                self.assertEqual(issue.stream_observation["terminal"], "conflict")
                self.assertEqual(issue.stream_observation.get("stream_issue"),
                                 "response_id_mismatch" if data == start + end else "sequence_not_increasing")
                self.assertNotIn("finish", repr(vars(issue)))
                self.assertFalse(hasattr(issue, "confirmed_usage"))
                self.assertEqual(self.rows[-1], {"terminal": "conflict", "counter_state": "unverified"})
        result = self.step(numbered + end.replace(b'{"type"', b'{"sequence_number": 5, "type"', 1))
        self.assertEqual(result["response_id"], "finish")
        self.assertEqual(self.posts, 4)

    def test_failure_receipt_survives_reopen_and_records_charges_once(self):
        self.body = frame("response.failed", status="failed", error={"code": "server_error",
                                                                    "message": "private-fault"})
        model = DeepSeekResponsesModel(self.broker, credential_ref="fixture", transport=self.transport)
        connection = BrainConnection("deepseek", 1, "offline", "api_credentials", "fixture",
            "reef_agent", "1", "reef_loop", "remote", model="deepseek-flash", endpoint=model.endpoint)
        member = Context("member", "offline", str(uuid4()))
        call = BackendCall(connection, member.principal, 1, "session", "a" * 32, "a" * 32, context=member)
        guard = lambda *args: True
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "backend"
            ReefAgentBackend.provision(root)

            def backend():
                return ReefAgentBackend(root, model=model, sessions=lambda _: Session(member, [], authorize=guard))

            result = backend().submit(call, "Test.", lambda event: None, guard)
            self.assertEqual((result.state, result.reason), ("failed", "model_response_failed"))
            self.assertEqual(backend().resume(call, lambda event: None, guard).state, "failed")
            saved = backend().inspect(call)
            self.assertEqual(self.posts, 1)
            self.assertFalse(saved["calls"])
            step, = saved["steps"]
            self.assertEqual(step["stream_observation"]["terminal"], "response.failed")
            self.assertEqual(step["usage"], {"input_tokens": 11, "output_tokens": 8})
            self.assertEqual(saved["usage"]["input_tokens"], 11)
            self.assertEqual(saved["usage"]["output_tokens"], 8)
            self.assertNotIn("private-fault", repr(saved))

    def test_observer_errors_never_release_output_or_reenter_the_model(self):
        def broken(row):
            self.rows.append(row)
            raise ValueError("private-observer-detail")

        for data in (frame("response.completed", status="completed", output=[{"type": "reasoning"}]),
                     frame("response.failed", status="failed", error={"code": "server_error"}),
                     b'data: {"type":"response.created"}\n\n'):
            self.body = data
            model = DeepSeekResponsesModel(self.broker, credential_ref="fixture", transport=self.transport,
                                           response_observer=broken)
            with self.assertRaises(ModelStepError) as caught:
                model.step(model="deepseek-flash", input_items=[], tools=[], guard=lambda *args: True)
            error = caught.exception
            self.assertEqual((error.reason, error.delivery, error.uncertain),
                             ("model_observation_unavailable", "response_received", True))
            self.assertNotIn("private-observer-detail", repr(vars(error)))
        self.assertEqual((self.posts, len(self.rows)), (3, 3))

    def test_empty_completion_and_missing_usage_are_distinguished_from_a_missing_terminal(self):
        with self.assertRaises(ModelStepError) as empty:
            self.step(frame("response.completed", status="completed"))
        self.assertEqual(empty.exception.reason, "model_response_empty")
        self.assertEqual(empty.exception.confirmed_usage, {"input_tokens": 11, "output_tokens": 8})
        self.assertEqual(self.rows[-1]["terminal"], "response.completed")
        self.assertEqual(self.rows[-1]["terminal_reason"], "empty_output")
        result = self.step(frame("response.incomplete", status="incomplete", usage=None,
                                 incomplete_details={"reason": "max_tokens"}))
        self.assertEqual((result["usage"], self.rows[-1]["counter_state"]), ({}, "missing"))
        self.assertNotIn("input_tokens", self.rows[-1])
        self.assertEqual((self.posts, len(self.rows)), (2, 2))

    def test_provider_unavailability_supplies_no_result_or_replay_authority(self):
        def unavailable(*args, **options):
            self.posts += 1
            options["response_info"].update(status=503, received_bytes=18, elapsed_ms=100, event_count=0)
            return 503, b'{"error":"secret"}'

        model = DeepSeekResponsesModel(self.broker, credential_ref="fixture", transport=unavailable,
                                       response_observer=self.rows.append)
        with self.assertRaises(ModelStepError) as caught:
            model.step(model="deepseek-flash", input_items=[], tools=[], guard=lambda *args: True)
        error = caught.exception
        self.assertEqual((error.reason, error.uncertain, error.delivery), ("model_http_503", True, "response_received"))
        self.assertEqual(error.stream_observation, {"code": "model_http_error", "delivery": "response_received",
            "http_status": 503, "phase": "response_headers", "terminal": "missing", "counter_state": "unverified",
            "received_bytes": 18, "elapsed_ms": 100, "event_count": 0, "usage_unknown": True,
            "tool_side_effects": False})
        self.assertNotIn("secret", repr(vars(error)))
        self.assertFalse(hasattr(error, "confirmed_usage"))
        self.assertEqual((self.posts, self.rows), (1, []))

    def test_discarded_actions_cannot_hide_an_escaped_credential_from_the_observer(self):
        data = frame("response.incomplete", status="incomplete", incomplete_details={"reason": "max_output_tokens"},
                     output=[{"type": "function_call", "arguments": "local-synthetic-credential"}])
        with self.assertRaises(ModelStepError) as caught:
            self.step(data.replace(b"local-", b"\\u006cocal-"))
        self.assertEqual(caught.exception.reason, "model_response_credential_rejected")
        self.assertEqual(self.rows, [])
        self.assertNotIn("local-synthetic", repr(vars(caught.exception)))

    def test_unavailable_service_preserves_a_conflicting_refusal_or_sensitive_echo_as_a_stop(self):
        def unavailable(*args, **options):
            self.posts += 1
            options["response_info"].update(status=503, received_bytes=len(body), elapsed_ms=100, event_count=0)
            return 503, body

        model = DeepSeekResponsesModel(self.broker, credential_ref="fixture", transport=unavailable)
        for body, evidence in (
                (b'{"error":{"code":"insufficient_quota"}}', {"prior_refusal": "model_quota_exhausted"}),
                (b'{"error":{"code":"invalid_api_key"}}', {"prior_refusal": "model_credential_rejected"}),
                (b'{"error":{"code":"invalid_api_key","type":"insufficient_quota"}}',
                 {"prior_refusal": "conflict"}),
                (b'{"error":{"message":"\\u006cocal-synthetic-credential"}}',
                 {"code": "model_response_credential_rejected"})):
            with self.subTest(expected=evidence):
                with self.assertRaises(ModelStepError) as caught:
                    model.step(model="deepseek-flash", input_items=[], tools=[], guard=lambda *args: True)
                error = caught.exception
                self.assertEqual((error.reason, error.uncertain), ("model_http_503", True))
                self.assertEqual({k: error.stream_observation.get(k) for k in evidence}, evidence)
                self.assertNotIn("synthetic-credential", repr(vars(error)))
        self.assertEqual(self.posts, 4)

    def test_damaged_stream_cannot_hide_a_later_authority_or_charge_signal(self):
        limit = frame("response.incomplete", status="incomplete", incomplete_details={"reason": "max_tokens"})
        invalid = b"data: {broken}\n\n"
        quota = frame("response.failed", status="failed", error={"code": "insufficient_quota"})
        malformed = frame("response.completed", status="completed", error={"code": "invalid_api_key"})
        for data, prior in ((invalid + quota, "model_quota_exhausted"),
                            (limit + quota, "model_quota_exhausted"),
                            (b"data: [DONE]\n\n" + quota, "model_quota_exhausted"),
                            (malformed, "model_credential_rejected")):
            with self.subTest(case=self.posts):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                error = caught.exception
                self.assertTrue(error.uncertain and error.stream_observation["usage_unknown"])
                self.assertEqual(error.stream_observation.get("prior_refusal"), prior)
                self.assertFalse(hasattr(error, "confirmed_usage"))
                self.assertFalse(hasattr(error, "provider_observation"))
        self.assertEqual(self.posts, 4)

    def test_discarded_frames_cannot_hide_provider_tools_or_escaped_echoes(self):
        limit = frame("response.incomplete", status="incomplete", incomplete_details={"reason": "max_tokens"})
        charged = frame("response.completed", status="completed", usage={"server_tool_use": {"tool_search": 1}})
        echo = b'data: {"type":"response.output_text.delta","delta":"\\u006cocal-synthetic-credential"}\n\n'
        for head in (b"data: {broken}\n\n", limit, b"data: [DONE]\n\n"):
            for tail, code in ((charged, "model_unexpected_server_tool"),
                               (echo, "model_response_credential_rejected")):
                with self.subTest(case=self.posts):
                    with self.assertRaises(ModelStepError) as caught:
                        self.step(head + tail)
                    error = caught.exception
                    self.assertTrue(error.uncertain)
                    self.assertEqual(error.reason, code)
                    self.assertFalse(hasattr(error, "confirmed_usage"))
                    self.assertNotIn("synthetic-credential", repr(vars(error)))
        self.assertEqual((self.posts, self.rows), (6, []))

    def test_a_sensitive_delta_never_authorizes_an_observation_or_a_local_incident(self):
        delta = b'data: {"type":"response.output_text.delta","delta":"local-synthetic-credential"}\n\n'
        for head in (delta, delta.replace(b"local-", b"\\u006cocal-")):
            for tail in (frame("response.failed", status="failed", error={"code": "server_error"}),
                         frame("response.completed", status="completed", output=[{"type": "reasoning"}]),
                         b"data: {broken}\n\n", b""):
                with self.subTest(case=self.posts):
                    with self.assertRaises(ModelStepError) as caught:
                        self.step(head + tail)
                    self.assertEqual(caught.exception.reason, "model_response_credential_rejected")
                    self.assertNotIn("local-synthetic", repr(vars(caught.exception)))
                    self.assertFalse(hasattr(caught.exception, "confirmed_usage"))
        self.assertEqual((self.posts, self.rows), (8, []))

    def test_raw_sensitive_bytes_in_a_malformed_event_prevent_local_recovery(self):
        for data in (b'data: {"detail":"local-synthetic-credential" broken}\n\n',
                     b'data: {broken}\n\ndata: {"ignored":"local-synthetic-credential"}\n\n'):
            with self.subTest(case=self.posts):
                with self.assertRaises(ModelStepError) as caught:
                    self.step(data)
                self.assertEqual(caught.exception.reason, "model_response_credential_rejected")
                self.assertNotIn("synthetic-credential", repr(vars(caught.exception)))
                self.assertTrue(caught.exception.uncertain)
        self.assertEqual((self.posts, self.rows), (2, []))

    def test_known_refusal_with_partial_counters_retains_only_the_reported_amount(self):
        with self.assertRaises(ModelStepError) as failed:
            self.step(frame("response.failed", status="failed", error={"code": "server_error"},
                            usage={"output_tokens": 7}))
        error = failed.exception
        self.assertEqual((error.reason, error.uncertain), ("model_response_failed", False))
        self.assertEqual(error.confirmed_usage, {"output_tokens": 7})
        self.assertTrue(error.stream_observation["usage_unknown"])
        self.assertEqual(self.rows[-1]["counter_state"], "missing")
        self.assertNotIn("input_tokens", self.rows[-1])
