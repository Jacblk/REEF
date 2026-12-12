"""Reach a member's workspace through the bound QEMU serial channel."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import stat
import struct
import threading
import time
from uuid import uuid4

from reef.capabilities import Context
from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy


MAX_FRAME = 32768


def _decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate transport key")
            result[key] = value
        return result
    try:
        value = json_copy(json.loads(raw, object_pairs_hook=unique), MAX_FRAME)
    except RecursionError as exc:
        raise ValueError("Guest frame exceeds nesting limit") from exc
    if type(value) is not dict:
        raise ValueError("Expected a guest response object")
    return value


class GuestChannel:
    """One correlated serial exchange, never an implicit side-effect retry."""

    def __init__(self, control_path, *, principal, scope, verify, peer_pid=None, timeout_seconds=75):
        if (not callable(verify) or type(peer_pid) is not int or peer_pid <= 0
                or type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 120):
            raise ValueError("Pinned Habitat verification and finite timeout are required")
        self.path = Path(control_path).absolute()
        self.principal, self.scope = principal, scope
        self.verify, self.peer_pid, self.timeout_seconds = verify, peer_pid, timeout_seconds
        self._thread_lock = threading.Lock()

    @contextmanager
    def _exclusive(self):
        with self._thread_lock:
            import fcntl
            lock_path = self.path.with_name("guest-channel.lock")
            if lock_path.is_symlink():
                raise ValueError("Redirected guest transport lock")
            descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield
            finally:
                os.close(descriptor)

    def request(self, method, *, context=None, **arguments):
        identity = uuid4().hex
        request = {"request_id": identity, "method": method, **arguments}
        if context is not None:
            request["context"] = {"principal": context.principal, "scope": context.scope,
                                  "guest_boot": context.guest_boot}
        raw = json.dumps(json_copy(request, MAX_FRAME), ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(raw) > MAX_FRAME + 1:
            raise ValueError("Guest request exceeds transport budget")
        with self._exclusive():
            if self.verify() is not True:
                raise ValueError("Original Habitat is not verified")
            info = self.path.lstat()
            if self.path.resolve(strict=True) != self.path or not stat.S_ISSOCK(info.st_mode):
                raise ValueError("Guest transport socket unavailable")
            deadline = time.monotonic() + self.timeout_seconds
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout_seconds)
                connection.connect(str(self.path))
                if not os.path.samestat(info, self.path.lstat()):
                    raise ValueError("Guest socket changed during connection")
                if self.peer_pid is not None:
                    peer = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if peer[0] != self.peer_pid or peer[1] != os.getuid():
                        raise ValueError("Guest socket peer differs from pinned QEMU")
                connection.sendall(raw)
                # QMP can report "running" before Debian opens ttyS1. Only an
                # empty hello can be probed again on this verified connection.
                probing = method == "hello" and not arguments and context is None
                buffer = b""
                discarded = 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Guest response unconfirmed")
                    connection.settimeout(min(remaining, 1) if probing else remaining)
                    try:
                        chunk = connection.recv(4096)
                    except TimeoutError:
                        if not probing or time.monotonic() >= deadline:
                            raise
                        connection.sendall(raw)
                        continue
                    if not chunk:
                        raise OSError("Guest control connection closed")
                    buffer += chunk
                    if len(buffer) > MAX_FRAME * 2:
                        raise ValueError("Guest response exceeds frame budget")
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if len(line) > MAX_FRAME:
                            raise ValueError("Guest response exceeds frame budget")
                        response = _decode(line)
                        if response.get("request_id") != identity or (probing and response == request):
                            discarded += 1
                            if discarded > 16:
                                raise ValueError("Guest response correlation unavailable")
                            continue
                        bound = response.get("context")
                        if (type(bound) is not dict or set(bound) != {"principal", "scope", "guest_boot"}
                                or type(bound["guest_boot"]) is not str or bound["principal"] != self.principal
                                or bound.get("scope") != self.scope
                                or context is not None and bound.get("guest_boot") != context.guest_boot):
                            raise ValueError("Guest identity or boot differs")
                        Context(**bound)
                        return response

    def hello(self):
        result = self.request("hello")
        value = result.get("result")
        if (type(value) is not dict or value.get("protocol") != "reef-guest-tools-v2"
                or any(type(value.get(key)) is not int or value[key] != 0 for key in ("service_uid", "member_uid"))
                or value.get("workspace") != "/state/workspace"):
            raise ValueError("Guest execution boundary differs")
        return Context(**result["context"])


class GuestWorkspaceAdapter:
    """Normal capability facade; every operation runs in the member's QEMU."""

    name, version = "workspace", 1
    commands = {
        "list": CommandSpec("List a directory inside this member's QEMU workspace.",
            {"path": Field(str, required=False, max_length=256)}),
        "read": CommandSpec("Read a UTF-8 file inside this member's QEMU workspace.",
            {"path": Field(str, max_length=256)}),
        "write": CommandSpec("Create or replace a UTF-8 file inside this member's QEMU workspace.",
            {"path": Field(str, max_length=256), "content": Field(str, max_length=8192)}, mutating=True,
            effects=("member_guest_filesystem_write",)),
        "run": CommandSpec("Run an argument vector as root in your Debian 13 amd64 QEMU, from /state/workspace. "
            "You can install packages and change any guest file. Python is /usr/bin/python3. "
            "Use systemd for persistent services. Ordinary child processes end with the command. "
            "The guest shares the host network via unrestricted NAT. Use habitat.read to see forwarded ports. "
            "Model keys stay in Core. "
            "You handle guest breakage and data loss from guest crashes. Core keeps one replaceable "
            "snapshot, initially the birth image, and decides your restore requests.",
            {"command": Field(list, max_length=64), "timeout_seconds": Field(int, minimum=1, maximum=60)},
            mutating=True, effects=("member_guest_process_execution",)),
    }

    def __init__(self, context, channel, *, dispatch=None):
        if context.principal != channel.principal or context.scope != channel.scope:
            raise ValueError("Guest channel belongs to a different member")
        self.context, self.channel = context, channel
        self.dispatch = dispatch
        self._terminal = {}

    def _request(self, method, **arguments):
        try:
            reply = self.channel.request(method, context=self.context, **arguments)
            value = reply["result"]
            if (type(value) is not dict or set(value) != {"status", "reason", "operation", "result"}
                    or value["status"] not in {"known", "unknown", "rejected"}):
                raise ValueError("Invalid guest result")
            reference = value["operation"]
            operation_id = (arguments["operation"]["operation_id"] if method == "lookup"
                            else arguments["command"].get("operation_id"))
            expected = ({"principal": self.context.principal, "scope": self.context.scope,
                         "capability": self.name, "version": self.version, "operation_id": operation_id}
                        if operation_id is not None else None)
            if reference != expected:
                raise ValueError("Guest response differs from original operation")
            if reference is not None:
                if reply.get("operation_complete") is True and value["status"] == "known":
                    self._terminal[reference["operation_id"]] = json_copy(value["result"])
            return Outcome(value["status"], value["result"], value["reason"])
        except Exception:
            return Outcome("unknown", reason="guest_operation_unconfirmed")

    def execute(self, action, arguments, operation_id):
        command = {"version": self.version, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        if self.dispatch is None:
            return self._request("execute", command=command)
        with self.dispatch(command) as decision:
            if decision == "lookup":
                return self.lookup(operation_id)
            if decision != "execute":
                return Outcome("rejected", reason=decision)
            return self._request("execute", command=command)

    def lookup(self, operation_id):
        reference = {"principal": self.context.principal, "scope": self.context.scope,
                     "capability": self.name, "version": self.version, "operation_id": operation_id}
        return self._request("lookup", operation=reference)

    def operation_complete(self, operation_id, outcome):
        return operation_id in self._terminal and self._terminal[operation_id] == outcome["result"]
