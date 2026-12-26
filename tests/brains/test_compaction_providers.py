"""Compaction preserves each provider's wire contract and cannot execute tools."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

from reef.brains import (BackendCall, BrainConnection, ContextCompactionPolicy,
                         CredentialBroker, DeepSeekResponsesModel,
                         OpenAIResponsesModel, ReefAgentBackend)
from reef.capabilities import Context, Session, WorkspaceAdapter


def message(text):
    return {"type": "message", "role": "assistant", "content": [
        {"type": "output_text", "text": text}]}


def completed(output, index, usage=None):
    response = {"id": "response_compaction_" + str(index), "status": "completed",
                "output": output, "usage": usage or {"input_tokens": 20, "output_tokens": 10}}
    return ("event: response.completed\ndata: " + json.dumps({
        "type": "response.completed", "response": response}) + "\n\n").encode()


class ProviderCompactionTests(unittest.TestCase):
    def scenario(self, provider, summary_kind="text", *, historical_text=None, max_context_bytes=262144):
        temporary = tempfile.TemporaryDirectory(prefix="reef-provider-compaction-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        workspace, journal = root / "workspace", root / "workspace-journal"
        workspace.mkdir(mode=0o700)
        journal.mkdir(mode=0o700)
        ReefAgentBackend.provision(root / "harness")
        context = Context("operator", "compaction-scope", str(uuid4()))
        member = Context("member-" + provider, context.scope, context.guest_boot)
        session = Session(member, [WorkspaceAdapter(member, workspace, journal_root=journal)],
                          authorize=lambda *args: True)
        broker = CredentialBroker()
        requests = []
        if historical_text is None:
            historical_text = "Historical checked result: 42. " + "past-detail;" * 1300
        summary_text = "The prior task established and checked the result 42."
        objective = 'Continue from the checked result; preserve this exact instruction: "42" / 下一步.'
        token = "fixture-" + provider + "-credential"

        def reasoning(marker):
            if provider == "openai":
                return {"type": "reasoning", "id": "rs_" + marker,
                        "encrypted_content": "encrypted-" + marker, "summary": []}
            return {"type": "reasoning", "id": "rs_" + marker,
                    "content": [{"type": "reasoning_text", "text": "private-" + marker}]}

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            payload = json.loads(body)
            requests.append({"url": endpoint.geturl(), "payload": payload,
                             "authorization": headers["Authorization"]})
            index = len(requests)
            if index == 1:
                return 200, completed([reasoning("historical"), message(historical_text)], index,
                    {"input_tokens": 100, "output_tokens": (len(historical_text.encode("utf-8")) + 3) // 4})
            if index == 2:
                if summary_kind == "unfinished":
                    return 200, b'data: {"type":"response.output_text.delta","delta":"unconfirmed"}\n\n'
                if summary_kind == "refusal":
                    return 200, completed([message("An otherwise valid prefix."), {
                        "type": "message", "role": "assistant", "content": [
                            {"type": "refusal", "refusal": "Unable to provide this summary."}]}], index)
                if summary_kind == "empty":
                    return 200, completed([reasoning("summary-only"), message(" \n\t")], index)
                if summary_kind == "overlong":
                    return 200, completed([message("界" * 10000)], index)
                if summary_kind == "reasoning-only":
                    return 200, completed([reasoning("summary-only")], index)
                if summary_kind == "tool":
                    catalog = requests[0]["payload"]["tools"]
                    if provider == "openai":
                        catalog = catalog[0]["tools"]
                    selected = next(tool for tool in catalog
                                    if tool["description"].startswith("workspace.write:"))
                    return 200, completed([{"type": "function_call", "name": selected["name"],
                        "call_id": "unexpected_summary_tool", "status": "completed",
                        "arguments": json.dumps({"path": "must-not-exist.txt", "content": "effect"})}], index)
                return 200, completed([reasoning("summary-only"), message(summary_text)], index)
            self.assertEqual(index, 3, "A compaction attempt must not be silently retried")
            return 200, completed([message("Continued with the verified result 42.")], index)

        if provider == "openai":
            broker.register_api("fixture-key", lambda: token)
            model = OpenAIResponsesModel(broker, reasoning_effort="xhigh", transport=transport)
            slug, effort, auth, reference = "gpt-6-astra", "xhigh", "api_credentials", "fixture-key"
        else:
            broker.register_api("reef-core-deepseek-api-key", lambda: token)
            model = DeepSeekResponsesModel(broker, reasoning_effort="max", transport=transport)
            slug, effort, auth, reference = "deepseek-flash", "max", "api_credentials", "ignored-member-choice"
        connection = BrainConnection(provider, 1, provider, auth, reference,
            "reef_agent", "1", "reef_loop", "remote", model=slug,
            options={"reasoning_effort": effort, "max_context_bytes": max_context_bytes},
            capabilities=("resume", "interrupt", "usage"))
        first = BackendCall(connection, member.principal, 1, "session-" + provider,
                            "a" * 32, "a" * 32, context=context)
        second = replace(first, turn_id="b" * 32, operation_id="b" * 32)
        policy = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=3000, retained_history_tokens=1000)

        def backend():
            return ReefAgentBackend(root / "harness", model=model, sessions=lambda call: session,
                                    compaction_policy=policy)

        return SimpleNamespace(backend=backend, first=first, second=second, requests=requests,
            workspace=workspace, historical_text=historical_text, summary_text=summary_text,
            objective=objective, token=token, slug=slug, effort=effort)

    def begin(self, scenario):
        backend = scenario.backend()
        result = backend.submit(scenario.first, "Establish a checked result.", lambda item: None, lambda *args: True)
        self.assertEqual(result.state, "completed")
        return backend, backend.inspect(scenario.first)

    def test_both_providers_compact_then_continue_with_original_model_policy(self):
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                scenario = self.scenario(provider)
                backend, original = self.begin(scenario)
                events = []
                result = backend.submit(scenario.second, scenario.objective, events.append, lambda *args: True)
                self.assertEqual(result.state, "completed")
                self.assertEqual(len(scenario.requests), 3)
                first, compact, continued = [item["payload"] for item in scenario.requests]
                self.assertIn("tools", first)
                self.assertNotIn("tools", compact)
                self.assertIn("tools", continued)
                self.assertTrue(any(item.get("role") == "developer" for item in compact["input"]))
                self.assertTrue(any(item.get("role") == "user" and item.get("content") == scenario.objective
                                    for item in continued["input"]))
                self.assertIn(scenario.summary_text, json.dumps(continued["input"]))
                self.assertNotIn(scenario.historical_text, json.dumps(continued["input"]))
                self.assertNotIn("summary-only", json.dumps(continued["input"]))
                self.assertLess(len(json.dumps(continued["input"])), len(json.dumps(original["context"])))
                for request in scenario.requests:
                    self.assertEqual(request["authorization"], "Bearer " + scenario.token)
                    self.assertEqual(request["payload"]["model"], scenario.slug)
                    self.assertEqual(request["payload"]["reasoning"], {"effort": scenario.effort})
                    self.assertTrue(request["payload"]["stream"])
                    self.assertNotIn("context_management", request["payload"])
                    self.assertNotIn("previous_response_id", request["payload"])
                    if provider == "openai":
                        self.assertEqual(request["url"], "https://api.openai.com/v1/responses")
                        self.assertFalse(request["payload"]["store"])
                        self.assertNotIn("max_output_tokens", request["payload"])
                    else:
                        self.assertEqual(request["url"], "https://api.deepseek.com/responses")
                        self.assertEqual(request["payload"]["max_output_tokens"], 8192)
                self.assertEqual(backend.inspect(scenario.first), original)
                audit = backend.inspect(scenario.second)
                self.assertIn(scenario.historical_text, json.dumps(audit))
                self.assertNotIn(scenario.historical_text, json.dumps(audit["context"]))
                self.assertEqual(result.usage, {"input_tokens": 40, "output_tokens": 20})
                compact_step, followup = scenario.backend().inspect(scenario.second)["steps"]
                self.assertEqual(compact_step["kind"], "compaction")
                self.assertNotEqual(compact_step["dispatch_id"], followup["dispatch_id"])
                for step in (compact_step, followup):
                    self.assertEqual(step["usage"], {"input_tokens": 20, "output_tokens": 10})
                self.assertEqual("".join(event["text"] for event in events if event["kind"] == "output"),
                                 "Continued with the verified result 42.")

    def test_summary_tool_call_is_rejected_without_dispatch_for_either_provider(self):
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                scenario = self.scenario(provider, "tool")
                backend, original = self.begin(scenario)
                result = backend.submit(scenario.second, scenario.objective, lambda item: None, lambda *args: True)
                self.assertEqual(result.state, "failed")
                self.assertEqual(result.usage, {"input_tokens": 20, "output_tokens": 10})
                self.assertEqual(len(scenario.requests), 2)
                self.assertNotIn("tools", scenario.requests[1]["payload"])
                self.assertFalse((scenario.workspace / "must-not-exist.txt").exists())
                self.assertEqual(backend.inspect(scenario.first), original)
                self.assertIn(scenario.historical_text, json.dumps(backend.inspect(scenario.second)["context"]))

    def test_invalid_completed_summaries_preserve_context_and_charge_reported_usage(self):
        for provider in ("openai", "deepseek"):
            for summary_kind in ("refusal", "empty", "overlong", "reasoning-only"):
                with self.subTest(provider=provider, summary=summary_kind):
                    scenario = self.scenario(provider, summary_kind)
                    backend, original = self.begin(scenario)
                    result = backend.submit(scenario.second, scenario.objective, lambda item: None, lambda *args: True)
                    self.assertEqual(result.state, "failed")
                    self.assertEqual(result.reason, "compaction_replacement_invalid" if summary_kind == "overlong"
                                     else "invalid_compaction_output")
                    self.assertEqual(result.usage, {"input_tokens": 20, "output_tokens": 10})
                    self.assertEqual(len(scenario.requests), 2)
                    self.assertEqual(backend.inspect(scenario.first), original)
                    expected = [*original["context"], {"role": "user", "content": scenario.objective}]
                    self.assertEqual(backend.inspect(scenario.second)["context"], expected)
                    step, = scenario.backend().inspect(scenario.second)["steps"]
                    self.assertEqual(step["usage"], result.usage)
                    replay = scenario.backend().resume(scenario.second, lambda item: None, lambda *args: True)
                    self.assertEqual(replay.state, "failed")
                    self.assertEqual(replay.usage, result.usage)
                    self.assertEqual(len(scenario.requests), 2)

    def test_multibyte_history_uses_reported_tokens_and_preserves_unicode(self):
        limit = 32768
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                scenario = self.scenario(provider, historical_text="Checked Unicode evidence: " + "界🙂" * 3000,
                                         max_context_bytes=limit)
                backend, original = self.begin(scenario)
                result = backend.submit(scenario.second, scenario.objective, lambda item: None, lambda *args: True)
                self.assertEqual(result.state, "completed")
                self.assertEqual(len(scenario.requests), 3)
                self.assertGreater(original["usage"]["output_tokens"], 3000)
                summary_input = scenario.requests[1]["payload"]["input"]
                summary_bytes = len(json.dumps({"input_items": summary_input, "tools": []},
                    ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                self.assertGreater(summary_bytes, limit * .6)
                self.assertLessEqual(summary_bytes, limit)
                continued = scenario.requests[2]["payload"]["input"]
                self.assertIn({"role": "user", "content": scenario.objective}, continued)
                self.assertEqual(backend.inspect(scenario.first), original)

    def test_unfinished_summary_stream_stays_unknown_without_replaying_request(self):
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                scenario = self.scenario(provider, "unfinished")
                backend, original = self.begin(scenario)
                result = backend.submit(scenario.second, scenario.objective, lambda item: None, lambda *args: True)
                self.assertEqual(result.state, "unknown")
                self.assertEqual(len(scenario.requests), 2)
                restarted = scenario.backend()
                resumed = restarted.resume(replace(scenario.second, operation_id="c" * 32),
                                           lambda item: None, lambda *args: True)
                self.assertEqual(resumed.state, "unknown")
                self.assertEqual(len(scenario.requests), 2)
                self.assertEqual(restarted.inspect(scenario.first), original)
                self.assertIn(scenario.historical_text, json.dumps(restarted.inspect(scenario.second)["context"]))


if __name__ == "__main__":
    unittest.main()
