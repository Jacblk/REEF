"""Stateless DeepSeek inference; Reef retains the agent loop and tool execution.

The native Responses route uses flat function definitions and plain reasoning
content in the full input history. Requests explicitly select the trusted
owner's reasoning effort, defaulting to max for the new DeepSeek member.
The caller supplies the model id. A well-formed id is sent unchanged on the
official endpoint; a malformed id is rejected before a credential or request
is used. Another id is never replaced with deepseek-flash.
The default server output budget is 8192 tokens, including reasoning tokens.
See https://api-docs.deepseek.com/guides/responses_api/ and
https://api-docs.deepseek.com/api/create-response/ for the wire contract.
"""

import json
import math
import re
from urllib.parse import urlsplit

from reef.brains._impl.auth import AuthRequired
from reef.brains._impl.model import _Denied, _exchange, _json_object, _invalid_number, _payload_guard
from reef.brains._impl.responses_model import OpenAIResponsesModel, _context_metadata
from reef.brains._impl.responses_stream import (
    StreamTerminalFailure, StreamUnconfirmed, _StreamTerminal, parse_responses_sse)
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES, ModelStepError
from reef.capabilities.contracts import json_copy


_MODEL_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,200}")


def _require_model_name(model):
    """Reject a malformed id before any credential or provider request."""
    if type(model) is not str or _MODEL_NAME.fullmatch(model) is None:
        raise ModelStepError("model_request_invalid")


def _contains_secret(value, secret):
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


class DeepSeekResponsesModel:
    """One bounded API-key step, with a credential chosen by the trusted owner.

    No request retry, implicit renewal, server-side conversation or built-in tool
    execution is used. Only a completed response may leave this adapter.
    """

    endpoint = "https://api.deepseek.com/responses"

    def __init__(self, broker, *, credential_ref="reef-core-deepseek-api-key",
                 reasoning_effort="max", max_output_tokens=8192, transport=_exchange):
        if (type(credential_ref) is not str or not credential_ref or len(credential_ref) > 200
                or not credential_ref.isprintable() or not callable(transport)):
            raise ValueError("A trusted DeepSeek credential reference and transport are required")
        if type(reasoning_effort) is not str or reasoning_effort not in {"none", "low", "high", "max"}:
            raise ValueError("Invalid DeepSeek reasoning effort")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 393216:
            raise ValueError("Invalid DeepSeek output token budget")
        self.broker, self.credential_ref, self.transport = broker, credential_ref, transport
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens

    def context_limits(self, model, *, credential_ref=None):
        """Read the provider catalog with the owner's fixed API credential."""
        del credential_ref
        _require_model_name(model)
        lease = self.broker.acquire(self.credential_ref, "api_credentials")
        headers = {"Authorization": "Bearer " + lease.access_token, "Accept": "application/json"}
        try:
            status, data = self.transport(urlsplit("https://api.deepseek.com/models"), None, headers,
                {"timeout_seconds": 30, "max_response_bytes": 1048576}, lambda *args: True, {}, method="GET")
            OpenAIResponsesModel._status(status)
            value = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
            if type(value) is not dict or type(value.get("data")) is not list:
                raise ValueError("Invalid model catalog")
            if _contains_secret(value, lease.access_token):
                raise ModelStepError("model_catalog_credential_rejected")
            selected = [item for item in value["data"] if type(item) is dict and item.get("id") == model]
            if len(selected) != 1:
                raise ModelStepError("model_context_metadata_unavailable")
            metadata = _context_metadata(selected[0])
            window, output = metadata.get("context_window"), metadata.get("max_output_tokens")
            if type(window) is not int or type(output) is not int or not self.max_output_tokens <= output < window:
                raise ModelStepError("model_context_metadata_unavailable")
            declared_input = metadata.get("max_input_tokens")
            if declared_input is None:
                declared_input = window
            if type(declared_input) is not int or not 1 <= declared_input <= window:
                raise ModelStepError("model_context_metadata_unavailable")
            return {"context_window_tokens": window,
                    "max_input_tokens": min(declared_input, window - self.max_output_tokens),
                    "max_output_tokens": output, "auto_compact_token_limit": metadata.get("auto_compact_token_limit"),
                    "effective_context_window_percent": metadata.get("effective_context_window_percent", 95),
                    "source": "provider_catalog"}
        except (AuthRequired, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("model_catalog_unavailable") from None

    def step(self, *, model, input_items, tools, credential_ref=None, guard,
             timeout_seconds=60, max_response_bytes=2097152, interrupted=lambda: False,
             max_output_tokens=None):
        # The shared harness argument cannot redirect the owner's API credential.
        del credential_ref
        _require_model_name(model)
        if (type(input_items) is not list or type(tools) is not list
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .05 <= timeout_seconds <= 120
                or type(max_response_bytes) is not int or not 1024 <= max_response_bytes <= 8388608
                or not callable(guard) or not callable(interrupted)
                or max_output_tokens is not None and (type(max_output_tokens) is not int
                    or not 1 <= max_output_tokens <= 393216)):
            raise ModelStepError("model_request_invalid")
        try:
            items = json_copy(input_items, MODEL_REQUEST_MAX_BYTES)
            catalog = json_copy(tools, MODEL_REQUEST_MAX_BYTES)
            if any(type(item) is not dict for item in items):
                raise ValueError()
            names = set()
            for tool in catalog:
                if (type(tool) is not dict or tool.get("type") != "function"
                        or set(tool) - {"type", "name", "description", "parameters", "strict"}
                        or type(tool.get("name")) is not str
                        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool["name"])
                        or tool["name"] in names):
                    raise ValueError()
                names.add(tool["name"])
                # DeepSeek documents JSON Schema, not OpenAI's strict flag.
                tool.pop("strict", None)
            payload = {"model": model, "input": items, "stream": True,
                       "reasoning": {"effort": self.reasoning_effort},
                       "max_output_tokens": self.max_output_tokens if max_output_tokens is None else max_output_tokens}
            if catalog:
                payload["tools"] = catalog
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(body) > MODEL_REQUEST_MAX_BYTES:
                raise ValueError()
        except (ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid") from None
        if interrupted():
            raise ModelStepError("model_interrupted")
        guard = _payload_guard(guard, model=model, endpoint=self.endpoint,
                               input_items=payload["input"], tools=payload.get("tools", []),
                               request_bytes=len(body), max_output_tokens=payload["max_output_tokens"])
        try:
            if guard("model_request", {"model": model}) is not True:
                raise ModelStepError("model_permission_revoked")
        except ModelStepError:
            raise
        except Exception:
            raise ModelStepError("model_permission_revoked") from None
        lease = self.broker.acquire(self.credential_ref, "api_credentials")
        headers = {"Authorization": "Bearer " + lease.access_token,
                   "Content-Type": "application/json", "Accept": "text/event-stream"}
        try:
            status, data = self.transport(urlsplit(self.endpoint), body, headers,
                {"timeout_seconds": timeout_seconds, "max_response_bytes": max_response_bytes},
                guard, {"model": model}, interrupted=interrupted, stop_body=_StreamTerminal())
            if interrupted():
                raise ModelStepError("model_interrupted", uncertain=True)
            if status == 401:
                raise AuthRequired("model_credential_rejected")
            if status == 403:
                raise ModelStepError("model_access_denied")
            if status == 429:
                raise ModelStepError("model_rate_limited")
            if status != 200:
                raise ModelStepError("model_http_%d" % status, uncertain=status >= 500)
            try:
                result = parse_responses_sse(data)
            except StreamTerminalFailure:
                raise ModelStepError("model_response_failed")
            except StreamUnconfirmed:
                raise ModelStepError("model_stream_unconfirmed", uncertain=True)
            except (ValueError, UnicodeError, TypeError, RecursionError):
                raise ModelStepError("model_stream_invalid", uncertain=True) from None
            if lease.access_token.encode("ascii") in data or _contains_secret(result, lease.access_token):
                raise ModelStepError("model_response_credential_rejected", uncertain=True)
            return result
        except (AuthRequired, ModelStepError):
            raise
        except _Denied:
            raise ModelStepError("model_permission_revoked") from None
        except Exception:
            reason = "model_interrupted" if interrupted() else "model_stream_unconfirmed"
            raise ModelStepError(reason, uncertain=True) from None
