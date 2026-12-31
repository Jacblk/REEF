"""Trusted configuration and the protocol adapter interface.

Configuration comes from the embedding operator, never from a member command.
Adapters must not retry uncertain effects or turn credentials into public events.
"""

from dataclasses import dataclass, field, replace
import math
import re
import sys
import threading
from urllib.parse import urlsplit

from reef.capabilities.contracts import FrameTooLarge, json_copy
from reef.capabilities import Context


CAPABILITIES = frozenset({"resume", "interrupt", "permissions", "usage", "streaming"})
TERMINAL = frozenset({"completed", "failed", "cancelled"})
STATES = TERMINAL | {"ready", "running", "waiting_permission", "auth_required", "held", "unknown"}
INCOMPLETE_STOP_REASONS = frozenset({"length", "max_tokens", "max_output_tokens", "model_context_window_exceeded",
                                     "pause_turn"})
MODEL_REQUEST_MAX_BYTES = 32 * 1024 * 1024
_DEFAULT_OUTPUT_TOKENS = 8192
_WIRE_BYTES_PER_TOKEN = 512
MODEL_RESPONSE_MAX_BYTES = _DEFAULT_OUTPUT_TOKENS * _WIRE_BYTES_PER_TOKEN


def valid_model_name(model, *, allow_slash=False):
    """Use identical spelling rules at registration, discovery and dispatch."""
    return (type(model) is str and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", model) is not None
            and ".." not in model and not model.startswith("/") and not model.endswith("/")
            and (allow_slash or "/" not in model))


def valid_api_endpoint(value, *, loopback_only=False, https_only=False):
    """A complete direct inference URL, with no credentials, query or fragment."""
    if (type(value) is not str or not 12 <= len(value) <= 200 or not value.isascii()
            or not value.isprintable() or any(char in value for char in " \\#?")):
        return False
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    if (parts.scheme not in {"http", "https"} or https_only and parts.scheme != "https"
            or not host or parts.username is not None or parts.password is not None
            or not parts.path.startswith("/") or parts.path.startswith("//")
            or value != f"{parts.scheme}://{parts.netloc}{parts.path}"):
        return False
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    if parts.netloc.lower() != authority or port == 0 or "%" in host:
        return False
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    return (not loopback_only and parts.scheme == "https" and port in (None, 443)
            and (":" in host or all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                    for label in host.split("."))))


@dataclass(frozen=True)
class ModelRequestPolicy:
    """Operator-owned limits for a single inference including any live retries."""

    first_response_seconds: float = 90
    idle_seconds: float = 90
    total_seconds: float | None = None
    max_request_bytes: int = MODEL_REQUEST_MAX_BYTES
    max_response_bytes: int | None = None
    max_retries: int = 2
    backoff_seconds: float = 1
    max_event_bytes: int | None = None
    max_result_bytes: int | None = None

    def resolved(self, output_tokens=None):
        """Freeze independent byte budgets before sending any part of a new turn."""
        if output_tokens is not None and (type(output_tokens) is not int or output_tokens < 1):
            raise ValueError("Invalid output token allowance")
        # Dense Responses SSE can spend about 184 bytes per reported token
        # on deltas, repeated output and framing. Keep headroom, but never
        # grow a limit from bytes or usage reported by the live stream.
        tokens = min(65536, max(4096, output_tokens or _DEFAULT_OUTPUT_TOKENS))
        body = self.max_response_bytes or tokens * _WIRE_BYTES_PER_TOKEN
        payload = tokens * 256
        event = self.max_event_bytes or min(payload, 8 * 1024**2)
        result = self.max_result_bytes or min(body, payload) + 4096
        return replace(self, max_response_bytes=body, max_event_bytes=min(body, event), max_result_bytes=result)

    @property
    def result_limit(self):
        # Saved turns predating automatic budgets may have only a body limit.
        # Keep their original allowance for ID, role and usage wrappers.
        if self.max_result_bytes is not None:
            return self.max_result_bytes
        if self.max_response_bytes is None:
            return self.resolved().max_result_bytes
        return min(sys.maxsize - 1, self.max_response_bytes + 4096)

    def __post_init__(self):
        for duration in (self.first_response_seconds, self.idle_seconds, self.backoff_seconds,
                         *(() if self.total_seconds is None else (self.total_seconds,))):
            if (type(duration) not in (int, float) or not .05 <= duration <= threading.TIMEOUT_MAX
                    or not math.isfinite(duration)):
                raise ValueError("Invalid inference duration")
        for size in (self.max_request_bytes,
                     *(n for n in (self.max_response_bytes, self.max_event_bytes, self.max_result_bytes) if n is not None)):
            if type(size) is not int or not 1024 <= size < sys.maxsize:
                raise ValueError("Invalid inference byte limit")
        if type(self.max_retries) is not int or not 0 <= self.max_retries < sys.maxsize:
            raise ValueError("Invalid inference retry limit")


def provider_diagnostic(value):
    """Bound original HTTP or terminal stream evidence before writing a receipt."""
    if type(value) is not dict:
        return None
    code, phase, status = value.get("code"), value.get("phase"), value.get("http_status")
    if (type(status) is not int or not (status == 200 or 400 <= status < 600)
            or phase != ("response" if status == 200 else "http_admission")
            or type(code) is not str or code not in {
                "model_quota_exhausted", "subscription_expired", "model_credential_rejected",
                "model_rate_limited", "model_access_denied", f"model_http_{status}"}):
        return None
    result = {"code": code, "phase": phase, "http_status": status}
    identifier = value.get("request_id")
    if type(identifier) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", identifier):
        result["request_id"] = identifier
    return result


_STREAM_PHASES = frozenset({
    "dns", "tcp", "tls", "send", "response_headers", "response_body", "parse", "persist"})
_STREAM_CODES = frozenset({
    "model_dns_resolution_failed", "model_connection_unavailable", "model_connection_failed",
    "model_tls_failed", "model_first_response_timeout", "model_response_timeout",
    "model_stream_interrupted", "model_stream_unconfirmed", "model_stream_invalid",
    "model_response_empty", "model_response_failed", "model_response_credential_rejected", "model_unexpected_server_tool",
    "model_response_incomplete", "model_response_too_large", "model_response_encoding_unsupported",
    "model_event_too_large", "model_result_too_large", "model_result_storage_unavailable", "model_result_withheld",
    "model_interrupted", "model_http_error", "model_permission_revoked",
    "dispatch_admission_denied", "dispatch_control_unavailable",
    "model_authority_unavailable", "model_interruption_check_unavailable"})
_STREAM_DELIVERY = frozenset({"local", "not_sent", "possibly_sent", "response_received"})
_ERROR_TYPES = frozenset({
    "Exception", "OSError", "TimeoutError", "ConnectionError", "ConnectionRefusedError",
    "ConnectionResetError", "ConnectionAbortedError", "BrokenPipeError", "PermissionError",
    "gaierror", "herror", "SSLError", "SSLEOFError", "SSLCertVerificationError",
    "SSLZeroReturnError", "SSLWantReadError", "SSLWantWriteError", "SSLSyscallError",
    "HTTPException", "RemoteDisconnected", "IncompleteRead", "BadStatusLine", "LineTooLong",
    "ValueError", "AssertionError"})


def stream_diagnostic(value):
    """Bound privacy-safe inference transport evidence. Never keep bodies or secrets."""
    if type(value) is not dict:
        return None
    code, phase, delivery = value.get("code"), value.get("phase"), value.get("delivery")
    if (type(code) is not str or code not in _STREAM_CODES
            or type(phase) is not str or phase not in _STREAM_PHASES
            or type(delivery) is not str or delivery not in _STREAM_DELIVERY):
        return None
    result = {"code": code, "phase": phase, "delivery": delivery}
    prior = provider_diagnostic({"code": value.get("prior_refusal"), "phase": "response", "http_status": 200})
    if code in {"model_stream_unconfirmed", "model_stream_invalid", "model_http_error",
                "model_response_incomplete", "model_stream_interrupted", "model_response_timeout",
                "model_response_too_large", "model_event_too_large"}:
        if prior is not None:
            result["prior_refusal"] = prior["code"]
        elif value.get("prior_refusal") == "conflict":
            result["prior_refusal"] = "conflict"
    for field, choices in (
            ("stream_issue", ("event_name_mismatch", "response_id_mismatch", "sequence_not_increasing",
                              "data_after_terminal", "unexpected_refusal", "invalid_usage_shape",
                              "invalid_token_count", "output_over_budget", "token_total_mismatch",
                              "invalid_cached_tokens", "invalid_reasoning_tokens", "invalid_safety_tokens")),
            ("terminal_seen", ("response.completed", "response.incomplete", "response.failed", "error")),
            ("reason_seen", ("max_output_tokens", "max_tokens", "content_filter")),
            ("terminal", ("response.completed", "response.incomplete", "response.failed", "error",
                          "missing", "partial", "conflict", "invalid")),
            ("terminal_reason", ("max_output_tokens", "max_tokens", "content_filter", "empty_output")),
            ("counter_state", ("verified", "missing", "invalid", "unverified"))):
        if type(value.get(field)) is str and value[field] in choices:
            result[field] = value[field]
    status = value.get("http_status")
    if type(status) is int and 100 <= status <= 599:
        result["http_status"] = status
    identifier = value.get("request_id")
    if type(identifier) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", identifier):
        result["request_id"] = identifier
    for name in ("elapsed_ms", "received_bytes", "first_byte_ms", "last_progress_ms",
                 "event_count", "timeout_ms"):
        number = value.get(name)
        if type(number) is int and 0 <= number <= 2 ** 31 - 1:
            result[name] = number
    for name in ("usage_unknown", "tool_side_effects"):
        flag = value.get(name)
        if type(flag) is bool:
            result[name] = flag
    operation = value.get("operation_id")
    if type(operation) is str and re.fullmatch(r"[0-9a-f]{32}", operation):
        result["operation_id"] = operation
    model = value.get("model")
    if type(model) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", model):
        result["model"] = model
    cancel = value.get("cancel_source")
    if cancel in {"interrupt", "deadline", "guard"}:
        result["cancel_source"] = cancel
    error_type = value.get("error_type")
    if type(error_type) is str and error_type in _ERROR_TYPES:
        result["error_type"] = error_type
    errno = value.get("errno")
    if type(errno) is int and -(2 ** 31) <= errno < 2 ** 31:
        result["errno"] = errno
    return result


class ModelStepError(Exception):
    """Sanitized model failure, distinguishing rejection from uncertain dispatch."""

    def __init__(self, reason, *, uncertain=False, delivery=None):
        if type(reason) is not str or re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
            raise ValueError("Model failure reasons must be safe codes")
        if type(uncertain) is not bool:
            raise ValueError("Invalid model uncertainty")
        super().__init__(reason)
        if delivery not in {None, "local", "not_sent", "possibly_sent", "response_received"}:
            raise ValueError("Invalid model delivery evidence")
        self.delivery = delivery or ("possibly_sent" if uncertain else None)
        self.reason, self.uncertain = reason, uncertain


def usage_counters(usage):
    """Return reported counters, {} for absent usage, or None for malformed usage."""
    if usage is None:
        return {}
    if (type(usage) is not dict or not usage.keys() <= {"input_tokens", "output_tokens"}
            or any(type(value) is not int or value < 0 for value in usage.values())):
        return None
    return dict(usage)


def result_failure(reason, result):
    """Keep bounded completion evidence without releasing the observed content."""
    error = ModelStepError(reason, delivery="response_received")
    usage = result.get("usage") if type(result) is dict else None
    counters = usage_counters(usage)
    if usage is not None and counters is not None and all(n < 2**63 for n in counters.values()):
        error.confirmed_usage = counters
    complete = getattr(error, "confirmed_usage", {}).keys() == {"input_tokens", "output_tokens"}
    error.stream_observation = {"code": error.reason, "phase": "parse" if reason == "model_result_withheld" else "persist",
        "delivery": error.delivery, "usage_unknown": not complete,
        "tool_side_effects": False}
    return error


def copy_model_result(result, limit):
    """Bound a completed observation independently of its wire representation."""
    try:
        return json_copy(result, limit)
    except FrameTooLarge:
        raise result_failure("model_result_too_large", result) from None


class ModelRequestBlocked(ModelStepError):
    """A trusted adapter stopped before sending. Hold the turn without charging a step."""

    def __init__(self, reason):
        super().__init__(reason, delivery="not_sent")


class ClientPreflightInterrupted(ModelRequestBlocked):
    """A temporary client transport loss before any member input was handed off."""

    @classmethod
    def check(cls, error, reason, *, sent, interrupted):
        if not sent and isinstance(error, (ConnectionError, TimeoutError)) and not interrupted():
            raise cls(reason) from None


@dataclass(frozen=True)
class InputBudgetPolicy:
    """Trusted request admission, separate from the compaction trigger.

    By default local counting conservatively charges UTF-8 bytes and explicit
    protocol framing. A trusted caller can calibrate ASCII accounting without
    changing the transport byte cap. The output allowance must also be
    enforced by the selected transport. Unknown provider capacity is never
    established by this operator-supplied policy.
    """

    context_window_tokens: int
    response_allowance_tokens: int
    max_input_tokens: int | None = None
    protocol_overhead_tokens: int = 256
    ascii_bytes_per_token: int = 1

    def __post_init__(self):
        if (type(self.context_window_tokens) is not int
                or not 512 <= self.context_window_tokens <= 100000000
                or type(self.response_allowance_tokens) is not int
                or not 1 <= self.response_allowance_tokens < self.context_window_tokens
                or type(self.protocol_overhead_tokens) is not int
                or not 0 <= self.protocol_overhead_tokens <= self.context_window_tokens
                or type(self.ascii_bytes_per_token) is not int or not 1 <= self.ascii_bytes_per_token <= 4
                or self.max_input_tokens is not None and (type(self.max_input_tokens) is not int
                    or not 1 <= self.max_input_tokens <= self.context_window_tokens)):
            raise ValueError("Invalid trusted input budget")

    @property
    def usable_tokens(self):
        return min(self.max_input_tokens or self.context_window_tokens,
                   self.context_window_tokens - self.response_allowance_tokens)


@dataclass(frozen=True)
class ContextCompactionPolicy:
    """Trusted model token window, separate from transport and task budgets."""

    context_window_tokens: int
    auto_compact_token_limit: int | None = None
    effective_context_window_percent: int = 95
    max_input_tokens: int | None = None
    retained_history_tokens: int = 20000

    def __post_init__(self):
        if (type(self.context_window_tokens) is not int or not 512 <= self.context_window_tokens <= 100000000
                or type(self.effective_context_window_percent) is not int
                or not 50 <= self.effective_context_window_percent <= 100
                or type(self.retained_history_tokens) is not int
                or not 1 <= self.retained_history_tokens <= 100000000):
            raise ValueError("Invalid context compaction policy")
        for value in (self.auto_compact_token_limit, self.max_input_tokens):
            if value is not None and (type(value) is not int or not 1 <= value <= self.context_window_tokens):
                raise ValueError("Invalid model context token limit")

    @property
    def usable_tokens(self):
        return min(self.context_window_tokens * self.effective_context_window_percent // 100,
                   self.max_input_tokens or self.context_window_tokens)

    @property
    def trigger_tokens(self):
        return min(self.context_window_tokens * 9 // 10, self.usable_tokens,
                   self.auto_compact_token_limit or self.context_window_tokens,
                   self.max_input_tokens * 95 // 100 if self.max_input_tokens else self.context_window_tokens)


@dataclass(frozen=True)
class BrainConnection:
    connection_id: str
    revision: int
    provider: str
    auth_method: str
    credential_ref: str | None
    protocol: str
    protocol_version: str
    execution_kind: str
    location: str
    model: str = ""
    endpoint: str = ""
    options: dict = field(default_factory=dict, repr=False)
    capabilities: tuple = ()

    def __post_init__(self):
        for value in (self.connection_id, self.provider, self.protocol, self.protocol_version):
            if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value) is None:
                raise ValueError("Invalid connection identifier")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("Invalid connection revision")
        if self.auth_method not in {"api_credentials", "oauth", "none"}:
            raise ValueError("Unsupported authentication method")
        if self.location not in {"local", "remote"} or self.execution_kind not in {"reef_loop", "external_runtime"}:
            raise ValueError("Invalid execution configuration")
        if self.auth_method == "none":
            if self.credential_ref is not None or self.location != "local":
                raise ValueError("Unauthenticated connections must be explicitly local")
        elif type(self.credential_ref) is not str or not self.credential_ref or len(self.credential_ref) > 200:
            raise ValueError("A credential reference is required")
        if type(self.capabilities) is not tuple or not set(self.capabilities) <= CAPABILITIES:
            raise ValueError("Invalid capability declaration")
        if type(self.model) is not str or len(self.model) > 200 or type(self.endpoint) is not str:
            raise ValueError("Invalid model or endpoint")
        object.__setattr__(self, "options", json_copy(self.options, 8192))

    def public(self):
        result = {"connection_id": self.connection_id, "revision": self.revision,
                "provider": self.provider, "auth_method": self.auth_method,
                "protocol": self.protocol, "protocol_version": self.protocol_version,
                "execution_kind": self.execution_kind, "location": self.location,
                "model": self.model, "capabilities": list(self.capabilities)}
        if "reasoning_effort" in self.options:
            result["reasoning_effort"] = self.options["reasoning_effort"]
        return result


@dataclass(frozen=True)
class BackendCall:
    connection: BrainConnection
    member_id: str
    generation: int
    session_id: str | None
    turn_id: str | None
    operation_id: str
    history: tuple = ()
    # Trusted caller context supplied by BrainManager, never parsed from model text.
    context: Context | None = None
    # Stable Reef identity remains available when a runtime has no native turn ID.
    original_operation_id: str | None = None
    memory_topics: tuple = ()
    memory_input_bytes: int | None = None
    # The harness pins the trusted byte envelope for disclosure checks during this turn.
    request_limit_bytes: int = MODEL_REQUEST_MAX_BYTES
    # Bound by the original trusted projection, including any combined wake.
    memory_wake_sources: tuple | None = None


@dataclass(frozen=True)
class BackendResult:
    state: str
    session_id: str | None = None
    turn_id: str | None = None
    usage: dict | None = None
    reason: str | None = None
    # Controls may fail without stopping the original turn. Only adapter evidence
    # about that original turn may reconcile its state.
    confirms_turn: bool = False
    provider_observation: dict | None = None

    def __post_init__(self):
        if self.state not in STATES:
            raise ValueError("Invalid backend state")
        if type(self.confirms_turn) is not bool:
            raise ValueError("Invalid original-turn evidence")
        if self.provider_observation is not None and provider_diagnostic(self.provider_observation) != self.provider_observation:
            raise ValueError("Invalid provider observation")
        for value in (self.session_id, self.turn_id):
            if value is not None and (type(value) is not str or not value or len(value) > 200):
                raise ValueError("Invalid backend reference")
        if self.reason is not None and (type(self.reason) is not str or
                re.fullmatch(r"[a-z0-9_]{1,100}", self.reason) is None):
            raise ValueError("Reasons must be safe codes")
        if self.usage is not None:
            if (type(self.usage) is not dict or set(self.usage) - {"input_tokens", "output_tokens"}
                    or any(type(v) is not int or v < 0 for v in self.usage.values())):
                raise ValueError("Invalid usage")


class LegacyRequestLimits(ValueError):
    """A formerly valid route can identify saved work but cannot start a new turn."""


class ProtocolRegistry:
    """Explicit trusted registrations; no import-by-name or vendor switches."""

    def __init__(self):
        self._adapters = {}

    def register(self, protocol, version, execution_kind, adapter):
        key = (protocol, version, execution_kind)
        if key in self._adapters:
            raise ValueError("Duplicate protocol registration")
        self._adapters[key] = adapter

    def resolve(self, connection, *, recovery=False):
        adapter = self._adapters.get((connection.protocol, connection.protocol_version, connection.execution_kind))
        if adapter is None:
            raise ValueError("Unregistered protocol")
        try:
            adapter.validate(connection)
        except LegacyRequestLimits:
            if not recovery:
                raise
        if not set(connection.capabilities) <= set(adapter.capabilities):
            raise ValueError("Unsupported connection capabilities")
        return adapter
