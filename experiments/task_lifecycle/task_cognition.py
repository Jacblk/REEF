"""One bounded candidate under an exact, separately approved disclosure grant.

The grant directory is global to the grant, not a disposable per-run directory.
An exclusive reservation survives uncertainty and never replenishes itself.
Construction is trusted embedding code; Context is not authentication.
"""

from contextlib import ExitStack, contextmanager
import base64
from hashlib import sha256
from http.client import HTTPResponse
import json
import os
from pathlib import Path
import re
import signal
import socket
import ssl
import stat
import time

from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy, validate_fields


HOST = "api.deepseek.com"
ROUTE = "/chat/completions"
MODEL = "deepseek-flash"
MODEL_VERSION = "DeepSeek-V4.1-Flash-1017"
INPUT_LIMIT = 4096
OUTPUT_LIMIT = 128
INPUT_RATE_NUSD = 300
OUTPUT_RATE_NUSD = 1200
MAX_RESPONSE_BYTES = 16384
PROJECTION = {"measurements": [17, 29], "allowed_operations": ["compare", "sum"]}
SUBMIT_FIELDS = {
    "task_id": Field(str, pattern="[0-9a-f]{32}"),
    "fixture_sha256": Field(str, pattern="[0-9a-f]{64}"),
    "source_sha256": Field(str, pattern="[0-9a-f]{64}"),
    "rule_sha256": Field(str, pattern="[0-9a-f]{64}"),
    "projection": Field(dict, max_length=2),
}
RESULT_FIELDS = {
    "state": Field(str, choices=("candidate",)), "operation_id": Field(str, pattern="[0-9a-f]{32}"),
    "candidate": Field(str, max_length=1024), "provenance": Field(dict), "usage": Field(dict),
}
_PROFILES = {
    "DeepSeek": {"provider": "DeepSeek", "host": HOST, "route": ROUTE,
                 "model": MODEL, "model_version": MODEL_VERSION,
                 "input_rate_nusd": INPUT_RATE_NUSD, "output_rate_nusd": OUTPUT_RATE_NUSD,
                 "spending_limit_nusd": 2_000_000,
                 "input_bound_basis": "exact-ascii-projection-with-reviewed-provider-template"},
    "OpenAI": {"provider": "OpenAI", "host": "api.openai.com", "route": "/v1/chat/completions",
               # The published identifier is an alias, not an immutable snapshot.
               "model": "gpt-6-luna", "model_version": "gpt-6-luna",
               # Reserve the highest published short-context input/cache-write
               # rate; no cache discount or alternate service tier is assumed.
               "input_rate_nusd": 250, "output_rate_nusd": 500,
               "spending_limit_nusd": 10_000_000,
               "input_bound_basis": "exact-ascii-projection-with-conservative-chat-framing"},
}


def provider_profile(provider):
    """Return one fixed reviewed profile; this does not select a fallback."""
    if type(provider) is not str or provider not in _PROFILES:
        raise ValueError("Unsupported bounded provider")
    return dict(_PROFILES[provider])


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def validate_projection(projection):
    if (type(projection) is not dict or set(projection) != set(PROJECTION)
            or type(projection["measurements"]) is not list
            or any(type(value) is not int for value in projection["measurements"])
            or projection != PROJECTION):
        raise ValueError("Projection differs from the bounded synthetic fixture")


def request_body(projection, model=None, output_tokens=OUTPUT_LIMIT, *, provider="DeepSeek"):
    """Only these synthetic values and the fixed instruction leave the host."""
    validate_projection(projection)
    profile = provider_profile(provider)
    model = profile["model"] if model is None else model
    if model != profile["model"] or output_tokens != OUTPUT_LIMIT:
        raise ValueError("Unsupported bounded provider configuration")
    prompt = ('Choose one operation for the synthetic measurements. Return only JSON '
              'with exactly one field, for example {"operation":"compare"}. '
              'Supported operations are compare and sum. Do not return code or instructions. '
              'Synthetic input: ' + canonical(projection).decode("ascii"))
    if provider == "OpenAI":
        # The fixed text is below 512 ASCII bytes. Reserve 4096 input tokens,
        # including conservative chat framing, and validate returned usage.
        # This is not a verified tokenizer count or a provider-side input cap.
        if len(prompt.encode("ascii")) > 512:
            raise ValueError("Prompt exceeds the reviewed ASCII bound")
        # OpenAI rejects tool_choice when no tools are supplied. Omitting both
        # keeps this request text-only, with no callable tool definitions.
        return canonical({"model": model, "messages": [{"role": "user", "content": prompt}],
                          "max_completion_tokens": output_tokens, "reasoning_effort": "none",
                          "stream": False, "store": False, "service_tier": "default"})
    # The published V4.1 non-thinking, single-user encoding consists of this
    # content plus four control tokens. UTF-8 bytes conservatively bound its
    # byte-level tokenization; no tools, images, schema prompt, or history exists.
    rendered = "<｜begin▁of▁sentence｜><｜User｜>" + prompt + "<｜Assistant｜></think>"
    if len(rendered.encode("utf-8")) > INPUT_LIMIT:
        raise ValueError("Prompt exceeds the reserved input token bound")
    return canonical({"model": model, "messages": [{"role": "user", "content": prompt}],
                      "max_tokens": output_tokens, "thinking": {"type": "disabled"},
                      "stream": False, "tool_choice": "none"})


def draft_grant(scope, *, task_id, fixture_sha256, source_sha256, rule_sha256,
                projection, grant_id, not_before, expires_at, retain_until, provider="DeepSeek"):
    """Prepare reviewable terms, without creating disclosure/spending authority."""
    args = {"task_id": task_id, "fixture_sha256": fixture_sha256,
            "source_sha256": source_sha256, "rule_sha256": rule_sha256, "projection": projection}
    SubmitSpec("", SUBMIT_FIELDS).validate(args)
    result = {
        "format": "reef-task-cognition-grant-v1", "grant_id": grant_id, "principal": "B", "scope": scope,
        **json_copy(args), **provider_profile(provider), "authorized": False, "approval_ref": "pending",
        "request_sha256": sha256(request_body(projection, provider=provider)).hexdigest(),
        "not_before": not_before, "expires_at": expires_at, "retain_until": retain_until,
        "max_calls": 1, "input_token_limit": INPUT_LIMIT, "output_token_limit": OUTPUT_LIMIT,
        "pricing_verified_at": not_before, "pricing_expires_at": expires_at,
        "rights": {name: True for name in ("read", "disclose", "execute", "spend", "retain")},
        "timeout_seconds": 35, "response_byte_limit": MAX_RESPONSE_BYTES,
    }
    validate_grant(result)
    return result


def validate_grant(grant):
    if type(grant) is not dict:
        raise ValueError("Grant must be a bounded record")
    profile = provider_profile(grant.get("provider"))
    fields = {
        **SUBMIT_FIELDS, "format": Field(str, choices=("reef-task-cognition-grant-v1",)),
        "grant_id": Field(str, pattern="[0-9a-f]{32}"), "principal": Field(str, choices=("B",)),
        "scope": Field(str, max_length=128), "provider": Field(str, choices=(profile["provider"],)),
        "host": Field(str, choices=(profile["host"],)), "route": Field(str, choices=(profile["route"],)),
        "model": Field(str, choices=(profile["model"],)), "model_version": Field(str, choices=(profile["model_version"],)),
        "authorized": Field(bool), "approval_ref": Field(str, max_length=256),
        "request_sha256": Field(str, pattern="[0-9a-f]{64}"),
        "not_before": Field(int, minimum=0), "expires_at": Field(int, minimum=1),
        "retain_until": Field(int, minimum=1), "max_calls": Field(int, minimum=0, maximum=1),
        "input_token_limit": Field(int, minimum=0, maximum=INPUT_LIMIT),
        "output_token_limit": Field(int, minimum=0, maximum=OUTPUT_LIMIT),
        "spending_limit_nusd": Field(int, minimum=0, maximum=profile["spending_limit_nusd"]),
        "input_rate_nusd": Field(int, choices=(profile["input_rate_nusd"],)),
        "output_rate_nusd": Field(int, choices=(profile["output_rate_nusd"],)),
        "pricing_verified_at": Field(int, minimum=0), "pricing_expires_at": Field(int, minimum=1),
        "rights": Field(dict, max_length=5), "timeout_seconds": Field(int, choices=(35,)),
        "response_byte_limit": Field(int, choices=(MAX_RESPONSE_BYTES,)),
        "input_bound_basis": Field(str, choices=(profile["input_bound_basis"],)),
    }
    validate_fields(fields, grant)
    validate_projection(grant["projection"])
    validate_fields({name: Field(bool) for name in ("read", "disclose", "execute", "spend", "retain")},
                    grant["rights"])
    if (not grant["scope"].strip() or not grant["approval_ref"].strip()
            or grant["not_before"] >= grant["expires_at"]
            or grant["expires_at"] > grant["retain_until"]
            or grant["retain_until"] - grant["not_before"] > 31 * 86400
            or grant["pricing_verified_at"] > grant["pricing_expires_at"]
            or grant["pricing_expires_at"] - grant["pricing_verified_at"] > 86400
            or grant["request_sha256"] != sha256(request_body(grant["projection"], provider=grant["provider"])).hexdigest()):
        raise ValueError("Invalid grant validity, retention, or request binding")


class SubmitSpec(CommandSpec):
    def validate(self, arguments):
        super().validate(arguments)
        validate_projection(arguments["projection"])


def validate_candidate(text):
    """Called by the guest workflow after recovery; never executes model text."""
    if type(text) is not str or not 0 < len(text.encode("utf-8")) <= 1024:
        raise ValueError("Candidate is empty or oversized")
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate candidate field")
            value[key] = item
        return value
    value = json.loads(text, object_pairs_hook=unique)
    validate_fields({"operation": Field(str, choices=("compare", "sum"))}, value)
    return value


def _sync_directory(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write_once(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    _sync_directory(path.parent)


def _read(path):
    raw = path.read_bytes()
    if len(raw) > 32768:
        raise ValueError("Oversized retained cognition record")
    return json.loads(raw)


class CognitionBackend:
    """Durable grant consumption and original result lookup, without retry."""

    @staticmethod
    def provision(grants_root, grant):
        validate_grant(grant)
        root = Path(grants_root).resolve(strict=True)
        folder = root / grant["grant_id"]
        folder.mkdir(mode=0o700)
        _sync_directory(root)
        _write_once(folder / "grant.json", canonical(grant))
        return folder

    def __init__(self, folder, *, sender, authorize, now=time.time):
        self.folder = Path(folder).absolute()
        self.sender, self.authorize, self.now = sender, authorize, now
        if not callable(sender) or not callable(authorize) or not callable(now):
            raise ValueError("Trusted sender, authority, and clock bindings required")

    def _grant(self):
        info = self.folder.lstat()
        if (not stat.S_ISDIR(info.st_mode) or self.folder.resolve() != self.folder
                or (os.name == "posix" and (info.st_uid != os.geteuid()
                                            or stat.S_IMODE(info.st_mode) != 0o700))):
            raise ValueError("Grant directory ownership or permissions differ")
        grant = _read(self.folder / "grant.json")
        validate_grant(grant)
        if self.folder.name != grant["grant_id"]:
            raise ValueError("Grant directory must use the globally stable grant ID")
        return grant

    def _allowed(self, context, grant, phase):
        if (context.principal != grant["principal"] or context.scope != grant["scope"]
                or self.now() >= grant["retain_until"] or not grant["rights"]["retain"]):
            return False
        try:
            return self.authorize(context, json_copy(grant), phase) is True
        except Exception:
            return False

    @staticmethod
    def _unknown(reason):
        return Outcome("unknown", reason=reason)

    def lookup(self, context, operation_id):
        grant = self._grant()
        if not self._allowed(context, grant, "lookup"):
            return Outcome("rejected", reason="not_authorized")
        reservation_path = self.folder / "reservation.json"
        if not reservation_path.exists():
            return self._unknown("operation_not_found")
        try:
            reservation = _read(reservation_path)
            if reservation["operation_id"] != operation_id:
                return self._unknown("operation_not_found")
            if (reservation["grant_sha256"] != digest(grant)
                    or reservation["request_sha256"] != grant["request_sha256"]
                    or reservation["arguments_sha256"] != digest({key: grant[key] for key in SUBMIT_FIELDS})
                    or reservation["principal"] != context.principal or reservation["scope"] != context.scope
                    or (self.folder / "request-body.raw").read_bytes() != request_body(grant["projection"], provider=grant["provider"])):
                return self._unknown("reservation_binding_mismatch")
            outcome = _read(self.folder / "outcome.json")
            if (outcome["operation_id"] != operation_id
                    or outcome["reservation_sha256"] != digest(reservation)):
                return self._unknown("outcome_binding_mismatch")
            if outcome["status"] == "unknown":
                return self._unknown(outcome["reason"])
            result = outcome["result"]
            validate_fields(RESULT_FIELDS, result)
            raw = (self.folder / "provider-response.json").read_bytes()
            response_sha = sha256(raw).hexdigest()
            expected = self._candidate(json.loads(raw), operation_id, grant, response_sha)
            if expected != result:
                return self._unknown("provider_evidence_mismatch")
            return Outcome("known", result)
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return self._unknown("reserved_without_verified_outcome")

    def submit(self, context, arguments, operation_id):
        SubmitSpec("", SUBMIT_FIELDS).validate(arguments)
        if type(operation_id) is not str or re.fullmatch("[0-9a-f]{32}", operation_id) is None:
            return Outcome("rejected", reason="invalid_operation")
        grant = self._grant()
        if not self._allowed(context, grant, "reservation"):
            return Outcome("rejected", reason="not_authorized")
        if any(arguments[name] != grant[name] for name in SUBMIT_FIELDS):
            return Outcome("rejected", reason="grant_binding_mismatch")
        reservation_path = self.folder / "reservation.json"
        if reservation_path.exists():
            try:
                reservation = _read(reservation_path)
                if reservation["operation_id"] != operation_id:
                    return Outcome("rejected", reason="call_allowance_exhausted")
                if reservation["arguments_sha256"] != digest(arguments):
                    return Outcome("rejected", reason="operation_conflict")
            except (ValueError, KeyError, TypeError):
                return self._unknown("incomplete_reservation")
            return self.lookup(context, operation_id)
        if set(path.name for path in self.folder.iterdir()) != {"grant.json"}:
            return self._unknown("reservation_evidence_missing")
        now = self.now()
        if (not grant["authorized"] or not all(grant["rights"].values())
                or not grant["not_before"] <= now < grant["expires_at"]
                or not grant["pricing_verified_at"] <= now < grant["pricing_expires_at"]):
            return Outcome("rejected", reason="grant_not_active")
        reserved_cost = INPUT_LIMIT * grant["input_rate_nusd"] + OUTPUT_LIMIT * grant["output_rate_nusd"]
        if grant["max_calls"] < 1:
            return Outcome("rejected", reason="call_allowance_exhausted")
        if grant["input_token_limit"] < INPUT_LIMIT or grant["output_token_limit"] < OUTPUT_LIMIT:
            return Outcome("rejected", reason="token_allowance_exhausted")
        if grant["spending_limit_nusd"] < reserved_cost:
            return Outcome("rejected", reason="spending_allowance_exhausted")
        body = request_body(arguments["projection"], provider=grant["provider"])
        reservation = {"operation_id": operation_id, "grant_sha256": digest(grant),
                       "arguments_sha256": digest(arguments), "request_sha256": sha256(body).hexdigest(),
                       "principal": context.principal, "scope": context.scope,
                       "guest_boot": context.guest_boot, "reserved_at": now, "calls": 1,
                       "input_tokens": INPUT_LIMIT, "output_tokens": OUTPUT_LIMIT,
                       "spending_nusd": reserved_cost}
        try:
            _write_once(reservation_path, canonical(reservation))
        except FileExistsError:
            return self.lookup(context, operation_id)
        try:
            _write_once(self.folder / "request-body.raw", body)
            if not self._send_allowed(context, grant):
                raise PermissionError("Send authority is no longer current")
            def record(event, values):
                if event not in ("tls", "send-enter", "send-return", "response-headers", "response-body",
                                 "network-diagnostics"):
                    raise ValueError("Unsupported sender evidence event")
                if event == "send-enter" and not self._send_allowed(context, grant):
                    raise PermissionError("Send authority is no longer current")
                if event == "response-body":
                    validate_fields({"body_base64": Field(str, max_length=22000)}, values)
                    raw = base64.b64decode(values["body_base64"], validate=True)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise ValueError("Oversized provider evidence")
                    _write_once(self.folder / "response-body.raw", raw)
                else:
                    _write_once(self.folder / (event + ".json"), canonical(json_copy(values, 4096)))
            response = self.sender(body, json_copy(grant), record)
            raw = canonical(json_copy(response, MAX_RESPONSE_BYTES))
            _write_once(self.folder / "provider-response.json", raw)
            result = self._candidate(response, operation_id, grant, sha256(raw).hexdigest())
            outcome = {"status": "known", "result": result}
        except Exception as error:
            # Exception messages may contain headers or secrets; retain only type.
            outcome = {"status": "unknown", "reason": "provider_" + type(error).__name__}
        _write_once(self.folder / "outcome.json", canonical({**outcome, "operation_id": operation_id,
                                                             "reservation_sha256": digest(reservation)}))
        return self.lookup(context, operation_id)

    def _send_allowed(self, context, grant):
        current = self._grant()
        now = self.now()
        return (current == grant and grant["authorized"] and all(grant["rights"].values())
                and grant["not_before"] <= now < grant["expires_at"]
                and grant["pricing_verified_at"] <= now < grant["pricing_expires_at"]
                and self._allowed(context, grant, "send"))

    @staticmethod
    def _candidate(response, operation_id, grant, response_sha):
        choice, = response["choices"]
        message, usage = choice["message"], response["usage"]
        names = ("prompt_tokens", "completion_tokens", "total_tokens")
        counts = {name: usage[name] for name in names}
        models = ((MODEL, MODEL_VERSION, MODEL_VERSION.lower()) if grant["provider"] == "DeepSeek"
                  else (grant["model"],))
        if (any(type(value) is not int or value < 0 for value in counts.values())
                or counts["prompt_tokens"] > INPUT_LIMIT or counts["completion_tokens"] > OUTPUT_LIMIT
                or counts["total_tokens"] != counts["prompt_tokens"] + counts["completion_tokens"]
                or response["model"] not in models
                or type(response["id"]) is not str or not 0 < len(response["id"]) <= 128
                or choice["finish_reason"] != "stop" or message["role"] != "assistant"
                or message.get("tool_calls") or message.get("server_tool_calls") or message.get("reasoning_content")
                or message.get("function_call") or message.get("refusal") not in (None, "")
                or type(message["content"]) is not str or len(message["content"].encode("utf-8")) > 1024):
            raise ValueError("Provider completion or usage is outside the grant")
        cost_bound = counts["prompt_tokens"] * grant["input_rate_nusd"] + counts["completion_tokens"] * grant["output_rate_nusd"]
        if cost_bound > grant["spending_limit_nusd"]:
            raise ValueError("Provider usage exceeds the reserved spending allowance")
        if grant["provider"] == "OpenAI":
            if response.get("service_tier") != "default":
                raise ValueError("Provider did not return the reviewed service tier")
            _openai_usage_details(usage, counts)
        return {"state": "candidate", "operation_id": operation_id, "candidate": message["content"],
                "provenance": {"grant_id": grant["grant_id"], "request_sha256": grant["request_sha256"],
                               "provider_id": response["id"], "provider_model": response["model"],
                               "response_sha256": response_sha}, "usage": counts}


def _openai_usage_details(usage, counts):
    """Reject modality, reasoning, and prediction charges outside this text plan."""
    allowed = {
        "prompt_tokens_details": {"cached_tokens", "cache_write_tokens", "audio_tokens", "image_tokens", "text_tokens"},
        "completion_tokens_details": {"reasoning_tokens", "audio_tokens", "accepted_prediction_tokens",
                                      "rejected_prediction_tokens", "text_tokens"},
    }
    for name, fields in allowed.items():
        details = usage.get(name, {})
        maximum = counts["prompt_tokens" if name == "prompt_tokens_details" else "completion_tokens"]
        if (type(details) is not dict or set(details) - fields
                or any(type(value) is not int or not 0 <= value <= maximum for value in details.values())):
            raise ValueError("Provider token details exceed the reviewed profile")
        zero = fields - ({"cached_tokens", "cache_write_tokens", "text_tokens"}
                         if name == "prompt_tokens_details" else {"text_tokens"})
        if any(details.get(key, 0) != 0 for key in zero):
            raise ValueError("Provider billed an unrequested token modality")
        if name == "prompt_tokens_details" and details.get("cached_tokens", 0) + details.get("cache_write_tokens", 0) > maximum:
            raise ValueError("Provider cache accounting exceeds total prompt tokens")


class CognitionAdapter:
    name = "cognition"
    version = 1
    lookup_fields = RESULT_FIELDS
    lookup_effects = ("private_candidate_read",)
    commands = {"submit": SubmitSpec(
        "Reserve one grant and obtain one untrusted plan candidate; never resubmit an uncertain request.",
        SUBMIT_FIELDS, mutating=True, effects=("durable_budget_reservation", "approved_provider_disclosure"),
        result_fields=RESULT_FIELDS)}

    def __init__(self, context, backend):
        self.context, self.backend = context, backend

    def execute(self, action, arguments, operation_id):
        return self.backend.submit(self.context, arguments, operation_id)

    def lookup(self, operation_id):
        return self.backend.lookup(self.context, operation_id)


class _SenderDeadlineExpired(TimeoutError):
    """Keep the total sender deadline distinct from an address-level timeout."""


class _NetworkDiagnostics:
    """One bounded observation per network phase; never retain exception text."""

    def __init__(self, grant, key):
        self.key = key
        self.value = {"format": "reef-provider-network-diagnostics-v1", "provider": grant["provider"],
            "grant_id": grant["grant_id"], "grant_sha256": digest(grant), "request_sha256": grant["request_sha256"],
            "local_request_id": "reef-" + digest({"grant_id": grant["grant_id"],
                                                  "request_sha256": grant["request_sha256"]}),
            "client_request_header": "X-Client-Request-Id" if grant["provider"] == "OpenAI" else None,
            "phases": []}

    @contextmanager
    def phase(self, name):
        row = {"phase": name, "started_monotonic_ns": time.monotonic_ns(), "status": "ok", "error": None}
        try:
            yield
        except BaseException as error:
            row.update(status="error", error=self.error_fields(error))
            raise
        finally:
            row["finished_monotonic_ns"] = time.monotonic_ns()
            row["duration_ns"] = row["finished_monotonic_ns"] - row["started_monotonic_ns"]
            self.value["phases"].append(row)

    def error_fields(self, error):
        names = {"OSError", "TimeoutError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError",
                 "ConnectionAbortedError", "BrokenPipeError", "PermissionError", "gaierror", "herror",
                 "SSLError", "SSLEOFError", "SSLCertVerificationError", "SSLZeroReturnError",
                 "SSLWantReadError", "SSLWantWriteError", "SSLSyscallError", "HTTPException",
                 "RemoteDisconnected", "IncompleteRead", "BadStatusLine", "LineTooLong", "ValueError"}
        kind = "TimeoutError" if isinstance(error, _SenderDeadlineExpired) else type(error).__name__
        result = {"type": kind if kind in names else "Exception"}
        for name in ("errno", "winerror", "verify_code"):
            value = getattr(error, name, None)
            if type(value) is int and -(2 ** 31) <= value < 2 ** 31:
                result[name] = value
        for name in ("library", "reason"):
            value = getattr(error, name, None)
            if (type(value) is str and re.fullmatch("[A-Z][A-Z0-9_]{0,95}", value)
                    and self.key not in value):
                result[name] = value
        return result


def _connect_addresses(addresses, timeout):
    """Use create_connection's original address order, with DNS already observed.

    As in socket.create_connection, alternate resolved addresses are tried only
    before any TLS handshake or request. No connection is retried after success.
    """
    last_error = None
    for family, kind, protocol, _, address in addresses:
        tcp = None
        try:
            tcp = socket.socket(family, kind, protocol)
            tcp.settimeout(timeout)
            tcp.connect(address)
            return tcp
        except _SenderDeadlineExpired:
            if tcp is not None:
                tcp.close()
            raise
        except OSError as error:
            last_error = error
            if tcp is not None:
                tcp.close()
    if last_error is not None:
        raise last_error
    raise OSError("getaddrinfo returned no addresses")


class _ProviderSender:
    """Trusted native sender; no redirects, SDK retries, proxy, or guest keys.

    The supplied key loader is called only inside the approved send. This sender
    needs a POSIX main-thread deadline; local tests substitute the provider seam.
    """

    def __init__(self, key_loader, provider, grant_sha256=None):
        self.key_loader, self.profile = key_loader, provider_profile(provider)
        self.grant_sha256 = grant_sha256

    @staticmethod
    @contextmanager
    def _deadline(seconds):
        if os.name != "posix" or signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
            raise RuntimeError("A dedicated POSIX sender deadline is required")
        def expired(signum, frame):
            raise _SenderDeadlineExpired("Provider deadline expired")
        previous = signal.signal(signal.SIGALRM, expired)
        try:
            signal.setitimer(signal.ITIMER_REAL, seconds)
            yield
        except _SenderDeadlineExpired:
            raise TimeoutError("Provider deadline expired") from None
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def __call__(self, body, grant, record):
        validate_grant(grant)
        if (grant["provider"] != self.profile["provider"]
                or self.grant_sha256 is not None and digest(grant) != self.grant_sha256
                or body != request_body(grant["projection"], provider=grant["provider"])):
            raise ValueError("Sender, exact grant, or request body binding differs")
        host, route = self.profile["host"], self.profile["route"]
        key = self.key_loader()
        if type(key) is not str or re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", key) is None:
            raise ValueError("Missing provider credential")
        key_bytes = key.encode("ascii")
        diagnostic = _NetworkDiagnostics(grant, key)
        correlation = ("X-Client-Request-Id: " + diagnostic.value["local_request_id"] + "\r\n"
                       if diagnostic.value["client_request_header"] else "")
        headers = (f"POST {route} HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(body)}\r\nConnection: close\r\n{correlation}Authorization: Bearer ").encode("ascii")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        try:
            with self._deadline(grant["timeout_seconds"]):
                with diagnostic.phase("dns"):
                    addresses = socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)
                with diagnostic.phase("tcp"):
                    tcp = _connect_addresses(addresses, grant["timeout_seconds"])
                with tcp:
                    with diagnostic.phase("tls"):
                        secured = context.wrap_socket(tcp, server_hostname=host)
                    with secured as tls:
                        record("tls", {"server_name": host, "tls_version": tls.version(),
                                       "certificate_sha256": sha256(tls.getpeercert(binary_form=True)).hexdigest()})
                        record("send-enter", {"method": "POST", "host": host, "route": route,
                                              "body_sha256": sha256(body).hexdigest(), "body_bytes": len(body)})
                        with diagnostic.phase("send"):
                            tls.sendall(headers + key_bytes + b"\r\n\r\n" + body)
                        record("send-return", {"completed_tls_writes": 1})
                        with ExitStack() as response_scope:
                            with diagnostic.phase("response_headers"):
                                response = response_scope.enter_context(HTTPResponse(tls, method="POST"))
                                response.begin()
                                selected = {name.lower(): value for name, value in response.getheaders()
                                            if name.lower() in ("date", "content-type", "content-length", "x-request-id")}
                            if key_bytes in canonical(selected):
                                raise ValueError("Credential reflected in response")
                            record("response-headers", {"status": response.status, "headers": selected})
                            declared = response.length
                            with diagnostic.phase("response_body"):
                                raw = response.read(MAX_RESPONSE_BYTES + 1)
                                if key_bytes in raw or len(raw) > MAX_RESPONSE_BYTES:
                                    raise ValueError("Provider response cannot be retained safely")
                                parsed = json.loads(raw)
                                if key_bytes in canonical(parsed):
                                    raise ValueError("Credential reflected through JSON escaping")
                                record("response-body", {"body_base64": base64.b64encode(raw).decode("ascii")})
                                if (declared is not None and declared != len(raw)) or response.status != 200:
                                    raise ValueError("Provider response is not a bounded success")
                            return parsed
        finally:
            record("network-diagnostics", diagnostic.value)


class DeepSeekSender(_ProviderSender):
    """Compatibility entry point for the original fixed DeepSeek profile."""

    def __init__(self, key_loader):
        super().__init__(key_loader, "DeepSeek")


def provider_sender(grant, key_loader):
    """Bind one explicit provider and grant; never retry or choose a fallback."""
    validate_grant(grant)
    return _ProviderSender(key_loader, grant["provider"], digest(grant))
