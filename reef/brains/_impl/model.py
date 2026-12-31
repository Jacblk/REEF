"""Bounded, non-streaming text turns over the Chat Completions protocol.

The trusted connection supplies the complete endpoint and credential reference.
Provider names are descriptive; protocol behavior never switches on a vendor.
The embedding Reef coordinator owns session history and durable operation claims.
This adapter performs one request, without redirects, retries, or automatic login.
"""

from contextlib import ExitStack, closing
import errno
import hashlib
import http.client
from io import BytesIO
import ipaddress
import json
import math
import queue
import re
import socket
import ssl
import sys
import threading
import time
from urllib.parse import urlsplit

from reef.brains._impl import inference
from reef.brains._impl.input_budget import envelope_bytes
from reef.brains._impl.request_clock import RequestClock, read_observer
from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains.contracts import (BackendResult, MODEL_REQUEST_MAX_BYTES, ModelRequestPolicy,
                                  ModelStepError, stream_diagnostic)
from reef.capabilities.contracts import json_copy


class _Denied(Exception):
    pass


class _Unavailable(Exception):
    pass


def _allowed(guard, arguments):
    try:
        return read_observer(guard, "model_request", arguments) is True
    except Exception:
        raise _Unavailable() from None


def _check_cancellation(interrupted, delivery="local"):
    try:
        cancelled = read_observer(interrupted)
    except Exception:
        raise ModelStepError("model_interruption_check_unavailable",
                             uncertain=delivery != "local", delivery=delivery) from None
    if cancelled:
        raise ModelStepError("model_interrupted", uncertain=delivery != "local", delivery=delivery)


def _check_authority(guard, model, delivery="local"):
    try:
        if _allowed(guard, {"model": model}):
            return
        reason = "model_permission_revoked"
    except _Unavailable:
        reason = "model_authority_unavailable"
    raise ModelStepError(reason, uncertain=delivery != "local", delivery=delivery)


def _direct_guard(guard, *, model, **payload):
    """Check the actual serialized request before acquiring a credential."""
    bound = _payload_guard(guard, model=model, **payload)
    _check_authority(bound, model)
    return bound


def _payload_guard(guard, *, model, endpoint, input_items, tools,
                   request_bytes=None, max_output_tokens=None, max_bytes=MODEL_REQUEST_MAX_BYTES):
    """Opt in to exact serializer output without changing legacy callables."""
    size = max(request_bytes or 0, envelope_bytes(input_items, tools))
    if size > max_bytes:
        raise inference.SerializedOverflow(size)
    try:
        bind = getattr(guard, "for_request", None)
        complete = bind is not None
        if bind is None:
            bind = getattr(guard, "for_payload", None)
        if bind is None:
            return guard
        payload = json_copy({"input_items": input_items, "tools": tools}, max_bytes)
        if complete:
            payload.update(request_bytes=request_bytes, max_output_tokens=max_output_tokens)
        bound = bind(model=model, endpoint=endpoint, **payload)
        if not callable(bound):
            raise ValueError("A concrete payload guard must be callable")
        return bound
    except ModelStepError:
        raise
    except Exception:
        raise ModelStepError("model_authority_unavailable", delivery="local") from None


def _json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate response field")
        value[key] = item
    return value


def _invalid_number(value):
    raise ValueError("Non-finite response number")


_PROVIDER_REFUSALS = {
    "insufficient_quota": "model_quota_exhausted",
    "quota_exhausted": "model_quota_exhausted",
    "model_quota_exhausted": "model_quota_exhausted",
    "insufficient_balance": "model_quota_exhausted",
    "insufficient_credits": "model_quota_exhausted",
    "subscription_expired": "subscription_expired",
    "invalid_api_key": "model_credential_rejected",
    "invalid_token": "model_credential_rejected",
    "token_expired": "model_credential_rejected",
    "authentication_error": "model_credential_rejected",
    "model_credential_rejected": "model_credential_rejected",
    "rate_limit_exceeded": "model_rate_limited",
    "rate_limit_error": "model_rate_limited",
}


def _http_error(data):
    try:
        value = json.loads(data, object_pairs_hook=_json_object, parse_constant=_invalid_number)
    except (ValueError, TypeError, RecursionError):
        return None
    error = value.get("error") if type(value) is dict else None
    return error if type(error) is dict else None


def _refusal_reason(error, *, conflict=None):
    """Accept one unambiguous structured reason, never raw diagnostic text."""
    if type(error) is not dict:
        return None
    reasons = set()
    for field in ("code", "type", "status"):
        code = error.get(field)
        reason = _PROVIDER_REFUSALS.get(code.lower()) if type(code) is str else None
        if reason is not None:
            reasons.add(reason)
    if len(reasons) > 1:
        return conflict
    return next(iter(reasons), None)


def _refusal_error(reason):
    if reason == "model_credential_rejected":
        return AuthRequired(reason)
    return ModelStepError(reason or "model_response_failed", delivery="response_received")


def _check_direct_status(status, data):
    if status == 200:
        return
    if status == 401:
        raise AuthRequired("model_credential_rejected")
    if data and 400 <= status < 500:
        reason = _refusal_reason(_http_error(data))
        if reason is not None:
            raise _refusal_error(reason)
    if status == 403:
        raise ModelStepError("model_access_denied", delivery="response_received")
    if status == 429:
        raise ModelStepError("model_rate_limited", delivery="response_received")
    raise ModelStepError(f"model_http_{status}", uncertain=status >= 500, delivery="response_received")


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _resolve(host, port, clock):
    """A late resolver has no socket, credentials or authority to send."""
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except Exception as error:
            result.put(error)

    threading.Thread(target=resolve, daemon=True).start()
    while True:
        try:
            addresses = result.get(timeout=min(.05, clock.remaining()))
            break
        except queue.Empty:
            continue
    if isinstance(addresses, Exception):
        raise addresses
    if not addresses:
        raise socket.gaierror("Endpoint resolution failed")
    return addresses


def _connect(endpoint, clock, interrupted):
    """Follow getaddrinfo order like socket.create_connection, under one watchdog."""
    addresses = _resolve(endpoint.hostname, endpoint.port or (443 if endpoint.scheme == "https" else 80), clock)
    clock.phase = "tcp"
    local = endpoint.scheme == "http" or _loopback(endpoint.hostname)
    candidates = [row for row in addresses if row[0] in (socket.AF_INET, socket.AF_INET6)
                  and (not local or ipaddress.ip_address(row[4][0]).is_loopback)]
    if not candidates:
        raise ValueError("No eligible endpoint address")
    for index, (family, kind, protocol, _, address) in enumerate(candidates):
        remaining = clock.remaining()
        clock.check_interruption()
        transport = None
        try:
            transport = clock.track(socket.socket(family, kind, protocol))
            # Leave time for the next family even when the first SYN stalls.
            transport.settimeout(max(.001, remaining / (len(candidates) - index)))
            transport.connect(address)
            transport.settimeout(max(.001, clock.remaining()))
            return transport
        except OSError:
            if transport is not None:
                transport.close()
            if index + 1 == len(candidates):
                raise


# RFC 9110 field names and RFC 9112 chunk extensions. Validate framing in
# place so there is no need to retain a second copy of the message.
_TOKEN = rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_QUOTED = rb'"(?:[\t !#-\[\]-~\x80-\xff]|\\[\t -~\x80-\xff])*"'
_CHUNK_SIZE = re.compile(rb"([0-9A-Fa-f]+)(?:[ \t]*;[ \t]*" + _TOKEN +
                         rb"(?:[ \t]*=[ \t]*(?:" + _TOKEN + rb"|" + _QUOTED + rb"))?)*")
_TRAILER = re.compile(rb"(" + _TOKEN + rb"):[\t -~\x80-\xff]*")


class _ModelResponse(http.client.HTTPResponse):
    """Require the HTTP message boundary before releasing model output."""

    def check_framing(self):
        # HTTPResponse can treat an invalid length as absent. That would let
        # an SSE terminal end a response whose framing is still unconfirmed.
        if self.headers.defects:
            raise http.client.HTTPException("Invalid response headers")
        coding = self.getheader("Transfer-Encoding")
        length = self.getheader("Content-Length")
        if coding is not None:
            if length is not None or coding.strip(" \t").lower() != "chunked":
                raise http.client.HTTPException("Ambiguous or unsupported transfer coding")
            self.chunked = True
            self.chunk_left = None
        elif length is not None:
            # RFC 9112 §6.3 permits a combined list of identical lengths.
            values = [part.strip(" \t") for part in length.split(",")]
            if not all(re.fullmatch("[0-9]+", value) for value in values):
                raise http.client.HTTPException("Invalid response length")
            lengths = {int(value) for value in values}
            if len(lengths) != 1:
                raise http.client.HTTPException("Conflicting response lengths")
            self.length = lengths.pop()

    def _chunk_line(self):
        line = self.fp.readline(http.client._MAXLINE + 1)
        if len(line) > http.client._MAXLINE:
            raise http.client.LineTooLong("chunk framing")
        if not line.endswith(b"\r\n"):
            raise http.client.IncompleteRead(b"")
        return line[:-2]

    def _get_chunk_left(self):
        # HTTPResponse.read1 delegates chunk transitions here. Its default
        # accepts arbitrary data separators and EOF in the trailer section.
        # A complete SSE event alone cannot confirm a tool call (RFC 9112 §7.1).
        if self.chunk_left:
            return self.chunk_left
        if self.chunk_left == 0 and self.fp.read(2) != b"\r\n":
            raise http.client.IncompleteRead(b"")
        size = _CHUNK_SIZE.fullmatch(self._chunk_line())
        if size is None:
            raise http.client.IncompleteRead(b"")
        self.chunk_left = int(size[1], 16)
        if self.chunk_left == 0:
            while line := self._chunk_line():
                field = _TRAILER.fullmatch(line)
                if field is None or field[1].lower() in (b"content-length", b"transfer-encoding"):
                    raise http.client.IncompleteRead(b"")
            self._close_conn()
            self.chunk_left = None
        return self.chunk_left


def _exchange(endpoint, body, headers, settings, guard, guard_arguments, *, method="POST", interrupted=None,
              read_error_body=False, response_info=None, stop_body=None):
    """At most one HTTP handoff. Address fallback ends at TCP connection."""
    attempt = settings.get("attempt") if method == "POST" else None
    clock = RequestClock(settings["timeout_seconds"], attempt, interrupted)
    sent, status, total = False, None, 0
    started = time.monotonic()
    first_byte = last_progress = None
    events = 0
    phase = "dns"
    connecting = True
    stream = inference.StreamProgress() if stop_body is not None else None

    def authorize():
        try:
            if not _allowed(guard, guard_arguments):
                raise _Denied()
        except (_Denied, _Unavailable):
            # The combined dispatch guard also checks turn cancellation.
            # Ask its owner before attributing a stop to permission loss.
            clock.check_interruption()
            raise

    try:
        with clock:
            transport = _connect(endpoint, clock, interrupted)
            phase = "tcp"
            connecting = False
            if endpoint.scheme == "https":
                phase = "tls"
                # Loading local trust policy is separate from network I/O.
                transport = clock.track(ssl.create_default_context().wrap_socket(
                    transport, server_hostname=endpoint.hostname, do_handshake_on_connect=False))
                connecting = True
                transport.do_handshake()
                connecting = False
            authorize()
            clock.check_interruption()
            clock.remaining()
            next_check = time.monotonic() + .1
            # The watchdog bounds every phase, including slowly dripped headers.
            # Do not leave a shorter connect timeout on later streaming reads.
            transport.settimeout(None)
            with ExitStack() as stack:
                connection = stack.enter_context(closing(http.client.HTTPConnection(endpoint.hostname, endpoint.port)))
                connection.response_class = _ModelResponse
                connection.sock = transport
                if attempt is not None and attempt.begin_http is not None:
                    attempt.begin_http()
                sent = True
                phase = "send"
                connection.request(method, endpoint.path or "/", body=body, headers=headers)
                phase = "response_headers"
                response = connection.getresponse()
                if hasattr(response, "close"):
                    stack.callback(response.close)
                status = response.status
                if response_info is not None:
                    response_info.update(status=status, request_id=(
                        response.getheader("x-request-id") or response.getheader("request-id")))
                if status != 200 and not read_error_body:
                    return status, b""
                if status < 200 or status in (204, 304):
                    return status, b""
                response.check_framing()
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("Unsupported response compression")
                limit = settings["max_response_bytes"]
                if response.length is not None and response.length > limit:
                    raise ValueError("Response limit exceeded")
                # Keep the wire image for credential checks without pinning
                # a Python object per read or a join table for tiny chunks.
                received_body = BytesIO()
                terminal = False
                phase = "response_body"
                while True:
                    clock.remaining()
                    # Authorization is time-based while draining. No body is
                    # released without a fresh check, even for a one-read SSE.
                    if time.monotonic() >= next_check:
                        authorize()
                        clock.remaining()
                        next_check = time.monotonic() + .1
                    chunk = response.read1(min(65536, limit + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise ValueError("Response limit exceeded")
                    now = time.monotonic()
                    if first_byte is None:
                        first_byte = now
                    if stream is None or stream.observe(chunk):
                        clock.progress()
                        last_progress = now
                        events += 1
                    received_body.write(chunk)
                    # Framed HTTP still owns the message boundary after an
                    # SSE terminal. A later chunk can contradict a tool call
                    # or exceed the body budget. Only unframed peers may
                    # deliberately leave the socket open after the terminal.
                    if (status == 200 and stop_body is not None and stop_body(chunk)
                            and response.length in (None, 0) and not getattr(response, "chunked", False)):
                        terminal = True
                        break
                clock.remaining()
                if not terminal and response.length not in (None, 0):
                    raise ValueError("Incomplete response")
                data = received_body.getvalue()
                if status == 200 and hasattr(stop_body, "bind_body"):
                    # The decoder can still verify usage locally if a disclosure
                    # is withdrawn at release. Never bind a partial HTTP message.
                    stop_body.bind_body(data)
                authorize()
                clock.check_interruption()
                clock.remaining()
                if response_info is not None:
                    response_info.update(
                        elapsed_ms=max(0, int((time.monotonic() - started) * 1000)),
                        received_bytes=total, event_count=events,
                        timeout_ms=max(0, int(settings.get("timeout_seconds", 0) * 1000)))
                    if first_byte is not None:
                        response_info["first_byte_ms"] = max(0, int((first_byte - started) * 1000))
                    if last_progress is not None:
                        response_info["last_progress_ms"] = max(0, int((last_progress - started) * 1000))
                return status, data
    except (_Denied, _Unavailable) as error:
        if method != "POST" or not sent and isinstance(error, _Denied):
            raise
        delivery = "response_received" if status is not None else "possibly_sent" if sent else "not_sent"
        code = "model_authority_unavailable" if isinstance(error, _Unavailable) else "model_permission_revoked"
        failure = ModelStepError(code, uncertain=sent, delivery=delivery)
        diagnostic = stream_diagnostic({
            "code": code, "phase": phase, "delivery": delivery, "http_status": status,
            "request_id": None if response_info is None else response_info.get("request_id"),
            "elapsed_ms": max(0, int((time.monotonic() - started) * 1000)),
            "received_bytes": total, "event_count": events, "usage_unknown": sent,
            "tool_side_effects": False, "cancel_source": "guard"})
        if diagnostic is not None:
            failure.stream_observation = diagnostic
        raise failure from None
    except (OSError, http.client.HTTPException, ValueError, AssertionError) as error:
        # A connector may reject admission before returning a socket. Only
        # this exchange knows whether the HTTP request has been handed off.
        if isinstance(error, AssertionError) and (sent or phase != "dns"):
            raise
        # Socket shutdown can surface as EOF, a TLS error or an incomplete read.
        # Check the clock and bytes consumed instead of matching error messages.
        if method != "POST":
            raise
        if phase == "dns":
            phase = clock.phase
        delivery = "response_received" if status is not None else "possibly_sent" if sent else "not_sent"
        observation = {
            "phase": phase, "delivery": delivery, "http_status": status,
            "request_id": None if response_info is None else response_info.get("request_id"),
            "elapsed_ms": max(0, int((time.monotonic() - started) * 1000)),
            "received_bytes": total, "error_type": type(error).__name__,
            "errno": getattr(error, "errno", None),
            "timeout_ms": max(0, int(settings.get("timeout_seconds", 0) * 1000)),
            "event_count": events, "usage_unknown": sent, "tool_side_effects": False,
            "cancel_source": ("guard" if clock.interruption_unavailable else "interrupt" if clock.cancelled
                              else "deadline" if clock.expired else None)}
        if first_byte is not None:
            observation["first_byte_ms"] = max(0, int((first_byte - started) * 1000))
        if last_progress is not None:
            observation["last_progress_ms"] = max(0, int((last_progress - started) * 1000))
        def fail(reason, *, uncertain, temporary=False):
            if temporary and connecting and not sent and attempt is not None:
                failure = inference.Transient(reason, sent=False, exchange=response_info)
            else:
                failure = ModelStepError(reason, uncertain=uncertain, delivery=delivery)
            diagnostic = stream_diagnostic({**observation, "code": reason})
            if diagnostic is not None:
                failure.stream_observation = diagnostic
            raise failure from None
        if clock.interruption_unavailable:
            fail("model_interruption_check_unavailable", uncertain=sent)
        if clock.cancelled:
            fail("model_interrupted", uncertain=sent)
        # Only the exchange can prove the failure preceded both admission
        # handoff and HTTP. Never infer non-delivery from an exception alone.
        handshake_eof = connecting and phase == "tls" and isinstance(error, ssl.SSLEOFError)
        if isinstance(error, ssl.SSLError) and not handshake_eof:
            fail("model_tls_failed", uncertain=sent)
        if isinstance(error, TimeoutError) or clock.expired:
            received = stream.received if stream is not None else total
            partial = received or getattr(error, "partial", None) or status not in (None, 200)
            fail("model_response_timeout" if partial else "model_first_response_timeout",
                 uncertain=sent, temporary=not partial)
        if isinstance(error, ValueError):
            message = str(error)
            if message == "Response limit exceeded":
                fail("model_response_too_large", uncertain=True)
            if message == "Event limit exceeded":
                fail("model_event_too_large", uncertain=True)
            if message == "Unsupported response compression":
                fail("model_response_encoding_unsupported", uncertain=True)
            if message == "Incomplete response":
                fail("model_response_incomplete", uncertain=True)
        if sent:
            if isinstance(error, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError,
                                  http.client.IncompleteRead, http.client.RemoteDisconnected)):
                fail("model_stream_interrupted", uncertain=True)
            fail("model_stream_unconfirmed", uncertain=True)
        if isinstance(error, socket.gaierror) and error.errno != socket.EAI_AGAIN:
            fail("model_dns_resolution_failed", uncertain=False)
        if (handshake_eof or isinstance(error, (ConnectionRefusedError, ConnectionResetError,
                                                 ConnectionAbortedError, BrokenPipeError, socket.gaierror))
                or isinstance(error, OSError) and error.errno in {
                    errno.ENETDOWN, errno.ENETRESET, errno.ENETUNREACH, errno.EHOSTUNREACH}):
            fail("model_connection_unavailable", uncertain=False, temporary=True)
        fail("model_connection_failed", uncertain=False)


class ChatCompletionsBackend:
    """A shared protocol implementation for an explicitly configured text loop."""

    capabilities = frozenset({"usage"})

    def __init__(self, broker=None):
        self.broker = broker

    def _settings(self, connection):
        settings = {"timeout_seconds": 30, "max_response_bytes": None,
                    "max_input_bytes": 65536, "max_output_tokens": 512,
                    "output_limit_field": "max_completion_tokens"}
        if type(connection.options) is not dict or set(connection.options) - set(settings):
            raise ValueError("Unsupported text protocol options")
        settings.update(connection.options)
        timeout = settings["timeout_seconds"]
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not .05 <= timeout <= 120:
            raise ValueError("Invalid request timeout")
        if "max_response_bytes" not in connection.options:
            policy = ModelRequestPolicy().resolved(settings["max_output_tokens"])
            settings["max_response_bytes"] = policy.max_response_bytes
        for key, maximum in (("max_response_bytes", sys.maxsize - 1), ("max_input_bytes", 1048576),
                             ("max_output_tokens", 65536)):
            if type(settings[key]) is not int or not 1 <= settings[key] <= maximum:
                raise ValueError("Invalid request budget")
        if settings["output_limit_field"] not in {"max_completion_tokens", "max_tokens"}:
            raise ValueError("Invalid output budget field")
        return settings

    def validate(self, connection):
        if (connection.protocol, connection.protocol_version, connection.execution_kind) != (
                "chat_completions", "1", "reef_loop"):
            raise ValueError("Unsupported model protocol")
        if not set(connection.capabilities) <= self.capabilities:
            raise ValueError("Unsupported model capability")
        if not connection.model or not connection.model.isprintable():
            raise ValueError("A model is required")
        if (len(connection.endpoint) > 2048 or not connection.endpoint.isascii()
                or any(ord(char) <= 32 or ord(char) == 127 for char in connection.endpoint)):
            raise ValueError("Invalid endpoint")
        endpoint = urlsplit(connection.endpoint)
        if (endpoint.scheme not in {"https", "http"} or not endpoint.hostname or endpoint.username is not None
                or endpoint.password is not None or endpoint.query or endpoint.fragment
                or endpoint.port is not None and not 1 <= endpoint.port <= 65535):
            raise ValueError("Endpoint must be a complete trusted URL without credentials or query")
        if endpoint.scheme == "http" and (connection.location != "local" or not _loopback(endpoint.hostname)):
            raise ValueError("Plain HTTP is restricted to an explicitly local loopback endpoint")
        if connection.auth_method == "none" and not _loopback(endpoint.hostname):
            raise ValueError("Unauthenticated endpoints must use loopback")
        self._settings(connection)

    def _authorization(self, connection):
        if connection.auth_method == "none":
            return {}
        if self.broker is None:
            raise AuthRequired("credential_broker_unavailable")
        lease = self.broker.acquire(connection.credential_ref, connection.auth_method)
        return {"Authorization": "Bearer " + lease.access_token}

    def _session(self, call):
        identity = json.dumps([call.member_id, call.generation, call.connection.connection_id,
                               call.connection.revision], separators=(",", ":")).encode()
        return call.session_id or "reef-model-" + hashlib.sha256(identity).hexdigest()[:32]

    def open(self, call, emit, guard):
        self.validate(call.connection)
        try:
            self._authorization(call.connection)
        except AuthRequired:
            return BackendResult("auth_required", reason="credential_unavailable")
        except RefreshUnknown:
            return BackendResult("unknown", reason="credential_exchange_unconfirmed")
        return BackendResult("ready", session_id=self._session(call))

    def submit(self, call, prompt, emit, guard):
        self.validate(call.connection)
        settings = self._settings(call.connection)
        try:
            messages = []
            if type(call.history) is not tuple or type(prompt) is not str or not prompt:
                raise ValueError("Invalid conversation")
            for message in call.history:
                if (type(message) is not dict or set(message) != {"role", "content"}
                        or message["role"] not in {"system", "developer", "user", "assistant"}
                        or type(message["content"]) is not str):
                    raise ValueError("Only text conversation history is supported")
                messages.append(dict(message))
            messages.append({"role": "user", "content": prompt})
            payload = {"model": call.connection.model, "messages": messages, "stream": False,
                       settings["output_limit_field"]: settings["max_output_tokens"]}
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            if len(body) > settings["max_input_bytes"]:
                return BackendResult("failed", reason="input_budget_exceeded")
        except (ValueError, TypeError, UnicodeError):
            return BackendResult("failed", reason="invalid_text_input")
        try:
            headers = {"Content-Type": "application/json", "Accept": "application/json",
                       **self._authorization(call.connection)}
        except AuthRequired:
            return BackendResult("auth_required", reason="credential_unavailable")
        except RefreshUnknown:
            return BackendResult("unknown", reason="credential_exchange_unconfirmed")
        arguments = {"connection_id": call.connection.connection_id, "model": call.connection.model,
                     "input_bytes": len(body), "max_output_tokens": settings["max_output_tokens"]}
        try:
            if not _allowed(guard, arguments):
                return BackendResult("failed", reason="not_authorized")
            status, raw = _exchange(urlsplit(call.connection.endpoint), body, headers, settings, guard, arguments)
        except _Unavailable:
            return BackendResult("failed", reason="model_authority_unavailable")
        except _Denied:
            return BackendResult("failed", reason="not_authorized")
        except ModelStepError as error:
            return BackendResult("unknown" if error.uncertain else "failed", reason=error.reason)
        except Exception:
            return BackendResult("unknown", reason="provider_outcome_unknown")
        if status in (401, 403):
            return BackendResult("failed", reason="provider_auth_rejected")
        if 300 <= status <= 399:
            return BackendResult("failed", reason="redirect_not_followed")
        if status in (400, 404, 405, 413, 415, 422, 429):
            return BackendResult("failed", reason="provider_rejected")
        if status != 200:
            return BackendResult("unknown", reason="provider_outcome_unknown")
        try:
            document = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object,
                                  parse_constant=_invalid_number)
            choices = document["choices"]
            if type(choices) is not list or len(choices) != 1:
                raise ValueError("Unsupported choices")
            choice = choices[0]
            message = choice["message"]
            if (message.get("role") != "assistant" or message.get("tool_calls") or message.get("function_call")
                    or type(message.get("content")) is not str or choice["finish_reason"] not in {"stop", "length"}):
                raise ValueError("Unsupported completion")
            output = message["content"]
            if not output.strip() and choice["finish_reason"] == "stop":
                return BackendResult("failed", reason="model_response_empty")
            authorization = headers.get("Authorization")
            if authorization:
                output = output.replace(authorization.removeprefix("Bearer "), "[redacted]")
            usage = document.get("usage")
            if (type(usage) is dict and type(usage.get("prompt_tokens")) is int and usage["prompt_tokens"] >= 0
                    and type(usage.get("completion_tokens")) is int and usage["completion_tokens"] >= 0):
                usage = {"input_tokens": usage["prompt_tokens"], "output_tokens": usage["completion_tokens"]}
            else:
                usage = None
            # ASCII JSON is an upper bound on the manager's UTF-8 event encoding.
            offset = 0
            while offset < len(output):
                low, high = 1, min(8000, len(output) - offset)
                while low < high:
                    middle = (low + high + 1) // 2
                    event = {"kind": "output", "text": output[offset:offset + middle]}
                    if len(json.dumps(event).encode("ascii")) <= 8000:
                        low = middle
                    else:
                        high = middle - 1
                emit({"kind": "output", "text": output[offset:offset + low]})
                offset += low
            return BackendResult("completed" if choice["finish_reason"] == "stop" else "failed",
                                 session_id=self._session(call), turn_id=call.turn_id,
                                 usage=usage, reason=None if choice["finish_reason"] == "stop" else "output_truncated")
        except Exception:
            return BackendResult("unknown", reason="provider_response_unconfirmed")

    def interrupt(self, call, emit, guard):
        return BackendResult("unknown", reason="interrupt_not_supported")

    def resume(self, call, emit, guard):
        return BackendResult("unknown", reason="resume_not_supported")

    def respond(self, call, request_id, response, emit, guard):
        return BackendResult("unknown", reason="permissions_not_supported")
