"""Offline memory tests use a synthetic route with an enforceable output cap.

This is not an OpenAI adapter. Its separate endpoint and deterministic output
allow disclosure and generation tests to exercise the hard input/output budget
contract independently of ChatGPT's unsupported max_output_tokens field.
"""

import json
from urllib.parse import urlsplit

from reef.brains import ModelStepError
from tests.core._subscription_access import SyntheticSubscriptionAccess


class SyntheticMemoryAccess(SyntheticSubscriptionAccess):
    endpoint = "https://memory-fixture.invalid/responses"


class SyntheticBudgetedMemoryModel:
    def __init__(self, broker, exchange):
        self.broker, self.exchange = broker, exchange

    def step(self, *, model, input_items, tools, credential_ref, guard,
             timeout_seconds, max_response_bytes, interrupted,
             max_output_tokens=None):
        payload = {"model": model, "input": input_items, "store": False, "stream": True}
        if tools:
            payload["tools"] = [{"type": "namespace", "name": "reef",
                "description": "Synthetic member tools.", "tools": tools}]
        if max_output_tokens is not None:
            if type(max_output_tokens) is not int or max_output_tokens < 1:
                raise ModelStepError("fixture_output_limit_invalid")
            payload["max_output_tokens"] = max_output_tokens
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        wire = json.loads(body)
        bound = guard.for_request(model=model, endpoint=SyntheticMemoryAccess.endpoint,
            input_items=wire["input"], tools=wire.get("tools", []), request_bytes=len(body),
            max_output_tokens=wire.get("max_output_tokens"))
        if interrupted():
            raise ModelStepError("model_interrupted")
        if bound("model_request", {"model": model}) is not True:
            raise ModelStepError("model_permission_revoked")
        self.broker.acquire(credential_ref, "oauth")
        result = self.exchange(urlsplit(SyntheticMemoryAccess.endpoint), body,
                               bound, {"model": model})
        # Deterministic responses declare their usage; refuse an over-budget
        # fixture instead of pretending the hard allowance was honored.
        if max_output_tokens is not None:
            output_tokens = result.get("usage", {}).get("output_tokens")
            if type(output_tokens) is not int or not 0 <= output_tokens <= max_output_tokens:
                raise ModelStepError("fixture_output_limit_exceeded")
        if len(json.dumps(result).encode()) > max_response_bytes:
            raise ModelStepError("fixture_response_limit_exceeded")
        return result
