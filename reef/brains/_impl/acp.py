"""ACP v1 over stdio for an explicitly trusted local agent executable.

This is a protocol boundary, not an OS sandbox. The configured agent may execute
its own native tools. Client filesystem/terminal methods are never advertised or
implemented. Operators must supply the process isolation and credential strategy.
No login, prompt retry, or session replacement is implicit.
"""

from dataclasses import asdict, replace
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
from uuid import uuid4

from reef._client_process import signal_client, wait_exit
from reef.brains._impl.shellenv import filter_env
from reef.brains.contracts import BackendResult


_FRAME_BYTES = 1048576
_OPTION_KINDS = {"allow_once", "allow_always", "reject_once", "reject_always"}
_PROCESS_ENV = frozenset({"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "LANG", "LC_ALL", "LC_CTYPE"})
_BLOCKED_ENV = frozenset({"PYTHONPATH", "PYTHONSTARTUP", "NODE_OPTIONS",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "BASH_ENV", "ENV"})


class _Unavailable(Exception):
    pass


class _Deadline(_Unavailable):
    pass


class _RPCError(Exception):
    def __init__(self, code):
        self.code = code


class _Unsupported(Exception):
    pass


def _reference(value):
    return type(value) is str and 0 < len(value) <= 200


def _result(call, state, reason=None, session_id=None, confirms_turn=False):
    return BackendResult(state, session_id=session_id or call.session_id,
                         turn_id=call.turn_id, reason=reason, confirms_turn=confirms_turn)


class _Peer:
    """One process, one member generation, independent read/write pumps."""

    def __init__(self, connection, environment, secret, guard, action):
        self.timeout = connection.options.get("timeout_seconds", 60)
        self.secret = secret
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.permission_since = None
        self.permission_elapsed = 0
        self.pending = {}
        self.permissions = {}
        self.outgoing = queue.Queue(maxsize=32)
        self.failed = False
        self.session_id = None
        self.load_session = False
        self.active = None
        self.finished = {}
        self.turn_bindings = {}
        self.sequence = 0
        self.updates = 0
        self.output_bytes = 0
        self.output_tail = ""
        self.cancel_requested = False
        self.tool_calls = {}
        if not guard(action, {}):
            raise PermissionError("Not authorized")
        self.process = subprocess.Popen(connection.options["command"],
            cwd=connection.options["cwd"], env=environment, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False,
            start_new_session=os.name == "posix",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.writer = threading.Thread(target=self._write_loop, daemon=True, name="reef-acp-write")
        self.reader = threading.Thread(target=self._read_loop, daemon=True, name="reef-acp-read")
        self.writer.start()
        self.reader.start()

    def sanitize(self, value):
        return value.replace(self.secret, "[redacted]") if self.secret else value

    def sanitized_json(self, value):
        if type(value) is str:
            return self.sanitize(value)
        if type(value) is list:
            return [self.sanitized_json(item) for item in value]
        if type(value) is dict:
            return {self.sanitize(key): self.sanitized_json(item) for key, item in value.items()}
        return value

    def _fail(self, *, graceful=False):
        with self.lock:
            if self.failed:
                return
            self.failed = True
            self.changed.notify_all()
        try:
            signal_client(self.process, force=not graceful)
        except OSError:
            try:
                self.process.kill()
            except OSError:
                pass
        try:
            self.outgoing.put_nowait(None)
        except queue.Full:
            pass

    def close(self):
        self._fail(graceful=True)
        wait_exit(self.process, .5)
        try:
            signal_client(self.process, force=True)
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            # No restart is authorized. The owner can still observe the peer.
            return
        for thread in (self.reader, self.writer):
            if thread is not threading.current_thread():
                thread.join(timeout=1)
        # A trusted runtime may have descendants holding inherited pipe handles.
        # Never wait indefinitely for a buffered stream lock held by such a read.
        for stream, thread in ((self.process.stdin, self.writer), (self.process.stdout, self.reader)):
            if not thread.is_alive():
                stream.close()

    def _write_loop(self):
        while True:
            item = self.outgoing.get()
            if item is None:
                return
            payload, guard, done, errors, deadline = item
            try:
                if self.failed:
                    raise _Unavailable()
                if guard is not None and not guard():
                    raise PermissionError("Not authorized")
                if self.failed or time.monotonic() >= deadline:
                    raise _Deadline()
                self.process.stdin.write(payload)
                self.process.stdin.flush()
            except (PermissionError, _Deadline) as error:
                errors.append(error)
            except Exception:
                errors.append(_Unavailable())
                self._fail()
            finally:
                done.set()
            if self.failed:
                return

    def send(self, message, guard=None, *, deadline=None):
        deadline = time.monotonic() + self.timeout if deadline is None else deadline
        if self.failed:
            raise _Unavailable()
        payload = (json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=True,
                              separators=(",", ":")) + "\n").encode("utf-8")
        if len(payload) > _FRAME_BYTES:
            raise ValueError("ACP message exceeds the configured boundary")
        done, errors = threading.Event(), []
        try:
            self.outgoing.put((payload, guard, done, errors, deadline), timeout=max(0, deadline - time.monotonic()))
        except queue.Full:
            self._fail()
            raise _Deadline() from None
        if not done.wait(max(0, deadline - time.monotonic())):
            self._fail()
            raise _Deadline()
        if errors:
            raise errors[0]

    def request(self, method, params, guard):
        deadline = time.monotonic() + self.timeout
        with self.lock:
            if self.failed:
                raise _Unavailable()
            self.sequence += 1
            identifier = "reef-" + str(self.sequence)
            self.pending[identifier] = None
        try:
            self.send({"id": identifier, "method": method, "params": params}, guard, deadline=deadline)
            with self.changed:
                while self.pending[identifier] is None and not self.failed:
                    # Only an outstanding human decision suspends the prompt.
                    # Guard checks, writes and ordinary progress share one budget.
                    paused = method == "session/prompt" and self.permission_since is not None
                    elapsed = self.permission_elapsed if method == "session/prompt" else 0
                    now = self.permission_since if paused else time.monotonic()
                    remaining = deadline + elapsed - now
                    if remaining <= 0:
                        self._fail()
                        raise _Deadline()
                    self.changed.wait(None if paused else remaining)
                message = self.pending[identifier]
            if message is None:
                raise _Unavailable()
            if "error" in message:
                error = message["error"]
                raise _RPCError(error.get("code") if type(error) is dict else None)
            if type(message.get("result")) is not dict:
                self._fail()
                raise _Unavailable()
            return message["result"]
        finally:
            with self.lock:
                self.pending.pop(identifier, None)

    def _read_loop(self):
        try:
            while True:
                line = self.process.stdout.readline(_FRAME_BYTES + 1)
                if not line or len(line) > _FRAME_BYTES or not line.endswith(b"\n"):
                    raise _Unavailable()
                message = json.loads(line.decode("utf-8"))
                if type(message) is not dict or message.get("jsonrpc") != "2.0":
                    raise _Unavailable()
                identifier = message.get("id")
                if "id" in message and type(identifier) not in (str, int):
                    raise _Unavailable()
                if "method" in message:
                    if type(message["method"]) is not str or type(message.get("params", {})) is not dict:
                        raise _Unavailable()
                    if "id" in message:
                        self._incoming_request(message)
                    else:
                        self._notification(message)
                else:
                    if ("result" in message) == ("error" in message):
                        raise _Unavailable()
                    with self.lock:
                        if identifier in self.pending and self.pending[identifier] is None:
                            self.pending[identifier] = message
                            self.changed.notify_all()
        except Exception:
            self._fail()

    def _notification(self, message):
        if message["method"] != "session/update":
            return
        params = message.get("params", {})
        with self.lock:
            active = self.active
        if active is None or params.get("sessionId") != self.session_id:
            return
        update = params.get("update")
        if type(update) is not dict:
            return
        if update.get("sessionUpdate") in {"tool_call", "tool_call_update"}:
            identifier = update.get("toolCallId")
            if not _reference(identifier):
                raise _Unavailable()
            previous = self.tool_calls.get(identifier, {})
            tool_call = {**previous, **update}
            if len(self.tool_calls) >= 128 and identifier not in self.tool_calls:
                raise _Unavailable()
            if len(json.dumps(tool_call, ensure_ascii=True)) > 4096:
                raise _Unavailable()
            self.tool_calls[identifier] = tool_call
            return
        if update.get("sessionUpdate") != "agent_message_chunk":
            return
        content = update.get("content")
        if type(content) is not dict or content.get("type") != "text" or type(content.get("text")) is not str:
            raise _Unavailable()
        value = content["text"]
        self.updates += 1
        self.output_bytes += len(value.encode("utf-8"))
        if self.updates > 4096 or self.output_bytes > _FRAME_BYTES:
            raise _Unavailable()
        value = self.sanitize(self.output_tail + value)
        retained = min(len(value), len(self.secret) - 1) if self.secret else 0
        self.output_tail = value[len(value) - retained:] if retained else ""
        value = value[:len(value) - retained] if retained else value
        self._emit_text(active, value)

    def _emit_text(self, active, value):
        # JSON's worst case escaping keeps each public event below 8192 bytes.
        for offset in range(0, len(value), 512):
            active[1]({"kind": "output", "text": value[offset:offset + 512]})

    def _incoming_request(self, message):
        if message["method"] != "session/request_permission":
            self.send({"id": message["id"], "error": {"code": -32601, "message": "Client method unavailable"}})
            return
        params = message.get("params", {})
        with self.lock:
            active = self.active
            available = len(self.permissions) < 8 and not self.cancel_requested
            if any(pending[0] == message["id"] for pending in self.permissions.values()):
                raise _Unavailable()
        options = params.get("options")
        tool_call = params.get("toolCall")
        valid = (active is not None and available and params.get("sessionId") == self.session_id
                 and type(options) is list and 1 <= len(options) <= 16 and type(tool_call) is dict)
        if valid:
            for option in options:
                if (type(option) is not dict or not _reference(option.get("optionId"))
                        or type(option.get("name")) is not str or len(option["name"]) > 200
                        or option.get("kind") not in _OPTION_KINDS):
                    valid = False
                    break
        if valid:
            tool_call = {**self.tool_calls.get(tool_call.get("toolCallId"), {}), **tool_call}
            description = json.dumps(self.sanitized_json(tool_call), ensure_ascii=True, separators=(",", ":"))
            valid = (_reference(tool_call.get("toolCallId")) and type(tool_call.get("title")) is str
                     and bool(tool_call["title"]) and len(description) <= 2500 and
                     len({option["optionId"] for option in options}) == len(options))
        if not valid:
            self.send({"id": message["id"], "result": {"outcome": {"outcome": "cancelled"}}})
            return
        request_id = uuid4().hex
        options = [{**option, "public_id": uuid4().hex} for option in options]
        event = {"kind": "permission", "request_id": request_id, "description": description,
                 "options": [{"option_id": option["public_id"], "kind": option["kind"],
                              "label": self.sanitize(option["name"])} for option in options]}
        if len(json.dumps(event, ensure_ascii=True).encode("utf-8")) > 8192:
            self.send({"id": message["id"], "result": {"outcome": {"outcome": "cancelled"}}})
            return
        with self.lock:
            cancelled = self.active is not active or self.cancel_requested
            if not cancelled:
                self.permissions[request_id] = (message["id"], options, tool_call, active)
        if cancelled:
            self.send({"id": message["id"], "result": {"outcome": {"outcome": "cancelled"}}})
            return
        active[1](event)
        with self.lock:
            if request_id in self.permissions and self.permission_since is None:
                self.permission_since = time.monotonic()
                self.changed.notify_all()

    def _resume_prompt_clock(self):
        if not self.permissions and self.permission_since is not None:
            self.permission_elapsed += time.monotonic() - self.permission_since
            self.permission_since = None
            self.changed.notify_all()

    def cancel_permissions(self):
        with self.lock:
            pending = list(self.permissions.values())
            self.permissions.clear()
            self._resume_prompt_clock()
        for identifier, *_ in pending:
            self.send({"id": identifier, "result": {"outcome": {"outcome": "cancelled"}}})


class ACPBackend:
    """A bounded generic ACP adapter; negotiated loading never resends a prompt."""

    capabilities = frozenset({"streaming", "interrupt", "permissions", "resume"})

    def __init__(self, broker=None):
        self.broker = broker
        self._peers = {}
        self._lock = threading.RLock()
        self._closed = False
        self._auth_retry = {}

    def validate(self, connection):
        if (connection.protocol != "acp" or connection.protocol_version != "1"
                or connection.execution_kind != "external_runtime" or connection.location != "local"
                or connection.endpoint or connection.model):
            raise ValueError("ACP requires a configured local runtime and its own model selection")
        options = connection.options
        if set(options) - {"command", "cwd", "timeout_seconds", "credential_env", "env_policy"}:
            raise ValueError("Unknown ACP process option")
        command, cwd = options.get("command"), options.get("cwd")
        if (type(command) is not list or not 1 <= len(command) <= 128
                or any(type(part) is not str or not part or len(part) > 4096 or "\x00" in part for part in command)
                or not Path(command[0]).is_absolute() or not Path(command[0]).is_file()
                or type(cwd) is not str or not Path(cwd).is_absolute() or not Path(cwd).is_dir()):
            raise ValueError("An explicit absolute executable and working directory are required")
        timeout = options.get("timeout_seconds", 60)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not .1 <= timeout <= 300:
            raise ValueError("Invalid ACP timeout")
        env_policy = options.get("env_policy")
        if env_policy is not None:
            if type(env_policy) is not dict:
                raise ValueError("Invalid ACP env_policy")
            filtered_check = filter_env({}, env_policy)
            if any(name.upper() in _BLOCKED_ENV for name in filtered_check):
                raise ValueError("ACP env_policy may not set blocked loader variables")
        variable = options.get("credential_env")
        if connection.auth_method == "none":
            if variable is not None:
                raise ValueError("A credential environment variable requires managed authentication")
        elif (self.broker is None or type(variable) is not str
                or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,100}", variable) is None
                or variable.upper() in _PROCESS_ENV | _BLOCKED_ENV):
            raise ValueError("An explicit credential broker and token environment variable are required")

    def _key(self, call):
        identity = json.dumps(asdict(call.connection), sort_keys=True, separators=(",", ":"))
        return (call.member_id, call.generation, hashlib.sha256(identity.encode()).hexdigest())

    def _existing(self, call):
        self.validate(call.connection)
        with self._lock:
            return self._peers.get(self._key(call))

    def _start(self, call, guard, action):
        self.validate(call.connection)
        with self._lock:
            if self._closed or len(self._peers) >= 32:
                raise _Unavailable()
            key = self._key(call)
            if key in self._peers:
                return self._peers[key]
            secret = None
            env_policy = call.connection.options.get("env_policy")
            if env_policy is not None:
                environment = {
                    name: value
                    for name, value in filter_env(os.environ, env_policy).items()
                    if name.upper() not in _BLOCKED_ENV
                }
            else:
                environment = {name: value for name, value in os.environ.items() if name.upper() in _PROCESS_ENV}
            if call.connection.auth_method != "none":
                lease = self.broker.acquire(call.connection.credential_ref, call.connection.auth_method)
                secret = lease.access_token
                environment[call.connection.options["credential_env"]] = secret
            peer = _Peer(call.connection, environment, secret, guard, action)
            self._peers[key] = peer
        result = peer.request("initialize", {"protocolVersion": 1, "clientCapabilities": {},
            "clientInfo": {"name": "reef", "version": "1"}}, lambda: guard(action, {}))
        if type(result.get("protocolVersion")) is not int or result["protocolVersion"] != 1:
            peer.close()
            raise _RPCError(-32600)
        capabilities = result.get("agentCapabilities", {})
        if type(capabilities) is not dict:
            peer.close()
            raise _RPCError(-32600)
        peer.load_session = capabilities.get("loadSession") is True
        if "resume" in call.connection.capabilities and not peer.load_session:
            peer.close()
            raise _Unsupported()
        return peer

    def _failure(self, call, error):
        if isinstance(error, _Deadline):
            return _result(call, "unknown", "protocol_deadline_exceeded")
        if isinstance(error, PermissionError):
            return _result(call, "failed", "not_authorized")
        if isinstance(error, _Unsupported):
            return _result(call, "failed", "unsupported_capability")
        if isinstance(error, _RPCError):
            return _result(call, "auth_required" if error.code == -32000 else "failed",
                           "authentication_required" if error.code == -32000 else "protocol_rejected")
        # Broker errors are imported lazily so no vendor authentication is coupled here.
        from reef.brains._impl.auth import AuthRequired
        if isinstance(error, AuthRequired):
            return _result(call, "auth_required", "authentication_required")
        return _result(call, "unknown", "protocol_outcome_unavailable")

    def _forget_auth_rejected(self, call):
        # Authentication rejection is definitive: no session/turn was accepted.
        # An explicit later call may acquire a fresh lease, never an automatic login.
        with self._lock:
            peer = self._peers.pop(self._key(call), None)
        if peer is not None:
            peer.close()

    def open(self, call, emit, guard):
        try:
            peer = self._existing(call)
            if peer is not None:
                if peer.session_id and not peer.failed:
                    return _result(call, "ready", session_id=peer.session_id)
                return _result(call, "unknown", "original_open_unresolved")
            if call.session_id is not None:
                return _result(call, "unknown", "existing_session_requires_resume")
            peer = self._start(call, guard, "open")
            response = peer.request("session/new", {"cwd": call.connection.options["cwd"], "mcpServers": []},
                                    lambda: guard("open", {}))
            if (not _reference(response.get("sessionId"))
                    or peer.secret and peer.secret in response["sessionId"]):
                peer.close()
                return _result(call, "unknown", "invalid_session_reference")
            peer.session_id = response["sessionId"]
            return _result(call, "ready", session_id=peer.session_id)
        except Exception as error:
            result = self._failure(call, error)
            if result.state == "auth_required":
                self._forget_auth_rejected(call)
            return result

    def submit(self, call, prompt, emit, guard):
        if type(prompt) is not str or len(prompt) > 4096 or not _reference(call.turn_id):
            raise ValueError("A bounded text prompt and turn identity are required")
        peer = self._existing(call)
        if peer is None:
            with self._lock:
                retry = self._auth_retry.get(self._key(call))
            if retry is not None and retry != (call.session_id, call.turn_id, call.operation_id, prompt):
                return _result(call, "failed", "turn_binding_mismatch")
            if retry is not None:
                try:
                    peer = self._start(call, guard, "submit")
                    if not peer.load_session:
                        return _result(call, "failed", "resume_unsupported")
                    peer.request("session/load", {"sessionId": call.session_id,
                        "cwd": call.connection.options["cwd"], "mcpServers": []}, lambda: guard("submit", {"prompt": prompt}))
                    peer.session_id = call.session_id
                except Exception as error:
                    result = self._failure(call, error)
                    if result.state == "auth_required":
                        self._forget_auth_rejected(call)
                    return result
        if peer is None or peer.session_id != call.session_id:
            return _result(call, "unknown", "session_unavailable")
        with peer.lock:
            fingerprint = (call.operation_id, hashlib.sha256(prompt.encode("utf-8")).hexdigest())
            if call.turn_id in peer.turn_bindings and peer.turn_bindings[call.turn_id] != fingerprint:
                return _result(call, "failed", "turn_binding_mismatch")
            if call.turn_id in peer.finished:
                return peer.finished[call.turn_id]
            if peer.active is not None or peer.failed:
                return _result(call, "unknown", "original_turn_unresolved")
            if len(peer.finished) >= 256:
                return _result(call, "failed", "session_turn_capacity")
            peer.turn_bindings[call.turn_id] = fingerprint
            active = (call, emit, guard, prompt)
            peer.active = active
            peer.permission_elapsed = 0
            peer.updates, peer.output_bytes = 0, 0
            peer.output_tail = ""
            peer.cancel_requested = False
            peer.tool_calls.clear()
        try:
            response = peer.request("session/prompt", {"sessionId": call.session_id,
                "prompt": [{"type": "text", "text": prompt}]}, lambda: guard("submit", {"prompt": prompt}))
            stop = response.get("stopReason")
            if stop not in {"end_turn", "max_tokens", "max_turn_requests", "refusal", "cancelled"}:
                raise _Unavailable()
            peer._emit_text(active, peer.sanitize(peer.output_tail))
            peer.output_tail = ""
            reason = {"max_tokens": "output_truncated", "max_turn_requests": "turn_limit_reached",
                      "refusal": "runtime_refused"}.get(stop)
            state = "failed" if reason else "cancelled" if stop == "cancelled" else "completed"
            result = _result(call, state, reason)
        except Exception as error:
            result = self._failure(call, error)
        finally:
            try:
                peer.cancel_permissions()
            except Exception:
                peer._fail()
            with peer.lock:
                peer.active = None
        with peer.lock:
            peer.finished[call.turn_id] = result
        if result.state == "unknown":
            peer._fail()
        with self._lock:
            if result.state == "auth_required":
                self._auth_retry[self._key(call)] = (call.session_id, call.turn_id, call.operation_id, prompt)
            else:
                self._auth_retry.pop(self._key(call), None)
        if result.state == "auth_required":
            self._forget_auth_rejected(call)
        return result

    def interrupt(self, call, emit, guard):
        peer = self._existing(call)
        if peer is None or peer.session_id != call.session_id:
            return _result(call, "unknown", "session_unavailable")
        with peer.lock:
            if call.turn_id in peer.finished:
                return replace(peer.finished[call.turn_id], confirms_turn=True)
            if peer.active is None or peer.active[0].turn_id != call.turn_id:
                return _result(call, "unknown", "original_turn_unresolved")
        try:
            def authorized():
                if not guard("interrupt", {}):
                    return False
                with peer.lock:
                    if peer.active is None or peer.active[0].turn_id != call.turn_id:
                        return False
                    peer.cancel_requested = True
                return True
            peer.send({"method": "session/cancel", "params": {"sessionId": call.session_id}},
                      authorized)
            peer.cancel_permissions()
            return _result(call, "running")
        except Exception as error:
            return self._failure(call, error)

    def respond(self, call, request_id, response, emit, guard):
        peer = self._existing(call)
        if peer is None or peer.session_id != call.session_id:
            return _result(call, "unknown", "session_unavailable")
        with peer.lock:
            pending = peer.permissions.get(request_id)
            if pending is None or pending[3][0].turn_id != call.turn_id:
                return _result(call, "failed", "permission_unavailable")
            identifier, options, tool_call, active = pending
            selected = next((option for option in options if response == {"option_id": option["public_id"]}), None)
            cancelled = response == {"cancelled": True} and type(response.get("cancelled")) is bool
            if selected is None and not cancelled:
                return _result(call, "failed", "invalid_permission_response")
            del peer.permissions[request_id]
            peer._resume_prompt_clock()

        def authorized():
            with peer.lock:
                if peer.active is not active or peer.cancel_requested:
                    return False
            if not guard("respond", {"request_id": request_id, "response": response}):
                return False
            if selected and selected["kind"].startswith("allow_"):
                return (active[2]("submit", {"prompt": active[3]}) and
                        guard("tool", {"request_id": request_id, "tool_call": tool_call,
                                       "option_id": selected["optionId"]}))
            return True

        outcome = {"outcome": "selected", "optionId": selected["optionId"]} if selected else {"outcome": "cancelled"}
        try:
            peer.send({"id": identifier, "result": {"outcome": outcome}}, authorized)
            return _result(call, "running")
        except PermissionError:
            # Denial is never converted to approval and unblocks the original turn.
            try:
                peer.send({"id": identifier, "result": {"outcome": {"outcome": "cancelled"}}})
            except Exception:
                peer._fail()
            return _result(call, "failed", "not_authorized")
        except Exception as error:
            return self._failure(call, error)

    def resume(self, call, emit, guard):
        if call.session_id is None:
            return _result(call, "unknown", "original_session_unavailable")
        try:
            peer = self._existing(call)
            if peer is not None:
                with peer.lock:
                    if peer.session_id != call.session_id:
                        return _result(call, "unknown", "original_session_unavailable")
                    if call.turn_id in peer.finished:
                        return replace(peer.finished[call.turn_id], confirms_turn=True)
                    if peer.failed:
                        return _result(call, "unknown", "original_session_unavailable", confirms_turn=True)
                    if peer.active is not None:
                        if peer.active[0].turn_id != call.turn_id:
                            return _result(call, "unknown", "original_turn_unresolved")
                        return _result(call, "waiting_permission" if peer.permissions else "running", confirms_turn=True)
                    return _result(call, "unknown" if call.turn_id else "ready",
                                   "original_turn_unresolved" if call.turn_id else None, confirms_turn=bool(call.turn_id))
            peer = self._start(call, guard, "resume")
            if not peer.load_session:
                return _result(call, "failed", "resume_unsupported")
            peer.request("session/load", {"sessionId": call.session_id,
                "cwd": call.connection.options["cwd"], "mcpServers": []}, lambda: guard("resume", {}))
            peer.session_id = call.session_id
            return _result(call, "unknown" if call.turn_id else "ready",
                           "original_turn_unresolved" if call.turn_id else None, confirms_turn=bool(call.turn_id))
        except Exception as error:
            result = self._failure(call, error)
            if result.state == "auth_required":
                self._forget_auth_rejected(call)
            return result

    def close(self):
        with self._lock:
            self._closed = True
            peers = list(self._peers.values())
        for peer in peers:
            peer.close()
