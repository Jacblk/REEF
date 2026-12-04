"""Original-only member turns through a locally managed Codex app-server.

Codex owns OAuth credentials. This adapter never reads them or starts login.
Native turn identifiers stay separate from Reef operation identifiers. A lost
mapping remains unknown, even if Codex can reload the surrounding thread.
"""

from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
from pathlib import Path
import queue
import threading
import time

from reef.brains.contracts import BackendResult
from reef.brains._impl.codex import CodexAppServer


def _reference(value):
    return type(value) is str and 0 < len(value) <= 200 and value.isprintable()


def _result(call, state, reason=None, *, session_id=None, confirms_turn=False):
    return BackendResult(state, session_id=session_id or call.session_id,
                         turn_id=call.turn_id, reason=reason, confirms_turn=confirms_turn)


@dataclass
class _Turn:
    call: object
    emit: object
    guard: object
    prompt: str
    notices: object = field(default_factory=lambda: queue.Queue(maxsize=1024))
    started: object = field(default_factory=threading.Event)
    native_id: str | None = None
    sent: bool = False
    cancel_requested: bool = False
    overflow: bool = False
    notice_bytes: int = 0


class _Runtime:
    def __init__(self, connection):
        options = connection.options
        self.client = CodexAppServer(options["command"], options["cwd"], options["codex_home"],
                                     timeout_seconds=options.get("timeout_seconds", 30))
        self.lock = threading.RLock()
        self.session_id = None
        self.open_attempted = False
        self.started = False
        self.unresolved = False
        self.active = None
        self.bindings = {}
        self.finished = {}
        self.client.subscribe(self.notice)

    def start(self):
        if not self.started:
            self.client.start()
            self.started = True

    def notice(self, method, params):
        if method not in {"item/agentMessage/delta", "turn/completed"} or type(params) is not dict:
            return
        with self.lock:
            active = self.active
            if active is None or params.get("threadId") != self.session_id:
                return
            turn = params.get("turn")
            native_id = params.get("turnId") if method == "item/agentMessage/delta" else (
                turn.get("id") if type(turn) is dict else None)
            if active.native_id is not None and native_id != active.native_id:
                return
            active.notice_bytes += len(json.dumps(params, ensure_ascii=True).encode("ascii"))
            if active.notice_bytes > 2 * 1048576:
                active.overflow = True
                return
            try:
                active.notices.put_nowait((method, params))
            except queue.Full:
                active.overflow = True


class CodexAppServerBackend:
    """Read-only native runtime with explicit OAuth and conservative recovery."""

    capabilities = frozenset({"streaming", "interrupt", "resume"})

    def __init__(self):
        self._lock = threading.RLock()
        self._runtimes = {}
        self._closed = False

    def validate(self, connection):
        if ((connection.protocol, connection.protocol_version, connection.execution_kind, connection.location)
                != ("codex_app_server", "2", "external_runtime", "local")
                or connection.auth_method != "oauth" or connection.credential_ref != "codex-managed"
                or connection.endpoint or not set(connection.capabilities) <= self.capabilities):
            raise ValueError("Codex requires a local runtime with Codex-managed OAuth")
        options = connection.options
        if set(options) - {"command", "cwd", "codex_home", "timeout_seconds", "turn_timeout_seconds"}:
            raise ValueError("Unknown Codex runtime option")
        command = options.get("command")
        if (type(command) is not list or not 1 <= len(command) <= 128
                or any(type(part) is not str or not part or len(part) > 4096 or "\x00" in part for part in command)
                or not Path(command[0]).is_absolute() or not Path(command[0]).is_file()):
            raise ValueError("An explicit absolute executable is required")
        for key in ("cwd", "codex_home"):
            value = options.get(key)
            if type(value) is not str or not Path(value).is_absolute() or not Path(value).is_dir():
                raise ValueError("Explicit existing runtime directories are required")
        for key, default, maximum in (("timeout_seconds", 30, 300), ("turn_timeout_seconds", 120, 3600)):
            value = options.get(key, default)
            if type(value) not in (int, float) or not math.isfinite(value) or not .1 <= value <= maximum:
                raise ValueError("Invalid Codex timeout")

    def _runtime(self, call, *, create=False):
        self.validate(call.connection)
        encoded = json.dumps(asdict(call.connection), sort_keys=True, separators=(",", ":")).encode()
        key = (call.member_id, call.generation, hashlib.sha256(encoded).hexdigest())
        with self._lock:
            runtime = self._runtimes.get(key)
            if runtime is None and create and not self._closed and len(self._runtimes) < 32:
                runtime = self._runtimes[key] = _Runtime(call.connection)
            return runtime

    @staticmethod
    def _authenticated(runtime):
        account = runtime.client.account()
        return account.get("authenticated") is True and account.get("auth_type") == "chatgpt"

    @staticmethod
    def _thread_parameters(connection):
        params = {"cwd": connection.options["cwd"], "sandbox": "read-only",
                  "approvalPolicy": "never", "modelProvider": "openai"}
        if connection.model:
            params["model"] = connection.model
        return params

    @staticmethod
    def _thread_id(response, connection):
        sandbox = response.get("sandbox", {})
        thread = response.get("thread", {})
        if (type(sandbox) is not dict or sandbox.get("type") != "readOnly"
                or sandbox.get("networkAccess", False) is not False
                or response.get("approvalPolicy") != "never" or response.get("modelProvider") != "openai"
                or type(response.get("cwd")) is not str
                or Path(response["cwd"]).resolve() != Path(connection.options["cwd"]).resolve()
                or type(thread) is not dict or not _reference(thread.get("id"))):
            raise ValueError("Codex did not confirm the restricted thread configuration")
        return thread["id"]

    def open(self, call, emit, guard):
        runtime = self._runtime(call, create=True)
        if runtime is None:
            return _result(call, "unknown", "runtime_unavailable")
        with runtime.lock:
            if runtime.session_id is not None:
                return _result(call, "ready", session_id=runtime.session_id)
            if runtime.open_attempted or call.session_id is not None:
                return _result(call, "unknown", "original_open_unresolved")
            runtime.open_attempted = True
        try:
            if not guard("open", {}):
                raise PermissionError()
            runtime.start()
            if not self._authenticated(runtime):
                with runtime.lock:
                    runtime.open_attempted = False
                return _result(call, "auth_required", "authentication_required")
            response = runtime.client.request("thread/start", self._thread_parameters(call.connection),
                                              guard=lambda: guard("open", {}))
            session_id = self._thread_id(response, call.connection)
            with runtime.lock:
                runtime.session_id = session_id
            return _result(call, "ready", session_id=session_id)
        except PermissionError:
            return _result(call, "failed", "not_authorized")
        except Exception:
            return _result(call, "unknown", "runtime_outcome_unavailable")

    def submit(self, call, prompt, emit, guard):
        if type(prompt) is not str or not prompt or len(prompt) > 4096 or not _reference(call.turn_id):
            raise ValueError("A bounded prompt and original Reef turn identity are required")
        runtime = self._runtime(call)
        if runtime is None or runtime.session_id != call.session_id:
            return _result(call, "unknown", "original_session_unavailable")
        fingerprint = (call.operation_id, hashlib.sha256(prompt.encode("utf-8")).hexdigest())
        with runtime.lock:
            prior = runtime.bindings.get(call.turn_id)
            if prior is not None and prior != fingerprint:
                return _result(call, "failed", "turn_binding_mismatch")
            if call.turn_id in runtime.finished:
                return runtime.finished[call.turn_id]
            if runtime.active is not None or runtime.client.failed or runtime.unresolved:
                return _result(call, "unknown", "original_turn_unresolved")
            if len(runtime.bindings) >= 256 and prior is None:
                return _result(call, "failed", "session_turn_capacity")
            runtime.bindings[call.turn_id] = fingerprint
            active = runtime.active = _Turn(call, emit, guard, prompt)

        def authorized():
            with runtime.lock:
                if runtime.active is not active or active.cancel_requested or not guard("submit", {"prompt": prompt}):
                    return False
                active.sent = True
                return True

        try:
            if not self._authenticated(runtime):
                result = _result(call, "auth_required", "authentication_required")
            else:
                params = {"threadId": call.session_id, "input": [{"type": "text", "text": prompt}],
                          "cwd": call.connection.options["cwd"], "approvalPolicy": "never",
                          "sandboxPolicy": {"type": "readOnly", "networkAccess": False}}
                response = runtime.client.request("turn/start", params, guard=authorized)
                turn = response.get("turn", {})
                if type(turn) is not dict or not _reference(turn.get("id")):
                    raise ValueError("Missing native turn identity")
                with runtime.lock:
                    active.native_id = turn["id"]
                    active.started.set()
                result = self._wait_turn(runtime, active)
        except PermissionError:
            result = _result(call, "cancelled" if active.cancel_requested and not active.sent else "failed",
                             None if active.cancel_requested and not active.sent else "not_authorized")
        except Exception:
            result = _result(call, "unknown", "runtime_outcome_unavailable")
        finally:
            active.started.set()
        with runtime.lock:
            if result.state != "auth_required":
                runtime.finished[call.turn_id] = result
            if result.state == "unknown":
                runtime.unresolved = True
            if runtime.active is active:
                runtime.active = None
        return result

    @staticmethod
    def _wait_turn(runtime, active):
        call = active.call
        deadline = time.monotonic() + call.connection.options.get("turn_timeout_seconds", 120)
        while time.monotonic() < deadline:
            if active.overflow:
                return _result(call, "unknown", "runtime_event_limit")
            try:
                method, params = active.notices.get(timeout=min(.05, max(.001, deadline - time.monotonic())))
            except queue.Empty:
                if runtime.client.failed:
                    return _result(call, "unknown", "runtime_outcome_unavailable")
                continue
            if method == "item/agentMessage/delta":
                if params.get("turnId") != active.native_id:
                    continue
                output = params.get("delta")
                if type(output) is not str:
                    return _result(call, "unknown", "invalid_runtime_event")
                # Even escaped astral Unicode fits the manager's 8192-byte event limit.
                for offset in range(0, len(output), 500):
                    active.emit({"kind": "output", "text": output[offset:offset + 500]})
            else:
                turn = params.get("turn", {})
                if type(turn) is not dict or turn.get("id") != active.native_id:
                    continue
                state = {"completed": "completed", "interrupted": "cancelled", "failed": "failed"}.get(turn.get("status"))
                if state is None:
                    return _result(call, "unknown", "invalid_runtime_event")
                return _result(call, state, "runtime_failed" if state == "failed" else None)
        return _result(call, "unknown", "original_turn_timeout")

    def interrupt(self, call, emit, guard):
        runtime = self._runtime(call)
        if runtime is None or runtime.session_id != call.session_id:
            return _result(call, "unknown", "original_session_unavailable")
        with runtime.lock:
            if call.turn_id in runtime.finished:
                return replace(runtime.finished[call.turn_id], confirms_turn=True)
            active = runtime.active
            if active is None or active.call.turn_id != call.turn_id:
                return _result(call, "unknown", "original_turn_unresolved")
            if not guard("interrupt", {}):
                return _result(call, "failed", "not_authorized")
            if not active.sent:
                active.cancel_requested = True
                return _result(call, "cancelled", confirms_turn=True)
        active.started.wait(call.connection.options.get("timeout_seconds", 30))
        with runtime.lock:
            if call.turn_id in runtime.finished:
                return replace(runtime.finished[call.turn_id], confirms_turn=True)
            if active.native_id is None or runtime.active is not active:
                return _result(call, "unknown", "original_turn_unresolved")
        try:
            runtime.client.request("turn/interrupt", {"threadId": call.session_id, "turnId": active.native_id},
                                   guard=lambda: guard("interrupt", {}))
            # The acknowledgement is not proof that the original turn stopped.
            return _result(call, "running")
        except PermissionError:
            return _result(call, "failed", "not_authorized")
        except Exception:
            return _result(call, "unknown", "runtime_outcome_unavailable")

    def resume(self, call, emit, guard):
        if not _reference(call.session_id):
            return _result(call, "unknown", "original_session_unavailable")
        runtime = self._runtime(call)
        if runtime is not None:
            with runtime.lock:
                if runtime.session_id is not None and runtime.session_id != call.session_id:
                    return _result(call, "unknown", "original_session_unavailable")
                if call.turn_id in runtime.finished:
                    return replace(runtime.finished[call.turn_id], confirms_turn=True)
                if runtime.active is not None and runtime.active.call.turn_id == call.turn_id:
                    return _result(call, "unknown" if runtime.client.failed else "running", confirms_turn=True)
                if call.turn_id is not None:
                    return _result(call, "unknown", "original_turn_unresolved")
                if runtime.unresolved:
                    return _result(call, "unknown", "original_turn_unresolved")
                if runtime.session_id is not None and not runtime.client.failed:
                    return _result(call, "ready")
        # A fresh process has no trustworthy Reef-to-native turn mapping.
        if call.turn_id is not None:
            return _result(call, "unknown", "original_turn_unresolved")
        runtime = self._runtime(call, create=True)
        if runtime is None or runtime.client.failed:
            return _result(call, "unknown", "runtime_unavailable")
        with runtime.lock:
            if runtime.open_attempted:
                return _result(call, "unknown", "original_resume_unresolved")
            runtime.open_attempted = True
        try:
            if not guard("resume", {}):
                raise PermissionError()
            runtime.start()
            if not self._authenticated(runtime):
                with runtime.lock:
                    runtime.open_attempted = False
                return _result(call, "auth_required", "authentication_required")
            params = {**self._thread_parameters(call.connection), "threadId": call.session_id, "excludeTurns": True}
            response = runtime.client.request("thread/resume", params, guard=lambda: guard("resume", {}))
            session_id = self._thread_id(response, call.connection)
            if session_id != call.session_id:
                return _result(call, "unknown", "original_session_unavailable")
            with runtime.lock:
                runtime.session_id = session_id
            return _result(call, "ready")
        except PermissionError:
            return _result(call, "failed", "not_authorized")
        except Exception:
            return _result(call, "unknown", "runtime_outcome_unavailable")

    def close(self):
        with self._lock:
            self._closed = True
            runtimes = list(self._runtimes.values())
        for runtime in runtimes:
            runtime.client.unsubscribe(runtime.notice)
            runtime.client.close()
