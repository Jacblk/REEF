"""One member-authorized turn over an injected, tool-free Copilot SDK bridge."""

import json
import re
import time

from reef.brains.contracts import ModelStepError, valid_model_name
from reef.capabilities.contracts import json_copy
from . import inference
from .auth import AuthRequired
from .model import _invalid_number, _json_object, _payload_guard
from .protocol_convert import chat_to_responses, responses_to_chat


_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def _request(model, input_items, tools, limit):
    source = json_copy({"items": input_items, "tools": tools}, limit)
    items = source["items"]
    if not items or any(type(item) is not dict for item in items):
        raise ValueError()
    # Only the trusted, leading instruction block has system authority.
    leading = 0
    while leading < len(items) and items[leading].get("role") in {"system", "developer"}:
        leading += 1
    prompt = "\n\n".join(item["content"] for item in responses_to_chat(items[:leading]))
    messages = responses_to_chat(items[leading:])
    if not messages:
        raise ValueError()
    definitions = []
    names = set()
    for tool in source["tools"]:
        if (type(tool) is not dict or tool.get("type") != "function"
                or set(tool) - {"type", "name", "description", "parameters", "strict"}
                or type(tool.get("name")) is not str or not _NAME.fullmatch(tool["name"])
                or tool["name"] in names or type(tool.get("parameters")) is not dict
                or type(tool.get("description", "")) is not str):
            raise ValueError()
        names.add(tool["name"])
        definitions.append({"name": tool["name"], "description": tool.get("description", ""),
                            "parameters": tool["parameters"]})
    payload = {"operation": "call", "model": model, "prompt": prompt, "items": messages, "tools": definitions}
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(data) + 1 > limit:
        raise ValueError()
    return data, ([{"role": "system", "content": prompt}] if prompt else []) + messages, definitions


def _observation(reply, model, definitions, limit):
    if type(reply) is not dict or reply.get("model") != model:
        raise ValueError()
    if reply.get("refusal"):
        raise ModelStepError("model_response_failed")
    if reply.get("status") != "completed":
        raise ValueError()
    message, usage = reply["output"], reply["usage"]
    if (type(message) is not dict or message.get("role") != "assistant"
            or type(message.get("content", "")) is not str or type(message.get("tool_calls", [])) is not list
            or type(usage) is not dict or any(type(usage.get(k)) is not int or usage[k] < 0
                                                for k in ("input_tokens", "output_tokens"))):
        raise ValueError()
    seen = set()
    names = {item["name"] for item in definitions}
    for call in message.get("tool_calls", []):
        if (type(call) is not dict or call.get("type") != "function"
                or type(call.get("id")) is not str or not call["id"] or call["id"] in seen
                or type(call.get("function")) is not dict or call["function"]["name"] not in names
                or type(call["function"]["arguments"]) is not str):
            raise ValueError()
        arguments = json.loads(call["function"]["arguments"], object_pairs_hook=_json_object,
                               parse_constant=_invalid_number)
        if type(arguments) is not dict:
            raise ValueError()
        json_copy(arguments, limit)
        seen.add(call["id"])
    output = chat_to_responses([message])
    if not output:
        raise ValueError()
    return json_copy({"output": output, "usage": {k: usage[k] for k in ("input_tokens", "output_tokens")}}, limit)


class CopilotModel:
    """The SDK owns wire serialization. Never relax a caller's output token limit."""

    endpoint = "copilot-sdk"
    supports_request_policy = True

    def __init__(self, exchange):
        self._exchange = exchange

    def step(self, *, model, input_items, tools, guard, credential_ref=None, timeout_seconds=60,
             max_response_bytes=1048576, interrupted=lambda: False, max_output_tokens=None, attempt=None):
        del credential_ref
        if (not valid_model_name(model) or not inference.valid(timeout_seconds, max_response_bytes, attempt)
                or type(input_items) is not list or type(tools) is not list
                or not callable(interrupted) or not callable(guard)):
            raise ModelStepError("model_request_invalid")
        if max_output_tokens is not None:
            raise ModelStepError("subscription_output_limit_unsupported")
        try:
            limit = inference.request_limit(attempt)
            data, messages, definitions = _request(model, input_items, tools, limit)
        except (KeyError, ValueError, TypeError, RecursionError):
            raise ModelStepError("model_request_invalid") from None
        bound = _payload_guard(guard, model=model, endpoint=self.endpoint, input_items=messages,
                               tools=definitions, request_bytes=len(data) + 1, max_bytes=limit)

        def check():
            if interrupted():
                raise ModelStepError("model_interrupted")
            try:
                if bound("model_request", {"model": model}) is True:
                    return
            except Exception:
                pass
            raise ModelStepError("model_permission_revoked")

        check()
        deadline = time.monotonic() + timeout_seconds
        if attempt and attempt.deadline is not None:
            deadline = min(deadline, attempt.deadline)
        try:
            reply = self._exchange(data, deadline, max_response_bytes, interrupted, check)
            if interrupted():
                raise ModelStepError("model_interrupted", uncertain=True)
            return _observation(reply, model, definitions, max_response_bytes)
        except (AuthRequired, ModelStepError):
            raise
        except Exception:
            raise ModelStepError("model_stream_unconfirmed", uncertain=True) from None
