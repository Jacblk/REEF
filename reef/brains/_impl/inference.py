"""Retry live model inference only with positive evidence of no handoff."""

from dataclasses import dataclass
import math
import time

from reef.brains.contracts import (MODEL_REQUEST_MAX_BYTES, ClientPreflightInterrupted,
                                   ModelRequestPolicy, ModelStepError)


@dataclass(frozen=True)
class Attempt:
    policy: ModelRequestPolicy
    deadline: float | None


class SerializedOverflow(ModelStepError):
    """An exact byte count measured locally, before credential use or handoff."""

    def __init__(self, size):
        super().__init__("context_budget_exceeded", delivery="local")
        self.size = size


class Transient(ModelStepError):
    """A temporary transport failure. Only an unsent attempt can be repeated."""

    def __init__(self, reason, *, sent):
        super().__init__(reason, uncertain=sent, delivery="possibly_sent" if sent else "not_sent")
        self.sent = sent


def valid(timeout, response, attempt):
    if attempt is not None and type(attempt) is not Attempt:
        return False
    first = attempt.policy.first_response_seconds if attempt is not None else 120
    limit = attempt.policy.max_response_bytes if attempt is not None else 8388608
    return (type(timeout) in (int, float) and .05 <= timeout <= first and math.isfinite(timeout)
            and type(response) is int and 1024 <= response <= limit)


class StreamProgress:
    """Ignore SSE comment lines across read boundaries. Anything else may be output."""

    def __init__(self):
        self.received = False
        self._comment = None

    def observe(self, chunk):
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


def infer(adapter, policy, *, remaining, record, **request):
    if policy is None:
        return adapter.step(**request)
    budgets = [item for item in (remaining, policy.total_seconds) if item is not None]
    deadline = time.monotonic() + min(budgets) if budgets else None
    attempt = Attempt(policy, deadline)
    retries = 0
    delay = policy.backoff_seconds

    def stopped():
        return request["interrupted"]() or deadline is not None and time.monotonic() >= deadline

    def allowed():
        return not stopped() and request["guard"]("model_request", {"model": request["model"]}) is True

    while True:
        try:
            if stopped():
                reason = "model_interrupted" if request["interrupted"]() else "model_total_timeout"
                raise ModelStepError(reason, delivery="local")
            return adapter.step(**request, attempt=attempt)
        except (Transient, ClientPreflightInterrupted) as error:
            # Never start a later attempt that could erase evidence of an
            # earlier handoff, even if no response bytes have arrived yet.
            if error.uncertain or isinstance(error, Transient) and error.sent:
                raise
            if (retries >= policy.max_retries or deadline is not None and time.monotonic() + delay >= deadline
                    or not allowed() or not wait(delay, stopped) or not allowed()):
                if isinstance(error, ClientPreflightInterrupted):
                    raise
                raise ClientPreflightInterrupted(error.reason) from None
            retries += 1
            record(retries, error.reason, False)
            delay = min(2 * delay, max(60, policy.backoff_seconds))
