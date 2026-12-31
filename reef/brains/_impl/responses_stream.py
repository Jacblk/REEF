"""Shared Responses SSE parsing for adapters that speak that event stream.

This module reads events only. It does not build request bodies, attach OAuth
headers, name namespace tools, or map ChatGPT subscription error codes.
"""

import json
import re

from reef.brains.contracts import (ModelRequestBlocked, ModelStepError, copy_model_result, provider_diagnostic,
                                  stream_diagnostic, usage_counters)
from reef.brains._impl import inference
from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains._impl.model import (_Denied, _check_authority, _check_cancellation, _check_direct_status,
                                    _exchange, _http_error, _invalid_number, _json_object, _refusal_error,
                                    _refusal_reason)


class EventTooLarge(ValueError):
    pass


class StreamTerminalFailure(Exception):
    """A terminal Responses event. ``code`` is the provider string, or None."""

    def __init__(self, code, *, reason=None):
        self.code = code
        self.reason = reason
        super().__init__(code if type(code) is str else "response_terminal")

    @classmethod
    def refusal(cls, error, *, field="code"):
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


def _omit_secret_id(info, secret):
    if secret and isinstance(info, dict):
        value = info.get("request_id")
        if isinstance(value, str) and secret in value:
            del info["request_id"]


def direct_request(transport, endpoint, body, headers, settings, guard, model, interrupted, decoder, secret,
                   *, output_tokens=None, max_event_bytes=None, max_result_bytes=None):
    """Share the handoff boundary and safe failure evidence across direct protocols."""
    info = {}
    status = data = None
    attempt = settings.get("attempt")
    settings["max_response_bytes"], limits = inference.response_limits(
        attempt, settings["max_response_bytes"], max_event_bytes, max_result_bytes, output_tokens)
    decoder.max_event_bytes = limits.max_event_bytes
    if (attempt is not None and attempt.handoff is not None and transport is not _exchange
            and getattr(transport, "supports_controlled_handoff", False) is not True):
        raise ModelStepError("model_handoff_unsupported", delivery="not_sent")
    try:
        status, data = transport(endpoint, body, headers, settings, guard, {"model": model},
                                 interrupted=interrupted, read_error_body=bool(secret),
                                 response_info=info, stop_body=decoder)
        _check_cancellation(interrupted, "response_received")
        if transport is not _exchange:
            _check_authority(guard, model, "response_received")
        if len(data) > settings["max_response_bytes"]:
            raise _stream_error("model_response_too_large", status, info, data)
        result = direct_result(decoder.parse, data, secret, status, info)
        # The harness checks the pinned result budget for managed attempts.
        return copy_model_result(result, limits.result_limit) if attempt is None else result
    except (AuthRequired, RefreshUnknown, ModelStepError) as error:
        if status is not None or info.get("status") is not None or info.get("request_id"):
            inference.check_delivery(error, "response_received")
        # A client-process preflight claim cannot prove what an HTTP transport
        # did with the body. The native exchange supplies its own Transient.
        # A refusal at the dispatch gate still precedes the actual write.
        if isinstance(error, inference.Transient) and error.exchange is not info:
            inference.check_delivery(error, "possibly_sent")
        if isinstance(error, ModelRequestBlocked) and not (
                type(error) is ModelRequestBlocked and error.reason == "dispatch_admission_denied"):
            inference.check_delivery(error, "possibly_sent")
        for field in ("stream_observation", "provider_observation"):
            _omit_secret_id(getattr(error, field, None), secret)
        if secret and secret in (getattr(error, "request_id", None) or ""):
            del error.request_id
        if (isinstance(error, ModelStepError) and error.reason == "model_permission_revoked"
                and error.delivery == "response_received"):
            # A revoked source cannot release content. A complete, validated
            # stream can still settle this dispatch and its observed usage.
            if status is None:
                status, data = info.get("status"), decoder.bound_body
            if status == 200 and type(data) is bytes and len(data) <= settings["max_response_bytes"]:
                try:
                    result = direct_result(decoder.parse, data, secret, status, info)
                except (AuthRequired, ModelStepError):
                    pass
                else:
                    error.verified_usage = result.get("usage", {})
        raise
    except _Denied:
        raise ModelStepError("model_permission_revoked", delivery="local") from None
    except Exception as error:
        _omit_secret_id(info, secret)
        received = info.get("status") is not None
        delivery = "response_received" if received else "possibly_sent"
        _check_cancellation(interrupted, delivery)
        failure = ModelStepError("model_stream_unconfirmed", uncertain=True, delivery=delivery)
        diagnostic = stream_diagnostic({
            **info, "code": failure.reason, "phase": "response_body" if received else "send",
            "delivery": delivery, "http_status": info.get("status"), "error_type": type(error).__name__,
            "errno": getattr(error, "errno", None), "usage_unknown": True, "tool_side_effects": False})
        if diagnostic is not None:
            failure.stream_observation = diagnostic
        raise failure from None


def direct_result(parse, data, secret, status, response_info):
    """Only authenticated endpoints can supply billing or authentication evidence."""
    _omit_secret_id(response_info, secret)
    try:
        _check_direct_status(status, data if secret else None)
        return _direct_stream(parse, data, secret, status, response_info)
    except (AuthRequired, ModelStepError) as error:
        if secret:
            if (status == 200 and isinstance(error, ModelStepError)
                    and error.reason in {"model_response_failed", "model_response_empty"}):
                error.stream_observation = stream_diagnostic({
                    **response_info, "code": error.reason, "phase": "parse",
                    "http_status": status, "delivery": "response_received",
                    "usage_unknown": True, "tool_side_effects": False})
            elif (isinstance(error, ModelStepError) and error.uncertain and type(status) is int
                    and 500 <= status < 600 and error.reason == f"model_http_{status}"):
                # A gateway status cannot establish an account refusal. Preserve
                # any contradictory signal for the owner deciding what to stop.
                detail = _http_error(data)
                echoed = secret.encode("ascii") in data or _contains_secret(detail, secret)
                error.stream_observation = stream_diagnostic({
                    **response_info, "phase": "response_headers", "prior_refusal": _refusal_reason(detail, conflict="conflict"),
                    "code": "model_response_credential_rejected" if echoed else "model_http_error",
                    "http_status": status, "delivery": "response_received", "terminal": "missing",
                    "counter_state": "unverified", "usage_unknown": True, "tool_side_effects": False})
            diagnostic = provider_diagnostic({
                "code": str(error), "phase": "response" if status == 200 else "http_admission",
                "http_status": status, "request_id": response_info.get("request_id")})
            if diagnostic is not None:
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
    except StreamUnconfirmed as error:
        reason = "model_response_credential_rejected" if echoed else "model_stream_unconfirmed"
        failure = _stream_error(reason, status, response_info, data)
        if secret and not echoed and getattr(error, "prior_refusal", None):
            failure.stream_observation["prior_refusal"] = error.prior_refusal
        raise failure from None
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        if echoed:
            raise ModelStepError("model_response_credential_rejected", uncertain=True,
                                 delivery="response_received") from None
        if isinstance(error, EventTooLarge):
            raise _stream_error("model_event_too_large", status, response_info, data) from None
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


class EventStream:
    """One incremental SSE decoder for live reads and buffered transports.

    A CR ends a line immediately. A following LF belongs to the same line
    even when delivered by another read. Process the entire supplied chunk
    before reporting a terminal event, including a started optional suffix.
    """

    _newline = re.compile(br"\r\n?|\n")
    terminals = frozenset()
    allow_done = True

    def __init__(self):
        self._prefix = b""
        self._line = bytearray()
        self._event_name = ""
        self.max_event_bytes = None
        self._data = bytearray()
        self._cr = False
        self._terminal = False
        self._failure = None
        self._conflict = False
        self.bound_body = None
        self.done = False

    def __call__(self, chunk):
        if self._prefix is not None:
            self._prefix, chunk = inference.sse_start(self._prefix, chunk)
        start = 1 if self._cr and chunk.startswith(b"\n") else 0
        self._cr = chunk.endswith(b"\r")
        for separator in self._newline.finditer(chunk, start):
            end = separator.start()
            self._line.extend(chunk[start:end])
            self._accept_line()
            self._line.clear()
            start = separator.end()
        self._line.extend(chunk[start:])
        if self.max_event_bytes and self._line.startswith(b"data:"):
            self._check_size(len(self._line) - self._data_start())
        return self._terminal and not self._line and not self._data

    def _data_start(self):
        # SSE removes at most one space after the colon. Other whitespace
        # is part of the payload, including in a still-incomplete line.
        return len(b"data: ") if self._line.startswith(b"data: ") else len(b"data:")

    def _check_size(self, added):
        if self.max_event_bytes and len(self._data) + added > self.max_event_bytes:
            raise EventTooLarge("Event limit exceeded")

    def _fail(self, error):
        if self._failure is None:
            self._failure = error.with_traceback(None)
        else:
            self._conflict = True

    def _inspect_event(self, event, name):
        """Inspect bounded safety signals even when an earlier frame forbids output."""

    def _accept_line(self):
        if self._line:
            try:
                line = self._line.decode("utf-8")
                if line.startswith("event:") or line == "event":
                    self._event_name = line[6:].removeprefix(" ")
            except UnicodeError:
                self._fail(ValueError("Invalid UTF-8 event"))
            if self._line == b"data" or self._line.startswith(b"data:"):
                start = len(b"data") if self._line == b"data" else self._data_start()
                self._check_size(len(self._line) - start)
                self._data.extend(self._line[start:])
                self._data.append(10)
            return
        name, self._event_name = self._event_name, ""
        if not self._data:
            return
        data, self._data = self._data, bytearray()
        data.pop()
        if not data:
            return
        # Preserve compatibility with space-padded markers after accounting
        # for their full event size.
        done = re.fullmatch(br" *\[DONE\]", data) is not None
        discarded = self.done or self._terminal and not done
        if discarded:
            self._fail(StreamUnconfirmed())
        if done:
            if discarded:
                return
            self.done = self._terminal = True
            if not self.allow_done:
                self._fail(StreamUnconfirmed())
            return
        try:
            event = json.loads(data.decode("utf-8"), object_pairs_hook=_json_object, parse_constant=_invalid_number)
            if type(event) is not dict:
                raise ValueError("Invalid stream event")
            self._inspect_event(event, name)
            if discarded:
                return
            self._terminal = event.get("type") in self.terminals
            if self._failure is None:
                self.receive(event)
        except StreamTerminalFailure as error:
            self._terminal = True
            self._fail(error)
        except (ValueError, KeyError, TypeError, RecursionError, StreamUnconfirmed) as error:
            if not discarded:
                self._fail(error)

    def bind_body(self, body):
        """Only the exchange that fed these exact bytes may reuse the parsed state."""
        self.bound_body = body

    def _buffered_stream(self):
        return type(self)()

    def parse(self, body):
        if self.bound_body is not body:
            # A substituted transport can return buffered bytes directly.
            stream = self._buffered_stream()
            stream.max_event_bytes = self.max_event_bytes
            stream(body)
        else:
            stream = self
        return self._finish_stream(stream)

    def _unfinished(self):
        return bool(self._prefix or self._data or self._line.startswith(b"data:")
                    or self._line and b"data:".startswith(self._line))

    def _finish_stream(self, stream):
        """Use the decoder that consumed the exact body, even with a buffered transport."""
        unfinished = stream._unfinished()
        if stream._conflict or unfinished:
            # A contradictory tail invalidates settlement. Only the bounded
            # category of the first refusal is useful for diagnosis.
            error = StreamUnconfirmed()
            error.terminal = "partial" if unfinished else "conflict"
            if isinstance(stream._failure, StreamTerminalFailure):
                error.prior_refusal = stream._failure.reason
            raise error
        if stream._line:
            stream._line.decode("utf-8")
        if stream._failure is not None:
            raise stream._failure
        return stream.result()


class _StreamTerminal(EventStream):
    terminals = frozenset({"response.completed", "response.failed", "response.incomplete", "error"})

    def __init__(self):
        super().__init__()
        self.completed = self.incomplete = None

    def receive(self, event):
        kind = event.get("type")
        response = event.get("response")
        has_error = (event.get("error") is not None
                     or type(response) is dict and response.get("error") is not None)
        if kind == "response.incomplete":
            details = response.get("incomplete_details") if type(response) is dict else None
            if (has_error or type(details) is not dict or response.get("status") != "incomplete"
                    or details.get("reason") not in {"max_output_tokens", "max_tokens"}
                    or type(response.get("output")) is not list):
                raise StreamTerminalFailure.refusal(None)
            self.completed, self.incomplete = response, details["reason"]
        if kind in {"response.failed", "error"}:
            if self.completed is not None or (type(response) is dict and response.get("status") not in (None, "failed")):
                raise StreamUnconfirmed()
            error = response.get("error") if type(response) is dict else event.get("error")
            if kind == "error" and error is None:
                error = event
            raise StreamTerminalFailure.refusal(error)
        if kind == "response.completed":
            if (has_error or type(response) is not dict or response.get("status") != "completed"
                    or response.get("incomplete_details") is not None
                    or type(response.get("output")) is not list):
                raise ValueError("invalid completed response")
            self.completed = response

    def result(self):
        if self.completed is None:
            raise StreamUnconfirmed()
        identifier = self.completed.get("id")
        if type(identifier) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
            raise ValueError("invalid response id")
        for item in self.completed["output"]:
            if type(item) is not dict:
                raise ValueError("invalid response output")
            if self.incomplete is None:
                if item.get("status", "completed") != "completed":
                    raise ValueError("incomplete response output")
                if item.get("type") == "function_call":
                    tool_arguments(item.get("arguments"))
        usage = self.completed.get("usage")
        if type(usage) is dict:
            usage = {key: usage[key] for key in ("input_tokens", "output_tokens") if key in usage}
        usage = usage_counters(usage)
        if usage is None:
            raise ValueError("invalid response usage")
        if self.incomplete:
            return incomplete_result(identifier, self.completed["output"], usage, self.incomplete)
        return {"response_id": identifier, "output": self.completed["output"], "usage": usage}


def parse_responses_sse(stream):
    """Validate all buffered frames with the live Responses parser."""
    return _StreamTerminal().parse(stream)
