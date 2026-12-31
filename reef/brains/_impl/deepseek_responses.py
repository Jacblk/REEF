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
import re
from urllib.parse import urlsplit

from reef.brains._impl import inference
from reef.brains._impl.auth import AuthRequired
from reef.brains._impl.deepseek_stream import observe_response
from reef.brains._impl.model_catalog import catalog
from reef.brains._impl.model import (
    _check_cancellation, _check_direct_status, _exchange, _json_object, _invalid_number, _direct_guard)
from reef.brains._impl.responses_model import _context_metadata
from reef.brains._impl.responses_stream import _contains_secret, direct_request
from reef.brains.contracts import ModelStepError, valid_model_name
from reef.capabilities.contracts import json_copy


def _require_model_name(model):
    """Reject a malformed id before any credential or provider request."""
    if not valid_model_name(model):
        raise ModelStepError("model_request_invalid", delivery="local")


class DeepSeekResponsesModel(inference.BuiltinAdapter):
    """One bounded API-key step, with a credential chosen by the trusted owner.

    Only completed output can propose tools. An optional trusted observer gets
    one bounded record per parsed response, including unusable streams, with
    no response content, free-form error text or raw response identifiers.
    """

    endpoint = "https://api.deepseek.com/responses"

    default_output_tokens = 8192
    catalog_suffix = "/responses"
    supports_response_limits = True
    supports_controlled_handoff = True

    def __init__(self, broker, *, credential_ref="reef-core-deepseek-api-key",
                 reasoning_effort="max", max_output_tokens=default_output_tokens, transport=_exchange,
                 response_observer=None):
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
        if response_observer is not None and not callable(response_observer):
            raise ValueError("A callable response observer is required")
        self.response_observer = response_observer

    def context_limits(self, model, *, credential_ref=None):
        """Read the provider catalog with the owner's fixed API credential."""
        del credential_ref
        _require_model_name(model)
        lease = self.broker.acquire(self.credential_ref, "api_credentials")
        headers = {"Authorization": "Bearer " + lease.access_token, "Accept": "application/json"}
        try:
            status, data = self.transport(urlsplit("https://api.deepseek.com/models"), None, headers,
                {"timeout_seconds": 30, "max_response_bytes": 1048576}, lambda *args: True, {}, method="GET")
            _check_direct_status(status, data)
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

    def catalog(self):
        return catalog(self)

    def step(self, *, model, input_items, tools, credential_ref=None, guard,
             timeout_seconds=60, max_response_bytes=None, interrupted=lambda: False,
             max_output_tokens=None, attempt=None, max_event_bytes=None, max_result_bytes=None):
        # The shared harness argument cannot redirect the owner's API credential.
        del credential_ref
        _require_model_name(model)
        if (type(input_items) is not list or type(tools) is not list
                or not inference.valid(timeout_seconds, max_response_bytes, attempt, max_event_bytes, max_result_bytes)
                or not callable(guard) or not callable(interrupted)
                or max_output_tokens is not None and (type(max_output_tokens) is not int
                    or not 1 <= max_output_tokens <= 393216)):
            raise ModelStepError("model_request_invalid", delivery="local")
        try:
            items = json_copy(input_items, inference.request_limit(attempt))
            catalog = json_copy(tools, inference.request_limit(attempt))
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
        except (ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid", delivery="local") from None
        _check_cancellation(interrupted)
        guard = _direct_guard(guard, model=model, endpoint=self.endpoint,
                               input_items=payload["input"], tools=payload.get("tools", []),
                               max_bytes=inference.request_limit(attempt), request_bytes=len(body), max_output_tokens=payload["max_output_tokens"])
        lease = self.broker.acquire(self.credential_ref, "api_credentials")
        headers = {"Authorization": "Bearer " + lease.access_token,
                   "Content-Type": "application/json", "Accept": "text/event-stream"}
        with observe_response(payload["max_output_tokens"], lease.access_token, self.response_observer) as decoder:
            return direct_request(self.transport, urlsplit(self.endpoint), body, headers,
                                  inference.settings(timeout_seconds, max_response_bytes, attempt),
                                  guard, model, interrupted, decoder, lease.access_token,
                                  output_tokens=payload["max_output_tokens"], max_event_bytes=max_event_bytes,
                                  max_result_bytes=max_result_bytes)
