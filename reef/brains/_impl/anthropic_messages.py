"""Stateless stdlib-only Anthropic Messages inference adapter for REEF.

Wire format and prompt-cache breakpoint selection adapted from
microsoft/FreeHand (src/freehand/runtime/providers.py), MIT License,
Copyright (c) Microsoft Corporation. See THIRD_PARTY_NOTICES.md.

Security and durability invariants (matching DeepSeekResponsesModel):
- Pure Python standard library; does not import the third-party ``anthropic`` SDK.
- Reuses ``reef.brains._impl.model._exchange`` for DNS-pinned, no-redirect,
  bounded, interruptible HTTP/TLS transport.
- Never retries, never refreshes credentials implicitly, checks ``_payload_guard``,
  rejects secret echo in responses, and releases output only after an explicit
  ``message_stop`` SSE frame.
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
    _Denied, _exchange, _invalid_number, _json_object, _payload_guard)
from reef.brains._impl.protocol_convert import anthropic_to_responses, responses_to_anthropic
from reef.brains._impl.responses_stream import (StreamTerminalFailure, StreamUnconfirmed,
                                                 direct_result, incomplete_result, tool_arguments)
from reef.brains.contracts import ModelStepError, valid_api_endpoint, valid_model_name
from reef.capabilities.contracts import json_copy


_TOOL_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MSG_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
CACHE_BREAKPOINTS = 4


def select_cache_points(ends: list[int], messages: list[dict[str, Any]]) -> list[int]:
    """Select up to 3 prompt-cache message indices from prior turn ends."""
    def cacheable(msg: dict[str, Any]) -> bool:
        content = msg.get("content")
        if msg.get("role") not in ("user", "assistant") or not isinstance(content, list) or not content:
            return False
        last = content[-1]
        return (
            isinstance(last, dict)
            and last.get("type") not in ("thinking", "redacted_thinking")
            and not (last.get("type") == "text" and not last.get("text"))
            and "cache_control" not in last
        )

    used = sum(
        1
        for msg in messages
        if isinstance(msg.get("content"), list)
        for block in msg["content"]
        if isinstance(block, dict) and "cache_control" in block
    )
    points: list[int] = []
    for end in sorted(set(ends), reverse=True):
        if len(points) >= CACHE_BREAKPOINTS - 1 - used:
            break
        idx = min(end - 1, len(messages) - 2)
        while idx >= 0 and not cacheable(messages[idx]):
            idx -= 1
        if idx >= 0 and idx not in points:
            points.append(idx)
    return sorted(points)


class _AnthropicStreamTerminal:
    """Detect terminal Anthropic SSE events without waiting for connection EOF."""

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
            try:
                event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
            except (ValueError, UnicodeError, TypeError):
                continue
            if type(event) is dict and event.get("type") in {"message_stop", "error"}:
                return True
        return False


def parse_anthropic_sse(stream: bytes) -> dict[str, Any]:
    """Parse a bounded Anthropic Messages SSE stream into REEF's normalized step result.

    Raises ``StreamTerminalFailure`` on ``error`` or ``refusal`` stop_reason,
    ``StreamUnconfirmed`` when ``message_stop`` was never observed, and
    ``ValueError`` on malformed UTF-8 or JSON frames.
    """
    try:
        text = stream.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError as exc:
        raise ValueError("invalid anthropic stream") from exc

    message_id: str | None = None
    stop_reason: str | None = None
    stopped = False
    usage: dict[str, int] = {}
    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, list[str]] = {}
    closed: set[int] = set()

    frames = text.split("\n\n")
    for index, raw_block in enumerate(frames):
        data = "\n".join(line[5:].lstrip(" ") for line in raw_block.split("\n") if line.startswith("data:"))
        if not data:
            continue
        if stopped or index == len(frames) - 1:
            raise StreamUnconfirmed()
        event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
        if type(event) is not dict:
            raise ValueError("invalid anthropic event")
        kind = event.get("type")
        if kind == "ping":
            continue
        if kind == "error":
            if stop_reason is not None:
                raise StreamUnconfirmed()
            raise StreamTerminalFailure.from_frame(event.get("error"), frames, index, field="type")
        if message_id is None and kind != "message_start" or stop_reason is not None and kind != "message_stop":
            raise StreamUnconfirmed()
        if kind == "message_start":
            if message_id is not None:
                raise StreamUnconfirmed()
            msg = event.get("message")
            if type(msg) is not dict:
                raise ValueError("invalid message_start")
            mid = msg.get("id")
            if type(mid) is not str or _MSG_ID.fullmatch(mid) is None:
                raise ValueError("invalid message id")
            message_id = mid
            msg_usage = msg.get("usage")
            if type(msg_usage) is dict:
                for field in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"):
                    if field in msg_usage:
                        val = msg_usage[field]
                        if type(val) is not int or val < 0:
                            raise ValueError("invalid anthropic usage")
                        usage[field] = val
        elif kind == "content_block_start":
            idx = event.get("index")
            cb = event.get("content_block")
            if type(idx) is not int or idx != len(blocks) or type(cb) is not dict:
                raise ValueError("invalid content_block_start")
            if cb.get("type") == "text" and type(cb.get("text", "")) is not str:
                raise ValueError("Invalid initial text")
            blocks[idx] = dict(cb)
            if cb.get("type") == "tool_use":
                partial_json[idx] = []
        elif kind == "content_block_delta":
            idx = event.get("index")
            delta = event.get("delta")
            if type(idx) is not int or idx not in blocks or idx in closed or type(delta) is not dict:
                raise ValueError("invalid content_block_delta")
            dkind = delta.get("type")
            if dkind == "text_delta":
                piece = delta.get("text")
                if blocks[idx].get("type") != "text" or type(piece) is not str:
                    raise ValueError("invalid text_delta")
                blocks[idx]["text"] = str(blocks[idx].get("text") or "") + piece
            elif dkind == "input_json_delta":
                piece = delta.get("partial_json")
                if idx not in partial_json or type(piece) is not str:
                    raise ValueError("invalid input_json_delta")
                partial_json[idx].append(piece)
            elif idx in partial_json:
                raise ValueError("Invalid tool delta")
        elif kind == "content_block_stop":
            idx = event.get("index")
            if type(idx) is not int or idx not in blocks or idx in closed:
                raise ValueError("invalid content_block_stop")
            closed.add(idx)
        elif kind == "message_delta":
            delta = event.get("delta")
            if type(delta) is dict and "stop_reason" in delta:
                sr = delta["stop_reason"]
                if sr is not None and type(sr) is not str:
                    raise ValueError("invalid stop_reason")
                stop_reason = sr
            m_usage = event.get("usage")
            if type(m_usage) is dict and "output_tokens" in m_usage:
                val = m_usage["output_tokens"]
                if type(val) is not int or val < 0:
                    raise ValueError("invalid output_tokens")
                usage["output_tokens"] = val
        elif kind == "message_stop":
            stopped = True

    if not stopped or message_id is None:
        raise StreamUnconfirmed()
    if stop_reason == "refusal":
        raise StreamTerminalFailure("refusal")

    ordered_blocks = list(blocks.values())
    truncated = stop_reason in {"max_tokens", "model_context_window_exceeded", "pause_turn"}
    if truncated:
        ordered_blocks = [block for block in ordered_blocks if block.get("type") == "text"]
    else:
        if (stop_reason not in {"end_turn", "stop_sequence", "tool_use"} or len(closed) != len(blocks)
                or bool(partial_json) != (stop_reason == "tool_use")):
            raise StreamUnconfirmed()
        for idx, fragments in partial_json.items():
            block = blocks[idx]
            if fragments:
                if block.get("input") not in (None, {}):
                    raise ValueError("Conflicting tool inputs")
                block["input"] = tool_arguments("".join(fragments))
            if (type(block.get("input")) is not dict or not block.get("id")
                    or not _TOOL_NAME.fullmatch(block.get("name", ""))):
                raise ValueError("Incomplete tool use")
    normalized_output = anthropic_to_responses([{"role": "assistant", "content": ordered_blocks}])
    if not truncated and not normalized_output:
        raise ValueError("Empty Anthropic response")
    norm_usage: dict[str, int] = {}
    if "input_tokens" in usage:
        norm_usage["input_tokens"] = (
            usage["input_tokens"]
            + usage.get("cache_read_input_tokens", 0)
            + usage.get("cache_creation_input_tokens", 0)
        )
    if "output_tokens" in usage:
        norm_usage["output_tokens"] = usage["output_tokens"]
    if truncated:
        return incomplete_result(message_id, normalized_output, norm_usage, stop_reason)
    return {"response_id": message_id, "output": normalized_output, "usage": norm_usage}


class AnthropicMessagesModel:
    """One bounded API-key step over the Anthropic Messages SSE API (pure stdlib)."""

    endpoint = "https://api.anthropic.com/v1/messages"
    anthropic_version = "2023-06-01"
    default_credential_ref = "reef-core-anthropic-api-key"

    catalog_suffix = "/messages"
    supports_request_policy = True
    reasoning_efforts = ("low", "medium", "high", "max")

    def __init__(
        self,
        broker: Any,
        *,
        credential_ref: str = "reef-core-anthropic-api-key",
        reasoning_effort: str | None = None,
        max_output_tokens: int = 8192,
        endpoint: str | None = None,
        transport: Any = _exchange,
    ) -> None:
        if (
            type(credential_ref) is not str
            or not credential_ref
            or len(credential_ref) > 200
            or not credential_ref.isprintable()
            or not callable(transport)
        ):
            raise ValueError("A trusted Anthropic credential reference and transport are required")
        if reasoning_effort is not None and (
            type(reasoning_effort) is not str or reasoning_effort not in self.reasoning_efforts
        ):
            raise ValueError("Invalid Anthropic reasoning effort")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 200000:
            raise ValueError("Invalid Anthropic output token budget")
        if endpoint is not None:
            parsed = urlsplit(endpoint)
            if parsed.scheme not in {"https", "http"} or not parsed.hostname:
                raise ValueError("Invalid Anthropic endpoint URL")
            self.endpoint = endpoint
        self.broker = broker
        self.credential_ref = credential_ref
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens
        self.transport = transport

    def catalog(self):
        return catalog(self, anthropic_version=self.anthropic_version)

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
        attempt: inference.Attempt | None = None,
    ) -> dict[str, Any]:
        del credential_ref
        if (
            not valid_api_endpoint(self.endpoint)
            or not valid_model_name(model, allow_slash=True)
            or type(input_items) is not list
            or type(tools) is not list
            or not inference.valid(timeout_seconds, max_response_bytes, attempt)
            or not callable(guard)
            or not callable(interrupted)
            or (
                max_output_tokens is not None
                and (type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 200000)
            )
        ):
            raise ModelStepError("model_request_invalid", delivery="local")

        try:
            items = json_copy(input_items, inference.request_limit(attempt))
            catalog = json_copy(tools, inference.request_limit(attempt))
            if any(type(item) is not dict for item in items):
                raise ValueError()
            anth_items = responses_to_anthropic(items)
            system_parts = [m["content"] for m in anth_items if m.get("role") == "system" and m.get("content")]
            messages = [m for m in anth_items if m.get("role") != "system"]
            if not messages:
                raise ValueError()

            anth_tools = []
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
                schema = tool.get("parameters") if isinstance(tool.get("parameters"), dict) else {"type": "object", "properties": {}}
                anth_tool: dict[str, Any] = {"name": tool["name"], "input_schema": schema}
                if isinstance(tool.get("description"), str) and tool["description"]:
                    anth_tool["description"] = tool["description"]
                anth_tools.append(anth_tool)

            budget = self.max_output_tokens if max_output_tokens is None else max_output_tokens
            payload: dict[str, Any] = {
                "model": model,
                "max_tokens": budget,
                "messages": messages,
                "stream": True,
            }
            if self.reasoning_effort is not None:
                payload["output_config"] = {"effort": self.reasoning_effort}
            if system_parts:
                payload["system"] = "\n\n".join(str(p) for p in system_parts)
            if anth_tools:
                payload["tools"] = anth_tools
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid", delivery="local") from None

        if interrupted():
            raise ModelStepError("model_interrupted", delivery="local")

        guard = _payload_guard(
            guard,
            model=model,
            endpoint=self.endpoint,
            input_items=payload["messages"],
            tools=payload.get("tools", []),
            max_bytes=inference.request_limit(attempt), request_bytes=len(body),
            max_output_tokens=budget,
        )
        try:
            if guard("model_request", {"model": model}) is not True:
                raise ModelStepError("model_permission_revoked", delivery="local")
        except ModelStepError:
            raise
        except Exception:
            raise ModelStepError("model_permission_revoked", delivery="local") from None

        lease = self.broker.acquire(self.credential_ref, "api_credentials")
        headers = {
            "x-api-key": lease.access_token,
            "anthropic-version": self.anthropic_version,
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        response_info = {}
        try:
            status, data = self.transport(
                urlsplit(self.endpoint),
                body,
                headers,
                inference.settings(timeout_seconds, max_response_bytes, attempt),
                guard,
                {"model": model},
                interrupted=interrupted,
                read_error_body=True,
                response_info=response_info, stop_body=_AnthropicStreamTerminal(),
            )
            if interrupted():
                raise ModelStepError("model_interrupted", uncertain=True, delivery="response_received")
            return direct_result(parse_anthropic_sse, data, lease.access_token, status, response_info)
        except (AuthRequired, ModelStepError):
            raise
        except _Denied:
            raise ModelStepError("model_permission_revoked", delivery="local") from None
        except Exception:
            reason = "model_interrupted" if interrupted() else "model_stream_unconfirmed"
            raise ModelStepError(reason, uncertain=True) from None
