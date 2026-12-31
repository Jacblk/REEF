"""DeepSeek terminal evidence from the shared Responses decoder."""

from contextlib import contextmanager
import hashlib
import re

from reef.brains._impl.model import _refusal_reason
from reef.brains._impl.responses_stream import (
    StreamTerminalFailure, StreamUnconfirmed, _StreamTerminal, _contains_secret)
from reef.brains.contracts import ModelStepError, stream_diagnostic


class _InvalidUsage(ValueError):
    """A failed counter check, identified without copying the rejected values."""


def _billing(response, output_limit):
    """Reject contradictory counters before any output can leave the adapter."""
    usage = response.get("usage")
    if usage is None:
        return {"counter_state": "missing"}
    if type(usage) is not dict:
        raise _InvalidUsage("invalid_usage_shape")
    counters = {k: usage[k] for k in ("input_tokens", "output_tokens") if k in usage}
    if any(type(n) is not int or not 0 <= n < 2**63 for n in counters.values()):
        raise _InvalidUsage("invalid_token_count")
    if counters.get("output_tokens", 0) > output_limit:
        raise _InvalidUsage("output_over_budget")
    complete = len(counters) == 2
    if "total_tokens" in usage:
        total = usage["total_tokens"]
        if (type(total) is not int or not 0 <= total < 2**63 or total < sum(counters.values())
                or complete and total != sum(counters.values())):
            raise _InvalidUsage("token_total_mismatch")
    for parent, field in (("input_tokens", "cached_tokens"), ("output_tokens", "reasoning_tokens"),
                          ("output_tokens", "safety_tokens")):
        details = usage.get(parent + "_details")
        if details is None:
            continue
        if type(details) is not dict:
            raise _InvalidUsage("invalid_usage_shape")
        if field in details:
            count = details[field]
            if type(count) is not int or not 0 <= count <= counters.get(parent, -1):
                raise _InvalidUsage("invalid_" + field)
            counters[field] = count
    return {"counter_state": "verified" if complete else "missing", **counters}


def _unexpected_server_tool(event):
    """The adapter offers only local functions. Server tools have separate charges."""
    kind, item = event.get("type"), event.get("item")
    if (type(kind) is str and kind.startswith("response.web_search_call.")
            or type(item) is dict and item.get("type") == "web_search_call"):
        return True
    response = event.get("response")
    if type(response) is not dict:
        return False
    output = response.get("output")
    if type(output) is list and any(type(i) is dict and i.get("type") == "web_search_call" for i in output):
        return True
    usage = response.get("usage")
    counts = usage.get("server_tool_use") if type(usage) is dict else None
    return counts is not None and (
        type(counts) is not dict or not counts.keys() <= {"tool_search", "tool_fetch", "tool_image_search"}
        or any(type(value) is not int or value != 0 for value in counts.values()))


class _ObservedStream(_StreamTerminal):
    """Extract counters from the native parser's own terminal, without re-reading SSE."""

    def __init__(self, output_limit, secret):
        super().__init__()
        self.output_limit = output_limit
        self.observation = self.terminal_event = None
        self._secret = secret
        self.sensitive = False
        self.server_tool = False
        self.refusal = None
        self.issue = None
        self._last_sequence = -1
        self._response_id = None

    def _buffered_stream(self):
        return type(self)(self.output_limit, self._secret)

    def _mark_conflict(self, issue):
        self._conflict = True
        self.issue = self.issue or issue

    def _inspect_event(self, event, name):
        if (name.startswith("response.") or name == "error") and event.get("type") != name:
            self._mark_conflict("event_name_mismatch")
        if self._terminal:
            self.issue = self.issue or "data_after_terminal"
        if _contains_secret(event, self._secret):
            self.sensitive = True
        if _unexpected_server_tool(event):
            self.server_tool = True
        # A damaged stream cannot establish a provider refusal. A structured
        # signal still prevents the owner treating the loss as seat-local.
        response = event.get("response")
        reason = (_refusal_reason(response.get("error"), conflict="conflict") if type(response) is dict else None)
        reason = reason or _refusal_reason(event.get("error"), conflict="conflict")
        if event.get("type") == "error":
            reason = reason or _refusal_reason(event, conflict="conflict")
        if reason:
            self.refusal = self.refusal or reason
            if event.get("type") not in self.terminals:
                self._mark_conflict("unexpected_refusal")

    def receive(self, event):
        # The terminal is authoritative only within one ordered response.
        # Keep checking refusal and disclosure signals after a conflict.
        if "sequence_number" in event:
            sequence = event["sequence_number"]
            if type(sequence) is not int or sequence <= self._last_sequence:
                self._mark_conflict("sequence_not_increasing")
            else:
                self._last_sequence = sequence
        response = event.get("response")
        if type(response) is dict and type(response.get("id")) is str:
            if self._response_id is not None and self._response_id != response["id"]:
                self._mark_conflict("response_id_mismatch")
            self._response_id = response["id"]
        if event.get("type") in self.terminals:
            self.terminal_event = event
        super().receive(event)

    def _hint(self):
        """These fields go through stream_diagnostic before leaving the decoder."""
        event = self.terminal_event or {}
        response = event.get("response")
        details = response.get("incomplete_details") if type(response) is dict else None
        reason = details.get("reason") if type(details) is dict and event.get("type") == "response.incomplete" else None
        return {"terminal_seen": event.get("type"), "reason_seen": reason, "stream_issue": self.issue}

    def check_server_tools(self, info):
        if self.server_tool:
            failure = ModelStepError("model_unexpected_server_tool", uncertain=True, delivery="response_received")
            failure.stream_observation = stream_diagnostic({
                **info, **self._hint(), "code": failure.reason,
                "phase": "response_body" if info.get("phase") == "response_body" else "parse",
                "http_status": 200, "delivery": failure.delivery, "usage_unknown": True, "tool_side_effects": None})
            raise failure from None

    def describe_failure(self, error):
        """Attach only validated counters, and keep partial observations separate."""
        row = self.observation
        info = getattr(error, "stream_observation", None) or {}
        if self.refusal and error.uncertain and info:
            info = stream_diagnostic({**info, "prior_refusal": self.refusal})
            error.stream_observation = info
        self.check_server_tools(info)
        if self.sensitive and (row or error.uncertain):
            raise ModelStepError("model_response_credential_rejected", uncertain=True,
                                 delivery="response_received") from None
        if (error.uncertain and info.get("phase") == "response_body" and info.get("http_status") == 200
                and error.reason in {"model_response_incomplete", "model_stream_interrupted",
                                     "model_stream_unconfirmed", "model_response_timeout",
                                     "model_response_too_large", "model_event_too_large"}):
            error.stream_observation = stream_diagnostic({
                **info, **self._hint(), "terminal": "partial" if info.get("received_bytes") else "missing",
                "counter_state": "unverified", "usage_unknown": True})
            return None
        if not row or error.reason not in {"model_stream_invalid", "model_response_failed",
                                           "model_response_empty", "model_stream_unconfirmed"}:
            return None
        if error.reason == "model_response_empty":
            row["terminal_reason"] = "empty_output"
        if not error.uncertain and row["counter_state"] in {"verified", "missing"}:
            error.confirmed_usage = {key: row[key] for key in ("input_tokens", "output_tokens") if key in row}
        hint = self._hint() if error.uncertain else {}
        error.stream_observation = stream_diagnostic({
            **info, **hint, **row, "code": error.reason, "phase": "parse",
            "http_status": 200, "delivery": error.delivery, "tool_side_effects": False,
            "usage_unknown": error.uncertain or row["counter_state"] != "verified"})
        return row

    def _finish_stream(self, stream):
        try:
            try:
                return super()._finish_stream(stream)
            except StreamTerminalFailure as failure:
                if failure.reason is None:
                    stream._observe_failure()
                raise
        except StreamUnconfirmed as error:
            terminal = getattr(error, "terminal", "conflict" if stream.terminal_event else "missing")
            stream.observation = {"terminal": terminal, "counter_state": "unverified"}
            raise
        except (TypeError, KeyError, ValueError, RecursionError):
            if not stream.observation or stream.observation.get("counter_state") != "invalid":
                stream.observation = {"terminal": "invalid", "counter_state": "unverified"}
            raise
        finally:
            self.observation = stream.observation
            self.terminal_event = stream.terminal_event
            self.sensitive = stream.sensitive
            self.server_tool = stream.server_tool
            self.refusal = stream.refusal
            self.issue = stream.issue
            stream._secret = None

    def _observe_failure(self):
        event = self.terminal_event
        response = event.get("response")
        kind = event["type"]
        if kind == "error" or event.get("error") is not None:
            return
        if type(response) is not dict:
            raise ValueError("Missing response")
        error, details = response.get("error"), response.get("incomplete_details")
        if kind == "response.incomplete" and error is not None:
            return
        if kind == "response.failed" and type(error) is dict:
            # Unrecognized or contradictory codes cannot establish that an
            # account, access or quota problem was confined to this request.
            codes = [error[k] for k in ("code", "type", "status") if k in error]
            if any(code != "server_error" for code in codes):
                return
        if (type(response.get("id")) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", response["id"])
                or type(response.get("output")) is not list):
            raise ValueError("Invalid terminal envelope")
        if (kind == "response.failed" and response.get("status") == "failed"
                and type(error) is dict and error.get("code") == "server_error" and details is None):
            self._observe(response)
        elif (kind == "response.incomplete" and response.get("status") == "incomplete"
              and type(details) is dict and details.get("reason") == "content_filter"):
            self._observe(response, "content_filter")
        else:
            raise ValueError("Unverified terminal")

    def _observe(self, response, reason=None):
        terminal = "response." + response["status"]
        try:
            data = _billing(response, self.output_limit)
        except _InvalidUsage as error:
            self.issue = error.args[0]
            self.observation = {"terminal": terminal, "counter_state": "invalid"}
            raise
        data.update(terminal=terminal, response_hash=hashlib.sha256(response["id"].encode()).hexdigest())
        if reason:
            data["terminal_reason"] = reason
        if type(response.get("model")) is str:
            data["model_hash"] = hashlib.sha256(response["model"].encode()).hexdigest()
        self.observation = data

    def result(self):
        if self.completed is not None:
            if type(self.completed.get("id")) is not str:
                raise ValueError("Invalid response id")
            self._observe(self.completed, self.incomplete)
        return super().result()


def _report(observer, evidence):
    if observer is not None:
        try:
            observer(dict(evidence))
        except Exception:
            raise ModelStepError("model_observation_unavailable", uncertain=True,
                                 delivery="response_received") from None


@contextmanager
def observe_response(output_limit, secret, observer):
    """Bind one decoder and at most one safe observation to a single request."""
    decoder = _ObservedStream(output_limit, secret)
    try:
        yield decoder
    except ModelStepError as error:
        row = decoder.describe_failure(error)
        if row is not None:
            _report(observer, row)
        raise
    else:
        decoder.check_server_tools({})
        if decoder.sensitive:
            raise ModelStepError("model_response_credential_rejected", uncertain=True, delivery="response_received")
        _report(observer, decoder.observation)
    finally:
        decoder._secret = None
