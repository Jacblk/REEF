"""Stateless DeepSeek inference; Reef retains the agent loop and tool execution.

The native Responses route uses flat function definitions and plain reasoning
content in the full input history. Requests explicitly select the trusted
owner's reasoning effort, defaulting to max for the new DeepSeek member.
The default server output budget is 8192 tokens, including reasoning tokens.
See https://api-docs.deepseek.com/guides/responses_api/ and
https://api-docs.deepseek.com/api/create-response/ for the wire contract.
"""

import json
import math
import re
from urllib.parse import urlsplit

from reef.brains._impl.auth import AuthRequired
from reef.brains._impl.model import _Denied, _exchange
from reef.brains._impl.responses_model import OpenAIResponsesModel, _StreamTerminal
from reef.brains.contracts import ModelStepError
from reef.capabilities.contracts import json_copy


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

    def __init__(self, broker, *, credential_ref="reef-core-deepseek-api-key",
                 reasoning_effort="max", max_output_tokens=8192, transport=_exchange):
        if (type(credential_ref) is not str or not credential_ref or len(credential_ref) > 200
                or not credential_ref.isprintable() or not callable(transport)):
            raise ValueError("A trusted DeepSeek credential reference and transport are required")
        if type(reasoning_effort) is not str or reasoning_effort not in {"none", "low", "high", "max"}:
            raise ValueError("Invalid DeepSeek reasoning effort")
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 32768:
            raise ValueError("Invalid DeepSeek output token budget")
        self.broker, self.credential_ref, self.transport = broker, credential_ref, transport
        self.reasoning_effort = reasoning_effort
        self.max_output_tokens = max_output_tokens

    def step(self, *, model, input_items, tools, credential_ref=None, guard,
             timeout_seconds=60, max_response_bytes=2097152, interrupted=lambda: False):
        # The shared harness argument cannot redirect the owner's API credential.
        del credential_ref
        if (model != "deepseek-flash" or type(input_items) is not list or type(tools) is not list
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .05 <= timeout_seconds <= 120
                or type(max_response_bytes) is not int or not 1024 <= max_response_bytes <= 8388608
                or not callable(guard) or not callable(interrupted)):
            raise ModelStepError("model_request_invalid")
        try:
            items, catalog = json_copy(input_items, 1048576), json_copy(tools, 262144)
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
                       "max_output_tokens": self.max_output_tokens}
            if catalog:
                payload["tools"] = catalog
            body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(body) > 1048576:
                raise ValueError()
        except (ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid") from None
        if interrupted():
            raise ModelStepError("model_interrupted")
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
            status, data = self.transport(urlsplit("https://api.deepseek.com/responses"), body, headers,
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
            result = OpenAIResponsesModel._completed(data)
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
