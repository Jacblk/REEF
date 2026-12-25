"""Stateless stdlib-only Chat Completions tool-calling inference adapter for REEF.

SSE delta merging and wire translation adapted from microsoft/FreeHand
(src/freehand/runtime/providers.py), MIT License, Copyright (c) Microsoft Corporation.
See THIRD_PARTY_NOTICES.md.

Reuses ``reef.brains._impl.model._exchange`` for DNS-pinned, no-redirect,
bounded, interruptible HTTP/TLS transport and normalizes output back to REEF's
Responses-style ``{"response_id", "output", "usage"}`` contract.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from reef.brains._impl import inference
from reef.brains._impl.auth import AuthRequired
from reef.brains._impl.model_catalog import catalog
from reef.brains._impl.model import (
    _check_cancellation, _exchange, _direct_guard)
from reef.brains._impl.protocol_convert import chat_to_responses, responses_to_chat
from reef.brains._impl.responses_stream import (EventStream, StreamTerminalFailure, StreamUnconfirmed,
                                                 direct_request, incomplete_result, tool_arguments)
from reef.brains.contracts import ModelStepError, valid_api_endpoint, valid_model_name
from reef.capabilities.contracts import json_copy


_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_RESP_ID = re.compile(r"[A-Za-z0-9_.:-]{1,200}")


def _merge_tool_calls(acc: dict[int, dict[str, Any]], incoming: list[Any]) -> None:
    for item in incoming:
        if type(item) is not dict:
            raise ValueError("invalid tool_call delta")
        idx = item.get("index")
        if type(idx) is not int or idx < 0:
            raise ValueError("invalid tool_call index")
        entry = acc.setdefault(idx, {"id": "", "type": "function", "function": {"name": [], "arguments": []}})
        if item.get("type", "function") != "function":
            raise ValueError("Unsupported tool call type")
        if item.get("id") is not None:
            if type(item["id"]) is not str or entry["id"] and entry["id"] != item["id"]:
                raise ValueError("Inconsistent tool id")
            entry["id"] = item["id"]
        fn = item.get("function")
        if fn is not None:
            if type(fn) is not dict or any(fn.get(k) is not None and type(fn[k]) is not str
                                           for k in ("name", "arguments")):
                raise ValueError("Invalid tool delta")
            if isinstance(fn.get("name"), str):
                entry["function"]["name"].append(fn["name"])
            if isinstance(fn.get("arguments"), str):
                entry["function"]["arguments"].append(fn["arguments"])


class _ChatStreamTerminal(EventStream):
    def __init__(self):
        super().__init__()
        self.response_id: str | None = None
        self.content_parts: list[str] = []
        self.tool_calls: dict[int, dict[str, Any]] = {}
        self.finish_reason: str | None = None
        self.usage: dict[str, int] = {}

    def receive(self, event):
        if "error" in event and event["error"] is not None:
            if self.done or self.finish_reason is not None or event.get("type") not in (None, "error") or event.get("choices"):
                raise StreamUnconfirmed()
            raise StreamTerminalFailure.refusal(event["error"])

        eid = event.get("id")
        if isinstance(eid, str) and eid:
            if _RESP_ID.fullmatch(eid) is None or self.response_id not in (None, eid):
                raise ValueError("invalid chat response id")
            self.response_id = eid

        raw_usage = event.get("usage")
        if type(raw_usage) is dict:
            if "prompt_tokens" in raw_usage:
                val = raw_usage["prompt_tokens"]
                if type(val) is not int or val < 0:
                    raise ValueError("invalid prompt_tokens")
                self.usage["input_tokens"] = val
            if "completion_tokens" in raw_usage:
                val = raw_usage["completion_tokens"]
                if type(val) is not int or val < 0:
                    raise ValueError("invalid completion_tokens")
                self.usage["output_tokens"] = val

        choices = event.get("choices")
        if choices is None:
            return
        if type(choices) is not list:
            raise ValueError("invalid choices")
        if not choices:
            return
        if self.finish_reason is not None or len(choices) != 1:
            raise StreamUnconfirmed()
        choice = choices[0]
        if type(choice) is not dict or choice.get("index", 0) != 0:
            raise ValueError("invalid choice")
        delta = choice.get("delta")
        if delta is not None and (type(delta) is not dict or delta.get("function_call") is not None):
            raise ValueError("Unsupported chat delta")
        if type(delta) is dict:
            if "content" in delta and delta["content"] is not None:
                if type(delta["content"]) is not str:
                    raise ValueError("invalid delta content")
                self.content_parts.append(delta["content"])
            if "tool_calls" in delta and delta["tool_calls"] is not None:
                if type(delta["tool_calls"]) is not list:
                    raise ValueError("invalid delta tool_calls")
                _merge_tool_calls(self.tool_calls, delta["tool_calls"])
        fr = choice.get("finish_reason")
        if fr is not None:
            if type(fr) is not str:
                raise ValueError("invalid finish_reason")
            self.finish_reason = fr

    def result(self):
        if self.finish_reason == "content_filter":
            raise StreamTerminalFailure("content_filter")
        if self.response_id is None:
            raise StreamUnconfirmed()
        assistant_msg: dict[str, Any] = {"role": "assistant", "content": "".join(self.content_parts)}
        if self.finish_reason == "length":
            return incomplete_result(self.response_id, chat_to_responses([assistant_msg]), self.usage, self.finish_reason)
        if not self.done or self.finish_reason not in (None, "stop", "tool_calls"):
            raise StreamUnconfirmed()
        if bool(self.tool_calls) != (self.finish_reason == "tool_calls"):
            raise StreamUnconfirmed()
        if self.tool_calls:
            if sorted(self.tool_calls) != list(range(len(self.tool_calls))):
                raise ValueError("Missing tool call")
            ordered_calls = [{**call, "function": {key: "".join(parts) for key, parts in call["function"].items()}}
                             for _, call in sorted(self.tool_calls.items())]
            for call in ordered_calls:
                if not call["id"] or not _TOOL_NAME.fullmatch(call["function"]["name"]):
                    raise ValueError("incomplete tool_call in chat stream")
                tool_arguments(call["function"]["arguments"])
            assistant_msg["tool_calls"] = ordered_calls
        elif not assistant_msg["content"].strip():
            raise ValueError("Empty chat response")
        output = chat_to_responses([assistant_msg])
        return {"response_id": self.response_id, "output": output, "usage": self.usage}


def parse_chat_sse(stream: bytes) -> dict[str, Any]:
    return _ChatStreamTerminal().parse(stream)


class ChatToolsModel(inference.BuiltinAdapter):
    """One bounded step over an OpenAI-compatible Chat Completions SSE route."""

    default_credential_ref = "reef-core-chat-api-key"
    _LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

    catalog_suffix = "/chat/completions"
    supports_response_limits = True
    supports_controlled_handoff = True
    reasoning_efforts = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

    def __init__(
        self,
        broker: Any,
        *,
        endpoint: str,
        credential_ref: str = "reef-core-chat-api-key",
        auth_method: str = "api_credentials",
        max_output_tokens: int | None = None,
        reasoning_effort: str | None = None,
        transport: Any = _exchange,
    ) -> None:
        parsed = urlsplit(endpoint)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("A valid HTTP/HTTPS Chat Completions endpoint is required")
        if auth_method not in {"api_credentials", "none"}:
            raise ValueError("Invalid Chat Completions authentication method")
        if auth_method == "none" and parsed.hostname.lower() not in self._LOOPBACK_HOSTS:
            raise ValueError("Unauthenticated Chat Completions endpoints must be loopback")
        if (
            type(credential_ref) is not str
            or not credential_ref
            or len(credential_ref) > 200
            or not credential_ref.isprintable()
            or not callable(transport)
        ):
            raise ValueError("A trusted credential reference and transport are required")
        if max_output_tokens is not None and (type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 393216):
            raise ValueError("Invalid output token budget")
        if reasoning_effort is not None and (
            type(reasoning_effort) is not str or reasoning_effort not in self.reasoning_efforts
        ):
            raise ValueError("Invalid Chat Completions reasoning effort")
        self.broker = broker
        self.endpoint = endpoint
        self.credential_ref = credential_ref
        self.auth_method = auth_method
        self.max_output_tokens = max_output_tokens
        self.reasoning_effort = reasoning_effort
        self.transport = transport

    def catalog(self):
        return catalog(self, authenticated=self.auth_method != "none")

    def step(
        self,
        *,
        model: str,
        input_items: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        credential_ref: str | None = None,
        guard: Any,
        timeout_seconds: float = 60,
        max_response_bytes: int | None = None,
        interrupted: Any = lambda: False,
        max_output_tokens: int | None = None,
        attempt: inference.Attempt | None = None,
        max_event_bytes: int | None = None,
        max_result_bytes: int | None = None,
    ) -> dict[str, Any]:
        del credential_ref
        if (
            not valid_api_endpoint(self.endpoint, loopback_only=self.auth_method == "none")
            or not valid_model_name(model, allow_slash=True)
            or type(input_items) is not list
            or type(tools) is not list
            or not inference.valid(timeout_seconds, max_response_bytes, attempt, max_event_bytes, max_result_bytes)
            or not callable(guard)
            or not callable(interrupted)
            or (
                max_output_tokens is not None
                and (type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 393216)
            )
        ):
            raise ModelStepError("model_request_invalid", delivery="local")

        try:
            items = json_copy(input_items, inference.request_limit(attempt))
            catalog = json_copy(tools, inference.request_limit(attempt))
            if any(type(item) is not dict for item in items):
                raise ValueError()
            messages = responses_to_chat(items)
            if not messages:
                raise ValueError()
            chat_tools = []
            seen_names: set[str] = set()
            for tool in catalog:
                if (
                    type(tool) is not dict
                    or tool.get("type") != "function"
                    or set(tool) - {"type", "name", "description", "parameters", "strict"}
                    or type(tool.get("name")) is not str
                    or _TOOL_NAME.fullmatch(tool["name"]) is None
                    or tool["name"] in seen_names
                ):
                    raise ValueError()
                seen_names.add(tool["name"])
                fn: dict[str, Any] = {"name": tool["name"]}
                if isinstance(tool.get("description"), str) and tool["description"]:
                    fn["description"] = tool["description"]
                if isinstance(tool.get("parameters"), dict):
                    fn["parameters"] = tool["parameters"]
                chat_tools.append({"type": "function", "function": fn})

            budget = self.max_output_tokens if max_output_tokens is None else max_output_tokens
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if self.reasoning_effort is not None:
                payload["reasoning_effort"] = self.reasoning_effort
            if budget is not None:
                payload["max_tokens"] = budget
            # Ollama reads keep_alive on /v1/chat/completions and keeps the
            # model loaded for that duration after the request. Other Chat
            # Completions servers are left unchanged.
            endpoint = urlsplit(self.endpoint)
            if endpoint.port == 11434 and (endpoint.hostname or "").lower() in self._LOOPBACK_HOSTS:
                payload["keep_alive"] = "30m"
            if chat_tools:
                payload["tools"] = chat_tools
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid", delivery="local") from None

        _check_cancellation(interrupted)

        guard = _direct_guard(
            guard,
            model=model,
            endpoint=self.endpoint,
            input_items=payload["messages"],
            tools=payload.get("tools", []),
            max_bytes=inference.request_limit(attempt), request_bytes=len(body),
            max_output_tokens=budget,
        )

        secret = ""
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        authenticated = self.auth_method != "none"
        if authenticated:
            lease = self.broker.acquire(self.credential_ref, "api_credentials")
            secret = lease.access_token
            headers["Authorization"] = "Bearer " + secret
        return direct_request(self.transport, urlsplit(self.endpoint), body, headers,
                              inference.settings(timeout_seconds, max_response_bytes, attempt),
                              guard, model, interrupted, _ChatStreamTerminal(), secret,
                              output_tokens=budget, max_event_bytes=max_event_bytes,
                              max_result_bytes=max_result_bytes)
