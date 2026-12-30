"""Retry live model inference only with positive evidence of no handoff."""

from codecs import BOM_UTF8
from dataclasses import dataclass
from collections.abc import Callable
import math
import sys
import time

from reef.brains.contracts import (MODEL_REQUEST_MAX_BYTES, ClientPreflightInterrupted,
                                   ModelRequestPolicy, ModelStepError)
from .auth import AuthRequired, RefreshUnknown
from .request_clock import read_observer


class BuiltinAdapter:
    """Model adapters that share the limits checked by valid() on each request."""

    supports_request_policy = True


@dataclass(frozen=True)
class Attempt:
    policy: ModelRequestPolicy
    deadline: float | None
    begin_http: Callable[[], None] | None = None
    controlled: bool = True

    @property
    def handoff(self):
        """Only controlled transports must participate in external admission."""
        return self.begin_http if self.controlled else None


class SerializedOverflow(ModelStepError):
    """An exact byte count measured locally, before credential use or handoff."""

    def __init__(self, size):
        super().__init__("context_budget_exceeded", delivery="local")
        self.size = size


class Transient(ModelStepError):
    """A temporary transport failure. Only an unsent attempt can be repeated."""

    def __init__(self, reason, *, sent, exchange=None):
        super().__init__(reason, uncertain=sent, delivery="possibly_sent" if sent else "not_sent")
        self.sent = sent
        # Live identity only. A previous exchange cannot vouch for this one.
        self.exchange = exchange


def valid(timeout, response, attempt, event=None, result=None):
    if attempt is not None and type(attempt) is not Attempt:
        return False
    first = attempt.policy.first_response_seconds if attempt is not None else 120
    if type(timeout) not in (int, float) or not .05 <= timeout <= first or not math.isfinite(timeout):
        return False
    if attempt is None:
        return all(n is None or type(n) is int and 1024 <= n < sys.maxsize for n in (response, event, result))
    limit = attempt.policy.max_response_bytes or sys.maxsize - 1
    return (event is None and result is None
            and (response is None or type(response) is int and 1024 <= response <= limit))


def response_limits(attempt, response, event, result, output_tokens=None):
    """Resolve bare adapter calls and keep numeric turn snapshots, including legacy ones, intact."""
    if attempt is None:
        limits = ModelRequestPolicy(max_response_bytes=response, max_event_bytes=event,
                                    max_result_bytes=result).resolved(output_tokens)
    else:
        limits = attempt.policy
        if limits.max_response_bytes is None:
            limits = limits.resolved(output_tokens)
    body = limits.max_response_bytes
    return min(body, response) if response is not None else body, limits


def sse_start(prefix, chunk):
    """Discard one optional UTF-8 signature, even if split across reads."""
    data = prefix + chunk
    if len(data) < len(BOM_UTF8) and BOM_UTF8.startswith(data):
        return data, b""
    return None, data.removeprefix(BOM_UTF8)


class StreamProgress:
    """Ignore SSE comment lines across read boundaries. Anything else may be output."""

    def __init__(self):
        self.received = False
        self._comment = None
        self._prefix = b""

    def observe(self, chunk):
        if self._prefix is not None:
            self._prefix, chunk = sse_start(self._prefix, chunk)
        advanced = False
        for line in chunk.splitlines(keepends=True):
            if self._comment is None:
                self._comment = line.startswith(b":")
            if not self._comment and line.rstrip(b"\r\n"):
                self.received = advanced = True
            if line.endswith((b"\r", b"\n")):
                self._comment = None
        return advanced


def settings(timeout, response, attempt):
    result = {"timeout_seconds": timeout, "max_response_bytes": response}
    if attempt is not None:
        result["attempt"] = attempt
    return result


def request_limit(attempt):
    return attempt.policy.max_request_bytes if attempt is not None else MODEL_REQUEST_MAX_BYTES


def wait(delay, stopped):
    """An interrupt or resource stop must win even during the backoff."""
    until = time.monotonic() + delay
    while not stopped():
        remaining = until - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(.05, remaining))
    return False


def check_delivery(error, delivery):
    """Positive HTTP evidence overrides any adapter claim of a local rejection."""
    if isinstance(error, ModelStepError):
        if error.delivery not in {"local", "not_sent"}:
            return
    elif isinstance(error, AuthRequired) and str(error) == "model_credential_rejected":
        # A provider can explicitly reject the credential after handoff.
        return
    raise ModelStepError("model_handoff_unconfirmed", uncertain=True, delivery=delivery) from None


def infer(adapter, policy, *, remaining, record, handoff=None, **request):
    if policy is None:
        if handoff is not None:
            raise ModelStepError("model_handoff_unsupported", delivery="not_sent")
        return adapter.step(**request)
    budgets = [item for item in (remaining, policy.total_seconds) if item is not None]
    deadline = time.monotonic() + min(budgets) if budgets else None
    handoff_started = False

    def begin_handoff():
        nonlocal handoff_started
        if handoff_started:
            raise ModelStepError("model_handoff_unconfirmed", uncertain=True)
        if handoff is not None:
            handoff()
        handoff_started = True

    attempt = Attempt(policy, deadline, begin_handoff, controlled=handoff is not None)
    retries = 0
    delay = policy.backoff_seconds

    def stop_reason():
        try:
            if read_observer(request["interrupted"]):
                return "model_interrupted"
        except Exception:
            raise ModelStepError("model_interruption_check_unavailable", delivery="local") from None
        if deadline is not None and time.monotonic() >= deadline:
            return "model_total_timeout"

    def allowed():
        if stop_reason():
            return False
        try:
            permitted = read_observer(request["guard"], "model_request", {"model": request["model"]}) is True
        except Exception:
            raise ModelStepError("model_authority_unavailable", delivery="local") from None
        if not permitted:
            # Let the harness preserve any specific admission/disclosure hold.
            # A refusal must not become a scheduled network recovery.
            raise ModelStepError("model_permission_revoked", delivery="not_sent")
        return True

    while True:
        try:
            reason = stop_reason()
            if reason:
                raise ModelStepError(reason, delivery="local")
            return adapter.step(**request, attempt=attempt)
        except (ModelStepError, AuthRequired, RefreshUnknown) as error:
            if handoff_started:
                check_delivery(error, "possibly_sent")
            if not isinstance(error, (Transient, ClientPreflightInterrupted)) or error.uncertain:
                raise
            if error.delivery != "not_sent" or isinstance(error, Transient) and error.sent:
                raise ModelStepError("model_handoff_unconfirmed", uncertain=True) from None
            if (retries >= policy.max_retries or deadline is not None and time.monotonic() + delay >= deadline
                    or not allowed() or not wait(delay, stop_reason) or not allowed()):
                if isinstance(error, ClientPreflightInterrupted):
                    raise
                blocked = ClientPreflightInterrupted(error.reason)
                if hasattr(error, "stream_observation"):
                    blocked.stream_observation = error.stream_observation
                raise blocked from None
            retries += 1
            record(retries, error)
            delay = min(2 * delay, max(60, policy.backoff_seconds))
