"""Shared Responses SSE parsing for adapters that speak that event stream.

This module reads events only. It does not build request bodies, attach OAuth
headers, name namespace tools, or map ChatGPT subscription error codes.
"""

import json
import re

from reef.brains.contracts import ModelStepError, provider_diagnostic, stream_diagnostic
from reef.brains._impl.auth import AuthRequired
from reef.brains._impl.model import (_check_direct_status, _invalid_number, _json_object,
                                     _refusal_error, _refusal_reason)


class StreamTerminalFailure(Exception):
    """A terminal Responses event. ``code`` is the provider string, or None."""

    def __init__(self, code, *, reason=None):
        self.code = code
        self.reason = reason
        super().__init__(code if type(code) is str else "response_terminal")

    @classmethod
    def from_frame(cls, error, frames, index, *, field="code"):
        """Only a fully delimited final error can confirm a provider refusal."""
        if index == len(frames) - 1 or any(
                line.startswith("data:") and line[5:].strip() not in ("", "[DONE]")
                for frame in frames[index + 1:] for line in frame.split("\n")):
            raise StreamUnconfirmed()
        code = error.get(field) if type(error) is dict else None
        return cls(code if type(code) is str else None, reason=_refusal_reason(error))


class StreamUnconfirmed(Exception):
    """The stream ended without one completed response."""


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


def direct_result(parse, data, secret, status, response_info):
    """Only authenticated endpoints can supply billing or authentication evidence."""
    try:
        _check_direct_status(status, data if secret else None)
        return _direct_stream(parse, data, secret, status, response_info)
    except (AuthRequired, ModelStepError) as error:
        if secret:
            diagnostic = provider_diagnostic({
                "code": str(error), "phase": "response" if status == 200 else "http_admission",
                "http_status": status, "request_id": response_info.get("request_id")})
            if diagnostic is not None:
                if secret in diagnostic.get("request_id", ""):
                    del diagnostic["request_id"]
                if "request_id" in diagnostic:
                    error.request_id = diagnostic["request_id"]
                error.provider_observation = diagnostic
        raise


def _direct_stream(parse, data, secret, status=None, response_info=None):
    echoed = bool(secret and secret.encode("ascii") in data)
    try:
        result = parse(data)
    except StreamTerminalFailure as failure:
        raise _refusal_error(failure.reason if secret else None) from None
    except StreamUnconfirmed:
        reason = "model_response_credential_rejected" if echoed else "model_stream_unconfirmed"
        raise _stream_error(reason, status, response_info, data) from None
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        raise _stream_error("model_stream_invalid", status, response_info, data, error) from None
    if echoed or secret and _contains_secret(result, secret):
        raise ModelStepError("model_response_credential_rejected", uncertain=True, delivery="response_received")
    if not result["output"] and result.get("status") != "incomplete":
        raise ModelStepError("model_response_empty", delivery="response_received")
    return result


def _stream_error(reason, status, response_info, data, error=None):
    failure = ModelStepError(reason, uncertain=True, delivery="response_received")
    info = response_info if type(response_info) is dict else {}
    diagnostic = stream_diagnostic({
        "code": reason if reason != "model_response_credential_rejected" else "model_stream_unconfirmed",
        "phase": "parse", "delivery": "response_received", "http_status": status,
        "request_id": info.get("request_id"),
        "received_bytes": info.get("received_bytes", len(data) if type(data) is bytes else None),
        "elapsed_ms": info.get("elapsed_ms"), "first_byte_ms": info.get("first_byte_ms"),
        "last_progress_ms": info.get("last_progress_ms"), "event_count": info.get("event_count"),
        "timeout_ms": info.get("timeout_ms"),
        "error_type": None if error is None else type(error).__name__,
        "usage_unknown": True, "tool_side_effects": False})
    if diagnostic is not None and reason != "model_response_credential_rejected":
        failure.stream_observation = diagnostic
    return failure


def incomplete_result(response_id, output, usage, reason):
    """Keep only partial assistant text. No pending action can leave this path."""
    texts = []
    for item in output:
        if item.get("type") != "message" or item.get("role") != "assistant":
            continue
        for part in item["content"]:
            if type(part) is not dict:
                raise ValueError("Invalid partial message")
            if part.get("type") == "output_text" and type(part.get("text")) is str:
                texts.append(part["text"])
    message = {"type": "message", "role": "assistant",
               "content": [{"type": "output_text", "text": "".join(texts)}]}
    return {"response_id": response_id, "output": [message] if texts else [], "usage": usage,
            "status": "incomplete", "stop_reason": reason}


def tool_arguments(raw):
    if type(raw) is not str:
        raise ValueError("Missing tool arguments")
    parsed = json.loads(raw, object_pairs_hook=_json_object, parse_constant=_invalid_number)
    if type(parsed) is not dict:
        raise ValueError("Tool arguments must be a JSON object")
    return parsed


def parse_responses_sse(stream):
    """Return a completed response or explicitly truncated text, or raise a stream failure.

    ``StreamTerminalFailure.code`` is the raw provider code when the event has
    a string code. Callers decide which codes they recognize. A malformed
    event raises ``ValueError``, including a stream that is not valid UTF-8.
    """
    try:
        text = stream.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeError as exc:
        raise ValueError("invalid responses stream") from exc
    completed = None
    incomplete = None
    done = False
    frames = text.split("\n\n")
    for index, block in enumerate(frames):
        data = "\n".join(line[5:].lstrip(" ") for line in block.split("\n") if line.startswith("data:"))
        if not data:
            continue
        if done or index == len(frames) - 1:
            raise StreamUnconfirmed()
        if data == "[DONE]":
            done = True
            continue
        if completed is not None:
            raise StreamUnconfirmed()
        event = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
        if type(event) is not dict:
            raise ValueError("invalid responses event")
        kind = event.get("type")
        if kind == "response.incomplete":
            response = event.get("response")
            details = response.get("incomplete_details") if type(response) is dict else None
            if (type(details) is not dict or response.get("status") != "incomplete"
                    or details.get("reason") not in {"max_output_tokens", "max_tokens"}
                    or type(response.get("output")) is not list):
                raise StreamTerminalFailure.from_frame(None, frames, index)
            completed, incomplete = response, details["reason"]
        if kind in {"response.failed", "error"}:
            response = event.get("response")
            if completed is not None or (type(response) is dict and response.get("status") not in (None, "failed")):
                raise StreamUnconfirmed()
            error = response.get("error") if type(response) is dict else event.get("error")
            if kind == "error" and error is None:
                error = event
            raise StreamTerminalFailure.from_frame(error, frames, index)
        if kind == "response.completed":
            completed = event.get("response")
            if (type(completed) is not dict or completed.get("status") != "completed"
                    or type(completed.get("output")) is not list):
                raise ValueError("invalid completed response")
    if completed is None:
        raise StreamUnconfirmed()
    identifier = completed.get("id")
    if type(identifier) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
        raise ValueError("invalid response id")
    for item in completed["output"]:
        if type(item) is not dict:
            raise ValueError("invalid response output")
        if incomplete is None:
            if item.get("status", "completed") != "completed":
                raise ValueError("incomplete response output")
            if item.get("type") == "function_call":
                tool_arguments(item.get("arguments"))
    usage = completed.get("usage") or {}
    if type(usage) is not dict:
        raise ValueError("invalid response usage")
    usage = {key: usage[key] for key in ("input_tokens", "output_tokens") if key in usage}
    if any(type(value) is not int or value < 0 for value in usage.values()):
        raise ValueError("invalid response usage")
    if incomplete:
        return incomplete_result(identifier, completed["output"], usage, incomplete)
    return {"response_id": identifier, "output": completed["output"], "usage": usage}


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
