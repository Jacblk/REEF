"""Bounded, non-streaming text turns over the Chat Completions protocol.

The trusted connection supplies the complete endpoint and credential reference.
Provider names are descriptive; protocol behavior never switches on a vendor.
The embedding Reef coordinator owns session history and durable operation claims.
This adapter performs one request, without redirects, retries, or automatic login.
"""

import hashlib
import http.client
import ipaddress
import json
import math
import queue
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from reef.brains._impl.auth import AuthRequired, RefreshUnknown
from reef.brains.contracts import BackendResult, MODEL_REQUEST_MAX_BYTES, ModelStepError
from reef.capabilities.contracts import json_copy


class _Denied(Exception):
    pass


def _allowed(guard, arguments):
    try:
        return guard("model_request", arguments) is True
    except Exception:
        return False


def _payload_guard(guard, *, model, endpoint, input_items, tools,
                   request_bytes=None, max_output_tokens=None):
    """Opt in to exact serializer output without changing legacy callables."""
    try:
        bind = getattr(guard, "for_request", None)
        complete = bind is not None
        if bind is None:
            bind = getattr(guard, "for_payload", None)
        if bind is None:
            return guard
        payload = json_copy({"input_items": input_items, "tools": tools}, MODEL_REQUEST_MAX_BYTES)
        if complete:
            payload.update(request_bytes=request_bytes, max_output_tokens=max_output_tokens)
        bound = bind(model=model, endpoint=endpoint, **payload)
        if not callable(bound):
            raise ValueError("A concrete payload guard must be callable")
        return bound
    except Exception:
        raise ModelStepError("model_permission_revoked") from None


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


def _refusal_reason(error):
    """Accept one unambiguous structured reason, never raw diagnostic text."""
    if type(error) is not dict:
        return None
    reasons = set()
    for field in ("code", "type", "status"):
        code = error.get(field)
        reason = _PROVIDER_REFUSALS.get(code.lower()) if type(code) is str else None
        if reason is not None:
            reasons.add(reason)
    return reasons.pop() if len(reasons) == 1 else None


def _refusal_error(reason):
    if reason == "model_credential_rejected":
        return AuthRequired(reason)
    return ModelStepError(reason or "model_response_failed")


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
        raise ModelStepError("model_access_denied")
    if status == 429:
        raise ModelStepError("model_rate_limited")
    raise ModelStepError(f"model_http_{status}", uncertain=status >= 500)


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _resolve(host, port, remaining):
    """Bound DNS waiting; a late daemon resolver cannot send the model request."""
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except Exception:
            result.put(None)

    threading.Thread(target=resolve, daemon=True).start()
    addresses = result.get(timeout=max(.001, remaining))
    if not addresses:
        raise OSError("Endpoint resolution failed")
    return addresses[0]


def _exchange(endpoint, body, headers, settings, guard, guard_arguments, *, method="POST", interrupted=None,
              read_error_body=False, response_info=None, stop_body=None):
    """One bounded socket attempt; the watchdog also bounds slow response headers."""
    deadline = time.monotonic() + settings["timeout_seconds"]
    family, kind, protocol, _, address = _resolve(endpoint.hostname, endpoint.port or
                                                  (443 if endpoint.scheme == "https" else 80),
                                                  deadline - time.monotonic())
    if (endpoint.scheme == "http" or _loopback(endpoint.hostname)) and not ipaddress.ip_address(address[0]).is_loopback:
        raise ValueError("Local endpoint resolved outside loopback")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Request deadline exceeded")
    state = {"socket": None, "expired": False}
    lock = threading.Lock()

    def expire():
        with lock:
            state["expired"] = True
            current = state["socket"]
            if current is not None:
                try:
                    current.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                current.close()

    def track(current):
        with lock:
            if state["expired"] or time.monotonic() >= deadline:
                current.close()
                raise TimeoutError("Request deadline exceeded")
            state["socket"] = current
        return current

    watchdog = threading.Timer(remaining, expire)
    watchdog.daemon = True
    watchdog.start()
    finished = threading.Event()

    def watch_interruption():
        while not finished.wait(.05):
            if interrupted():
                expire()
                return

    if interrupted is not None:
        threading.Thread(target=watch_interruption, daemon=True).start()
    connection = None
    try:
        transport = track(socket.socket(family, kind, protocol))
        transport.settimeout(max(.001, deadline - time.monotonic()))
        transport.connect(address)
        if endpoint.scheme == "https":
            transport = track(ssl.create_default_context().wrap_socket(
                transport, server_hostname=endpoint.hostname, do_handshake_on_connect=False))
            transport.do_handshake()
        if not _allowed(guard, guard_arguments):
            raise _Denied()
        if time.monotonic() >= deadline:
            raise TimeoutError("Request deadline exceeded")
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port)
        connection.sock = transport
        # HTTPConnection receives the already connected (and, for HTTPS, verified) socket.
        connection.request(method, endpoint.path or "/", body=body, headers=headers)
        response = connection.getresponse()
        if response_info is not None:
            response_info.update(status=response.status, request_id=response.getheader("x-request-id"))
        if response.status != 200 and not read_error_body:
            return response.status, b""
        if response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Unsupported response compression")
        limit = settings["max_response_bytes"]
        if response.length is not None and response.length > limit:
            raise ValueError("Response limit exceeded")
        chunks = []
        total = 0
        terminal = False
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Request deadline exceeded")
            chunk = response.read1(min(65536, limit + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("Response limit exceeded")
            chunks.append(chunk)
            if stop_body is not None and stop_body(chunk):
                terminal = True
                break
        if (not terminal and response.length not in (None, 0)) or state["expired"]:
            raise ValueError("Incomplete response")
        return response.status, b"".join(chunks)
    finally:
        finished.set()
        watchdog.cancel()
        if connection is not None:
            connection.close()
        with lock:
            if state["socket"] is not None:
                state["socket"].close()


class ChatCompletionsBackend:
    """A shared protocol implementation for an explicitly configured text loop."""

    capabilities = frozenset({"usage"})

    def __init__(self, broker=None):
        self.broker = broker

    def _settings(self, connection):
        settings = {"timeout_seconds": 30, "max_response_bytes": 1048576,
                    "max_input_bytes": 65536, "max_output_tokens": 512,
                    "output_limit_field": "max_completion_tokens"}
        if type(connection.options) is not dict or set(connection.options) - set(settings):
            raise ValueError("Unsupported text protocol options")
        settings.update(connection.options)
        timeout = settings["timeout_seconds"]
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not .05 <= timeout <= 120:
            raise ValueError("Invalid request timeout")
        for key, maximum in (("max_response_bytes", 8388608), ("max_input_bytes", 1048576),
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
        if not _allowed(guard, arguments):
            return BackendResult("failed", reason="not_authorized")
        try:
            status, raw = _exchange(urlsplit(call.connection.endpoint), body, headers, settings, guard, arguments)
        except _Denied:
            return BackendResult("failed", reason="not_authorized")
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
