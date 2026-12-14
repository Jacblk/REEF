"""One OAuth Responses step; Reef, not the provider adapter, owns the loop.

The ChatGPT-plan route requires SSE, stateless full input, and namespaced tools.
This adapter buffers a bounded stream and releases output only after an explicit
successful completion event. It never retries or performs implicit OAuth refresh.
"""

import json
import re
from urllib.parse import urlsplit

from reef.brains._impl import inference
from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains._impl.model import (
    _Denied, _check_direct_status, _exchange, _http_error, _invalid_number, _json_object, _payload_guard,
    _refusal_error, _refusal_reason)
from reef.brains._impl.responses_stream import (
    StreamTerminalFailure, StreamUnconfirmed, _StreamTerminal, parse_responses_sse)
from reef.brains.contracts import ModelStepError as ModelError, valid_model_name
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
    if code in {"subscription_sharing_usage_limit_exceeded", "model_quota_exhausted"}:
        availability = "limited"
    elif code == "model_rate_limited":
        availability = "rate_limited"
    elif code in {"subscription_sharing_invalid_user", "model_credential_rejected",
                  "chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context"}:
        availability = "authorization_required"
    elif code in {"subscription_sharing_user_not_eligible", "subscription_sharing_route_not_supported",
                  "subscription_sharing_unsupported_capability", "model_access_denied", "subscription_expired"}:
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


class OpenAIResponsesModel:
    """One step with optional reasoning policy selected by the trusted owner.

    Supports both the OpenAI OAuth subscription route (``auth_method="oauth"``)
    and standard OpenAI API-key authentication (``auth_method="api_credentials"``).
    None preserves the provider default. Explicit values must be supported by
    both the Responses API and the selected model. Accepted values pass through
    exactly, without fallback or normalization.
    """

    endpoint = "https://api.openai.com/v1/responses"
    default_credential_ref = "reef-core-openai-api-key"

    supports_request_policy = True

    def __init__(self, broker, *, reasoning_effort=None, transport=_exchange,
                 auth_method="oauth", endpoint=None, credential_ref=None):
        if reasoning_effort is not None and (type(reasoning_effort) is not str or reasoning_effort not in {
                "none", "minimal", "low", "medium", "high", "xhigh", "max"}):
            raise ValueError("Invalid OpenAI reasoning effort")
        if auth_method not in {"oauth", "api_credentials"}:
            raise ValueError("Invalid OpenAI authentication method")
        resolved_endpoint = self.endpoint if endpoint is None else endpoint
        parsed = urlsplit(resolved_endpoint) if type(resolved_endpoint) is str else None
        if parsed is None or parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("A valid HTTPS Responses endpoint is required")
        if credential_ref is not None and (type(credential_ref) is not str or not credential_ref
                or len(credential_ref) > 200 or not credential_ref.isprintable()):
            raise ValueError("Invalid credential reference")
        self.broker, self.transport = broker, transport
        self.reasoning_effort = reasoning_effort
        self.auth_method = auth_method
        self.endpoint = resolved_endpoint
        self.credential_ref = credential_ref

    def _headers(self, reference):
        target = self.credential_ref if reference is None and self.credential_ref is not None else reference
        lease = self.broker.acquire(target, self.auth_method)
        return {"Authorization": "Bearer " + lease.access_token,
                "Content-Type": "application/json", "Accept": "text/event-stream"}

    def _models_endpoint(self):
        endpoint = urlsplit(self.endpoint)
        if not endpoint.path.endswith("/responses") or endpoint.query or endpoint.fragment:
            raise ModelError("model_context_metadata_unavailable")
        return endpoint._replace(path=endpoint.path.removesuffix("/responses") + "/models")

    def catalog(self, credential_ref=None):
        """Return current account choices; this does not establish inference access."""
        endpoint = self._models_endpoint()
        headers = self._headers(credential_ref)
        headers["Accept"] = "application/json"
        try:
            status, data = self.transport(endpoint, None,
                headers, {"timeout_seconds": 30, "max_response_bytes": 1048576}, lambda *args: True, {}, method="GET")
            self._status(status, data, secret=headers["Authorization"][7:])
            value = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
            if type(value) is not dict:
                raise ValueError()
            if _contains_secret(value, headers["Authorization"][7:]):
                raise ModelError("model_catalog_credential_rejected")
            result = []
            seen = set()
            if type(value.get("models")) is list:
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
            if type(value.get("data")) is list:
                for model in value["data"]:
                    if type(model) is not dict or type(model.get("id")) is not str or not model["id"]:
                        raise ValueError()
                    slug = model["id"]
                    if slug in seen:
                        continue
                    seen.add(slug)
                    result.append({"slug": slug, "display_name": slug})
                return result
            raise ValueError()
        except (AuthRequired, RefreshUnknown, ModelError):
            raise
        except Exception:
            raise ModelError("model_catalog_unavailable") from None

    def context_limits(self, model, *, credential_ref=None):
        """Explicit account-metadata request; never infer limits from a model name."""
        if not valid_model_name(model, allow_slash=self.auth_method == "api_credentials"):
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

        if status != 200 and data:
            error = _http_error(data)
            code = error.get("code") if error else None
            if type(code) is str and code in _ADMISSION_ERRORS:
                raise observed(ModelError(code), code)
            if 400 <= status < 500 and status != 401:
                reason = _refusal_reason(error)
                if reason is not None:
                    raise observed(_refusal_error(reason), reason)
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
             max_output_tokens=None, attempt=None):
        if (not valid_model_name(model, allow_slash=self.auth_method == "api_credentials")
                or type(input_items) is not list or type(tools) is not list
                or not inference.valid(timeout_seconds, max_response_bytes, attempt)
                or max_output_tokens is not None and (type(max_output_tokens) is not int
                    or not 1 <= max_output_tokens <= 100000000)):
            raise ModelError("model_request_invalid")
        if max_output_tokens is not None and self.auth_method == "oauth":
            # The direct OAuth subscription route does not support that field.
            # Do not silently omit an output safeguard required by the caller.
            raise ModelError("subscription_output_limit_unsupported")
        try:
            items = json_copy(input_items, inference.request_limit(attempt))
            catalog = json_copy(tools, inference.request_limit(attempt))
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
            if max_output_tokens is not None:
                payload["max_output_tokens"] = max_output_tokens
            if self.reasoning_effort is not None:
                payload["reasoning"] = {"effort": self.reasoning_effort}
            if catalog:
                payload["tools"] = [{"type": "namespace", "name": "reef",
                    "description": "Tools authorized and executed by this Reef member.", "tools": catalog}]
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(body) > inference.request_limit(attempt):
                raise ValueError()
        except (ValueError, TypeError, RecursionError):
            raise ModelError("model_request_invalid") from None
        if interrupted():
            raise ModelError("model_interrupted")
        guard = _payload_guard(guard, model=model, endpoint=self.endpoint,
                               input_items=payload["input"], tools=payload.get("tools", []),
                               max_bytes=inference.request_limit(attempt), request_bytes=len(body), max_output_tokens=payload.get("max_output_tokens"))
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
                headers, inference.settings(timeout_seconds, max_response_bytes, attempt),
                guard, {"model": model}, interrupted=interrupted, read_error_body=True,
                response_info=response_info, stop_body=_StreamTerminal())
            if interrupted():
                raise ModelError("model_interrupted", uncertain=True)
            secret = headers["Authorization"][7:]
            if self.auth_method == "oauth":
                self._status(status, stream, response_info, secret=secret)
            else:
                _check_direct_status(status, stream)
            return self._completed(stream, response_info=response_info, secret=secret)
        except (AuthRequired, RefreshUnknown, ModelError):
            raise
        except _Denied:
            raise ModelError("model_permission_revoked") from None
        except Exception:
            reason = "model_interrupted" if interrupted() else "model_stream_unconfirmed"
            raise ModelError(reason, uncertain=True) from None

    def _completed(self, stream, *, response_info=None, secret=None):
        try:
            return parse_responses_sse(stream)
        except StreamTerminalFailure as failure:
            if self.auth_method != "oauth":
                raise _refusal_error(failure.reason) from None
            code = failure.code if failure.code in _ADMISSION_ERRORS else failure.reason or "model_response_failed"
            raise _observed_failure(_refusal_error(code), code, phase="stream_terminal", status=200,
                                    response_info=response_info, secret=secret) from None
        except StreamUnconfirmed:
            raise ModelError("model_stream_unconfirmed", uncertain=True)
        except (ValueError, UnicodeError, TypeError, RecursionError):
            raise ModelError("model_stream_invalid", uncertain=True) from None
