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
import math
import re
from typing import Any
from urllib.parse import urlsplit

from reef.brains._impl.auth import AuthRequired
from reef.brains._impl.model import _Denied, _exchange, _invalid_number, _json_object, _payload_guard
from reef.brains._impl.protocol_convert import chat_to_responses, responses_to_chat
from reef.brains._impl.responses_stream import StreamTerminalFailure, StreamUnconfirmed
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES, ModelStepError
from reef.capabilities.contracts import json_copy


_MODEL_NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,200}")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_RESP_ID = re.compile(r"[A-Za-z0-9_.:-]{1,200}")


def _contains_secret(value: Any, secret: str) -> bool:
    if not secret:
        return False
    pending = [value]
    while pending:
        item = pending.pop()
        if type(item) is str and secret in item:
            return True
        if type(item) is dict:
            pending.extend(item.keys())
            pending.extend(item.values())
        elif type(item) is list:
            pending.extend(item)
    return False


class _ChatStreamTerminal:
    """Detect Chat Completions SSE completion without waiting for socket EOF."""

    def __init__(self) -> None:
        self.pending = b""

    def __call__(self, chunk: bytes) -> bool:
        self.pending += chunk
        normalized = self.pending.replace(b"\r\n", b"\n")
        blocks = normalized.split(b"\n\n")
        self.pending = blocks[-1]
        for block in blocks[:-1]:
            data = b"\n".join(line[5:].lstrip(b" ") for line in block.split(b"\n") if line.startswith(b"data:"))
            if not data:
                continue
            if data == b"[DONE]":
                return True
            try:
                event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
            except (ValueError, UnicodeError, TypeError):
                continue
            if type(event) is dict and "error" in event:
                return True
        return False


def _merge_tool_calls(acc: dict[int, dict[str, Any]], incoming: list[Any]) -> None:
    for item in incoming:
        if type(item) is not dict:
            raise ValueError("invalid tool_call delta")
        idx = item.get("index")
        if type(idx) is not int or idx < 0:
            raise ValueError("invalid tool_call index")
        entry = acc.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
        if isinstance(item.get("id"), str) and item["id"]:
            entry["id"] = item["id"]
        fn = item.get("function")
        if type(fn) is dict:
            if isinstance(fn.get("name"), str):
                entry["function"]["name"] += fn["name"]
            if isinstance(fn.get("arguments"), str):
                entry["function"]["arguments"] += fn["arguments"]


def parse_chat_sse(stream: bytes) -> dict[str, Any]:
    """Parse a Chat Completions SSE stream into REEF's normalized step result."""
    try:
        text = stream.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError as exc:
        raise ValueError("invalid chat stream") from exc

    response_id: str | None = None
    content_parts: list[str] = []
    tool_calls: dict[int, dict[str, Any]] = {}
    finish_reason: str | None = None
    done = False
    usage: dict[str, int] = {}

    for block in text.split("\n\n"):
        data = "\n".join(line[5:].lstrip(" ") for line in block.split("\n") if line.startswith("data:"))
        if not data:
            continue
        if data == "[DONE]":
            done = True
            continue
        event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
        if type(event) is not dict:
            raise ValueError("invalid chat event")
        if "error" in event and event["error"] is not None:
            err = event["error"]
            code = err.get("code") if type(err) is dict else None
            raise StreamTerminalFailure(code if type(code) is str else None)

        eid = event.get("id")
        if isinstance(eid, str) and eid:
            if _RESP_ID.fullmatch(eid) is None:
                raise ValueError("invalid chat response id")
            response_id = eid

        raw_usage = event.get("usage")
        if type(raw_usage) is dict:
            if "prompt_tokens" in raw_usage:
                val = raw_usage["prompt_tokens"]
                if type(val) is not int or val < 0:
                    raise ValueError("invalid prompt_tokens")
                usage["input_tokens"] = val
            if "completion_tokens" in raw_usage:
                val = raw_usage["completion_tokens"]
                if type(val) is not int or val < 0:
                    raise ValueError("invalid completion_tokens")
                usage["output_tokens"] = val

        choices = event.get("choices")
        if choices is None:
            continue
        if type(choices) is not list:
            raise ValueError("invalid choices")
        if not choices:
            continue
        choice = choices[0]
        if type(choice) is not dict:
            raise ValueError("invalid choice")
        delta = choice.get("delta")
        if type(delta) is dict:
            if "content" in delta and delta["content"] is not None:
                if type(delta["content"]) is not str:
                    raise ValueError("invalid delta content")
                content_parts.append(delta["content"])
            if "tool_calls" in delta and delta["tool_calls"] is not None:
                if type(delta["tool_calls"]) is not list:
                    raise ValueError("invalid delta tool_calls")
                _merge_tool_calls(tool_calls, delta["tool_calls"])
        fr = choice.get("finish_reason")
        if fr is not None:
            if type(fr) is not str:
                raise ValueError("invalid finish_reason")
            finish_reason = fr

    if not done and finish_reason is None:
        raise StreamUnconfirmed()
    if response_id is None:
        raise ValueError("missing chat response id")
    if finish_reason == "content_filter":
        raise StreamTerminalFailure("content_filter")

    assistant_msg: dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
    if tool_calls:
        ordered_calls = [tool_calls[i] for i in sorted(tool_calls)]
        for call in ordered_calls:
            if not call["id"] or not call["function"]["name"]:
                raise ValueError("incomplete tool_call in chat stream")
        assistant_msg["tool_calls"] = ordered_calls
    output = chat_to_responses([assistant_msg])
    return {"response_id": response_id, "output": output, "usage": usage}


class ChatToolsModel:
    """One bounded step over an OpenAI-compatible Chat Completions SSE route."""

    default_credential_ref = "reef-core-chat-api-key"
    _LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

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
        self.broker = broker
        self.endpoint = endpoint
        self.credential_ref = credential_ref
        self.auth_method = auth_method
        self.max_output_tokens = max_output_tokens
        self.reasoning_effort = reasoning_effort
        self.transport = transport

    def step(
        self,
        *,
        model: str,
        input_items: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        credential_ref: str | None = None,
        guard: Any,
        timeout_seconds: float = 60,
        max_response_bytes: int = 2097152,
        interrupted: Any = lambda: False,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        del credential_ref
        if (
            type(model) is not str
            or _MODEL_NAME.fullmatch(model) is None
            or type(input_items) is not list
            or type(tools) is not list
            or type(timeout_seconds) not in (int, float)
            or not math.isfinite(timeout_seconds)
            or not 0.05 <= timeout_seconds <= 120
            or type(max_response_bytes) is not int
            or not 1024 <= max_response_bytes <= 8388608
            or not callable(guard)
            or not callable(interrupted)
            or (
                max_output_tokens is not None
                and (type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 393216)
            )
        ):
            raise ModelStepError("model_request_invalid")

        try:
            items = json_copy(input_items, MODEL_REQUEST_MAX_BYTES)
            catalog = json_copy(tools, MODEL_REQUEST_MAX_BYTES)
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
            if budget is not None:
                payload["max_tokens"] = budget
            if chat_tools:
                payload["tools"] = chat_tools
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(body) > MODEL_REQUEST_MAX_BYTES:
                raise ValueError()
        except (ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid") from None

        if interrupted():
            raise ModelStepError("model_interrupted")

        guard = _payload_guard(
            guard,
            model=model,
            endpoint=self.endpoint,
            input_items=payload["messages"],
            tools=payload.get("tools", []),
            request_bytes=len(body),
            max_output_tokens=budget,
        )
        try:
            if guard("model_request", {"model": model}) is not True:
                raise ModelStepError("model_permission_revoked")
        except ModelStepError:
            raise
        except Exception:
            raise ModelStepError("model_permission_revoked") from None

        secret = ""
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        if self.auth_method != "none":
            lease = self.broker.acquire(self.credential_ref, "api_credentials")
            secret = lease.access_token
            headers["Authorization"] = "Bearer " + secret
        try:
            status, data = self.transport(
                urlsplit(self.endpoint),
                body,
                headers,
                {"timeout_seconds": timeout_seconds, "max_response_bytes": max_response_bytes},
                guard,
                {"model": model},
                interrupted=interrupted,
                stop_body=_ChatStreamTerminal(),
            )
            if interrupted():
                raise ModelStepError("model_interrupted", uncertain=True)
            if status == 401:
                raise AuthRequired("model_credential_rejected")
            if status == 403:
                raise ModelStepError("model_access_denied")
            if status == 429:
                raise ModelStepError("model_rate_limited")
            if status != 200:
                raise ModelStepError(f"model_http_{status}", uncertain=status >= 500)
            try:
                result = parse_chat_sse(data)
            except StreamTerminalFailure:
                raise ModelStepError("model_response_failed")
            except StreamUnconfirmed:
                raise ModelStepError("model_stream_unconfirmed", uncertain=True)
            except (ValueError, UnicodeError, TypeError, RecursionError):
                raise ModelStepError("model_stream_invalid", uncertain=True) from None
            if secret and (secret.encode("ascii", errors="ignore") in data or _contains_secret(result, secret)):
                raise ModelStepError("model_response_credential_rejected", uncertain=True)
            return result
        except (AuthRequired, ModelStepError):
            raise
        except _Denied:
            raise ModelStepError("model_permission_revoked") from None
        except Exception:
            reason = "model_interrupted" if interrupted() else "model_stream_unconfirmed"
            raise ModelStepError(reason, uncertain=True) from None
