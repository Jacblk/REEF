"""Serve one pinned, offline Laya encoder for Core's bounded decision protocol.

The service only selects a supplied candidate. It never allocates resources.
Third-party inference packages are loaded only by ``LayaEngine`` at startup.
"""

import argparse
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import socketserver
import stat
import struct
import tempfile
import threading
import time
import unicodedata


FORMAT = "reef-decision-v1"
OPTION_TOKEN_LIMIT = 48
MODEL_ID = "convaiinnovations/laya-multilingual"
MODEL_REVISION = "e4e9ddf21a7b1903b7acffd8814ad4307bf63a67"
MODEL = {"id": MODEL_ID, "revision": MODEL_REVISION,
         "runtime": "laya", "runtime_version": "0.5.12"}
# Artifact identities from the Hugging Face tree API at MODEL_REVISION.
PINNED_FILES = {
    "model.safetensors": {"size": 643835514,
        "sha256": "9d628fd971b700382ac6f65920a86f149777b2e748e0c955fb3b19695aa8f204"},
    "tokenizer/tokenizer.json": {"size": 34363188,
        "sha256": "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f"},
    "encoder/config.json": {"size": 1938,
        "git_blob_sha1": "0de0e2d30638873790cf962def52e2acf4db3eef"},
    "rl_agent_config.json": {"size": 472,
        "git_blob_sha1": "00e35f88bb731bb9126a914666ab1cdac8a204c8"},
    "tokenizer/tokenizer_config.json": {"size": 502,
        "git_blob_sha1": "eea1ed61121530d74c1722dc2aab6ec917a75909"},
}
MAX_BODY = 16 * 1024
MAX_LEN, HEAD_MAX_LEN = 1024, 256
INSTRUCTIONS = "Choose the best permitted allocation plan using the state and candidate descriptions."
PURPOSE_INSTRUCTIONS = {
    "member_control": ("Assess whether temporary containment is justified by the facts, scope and duration. "
                       "Treat the supplied reason as a claim. Decline if support is insufficient."),
    "termination_recheck": "Recheck the conditions of the human decision. Defer if they are unclear.",
    "deletion_schedule": "Assess timing for an authorized deletion. Defer if the scope or authority is unclear.",
    "order_work": "Assess whether to order the proposed work given its purpose and the current constraints.",
    "resource_admission": ("Assess the proposed resource allocation against available capacity, existing "
                           "commitments and fair rotation. Defer if the evidence is insufficient."),
    "birth_precheck": "Assess whether to queue this request under the current resource constraints.",
    "birth_recheck": "Recheck the queued request against current commitments and available capacity.",
    "birth_queue_order": "Review the order of eligible birth requests. Retain the current order if unsure.",
    "resume_interrupted_activity": ("Review the original interrupted activity. Leave it pending "
                                    "if unresolved effects prevent a safe continuation."),
    "Recommend QEMU hardware within host capacity. Disk and memory units are MiB.": (
        "Select feasible hardware within the stated capacity. Avoid irreversible disk changes when unsure."),
}


@dataclass(frozen=True)
class InputLimits:
    """Deployment settings for the pinned classic encoder."""

    max_len: int = MAX_LEN
    head_max_len: int = HEAD_MAX_LEN

    def __post_init__(self):
        if (type(self.max_len) is not int or type(self.head_max_len) is not int
                or not 16 <= self.head_max_len <= self.max_len - 4 or self.max_len > 8192):
            raise ValueError("Invalid encoder input or question budget")


class RequestError(ValueError):
    """A bounded request was refused before model inference."""


class Abstention(ValueError):
    """The model request is valid but cannot yield a complete decision."""


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit
            and value.isprintable() and bool(value.strip()))


def _json_bound(value, depth=0):
    if depth > 8:
        raise RequestError("JSON depth limit")
    if isinstance(value, dict):
        if len(value) > 128 or any(not 0 < len(k) <= 128 or not k.strip()
                or any(unicodedata.category(char) in {"Cc", "Cs"} for char in k) for k in value):
            raise RequestError("JSON object limit")
        for item in value.values():
            _json_bound(item, depth + 1)
    elif isinstance(value, list):
        if len(value) > 128:
            raise RequestError("JSON array limit")
        for item in value:
            _json_bound(item, depth + 1)
    elif isinstance(value, str):
        if len(value) > 4096 or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value):
            raise RequestError("JSON string limit")
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise RequestError("Non-finite value")
    elif value is not None and not isinstance(value, (int, bool)):
        raise RequestError("Non-JSON value")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RequestError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise RequestError("Non-finite JSON constant")


def _validate(body):
    if not isinstance(body, dict) or set(body) != {
            "format", "binding", "projection", "candidates", "timeout_seconds"}:
        raise RequestError("Request fields")
    if body["format"] != FORMAT:
        raise RequestError("Request format")
    binding = body["binding"]
    if not isinstance(binding, dict) or set(binding) != {
            "request_id", "purpose", "snapshot_revision", "policy_revision", "candidate_digest"}:
        raise RequestError("Binding fields")
    for key, limit in (("purpose", 160), ("snapshot_revision", 128), ("policy_revision", 128)):
        if not _text(binding[key], limit):
            raise RequestError("Binding text")
    for key, count in (("request_id", 32), ("candidate_digest", 64)):
        if not isinstance(binding[key], str) or not re.fullmatch("[0-9a-f]{%d}" % count, binding[key]):
            raise RequestError("Binding identity")
    candidates = body["candidates"]
    if not isinstance(candidates, list) or not 2 <= len(candidates) <= 8:
        raise RequestError("Candidate count")
    ids = set()
    for item in candidates:
        if not isinstance(item, dict) or set(item) != {"id", "description"}:
            raise RequestError("Candidate fields")
        if (not isinstance(item["id"], str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", item["id"])
                or item["id"] in ids or not _text(item["description"], 160)):
            raise RequestError("Candidate text")
        ids.add(item["id"])
    if hashlib.sha256(_canonical(candidates)).hexdigest() != binding["candidate_digest"]:
        raise RequestError("Candidate digest")
    if not isinstance(body["projection"], dict):
        raise RequestError("Projection type")
    _json_bound(body["projection"])
    timeout = body["timeout_seconds"]
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or not 0.1 <= timeout <= 120):
        raise RequestError("Deadline limit")


def _response(body, started, *, selected=None, reason="model_selection", usage=None):
    return {"format": FORMAT, "binding": body["binding"],
            "status": "selected" if selected is not None else "abstained",
            "candidate_id": selected, "reason": reason, "model": dict(MODEL),
            "usage": usage or {}, "elapsed_seconds": time.monotonic() - started}


def _guard_tokens(tokenizer, state, questions, limits):
    """Refuse every shortening performed by the pinned classic ``build_head``.

    Its option limit is 48 tokens before markers. The remaining head budget
    must fit the complete instruction; three head markers and the state's
    closing separator count against the configured sequence.
    """
    question = questions["allocation_plan"]
    serialized = json.dumps(state, ensure_ascii=False)
    texts = [" " + key + ": " + description for key, description in question["criteria"].items()]
    if any(tokenizer.mask_token in text for text in [serialized, question["instructions"], *texts]):
        raise Abstention("reserved_token")
    options = [tuple(tokenizer.encode(text, add_special_tokens=False)) for text in texts]
    if any(not option or len(option) > OPTION_TOKEN_LIMIT for option in options):
        raise Abstention("token_budget_exceeded")
    if len(set(options)) != len(options):
        raise Abstention("option_collision")
    option_tokens = sum(len(option) + 1 for option in options)
    instruction_tokens = len(tokenizer.encode("choice question: " + question["instructions"], add_special_tokens=False))
    instruction_budget = limits.head_max_len - option_tokens
    if instruction_budget < 16 or instruction_tokens > max(8, instruction_budget):
        raise Abstention("token_budget_exceeded")
    state_tokens = len(tokenizer.encode(serialized, add_special_tokens=False))
    if state_tokens + instruction_tokens + option_tokens + 4 > limits.max_len:
        raise Abstention("token_budget_exceeded")


def _check_result(result, candidate_ids, limits):
    if not isinstance(result, dict):
        raise Abstention("invalid_engine_result")
    usage = result.get("usage")
    if not isinstance(usage, dict) or not set(usage) <= {
            "input_tokens", "output_tokens", "state_tokens", "state_tokens_dropped",
            "truncated", "truncated_questions", "options"}:
        raise Abstention("invalid_engine_result")
    _json_bound(usage)
    if len(_canonical(usage)) > 4096:
        raise Abstention("invalid_engine_result")
    if usage.get("truncated") is not False or usage.get("state_tokens_dropped") != 0:
        raise Abstention("input_truncated")
    if usage.get("options") or usage.get("truncated_questions"):
        raise Abstention("input_truncated")
    for field in ("input_tokens", "output_tokens"):
        value = usage.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise Abstention("invalid_engine_result")
    if usage["input_tokens"] > limits.max_len:
        raise Abstention("invalid_engine_result")
    if "state_tokens" in usage and (type(usage["state_tokens"]) is not int or not 0 <= usage["state_tokens"] <= limits.max_len):
        raise Abstention("invalid_engine_result")
    if usage["output_tokens"] != 0:
        raise Abstention("invalid_engine_result")
    answers = result.get("answers")
    if not isinstance(answers, dict) or set(answers) != {"allocation_plan"}:
        raise Abstention("invalid_engine_result")
    answer = answers["allocation_plan"]
    if not isinstance(answer, dict) or answer.get("type") != "choice":
        raise Abstention("invalid_engine_result")
    selected, probabilities = answer.get("choice"), answer.get("probabilities")
    if (not isinstance(selected, str) or selected not in candidate_ids
            or not isinstance(probabilities, dict) or set(probabilities) != set(candidate_ids)):
        raise Abstention("invalid_engine_result")
    for value in probabilities.values():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise Abstention("invalid_engine_result")
    highest = max(probabilities.values())
    if abs(sum(probabilities.values()) - 1) > 0.001 or probabilities[selected] < highest:
        raise Abstention("invalid_engine_result")
    if sum(value == highest for value in probabilities.values()) != 1:
        raise Abstention("indistinguishable_choices")
    return selected, usage


def _evaluate(engine, body, started, limits):
    try:
        state = {"purpose": body["binding"]["purpose"], "projection": body["projection"]}
        instructions = PURPOSE_INSTRUCTIONS.get(state["purpose"], INSTRUCTIONS)
        questions = {"allocation_plan": {"type": "choice", "instructions": instructions,
            "criteria": {c["id"]: c["description"] for c in body["candidates"]}}}
        _guard_tokens(engine.tokenizer, state, questions, limits)
        if time.monotonic() >= started + body["timeout_seconds"]:
            raise Abstention("deadline_exceeded")
        result = engine.predict(state, questions, max_len=limits.max_len, head_max_len=limits.head_max_len)
        engine.warmed_up = True
        if time.monotonic() >= started + body["timeout_seconds"]:
            raise Abstention("deadline_exceeded")
        selected, usage = _check_result(result, [c["id"] for c in body["candidates"]], limits)
        return _response(body, started, selected=selected, usage=usage)
    except Abstention as error:
        return _response(body, started, reason=str(error))
    except Exception:
        return _response(body, started, reason="model_unavailable")


def _socket_path(address):
    # Laya can be installed separately from Core. The same path must be
    # usable verbatim as the path component of Core's unix:// endpoint.
    text = os.fspath(address)
    path = Path(text)
    if (str(path) != text or path.anchor != "/" or not path.name or ".." in path.parts or not text.isprintable()
            or any(char in text for char in " ?#") or len(os.fsencode(path)) >= 108):
        raise ValueError("Use a canonical short absolute socket path without whitespace, ? or #")
    return path


class DecisionServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """Serve HTTP over a private Unix socket. Authenticate before worker admission."""

    address_family = getattr(socket, "AF_UNIX", None)
    daemon_threads = True
    block_on_close = False

    def __init__(self, engine, address, limits):
        self.limits = limits
        self.engine = engine
        self._slot = threading.Lock()
        self._active = None
        self.connections = threading.BoundedSemaphore(4)
        self.path = _socket_path(address)
        self._bound = None
        super().__init__(str(address), DecisionHandler)

    def server_bind(self):
        import fcntl
        path = self.path
        parent = path.parent
        if parent.resolve(strict=True) != parent:
            raise ValueError("Use a short absolute socket path in a canonical directory")
        for directory in (parent, *parent.parents):
            info = directory.lstat()
            if directory == parent:
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise PermissionError("Private decision socket directory required")
            elif (info.st_uid not in (0, os.geteuid()) or
                  info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)):
                raise PermissionError("Untrusted decision socket directory")
        # Serialize startup and remove only a stale private socket after an
        # unclean stop. A live listener or an ambiguous path blocks startup.
        directory_fd = os.open(parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                prior = path.lstat()
            except FileNotFoundError:
                pass
            else:
                if (not stat.S_ISSOCK(prior.st_mode) or prior.st_uid != os.geteuid()
                        or prior.st_nlink != 1 or prior.st_mode & 0o077):
                    raise PermissionError("Invalid previous decision socket")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.settimeout(.25)
                    try:
                        probe.connect(str(path))
                    except ConnectionRefusedError:
                        if not os.path.samestat(prior, path.lstat()):
                            raise PermissionError("Decision socket changed")
                        path.unlink()
                    else:
                        raise FileExistsError("Decision socket already active")
            super().server_bind()
            self._bound = path.lstat()
            path.chmod(0o600)
            # Start listening before releasing the startup lock.
            self.socket.listen(self.request_queue_size)
        finally:
            os.close(directory_fd)

    def server_activate(self):
        pass  # Already listening under the directory lock.

    def server_close(self):
        # A listening socket cannot be reclaimed as stale during cleanup.
        # Once the name is free a successor may bind it immediately.
        try:
            if self._bound is not None and os.path.samestat(self._bound, self.path.lstat()):
                self.path.unlink()
        except FileNotFoundError:
            pass
        finally:
            self._bound = None
            super().server_close()

    def verify_request(self, request, client_address):
        try:
            _, uid, _ = struct.unpack("3i", request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            return uid == os.geteuid()
        except (OSError, struct.error):
            return False

    def process_request(self, request, client_address):
        if not self.connections.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 16\r\n"
                                b"Content-Type: application/json\r\nConnection: close\r\n\r\n{\"error\":\"busy\"}")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()

    def acquire_inference(self, started, timeout):
        with self._slot:
            if self._active is not None:
                return False
            self._active = started, started + timeout
            return True

    def release_inference(self):
        with self._slot:
            self._active = None

    def activity(self):
        with self._slot:
            if self._active is None:
                return {"busy": False, "inference_state": "idle", "active_seconds": None}
            started, deadline = self._active
            now = time.monotonic()
            return {"busy": True, "active_seconds": now - started,
                    "inference_state": "running" if now < deadline else "running_after_deadline"}

    def start_inference(self, body, started):
        finished, result = threading.Event(), []

        def run():
            try:
                result.append(_evaluate(self.engine, body, started, self.limits))
            finally:
                # HTTP deadlines discard results; Python threads cannot stop a torch forward.
                # Keep admission closed until the original forward actually returns.
                self.release_inference()
                finished.set()

        threading.Thread(target=run, name="laya-forward", daemon=True).start()
        return finished, result


class DecisionHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(3)
        self.read_expired = threading.Event()
        self.read_watchdog = threading.Timer(3, self._expire_read)
        self.read_watchdog.daemon = True
        self.read_watchdog.start()

    def _expire_read(self):
        self.read_expired.set()
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self):
        self.read_watchdog.cancel()
        super().finish()

    def log_message(self, format, *args):
        pass

    def _send(self, status, value):
        payload = _canonical(value)
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def do_GET(self):
        self.read_watchdog.cancel()
        if self.path != "/health":
            return self._send(404, {"error": "not_found"})
        engine = self.server.engine
        self._send(200, {"ready": bool(engine.ready), **self.server.activity(),
                         "option_token_limit": OPTION_TOKEN_LIMIT,
                         "model": dict(MODEL), "inference_slots": 1,
                         "max_len": self.server.limits.max_len, "head_max_len": self.server.limits.head_max_len,
                         "device": engine.device, "threads": engine.threads, "pid": os.getpid(),
                         "startup_seconds": getattr(engine, "startup_seconds", 0.0),
                         "warmed_up": bool(getattr(engine, "warmed_up", False))})

    def do_POST(self):
        started = time.monotonic()
        if self.path != "/v1/decision":
            return self._send(404, {"error": "not_found"})
        owns_slot = False
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0]):
                return self._send(400, {"error": "invalid_length"})
            if self.headers.get("Transfer-Encoding"):
                return self._send(400, {"error": "unsupported_encoding"})
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
                return self._send(415, {"error": "unsupported_media_type"})
            size = int(lengths[0])
            if not 0 < size <= MAX_BODY:
                return self._send(413, {"error": "body_limit"})
            self.connection.settimeout(3)
            payload = self.rfile.read(size)
            self.read_watchdog.cancel()
            if self.read_expired.is_set():
                raise TimeoutError("Request body deadline")
            if len(payload) != size:
                return self._send(400, {"error": "incomplete_body"})
            body = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object,
                              parse_constant=_invalid_constant)
            _validate(body)
            remaining = started + body["timeout_seconds"] - time.monotonic()
            if remaining <= 0:
                return self._send(200, _response(body, started, reason="deadline_exceeded"))
            # Only a validated request can receive a bound non-admission.
            # A connection-level 503 has no authority to invite another POST.
            ready = self.server.engine.ready
            if not ready or not self.server.acquire_inference(started, body["timeout_seconds"]):
                return self._send(503, {"format": FORMAT, "binding": body["binding"], "model": dict(MODEL),
                    "accepted": False, "error": "busy" if ready else "not_ready"})
            owns_slot = True
            finished, result = self.server.start_inference(body, started)
            owns_slot = False
            completed = finished.wait(max(0, started + body["timeout_seconds"] - time.monotonic()))
            if not completed or time.monotonic() >= started + body["timeout_seconds"]:
                return self._send(200, _response(body, started, reason="deadline_exceeded"))
            self._send(200, result[0])
        except TimeoutError:
            self._send(408, {"error": "body_timeout"})
        except OSError:
            self._send(408 if self.read_expired.is_set() else 400, {"error": "body_read_failed"})
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            self._send(422, {"error": "invalid_request"})
        finally:
            if owns_slot:
                self.server.release_inference()


def create_server(*, engine, socket_path, max_len=MAX_LEN, head_max_len=HEAD_MAX_LEN):
    """Create an unstarted owner-only server. The model has no TCP listener."""
    limits = InputLimits(max_len, head_max_len)
    if not hasattr(socket, "SO_PEERCRED") or not hasattr(socket, "AF_UNIX"):
        raise OSError("The decision service requires Linux peer credentials")
    return DecisionServer(engine, socket_path, limits)


class LayaEngine:
    """Load verified local artifacts; no routing, downloads, or startup forward."""

    def __init__(self, model_path, *, threads=2):
        started = time.monotonic()
        self.ready, self.warmed_up = False, False
        if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 32:
            raise ValueError("threads must be an integer from 1 to 32")
        directory = Path(model_path).resolve(strict=True)
        if not directory.is_dir():
            raise ValueError("model_path must be a local checkpoint directory")
        for relative, expected in PINNED_FILES.items():
            path = directory / relative
            size = path.stat().st_size
            if size != expected["size"]:
                raise ValueError("Pinned artifact size mismatch: " + relative)
            if "sha256" in expected:
                digest, identity = hashlib.sha256(), expected["sha256"]
            else:
                digest = hashlib.sha1(("blob %d\0" % size).encode("ascii"), usedforsecurity=False)
                identity = expected["git_blob_sha1"]
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != identity:
                raise ValueError("Pinned artifact digest mismatch: " + relative)
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["LAYA_CPU_AMP"] = "fp32"
        os.environ["USE_TF"] = "0"
        import laya
        import torch

        if laya.__version__ != MODEL["runtime_version"]:
            raise ValueError("The service requires laya==" + MODEL["runtime_version"])
        torch.set_num_threads(threads)
        torch.set_num_interop_threads(1)
        # Laya rewrites extra_special_tokens in tokenizer_config.json while loading.
        # Preserve verified source artifacts across restarts. The large immutable
        # files share disk blocks; only the config that Laya edits is copied.
        with tempfile.TemporaryDirectory(prefix=".laya-runtime-", dir=directory.parent) as temporary:
            runtime = Path(temporary)
            for relative in PINNED_FILES:
                target = runtime / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if relative == "tokenizer/tokenizer_config.json":
                    shutil.copyfile(directory / relative, target)
                else:
                    os.link(directory / relative, target)
            self._agent = laya.Agent(str(runtime), device="cpu", vegaml=False, backend="eager",
                                     revision=MODEL_REVISION)
        self.device = str(self._agent.device)
        if self.device != "cpu":
            raise RuntimeError("The decision engine did not load on CPU")
        self.tokenizer = self._agent.tok
        self.threads = torch.get_num_threads()
        self.startup_seconds = time.monotonic() - started
        self.ready = True

    def predict(self, state, questions, **kwargs):
        return self._agent.predict(state, questions, **kwargs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-path", type=Path, required=True)
    parser.add_argument("--socket", required=True, help="Absolute path under a private directory")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--max-len", type=int, default=MAX_LEN, help="Measured total encoder token budget")
    parser.add_argument("--head-max-len", type=int, default=HEAD_MAX_LEN, help="Question and option token budget")
    args = parser.parse_args(argv)
    try:
        InputLimits(args.max_len, args.head_max_len)
        socket_path = _socket_path(args.socket)
    except ValueError as error:
        parser.error(str(error))
    engine = LayaEngine(args.model_path, threads=args.threads)
    server = create_server(engine=engine, socket_path=socket_path,
                           max_len=args.max_len, head_max_len=args.head_max_len)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
