"""One approved DeepSeek disclosure. Run inside the private Reef supervisor."""

from contextlib import contextmanager
from datetime import datetime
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
from zoneinfo import ZoneInfo


HOST = "api.deepseek.com"
ROUTE = "/chat/completions"
MODEL = "deepseek-flash"
ORIGINAL_NOTE_SHA256 = "bee006345d971551a0cd92e99690e3f6c5d9e737b3b6492e77e3f069c404a240"
BUSINESS_TEXT_SHA256 = "72bda16ee09619b7af49212394ba5367aca5c1e64bedffd99f919ea601bfbfa5"
INPUT_LIMIT = 256
OUTPUT_LIMIT = 64
TIMEOUT = 35
MAX_RESPONSE_BYTES = 1 << 20


def _stamp():
    return {"new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def _encode(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def request_body(note):
    if not isinstance(note, str) or sha256(note.encode("utf-8")).hexdigest() != ORIGINAL_NOTE_SHA256:
        raise ValueError("Note outside the authorized version")
    excerpt, separator, _ = note.rpartition("-")
    text = "Suggest one follow-up observation in one short sentence.\nNote: " + excerpt
    if not separator or sha256(text.encode("utf-8")).hexdigest() != BUSINESS_TEXT_SHA256:
        raise ValueError("Business message differs from the approved disclosure")
    # The published V4.1 non-thinking single-user template adds BOS, User,
    # Assistant and </think>. Count UTF-8 bytes conservatively before BPE merges.
    rendered = "<｜begin▁of▁sentence｜><｜User｜>" + text + "<｜Assistant｜></think>"
    if len(rendered.encode("utf-8")) > INPUT_LIMIT:
        raise ValueError("Approved prompt exceeds the input envelope")
    return _encode({"model": MODEL, "messages": [{"role": "user", "content": text}],
                    "max_tokens": OUTPUT_LIMIT, "thinking": {"type": "disabled"}})


def _sync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, data):
    """Exclusive, durable creation. A partial reservation still blocks another POST."""
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    _sync_dir(path.parent)


def _record(folder, name, **values):
    _write(folder / name, _encode({**_stamp(), **values}) + b"\n")


def _unknown(operation_id, reason):
    return {"state": "unknown", "operation_id": operation_id, "reason": reason,
            "candidate": None, "usage": None}


def read_result(evidence_dir, operation_id):
    """Read an original outcome without provider I/O. None means an empty grant directory."""
    folder = Path(evidence_dir)
    if not re.fullmatch(r"[a-f0-9]{32}", operation_id):
        raise ValueError("Invalid local operation ID")
    if not any(folder.iterdir()):
        return None
    try:
        claim = json.loads((folder / "reservation.json").read_bytes())
    except (FileNotFoundError, ValueError):
        return _unknown(operation_id, "incomplete_reservation")
    if not isinstance(claim, dict) or not isinstance(claim.get("operation_id"), str):
        return _unknown(operation_id, "invalid_reservation")
    if claim.get("operation_id") != operation_id:
        raise ValueError("This grant already belongs to another operation")
    try:
        result = json.loads((folder / "outcome.json").read_bytes())
    except (FileNotFoundError, ValueError):
        return _unknown(operation_id, "reserved_without_complete_outcome")
    if (not isinstance(result, dict) or result.get("operation_id") != operation_id
            or result.get("state") not in ("candidate", "unknown")):
        return _unknown(operation_id, "invalid_outcome")
    return result


@contextmanager
def _connect():
    # No SDK, proxies, TLS key logging, HTTP redirects or transport retries.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    with socket.create_connection((HOST, 443), timeout=TIMEOUT) as tcp:
        with context.wrap_socket(tcp, server_hostname=HOST) as tls:
            yield tls


@contextmanager
def _deadline():
    # Bound DNS, TLS and the entire response, including a slowly trickling body.
    def expired(signum, frame):
        raise TimeoutError("Provider exchange deadline expired")
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise RuntimeError("Another supervisor deadline is active")
    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, TIMEOUT)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _exchange(folder, body, key):
    headers = (f"POST {ROUTE} HTTP/1.1\r\nHost: {HOST}\r\nContent-Type: application/json\r\n"
               f"Content-Length: {len(body)}\r\nConnection: close\r\nAuthorization: Bearer ").encode("ascii")
    key_bytes = key.encode("ascii")
    request = headers + key_bytes + b"\r\n\r\n" + body
    with _deadline(), _connect() as tls:
        _record(folder, "tls.json", server_name=HOST, verified_peer=tls.getpeername(),
                peer_certificate_sha256=sha256(tls.getpeercert(binary_form=True)).hexdigest(),
                tls_version=tls.version(), cipher=tls.cipher())
        actual_headers, actual_body = request.split(b"\r\n\r\n", 1)
        _write(folder / "request-headers.redacted", actual_headers.replace(key_bytes, b"[REDACTED]") + b"\r\n\r\n")
        _write(folder / "request-body.raw", actual_body)
        _record(folder, "send-enter.json", method="POST", host=HOST, path=ROUTE,
                body_bytes=len(actual_body), body_sha256=sha256(actual_body).hexdigest())
        tls.sendall(request)
        _record(folder, "send-return.json", completed_tls_writes=1)
        with HTTPResponse(tls, method="POST") as response:
            response.begin()
            headers = {k.lower(): v for k, v in response.getheaders() if k.lower() in
                       ("date", "content-type", "content-length", "x-request-id", "x-ds-trace-id")}
            if key_bytes in _encode(headers):
                raise ValueError("Credential reflected in a response header")
            _record(folder, "response-headers.json", status=response.status, headers=headers)
            declared = response.length
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if key_bytes in raw:
                raise ValueError("Credential reflected in response body")
            _write(folder / "response-body.raw", raw)
            if len(raw) > MAX_RESPONSE_BYTES or (declared is not None and len(raw) != declared):
                raise ValueError("Oversized or incomplete response")
            if response.status != 200:
                raise ValueError("Provider returned a non-success status")
            return json.loads(raw)


def _candidate(obj, operation_id):
    choice, = obj["choices"]
    message, usage = choice["message"], obj["usage"]
    values = [usage[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens")]
    if (not all(type(n) is int and n >= 0 for n in values) or values[0] > INPUT_LIMIT
            or values[1] > OUTPUT_LIMIT or values[0] + values[1] != values[2]):
        raise ValueError("Invalid usage or token limit exceeded")
    # The API can echo the alias or report its published backing model version.
    response_model = obj.get("model")
    if (not obj.get("id") or not isinstance(response_model, str) or
            response_model.lower() not in (MODEL, "deepseek-v4.1-flash-1017") or message.get("role") != "assistant"
            or choice.get("finish_reason") != "stop" or message.get("tool_calls")
            or message.get("reasoning_content") or not isinstance(message.get("content"), str)
            or not message["content"].strip()):
        raise ValueError("Incomplete or unexpected provider completion")
    return {"state": "candidate", "operation_id": operation_id, "candidate": message["content"],
            "usage": usage, "provider_id": obj["id"], "provider_model": obj["model"]}


def _check_private_dir(folder):
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or folder.resolve() != folder or
            info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Expected supervisor-owned private grant directory")


def submit_once(evidence_dir, operation_id, note, api_key):
    """Use one stable, private grant directory for all runs and operation replays."""
    folder = Path(evidence_dir)
    _check_private_dir(folder)
    prior = read_result(folder, operation_id)
    if prior is not None:
        return prior
    if not isinstance(api_key, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", api_key):
        raise ValueError("Missing or malformed DeepSeek credential")
    body = request_body(note)
    # Persist the grant directory entry as well as the exclusive reservation.
    _sync_dir(folder.parent)
    try:
        _record(folder, "reservation.json", operation_id=operation_id, body_sha256=sha256(body).hexdigest(),
                maximum_calls=1, input_token_limit=INPUT_LIMIT, output_token_limit=OUTPUT_LIMIT,
                monetary_cap=None)
    except FileExistsError:
        return read_result(folder, operation_id)
    try:
        result = _candidate(_exchange(folder, body, api_key), operation_id)
    except Exception as exc:
        # Error text can include HTTP data or credentials. The stage-specific,
        # secret-free evidence records distinguish sends, responses and timeouts.
        result = _unknown(operation_id, type(exc).__name__)
    _write(folder / "outcome.json", _encode({**result, **_stamp()}) + b"\n")
    return read_result(folder, operation_id)
