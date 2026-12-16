"""Retry only live, pure model inference with positive evidence of no output."""

from dataclasses import dataclass
import math
import time

from reef.brains.contracts import (MODEL_REQUEST_MAX_BYTES, ClientPreflightInterrupted,
                                   ModelRequestPolicy, ModelStepError)


@dataclass(frozen=True)
class Attempt:
    policy: ModelRequestPolicy
    deadline: float | None


class Transient(ModelStepError):
    """A trusted HTTP attempt ended with no inference output and its socket closed."""

    def __init__(self, reason, *, sent, retry_after=0, refused=False):
        super().__init__(reason, uncertain=sent and not refused)
        self.sent = sent
        self.retry_after = retry_after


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


def check_transient_status(status, retry_after):
    # 408 explicitly rejects the request. A gateway timeout can still be billed.
    # Treat 503 as temporary only with a short, unambiguous retry instruction.
    if retry_after is None:
        if status == 503:
            return
        delay = 0
    else:
        if len(retry_after) > 2 or not retry_after.isascii() or not retry_after.isdigit():
            return
        delay = int(retry_after)
        if delay > 60:
            return
    raise Transient(f"model_http_{status}", sent=True, refused=status in {408, 503}, retry_after=delay)


def wait(delay, stopped):
    """An interrupt or resource stop must win even during the backoff."""
    until = time.monotonic() + delay
    while not stopped():
        remaining = until - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(.05, remaining))
    return False


def infer(adapter, policy, *, remaining, record, refusals, **request):
    if policy is None:
        return adapter.step(**request)
    budgets = [item for item in (remaining, policy.total_seconds) if item is not None]
    deadline = time.monotonic() + min(budgets) if budgets else None
    attempt = Attempt(policy, deadline)
    retries, unconfirmed, handed_off = 0, False, False
    delay = policy.backoff_seconds

    def stopped():
        return request["interrupted"]() or deadline is not None and time.monotonic() >= deadline

    def allowed():
        return not stopped() and request["guard"]("model_request", {"model": request["model"]}) is True

    while True:
        try:
            if stopped():
                raise ModelStepError("model_interrupted" if request["interrupted"]() else "model_total_timeout")
            return adapter.step(**request, attempt=attempt)
        except (Transient, ClientPreflightInterrupted) as error:
            unconfirmed |= error.uncertain
            # An HTTP refusal permits a live retry but proves the request left Core.
            handed_off |= isinstance(error, Transient) and error.sent
            pause = max(delay, error.retry_after) if isinstance(error, Transient) else delay
            if (retries >= policy.max_retries or deadline is not None and time.monotonic() + pause >= deadline
                    or not allowed() or not wait(pause, stopped) or not allowed()):
                if not handed_off and not unconfirmed:
                    if isinstance(error, ClientPreflightInterrupted):
                        raise
                    if error.reason in {"model_connection_unavailable", "model_first_response_timeout"}:
                        # The socket never handed off input on any attempt.
                        raise ClientPreflightInterrupted(error.reason) from None
                raise ModelStepError(error.reason, uncertain=unconfirmed) from None
            retries += 1
            record(retries, error.reason, unconfirmed)
            delay = min(2 * delay, max(60, policy.backoff_seconds))
        except ModelStepError as error:
            if unconfirmed and not error.uncertain and error.reason not in refusals:
                raise ModelStepError("model_previous_attempt_unconfirmed", uncertain=True) from None
            raise
