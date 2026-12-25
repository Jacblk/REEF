"""Decision-model port and the local Laya backend.

A backend judges by ``evaluate``. It does not execute, allocate, or mutate
members. Core executes an in-scope approval through this port, so another
backend can replace local Laya without rewriting that path.
"""

import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import struct
import threading
import time
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from reef._foundation import digest, safe_directory, trusted_ancestors
from reef.capabilities.contracts import json_copy


FORMAT = "reef-decision-v1"
MODEL = {"id": "convaiinnovations/laya-multilingual",
         "revision": "e4e9ddf21a7b1903b7acffd8814ad4307bf63a67",
         "runtime": "laya", "runtime_version": "0.5.12"}
MAX_REQUEST_BYTES = 16384
MAX_RESPONSE_BYTES = 32768
# Acts no backend may select or be offered. Core refuses them before execution.
EXCLUDED_DECISIONS = frozenset({
    "create_member", "terminate_member", "delete_member_data",
    "authorize_copy", "copy_member", "fork_member",
})
_REASON = re.compile(r"[a-z0-9_]{1,100}\Z")


class DecisionModel:
    """Judgment port. Implementations select or abstain; they do not execute.

    Inject any instance with this ``evaluate`` method as Core's
    ``decision_model``. ``LocalDecisionAdapter`` is the local Laya backend.
    A closed-source API backend is another subclass or compatible object.
    """

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        raise NotImplementedError("A decision backend must judge through evaluate")


def consult(model, projection, candidates, *, purpose, snapshot_revision, policy_revision):
    """Normalize one backend judgment. An excluded act is never a selection."""
    offered = []
    for item in candidates:
        if type(item) is not dict or type(item.get("id")) is not str:
            raise ValueError("Invalid decision candidates")
        if item["id"] in EXCLUDED_DECISIONS:
            raise ValueError("A decision request cannot offer an excluded act")
        offered.append(item["id"])
    try:
        judgment = model.evaluate(projection, candidates, purpose=purpose,
            snapshot_revision=snapshot_revision, policy_revision=policy_revision)
        reason = judgment.get("reason", "decision_abstained")
        if type(reason) is not str or _REASON.fullmatch(reason) is None:
            reason = "decision_response_invalid"
        candidate = judgment.get("candidate_id")
        # Only this transport proves non-admission against the exact outgoing
        # request ID, candidate digest, model and revisions in _result. A
        # generic backend's abstention cannot authorize a second question.
        if (purpose == "resume_interrupted_activity" and isinstance(model, LocalDecisionAdapter)
                and judgment.get("status") == "abstained" and candidate is None
                and judgment.get("accepted") is False and reason == "local_service_busy"):
            return {"status": "abstained", "candidate_id": None, "reason": reason, "accepted": False}
        if (judgment.get("status") == "selected" and candidate in offered
                and candidate not in EXCLUDED_DECISIONS):
            return {"status": "selected", "candidate_id": candidate, "reason": reason}
        if judgment.get("status") == "selected" and candidate in EXCLUDED_DECISIONS:
            return {"status": "abstained", "candidate_id": None, "reason": "decision_excluded"}
    except Exception:
        return {"status": "abstained", "candidate_id": None, "reason": "decision_unavailable"}
    return {"status": "abstained", "candidate_id": None, "reason": reason}


class _Fault(Exception):
    pass


def _text(value, maximum):
    return type(value) is str and 0 < len(value) <= maximum and value.isprintable() and bool(value.strip())


def _projection(value, depth=0):
    """Enforce the service's projection limits before disclosing any request."""
    if depth > 8:
        raise ValueError("Projection depth limit")
    if type(value) is dict:
        if len(value) > 128 or any(not 0 < len(key) <= 128 or not key.strip()
                or any(unicodedata.category(char) in {"Cc", "Cs"} for char in key) for key in value):
            raise ValueError("Projection object limit")
        for item in value.values():
            _projection(item, depth + 1)
    elif type(value) is list:
        if len(value) > 128:
            raise ValueError("Projection array limit")
        for item in value:
            _projection(item, depth + 1)
    elif type(value) is str and (len(value) > 4096
            or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)):
        raise ValueError("Projection string limit")


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate response field")
        result[name] = value
    return result


def _invalid_number(value):
    raise ValueError("Nonfinite response number")


def _truncated(value):
    if type(value) is dict:
        for key, item in value.items():
            if ((key.startswith("truncated") or key.endswith("_truncated")
                    or key == "state_tokens_dropped") and item not in (False, None, 0, [])):
                return True
            if _truncated(item):
                return True
    elif type(value) is list:
        return any(_truncated(item) for item in value)
    return False


class LocalDecisionAdapter(DecisionModel):
    """Local judgment over a private Unix socket or an explicit legacy loopback endpoint.

    This is one ``DecisionModel`` backend. The caller supplies an already
    authorized projection. The adapter neither discovers member data nor
    executes the selected candidate. There are no redirects, proxies,
    credentials, model downloads or automatic retries.
    """

    def __init__(self, endpoint, *, timeout_seconds=30, expected_model=None):
        try:
            if (type(endpoint) is not str or not endpoint.isascii() or len(endpoint) > 256
                    or any(ord(char) <= 32 or ord(char) == 127 for char in endpoint)):
                raise ValueError()
            parsed = urlsplit(endpoint)
            self._path = None
            if parsed.scheme == "unix":
                path = Path(parsed.path)
                if (not hasattr(socket, "SO_PEERCRED") or not path.is_absolute() or not path.name
                        or ".." in path.parts or endpoint != "unix://" + str(path)
                        or len(os.fsencode(path)) >= 108):
                    raise ValueError()
                self._path = path
                address = None
            else:
                address = ipaddress.ip_address(parsed.hostname or "")
                if (parsed.scheme != "http" or not address.is_loopback
                        or parsed.username is not None or parsed.password is not None
                        or parsed.query or parsed.fragment or parsed.path not in ("", "/", "/v1/decision")
                        or parsed.port is not None and not 1 <= parsed.port <= 65535):
                    raise ValueError()
            if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                    or not .1 <= timeout_seconds <= 120):
                raise ValueError()
            model = json_copy(MODEL if expected_model is None else expected_model, 4096)
            if type(model) is not dict or set(model) != set(MODEL) or any(
                    not _text(value, 200) for value in model.values()):
                raise ValueError()
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise ValueError("Invalid local decision configuration") from None
        self._address, self._port = address, parsed.port or 80
        self.timeout_seconds, self.expected_model = timeout_seconds, model

    def _request(self, projection, candidates, purpose, snapshot_revision, policy_revision):
        try:
            projection = json_copy(projection, MAX_REQUEST_BYTES)
            candidates = json_copy(candidates, MAX_REQUEST_BYTES)
            if (type(projection) is not dict or type(candidates) is not list or not 2 <= len(candidates) <= 8
                    or not _text(purpose, 160) or not _text(snapshot_revision, 128)
                    or not _text(policy_revision, 128)):
                raise ValueError()
            _projection(projection)
            identifiers = set()
            for candidate in candidates:
                if (type(candidate) is not dict or set(candidate) != {"id", "description"}
                        or type(candidate["id"]) is not str
                        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", candidate["id"]) is None
                        or candidate["id"] in identifiers or not _text(candidate["description"], 160)):
                    raise ValueError()
                identifiers.add(candidate["id"])
            request = {"format": FORMAT, "binding": {"request_id": uuid4().hex, "purpose": purpose,
                "snapshot_revision": snapshot_revision, "policy_revision": policy_revision,
                "candidate_digest": digest(candidates)}, "projection": projection,
                "candidates": candidates, "timeout_seconds": self.timeout_seconds}
            body = json.dumps(request, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                              allow_nan=False).encode("ascii")
            if len(body) > MAX_REQUEST_BYTES:
                raise ValueError()
            return request, body
        except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError):
            raise ValueError("Invalid or oversized decision request") from None

    def _connect(self, transport):
        if self._path is None:
            transport.connect((str(self._address), self._port))
            return
        try:
            parent = safe_directory(self._path.parent)
            trusted_ancestors(parent)
        except ValueError:
            raise PermissionError("Invalid local decision directory") from None
        directory = parent.lstat()
        info = self._path.lstat()
        if (directory.st_uid != os.geteuid() or directory.st_mode & 0o077
                or info.st_uid != os.geteuid() or info.st_mode & 0o077
                or not stat.S_ISSOCK(info.st_mode) or info.st_nlink != 1):
            raise PermissionError("Invalid local decision socket")
        transport.connect(str(self._path))
        _, uid, _ = struct.unpack("3i", transport.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.geteuid() or not os.path.samestat(info, self._path.lstat()):
            raise PermissionError("Invalid local decision peer")

    def _exchange(self, body, deadline):
        family = socket.AF_UNIX if self._path else socket.AF_INET6 if self._address.version == 6 else socket.AF_INET
        transport = socket.socket(family, socket.SOCK_STREAM)
        connection = http.client.HTTPConnection("localhost" if self._path else str(self._address), self._port)
        response = None

        def expire():
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            transport.close()

        watchdog = threading.Timer(max(.001, deadline - time.monotonic()), expire)
        watchdog.daemon = True
        watchdog.start()
        try:
            transport.settimeout(max(.001, deadline - time.monotonic()))
            self._connect(transport)
            connection.sock = transport
            if body is None:
                connection.request("GET", "/health", headers={"Accept": "application/json"})
            else:
                connection.request("POST", "/v1/decision", body=body,
                                   headers={"Content-Type": "application/json", "Accept": "application/json"})
            response = connection.getresponse()
            if response.status not in (200, 503):
                raise _Fault("local_service_http_error")
            lengths = response.headers.get_all("Content-Length", [])
            if (len(lengths) > 1 or lengths and (not lengths[0].isdigit()
                    or int(lengths[0]) > MAX_RESPONSE_BYTES)
                    or response.getheader("Content-Encoding", "identity") != "identity"
                    or response.getheader("Content-Type", "").split(";", 1)[0].strip() != "application/json"):
                raise _Fault("local_response_invalid")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES or lengths and len(raw) != int(lengths[0]):
                raise _Fault("local_response_invalid")
            return response.status, raw
        finally:
            watchdog.cancel()
            if response is not None:
                response.close()
            connection.close()
            transport.close()

    def health(self, *, deadline=None):
        """Read bounded deployment information through the configured transport."""
        now = time.monotonic()
        deadline = now + self.timeout_seconds if deadline is None else min(deadline, now + self.timeout_seconds)
        if not now < deadline:
            raise TimeoutError("Decision health deadline expired")
        try:
            status, raw = self._exchange(None, deadline)
            if status != 200 or len(raw) > 8192:
                raise OSError("Decision health unavailable")
            return json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_number)
        except (_Fault, RecursionError, ValueError):
            raise OSError("Invalid decision health") from None

    def wait_until_idle(self, *, deadline, stop):
        """Poll only health after a proven refusal. Never send a projection."""
        delay = .05
        while not stop.is_set() and time.monotonic() < deadline:
            try:
                health = self.health(deadline=min(deadline, time.monotonic() + 1))
                if (type(health) is not dict or health.get("model") != self.expected_model
                        or type(health.get("busy")) is not bool or type(health.get("ready")) is not bool):
                    return "local_service_unavailable"
                if not health["ready"]:
                    return "local_service_not_ready"
                if not health["busy"] and time.monotonic() < deadline and not stop.is_set():
                    return None
            except (TimeoutError, socket.timeout):
                return "local_service_timeout"
            except (OSError, http.client.HTTPException, _Fault, ValueError, RecursionError):
                return "local_service_unavailable"
            stop.wait(min(delay, max(0, deadline - time.monotonic())))
            delay = min(delay * 2, 1)
        return "local_service_busy"

    def _result(self, status, raw, request):
        try:
            result = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid_number)
            result = json_copy(result, MAX_RESPONSE_BYTES)
            if status == 503:
                if (type(result) is not dict or result.get("accepted") is not False
                        or result.get("error") not in ("busy", "not_ready")
                        or result != {"format": FORMAT, "model": self.expected_model,
                                      "binding": request["binding"], "accepted": False, "error": result["error"]}):
                    raise _Fault("local_service_http_error")
                return {"format": FORMAT, "binding": request["binding"], "model": dict(self.expected_model),
                        "status": "abstained", "candidate_id": None, "accepted": False,
                        "reason": "local_service_" + result["error"], "usage": {}}
            if (type(result) is not dict or set(result) != {"format", "binding", "status", "candidate_id",
                    "reason", "model", "usage", "elapsed_seconds"} or result["format"] != FORMAT
                    or result["status"] not in {"selected", "abstained"}
                    or type(result["reason"]) is not str
                    or re.fullmatch(r"[a-z][a-z0-9_]{0,99}", result["reason"]) is None
                    or type(result["usage"]) is not dict
                    or type(result["elapsed_seconds"]) not in (int, float)
                    or not math.isfinite(result["elapsed_seconds"]) or result["elapsed_seconds"] < 0):
                raise ValueError()
            json_copy(result["usage"], 4096)
            if result["binding"] != request["binding"]:
                raise _Fault("local_response_binding_mismatch")
            if result["model"] != self.expected_model:
                raise _Fault("local_model_mismatch")
            if result["status"] == "selected":
                if (type(result["candidate_id"]) is not str
                        or result["candidate_id"] not in {item["id"] for item in request["candidates"]}):
                    raise ValueError()
                if _truncated(result["usage"]):
                    raise _Fault("local_input_truncated")
            elif result["candidate_id"] is not None:
                raise ValueError()
            return result
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError, OverflowError):
            raise _Fault("local_response_invalid") from None

    def evaluate(self, projection, candidates, *, purpose, snapshot_revision, policy_revision):
        """Return a validated judgment or abstention. This method does not execute it."""
        request, body = self._request(projection, candidates, purpose, snapshot_revision, policy_revision)
        started = time.monotonic()
        deadline = started + self.timeout_seconds
        try:
            status, raw = self._exchange(body, deadline)
            result = self._result(status, raw, request)
            if status == 503:
                result["elapsed_seconds"] = max(0, time.monotonic() - started)
            if time.monotonic() >= deadline:
                raise _Fault("local_service_timeout")
            return result
        except _Fault as error:
            reason = str(error)
        except (TimeoutError, socket.timeout):
            reason = "local_service_timeout"
        except (OSError, http.client.HTTPException):
            reason = "local_service_unavailable"
        if time.monotonic() >= deadline:
            reason = "local_service_timeout"
        return {"format": FORMAT, "binding": request["binding"], "status": "abstained", "candidate_id": None,
                "reason": reason, "model": dict(self.expected_model), "usage": {},
                "elapsed_seconds": max(0, time.monotonic() - started)}
