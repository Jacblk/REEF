"""Independently validate optional network diagnostics from retained evidence.

Legacy evidence has no diagnostic member. Its absence is not evidence that a
phase did not occur. Diagnostics never establish a submission or completion.
"""

from hashlib import sha256
import json
from pathlib import Path
import re


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def optional_diagnostics(folder, grant, *, completed=False, unresolved=False, require=_require):
    """Return allowed extra members only after validating their exact binding."""
    path = Path(folder) / "network-diagnostics.json"
    if not path.exists():
        return set()
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4096,
            "Unsafe or oversized provider diagnostics")
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value, "Duplicate provider diagnostic field")
            value[key] = item
        return value
    value = json.loads(path.read_bytes(), object_pairs_hook=unique)
    require(type(value) is dict and set(value) == {"format", "provider", "grant_id", "grant_sha256",
            "request_sha256", "local_request_id", "client_request_header", "phases"},
            "Provider diagnostic fields differ")
    expected_id = "reef-" + sha256(_canonical({"grant_id": grant["grant_id"],
                                               "request_sha256": grant["request_sha256"]})).hexdigest()
    require(grant["provider"] in ("OpenAI", "DeepSeek")
            and value["format"] == "reef-provider-network-diagnostics-v1"
            and value["provider"] == grant["provider"] and value["grant_id"] == grant["grant_id"]
            and value["grant_sha256"] == sha256(_canonical(grant)).hexdigest()
            and value["request_sha256"] == grant["request_sha256"] and value["local_request_id"] == expected_id
            and value["client_request_header"] == ("X-Client-Request-Id" if grant["provider"] == "OpenAI" else None),
            "Provider diagnostic request binding differs")
    phases = value["phases"]
    order = ["dns", "tcp", "tls", "send", "response_headers", "response_body"]
    require(type(phases) is list and len(phases) <= len(order), "Unbounded provider diagnostic phases")
    previous = 0
    kinds = {"Exception", "OSError", "TimeoutError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError",
             "ConnectionAbortedError", "BrokenPipeError", "PermissionError", "gaierror", "herror", "SSLError", "SSLEOFError",
             "SSLCertVerificationError", "SSLZeroReturnError", "SSLWantReadError", "SSLWantWriteError", "SSLSyscallError",
             "HTTPException", "RemoteDisconnected", "IncompleteRead", "BadStatusLine", "LineTooLong", "ValueError"}
    for index, phase in enumerate(phases):
        require(type(phase) is dict and set(phase) == {"phase", "started_monotonic_ns", "finished_monotonic_ns",
                "duration_ns", "status", "error"} and phase["phase"] == order[index],
                "Provider diagnostic phase order or fields differ")
        start, end, duration = (phase[key] for key in ("started_monotonic_ns", "finished_monotonic_ns", "duration_ns"))
        require(all(type(number) is int for number in (start, end, duration))
                and 0 <= previous <= start <= end and duration == end - start,
                "Provider diagnostic duration differs")
        previous = end
        require(phase["status"] in ("ok", "error") and (index == len(phases) - 1 or phase["status"] == "ok"),
                "Provider diagnostics continue after an error")
        error = phase["error"]
        if phase["status"] == "ok":
            require(error is None, "Successful provider phase contains an error")
        else:
            require(type(error) is dict and "type" in error and error["type"] in kinds
                    and not set(error) - {"type", "errno", "winerror", "verify_code", "library", "reason"},
                    "Provider diagnostic error fields differ")
            for key, item in error.items():
                if key in ("errno", "winerror", "verify_code"):
                    require(type(item) is int and -(2 ** 31) <= item < 2 ** 31, "Invalid diagnostic error number")
                if key in ("library", "reason"):
                    require(type(item) is str and re.fullmatch("[A-Z][A-Z0-9_]{0,95}", item),
                            "Unbounded diagnostic error mnemonic")
    if completed:
        require(len(phases) == 6 and all(phase["status"] == "ok" for phase in phases),
                "Completed provider evidence has incomplete or failed diagnostic phases")
    if unresolved:
        require(len(phases) == 4 and all(phase["status"] == "ok" for phase in phases),
                "Unresolved send diagnostics contradict its completed TLS write or claim a response")
    return {"network-diagnostics.json"}
