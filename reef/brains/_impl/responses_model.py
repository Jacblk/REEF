"""One OAuth Responses step; Reef, not the provider adapter, owns the loop.

The ChatGPT-plan route requires SSE, stateless full input, and namespaced tools.
This adapter buffers a bounded stream and releases output only after an explicit
successful completion event. It never retries or performs implicit OAuth refresh.
"""

import json
import math
import re
from urllib.parse import urlsplit

from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains._impl.model import _Denied, _exchange, _json_object, _invalid_number, _payload_guard
from reef.brains.contracts import MODEL_REQUEST_MAX_BYTES, ModelStepError as ModelError
from reef.capabilities.contracts import json_copy


_ADMISSION_ERRORS = {"subscription_sharing_user_not_eligible", "subscription_sharing_usage_limit_exceeded",
    "subscription_sharing_usage_unavailable", "subscription_sharing_unsupported_capability",
    "subscription_sharing_route_not_supported", "subscription_sharing_invalid_user",
    "chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context",
    "subscription_sharing_user_unavailable"}


def _observed_failure(error, code, *, phase, status=None, response_info=None, secret=None):
    """Project documented restrictions without treating unknown usage as empty.

    A response observation is scoped to this request and registration. It is not
    evidence of a total balance, a reset time, or disabled paid-credit spending.
    Provider diagnostic text and arbitrary fields never leave this adapter.
    """
    availability = "unknown"
    if code == "subscription_sharing_usage_limit_exceeded":
        availability = "limited"
    elif code == "model_rate_limited":
        availability = "rate_limited"
    elif code in {"subscription_sharing_invalid_user", "model_credential_rejected",
                  "chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context"}:
        availability = "authorization_required"
    elif code in {"subscription_sharing_user_not_eligible", "subscription_sharing_route_not_supported",
                  "subscription_sharing_unsupported_capability", "model_access_denied"}:
        availability = "restricted"
    request_id = (response_info or {}).get("request_id")
    if (type(request_id) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,200}", request_id) is None
            or secret and secret in request_id):
        request_id = None
    error.http_status, error.request_id = status, request_id
    error.provider_observation = {"source": "provider_response", "phase": phase,
        "http_status": status, "code": code, "availability": availability, "request_id": request_id}
    return error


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


def _context_metadata(model):
    """Preserve known provider fields; absent metadata is not a guessed window."""
    result = {}
    for name in ("context_window", "max_context_window", "auto_compact_token_limit",
                 "max_input_tokens", "max_output_tokens"):
        if name not in model:
            continue
        value = model[name]
        if value is not None and (type(value) is not int or not 1 <= value <= 2**63 - 1):
            raise ValueError("Invalid model token metadata")
        result[name] = value
    if "effective_context_window_percent" in model:
        value = model["effective_context_window_percent"]
        if type(value) is not int or not 1 <= value <= 100:
            raise ValueError("Invalid model usable-window percentage")
        result["effective_context_window_percent"] = value
    if (result.get("context_window") is not None and result.get("max_context_window") is not None
            and result["context_window"] > result["max_context_window"]):
        raise ValueError("Conflicting model context windows")
    return result


class _StreamTerminal:
    """Recognize complete SSE frames without depending on HTTP connection EOF."""

    def __init__(self):
        self.pending = b""

    def __call__(self, chunk):
        self.pending += chunk
        # Normalize after accumulation, so split CRLF bytes remain intact.
        normalized = self.pending.replace(b"\r\n", b"\n")
        blocks = normalized.split(b"\n\n")
        self.pending = blocks[-1]
        for block in blocks[:-1]:
            data = b"\n".join(line[5:].lstrip(b" ") for line in block.split(b"\n") if line.startswith(b"data:"))
            if not data or data == b"[DONE]":
                continue
            try:
                event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
            except (ValueError, UnicodeError, TypeError):
                continue
            if type(event) is dict and event.get("type") in {
                    "response.completed", "response.failed", "response.incomplete", "error"}:
                return True
        return False


class OpenAIResponsesModel:
    """One step with optional reasoning policy selected by the trusted owner.

    None preserves the provider default. Explicit values must be supported by
    both the Responses API and the selected model. The Codex client option ultra
    includes delegation policy and is not a valid literal Responses effort.
    Accepted values pass through exactly, without fallback or normalization.
    """

    endpoint = "https://api.openai.com/v1/responses"

    def __init__(self, broker, *, reasoning_effort=None, transport=_exchange):
        if reasoning_effort is not None and (type(reasoning_effort) is not str or reasoning_effort not in {
                "none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid OpenAI reasoning effort")
        self.broker, self.transport = broker, transport
        self.reasoning_effort = reasoning_effort

    def _headers(self, reference):
        lease = self.broker.acquire(reference, "oauth")
        return {"Authorization": "Bearer " + lease.access_token,
                "Content-Type": "application/json", "Accept": "text/event-stream"}

    def catalog(self, credential_ref):
        """Return current account choices; this does not establish inference access."""
        headers = self._headers(credential_ref)
        headers["Accept"] = "application/json"
        try:
            status, data = self.transport(urlsplit("https://api.openai.com/v1/models"), None,
                headers, {"timeout_seconds": 30, "max_response_bytes": 1048576}, lambda *args: True, {}, method="GET")
            self._status(status, data, secret=headers["Authorization"][7:])
            value = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
            if type(value) is not dict or type(value.get("models")) is not list:
                raise ValueError()
            if _contains_secret(value, headers["Authorization"][7:]):
                raise ModelError("model_catalog_credential_rejected")
            result = []
            seen = set()
            for model in value["models"]:
                if type(model) is not dict:
                    raise ValueError()
                if model.get("visibility") == "list":
                    if type(model.get("slug")) is not str or type(model.get("display_name")) is not str:
                        raise ValueError()
                    if model["slug"] in seen:
                        raise ValueError("Duplicate model identifier")
                    seen.add(model["slug"])
                    result.append({"slug": model["slug"], "display_name": model["display_name"],
                                   **_context_metadata(model)})
            return result
        except (AuthRequired, RefreshUnknown, ModelError):
            raise
        except Exception:
            raise ModelError("model_catalog_unavailable") from None

    def context_limits(self, model, *, credential_ref):
        """Explicit account-metadata request; never infer limits from a model name."""
        if type(model) is not str or re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", model) is None:
            raise ModelError("model_request_invalid")
        selected = next((item for item in self.catalog(credential_ref) if item["slug"] == model), None)
        if selected is None or type(selected.get("context_window")) is not int:
            raise ModelError("model_context_metadata_unavailable")
        result = {"context_window_tokens": selected["context_window"],
                  "auto_compact_token_limit": selected.get("auto_compact_token_limit"),
                  "effective_context_window_percent": selected.get("effective_context_window_percent", 95),
                  "source": "provider_catalog"}
        for source, target in (("max_context_window", "max_context_window_tokens"),
                               ("max_input_tokens", "max_input_tokens"),
                               ("max_output_tokens", "max_output_tokens")):
            if selected.get(source) is not None:
                result[target] = selected[source]
        return result

    @staticmethod
    def _status(status, data=b"", response_info=None, *, secret=None):
        def observed(error, code):
            return _observed_failure(error, code, phase="http_admission", status=status,
                                     response_info=response_info, secret=secret)

        if status != 200:
            try:
                value = json.loads(data)
                error = value.get("error")
                code = error.get("code") if type(error) is dict else None
                if code in _ADMISSION_ERRORS:
                    raise observed(ModelError(code), code)
            except (ValueError, TypeError, AttributeError, UnicodeError):
                pass
        if status == 401:
            raise observed(AuthRequired("model_credential_rejected"), "model_credential_rejected")
        if status == 403:
            raise observed(ModelError("model_access_denied"), "model_access_denied")
        if status == 429:
            raise observed(ModelError("model_rate_limited"), "model_rate_limited")
        if status != 200:
            code = "model_http_%d" % status
            raise observed(ModelError(code, uncertain=status >= 500), code)

    def step(self, *, model, input_items, tools, credential_ref, guard,
             timeout_seconds=60, max_response_bytes=2097152, interrupted=lambda: False,
             max_output_tokens=None):
        if (type(model) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", model)
                or type(input_items) is not list or type(tools) is not list
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .05 <= timeout_seconds <= 120
                or type(max_response_bytes) is not int or not 1024 <= max_response_bytes <= 8388608
                or max_output_tokens is not None and (type(max_output_tokens) is not int
                    or not 1 <= max_output_tokens <= 100000000)):
            raise ModelError("model_request_invalid")
        if max_output_tokens is not None:
            # This direct subscription route does not support that field. Do
            # not silently omit an output safeguard required by the caller.
            raise ModelError("subscription_output_limit_unsupported")
        try:
            items = json_copy(input_items, MODEL_REQUEST_MAX_BYTES)
            catalog = json_copy(tools, MODEL_REQUEST_MAX_BYTES)
            for item in items:
                if type(item) is not dict or item.get("role") == "system":
                    raise ValueError()
            for tool in catalog:
                if (type(tool) is not dict or tool.get("type") != "function"
                        or set(tool) - {"type", "name", "description", "parameters", "strict"}
                        or type(tool.get("name")) is not str
                        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool["name"])):
                    raise ValueError()
            payload = {"model": model, "input": items, "store": False, "stream": True,
                       "include": ["reasoning.encrypted_content"]}
            if self.reasoning_effort is not None:
                payload["reasoning"] = {"effort": self.reasoning_effort}
            if catalog:
                payload["tools"] = [{"type": "namespace", "name": "reef",
                    "description": "Tools authorized and executed by this Reef member.", "tools": catalog}]
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(body) > MODEL_REQUEST_MAX_BYTES:
                raise ValueError()
        except (ValueError, TypeError, RecursionError):
            raise ModelError("model_request_invalid") from None
        if interrupted():
            raise ModelError("model_interrupted")
        guard = _payload_guard(guard, model=model, endpoint=self.endpoint,
                               input_items=payload["input"], tools=payload.get("tools", []),
                               request_bytes=len(body), max_output_tokens=payload.get("max_output_tokens"))
        try:
            if guard("model_request", {"model": model}) is not True:
                raise ModelError("model_permission_revoked")
        except ModelError:
            raise
        except Exception:
            raise ModelError("model_permission_revoked") from None
        headers = self._headers(credential_ref)
        try:
            response_info = {}
            status, stream = self.transport(urlsplit(self.endpoint), body,
                headers, {"timeout_seconds": timeout_seconds, "max_response_bytes": max_response_bytes},
                guard, {"model": model}, interrupted=interrupted, read_error_body=True,
                response_info=response_info, stop_body=_StreamTerminal())
            if interrupted():
                raise ModelError("model_interrupted", uncertain=True)
            secret = headers["Authorization"][7:]
            self._status(status, stream, response_info, secret=secret)
            return self._completed(stream, response_info=response_info, secret=secret)
        except (AuthRequired, RefreshUnknown, ModelError):
            raise
        except _Denied:
            raise ModelError("model_permission_revoked") from None
        except Exception:
            reason = "model_interrupted" if interrupted() else "model_stream_unconfirmed"
            raise ModelError(reason, uncertain=True) from None

    @staticmethod
    def _completed(stream, *, response_info=None, secret=None):
        try:
            text = stream.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            completed = None
            for block in text.split("\n\n"):
                data = "\n".join(line[5:].lstrip(" ") for line in block.split("\n") if line.startswith("data:"))
                if not data or data == "[DONE]":
                    continue
                event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
                if type(event) is not dict:
                    raise ValueError()
                kind = event.get("type")
                if kind in {"response.failed", "response.incomplete", "error"}:
                    response = event.get("response")
                    error = response.get("error") if type(response) is dict else event.get("error")
                    # Responses error events can put the code on the event.
                    if kind == "error" and error is None:
                        error = event
                    code = error.get("code") if type(error) is dict else None
                    code = code if type(code) is str and code in _ADMISSION_ERRORS else "model_response_failed"
                    raise _observed_failure(ModelError(code), code, phase="stream_terminal", status=200,
                                            response_info=response_info, secret=secret)
                if kind == "response.completed":
                    if completed is not None:
                        raise ValueError()
                    completed = event.get("response")
                    if (type(completed) is not dict or completed.get("status") != "completed"
                            or type(completed.get("output")) is not list):
                        raise ValueError()
            if completed is None:
                raise ModelError("model_stream_unconfirmed", uncertain=True)
            identifier = completed.get("id")
            if type(identifier) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
                raise ValueError()
            for item in completed["output"]:
                if type(item) is not dict or item.get("status") in {"in_progress", "incomplete"}:
                    raise ValueError()
            usage = completed.get("usage") or {}
            if type(usage) is not dict:
                raise ValueError()
            usage = {key: usage[key] for key in ("input_tokens", "output_tokens") if key in usage}
            if any(type(value) is not int or value < 0 for value in usage.values()):
                raise ValueError()
            return {"response_id": identifier, "output": completed["output"], "usage": usage}
        except ModelError:
            raise
        except (ValueError, UnicodeError, TypeError, RecursionError):
            raise ModelError("model_stream_invalid", uncertain=True) from None
