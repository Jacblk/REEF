"""Reach a member's workspace through the bound QEMU serial channel."""

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import socket
import stat
import struct
import threading
import time
from uuid import uuid4

from reef._foundation import digest, unix_socket_address
from reef.capabilities import Context, WorkspaceAdapter
from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy
from .ownership import exclusive_file_lock


MAX_FRAME = 32768


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Guest channel wait exceeded")
    return remaining


_GUEST_CAUSES = {
    TimeoutError: "guest_channel_timeout",
    PermissionError: "guest_channel_busy",
    ValueError: "guest_reply_invalid",
    OSError: "guest_transport_interrupted",
}


def guest_unknown_cause(error):
    """Classify a lost guest reply without treating unknown as a retry grant."""
    for kind, cause in _GUEST_CAUSES.items():
        if isinstance(error, kind):
            return cause
    return "guest_handler_failed"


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


class _DispatchDenied(Exception):
    """Control refused delivery before any guest command bytes were sent."""


class GuestChannel:
    """One correlated serial exchange, never an implicit side-effect retry."""

    def __init__(self, control_path, *, principal, scope, verify, peer_pid=None, timeout_seconds=75):
        if (not callable(verify) or type(peer_pid) is not int or peer_pid <= 0
                or type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 120):
            raise ValueError("Pinned Habitat verification and finite timeout are required")
        self.path = Path(control_path).absolute()
        self.principal, self.scope = principal, scope
        self.verify, self.peer_pid, self.timeout_seconds = verify, peer_pid, timeout_seconds
        self.member_commands = False
        self.directory_pages = False
        self._thread_lock = threading.Lock()
        self._verification = None

    @contextmanager
    def _exclusive(self, deadline):
        # The process lock is non-blocking. Wait inside the caller's deadline
        # instead of treating a busy channel as an unconfirmed guest effect.
        if not self._thread_lock.acquire(timeout=_remaining(deadline)):
            raise TimeoutError("Guest channel lock wait exceeded")
        with ExitStack() as stack:
            stack.callback(self._thread_lock.release)
            lock = self.path.with_name("guest-channel.lock")
            while True:
                _remaining(deadline)
                try:
                    stack.enter_context(exclusive_file_lock(lock))
                    break
                except PermissionError:
                    time.sleep(min(.05, _remaining(deadline)))
            yield

    def _verify(self, deadline):
        # A timed-out observer can finish, but it has no command or socket.
        # Never reuse its result or spawn competing observations on a channel.
        if self._verification is not None and self._verification.is_alive():
            self._verification.join(_remaining(deadline))
            _remaining(deadline)
        result = []

        def observe():
            try:
                result.append(self.verify())
            except Exception as error:
                result.append(error)

        _remaining(deadline)
        self._verification = threading.Thread(target=observe, daemon=True, name="reef-guest-verify")
        self._verification.start()
        self._verification.join(_remaining(deadline))
        _remaining(deadline)
        if result and isinstance(result[0], Exception):
            raise result[0]
        if not result or result[0] is not True:
            raise ValueError("Original Habitat is not verified")

    def request(self, method, *, context=None, before_send=None, on_send=None, **arguments):
        deadline = time.monotonic() + self.timeout_seconds
        identity = uuid4().hex
        request = {"request_id": identity, "method": method, **arguments}
        if context is not None:
            request["context"] = {"principal": context.principal, "scope": context.scope,
                                  "guest_boot": context.guest_boot}
        raw = json.dumps(json_copy(request, MAX_FRAME), ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(raw) > MAX_FRAME + 1:
            raise ValueError("Guest request exceeds transport budget")
        with self._exclusive(deadline):
            self._verify(deadline)
            info = self.path.lstat()
            if self.path.resolve(strict=True) != self.path or not stat.S_ISSOCK(info.st_mode):
                raise ValueError("Guest transport socket unavailable")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                with unix_socket_address(self.path) as address:
                    connection.settimeout(_remaining(deadline))
                    connection.connect(address)
                if not os.path.samestat(info, self.path.lstat()):
                    raise ValueError("Guest socket changed during connection")
                if self.peer_pid is not None:
                    peer = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if peer[0] != self.peer_pid or peer[1] != os.getuid():
                        raise ValueError("Guest socket peer differs from pinned QEMU")
                if before_send is not None:
                    before_send()
                connection.settimeout(_remaining(deadline))
                if on_send is not None:
                    on_send()
                connection.sendall(raw)
                # QMP can report "running" before Debian opens ttyS1. Only an
                # empty hello can be probed again on this verified connection.
                probing = method == "hello" and not arguments and context is None
                buffer = b""
                discarded = 0
                while True:
                    remaining = _remaining(deadline)
                    connection.settimeout(min(remaining, 1) if probing else remaining)
                    try:
                        chunk = connection.recv(4096)
                    except TimeoutError:
                        if not probing or time.monotonic() >= deadline:
                            raise
                        connection.settimeout(_remaining(deadline))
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
        self.member_commands = type(value.get("member_commands")) is int and value["member_commands"] == 1
        self.directory_pages = type(value.get("directory_pages")) is int and value["directory_pages"] == 1
        return Context(**result["context"])


class GuestWorkspaceAdapter:
    """Normal capability facade; every operation runs in the member's QEMU."""

    name, version = "workspace", 1
    commands = {
        "list": CommandSpec("List a directory inside this member's QEMU workspace.",
            {"path": Field(str, required=False, max_length=256)}),
        "read": CommandSpec("Read a QEMU file page. Continue at next_offset_bytes until eof. "
            "Use a negative offset_bytes for the tail or encoding=base64 for arbitrary bytes.",
            WorkspaceAdapter.member_read_fields()),
        "status": CommandSpec("Check the original workspace.run by operation_id. "
            "Use the returned logs or terminal receipt. An unknown outcome is not permission to rerun.",
            {"run_id": Field(str, pattern=r"[0-9a-f]{32}")}, lookup_argument="run_id"),
        "write": CommandSpec(WorkspaceAdapter.write_description,
            WorkspaceAdapter.write_fields(), mutating=True,
            effects=("member_guest_filesystem_write",)),
        "run": CommandSpec("Run an argument vector as root in your Debian 13 amd64 QEMU, from /state/workspace. "
            "You can install packages and change any guest file. Python is /usr/bin/python3. "
            "Omit timeout_seconds to run without a deadline. Long commands continue in the guest. "
            "Use workspace.status with the original operation_id and workspace.read on the logs. "
            "Manage guest log space and deletion yourself. Use systemd for independent services. "
            "Ordinary child processes end with the command. "
            "Guest NAT routing depends on host policy. Use habitat.read to see forwarded ports. "
            "Model keys stay in Core. "
            "You handle guest breakage and data loss from guest crashes. Core keeps one replaceable "
            "snapshot, initially the birth image, and decides your restore requests.",
            WorkspaceAdapter.member_run_fields(),
            mutating=True, effects=("member_guest_process_execution",)),
    }

    def __init__(self, context, channel, *, dispatch=None, dispatch_control=None, refusal=None, observe_only=False):
        if context.principal != channel.principal or context.scope != channel.scope:
            raise ValueError("Guest channel belongs to a different member")
        self.context, self.channel = context, channel
        if getattr(channel, "directory_pages", False) is True:
            self.commands = {**self.commands, "list": CommandSpec(
                WorkspaceAdapter.list_description, WorkspaceAdapter.list_fields())}
        if getattr(channel, "member_commands", False) is not True:
            # Existing disks are member-owned. Describe their actual dispatcher
            # until the member installs the extension in the guest.
            self.commands = {**self.commands,
                "status": CommandSpec("Look up an original legacy run receipt by operation ID. "
                    "Missing terminal evidence stays unknown. Do not repeat the command.",
                    {"run_id": Field(str, pattern=r"[0-9a-f]{32}")}, lookup_argument="run_id"),
                "read": CommandSpec("Read a small UTF-8 file on this legacy guest.",
                                    {"path": Field(str, max_length=256)}),
                "run": CommandSpec("Run as root inside your legacy Debian QEMU. Use systemd for long jobs "
                    "and redirect logs in the guest. The old dispatcher requires a 1 to 60 second timeout.",
                    WorkspaceAdapter.legacy_run_fields(),
                    mutating=True, effects=("member_guest_process_execution",))}
        self.dispatch = dispatch
        self.dispatch_control = dispatch_control
        self.observe_only = observe_only
        self.refusal = refusal
        # A long member session may check many jobs. Retain only the proof
        # of each terminal observation, never another copy of its log text.
        self._terminal = {}

    def _request(self, method, *, admission=None, **arguments):
        track_send = admission is not None and method == "execute" and type(self.channel) is GuestChannel
        handed_off = False

        def on_send():
            nonlocal handed_off
            handed_off = True

        try:
            if track_send:
                arguments["on_send"] = on_send
            operation_id = (arguments["operation"]["operation_id"] if method == "lookup"
                            else arguments["command"].get("operation_id"))
            if operation_id is not None:
                self._terminal.pop(operation_id, None)
            if method == "execute" and (self.dispatch_control is not None or self.observe_only):
                def before_send():
                    try:
                        if self.observe_only:
                            command = arguments["command"]
                            if (operation_id is None and command["action"] == "read"
                                    and self.dispatch_control.observe_read(
                                        self.context.principal, command["arguments"]["path"]) is True):
                                return
                        elif self.dispatch_control.guest_send(self.context.principal, operation_id) is True:
                            return
                    except Exception:
                        pass
                    raise _DispatchDenied()

                if isinstance(self.channel, GuestChannel):
                    arguments["before_send"] = before_send
                else:
                    # The invocation itself is the handoff to a custom channel.
                    before_send()
            reply = self.channel.request(method, context=self.context, **arguments)
            value = reply["result"]
            if (type(value) is not dict or set(value) != {"status", "reason", "operation", "result"}
                    or value["status"] not in {"known", "unknown", "rejected"}):
                raise ValueError("Invalid guest result")
            reference = value["operation"]
            expected = ({"principal": self.context.principal, "scope": self.context.scope,
                         "capability": self.name, "version": self.version, "operation_id": operation_id}
                        if operation_id is not None else None)
            if reference != expected and not (
                    value["status"] == "rejected" and reference is None and value["result"] is None
                    and value["reason"] in ("invalid_command", "command_too_large", "not_authorized")):
                raise ValueError("Guest response differs from original operation")
            if admission is not None and value["status"] == "rejected":
                admission.refused = value["reason"] or "guest_operation_rejected"
            if reference is not None:
                if reply.get("operation_complete") is True and value["status"] == "known":
                    self._terminal[operation_id] = ("known", digest(json_copy(value["result"])))
            return Outcome(value["status"], value["result"], value["reason"])
        except _DispatchDenied:
            if admission is not None:
                admission.unsent = True
                admission.refused = "dispatch_admission_denied"
            return Outcome("rejected", reason="dispatch_admission_denied")
        except Exception as error:
            if track_send and not handed_off:
                admission.unsent = True
                admission.refused = "guest_unavailable"
                return Outcome("rejected", reason=admission.refused)
            # Keep the public unknown reason. The cause is diagnostic only and
            # never authorizes a replacement operation.
            return Outcome("unknown", {"cause": guest_unknown_cause(error)},
                           "guest_operation_unconfirmed")

    def _matches_terminal_result(self, operation_id, result):
        return type(result) is dict and self._terminal.get(operation_id) == ("known", digest(result))

    def _status(self, run_id):
        outcome = self.lookup(run_id)
        if outcome.status == "known" and self._matches_terminal_result(run_id, outcome.result):
            if type(outcome.result.get("exit_code")) is int:
                return Outcome("known", {"state": "completed", "result": outcome.result})
            if type(outcome.result.get("bytes_written")) is int and type(outcome.result.get("path")) is str:
                return Outcome("rejected", reason="not_a_run_operation")
        if outcome.status == "unknown" and outcome.reason == "guest_command_pending":
            return Outcome("known", {"state": "pending",
                "stdout_path": f".reef-run-{run_id}/stdout", "stderr_path": f".reef-run-{run_id}/stderr"})
        cause = "guest_status_unconfirmed"
        if outcome.reason in ("original_operation_missing", "original_outcome_unconfirmed", "not_authorized"):
            cause = outcome.reason
        elif outcome.reason == "guest_operation_unconfirmed" and type(outcome.result) is dict:
            if outcome.result.get("cause") in _GUEST_CAUSES.values():
                cause = outcome.result["cause"]
        return Outcome("unknown", {"cause": cause}, "guest_operation_unconfirmed")

    def execute(self, action, arguments, operation_id):
        command = {"version": self.version, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id

        def send(admission=None):
            if action == "status":
                return self._status(arguments["run_id"])
            return self._request("execute", command=command, admission=admission)

        if self.dispatch is None:
            return send()
        with self.dispatch(command) as admission:
            decision = getattr(admission, "action", admission)
            if decision == "lookup":
                return self.lookup(operation_id)
            if decision != "execute":
                return Outcome("rejected", reason=decision)
            return send(None if isinstance(admission, str) else admission)

    def lookup(self, operation_id):
        if self.refusal is not None:
            reason = self.refusal(operation_id)
            if reason is not None:
                self._terminal[operation_id] = ("rejected", reason)
                return Outcome("rejected", reason=reason)
        reference = {"principal": self.context.principal, "scope": self.context.scope,
                     "capability": self.name, "version": self.version, "operation_id": operation_id}
        return self._request("lookup", operation=reference)

    def operation_refused(self, operation_id, outcome):
        # Only the host journal can supply this proof. A refused guest lookup
        # cannot settle a mutation that may already have reached the guest.
        return self._terminal.get(operation_id) == ("rejected", outcome["reason"])

    def operation_complete(self, operation_id, outcome):
        return self._matches_terminal_result(operation_id, outcome["result"])
