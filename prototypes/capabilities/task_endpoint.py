"""Scoped native identity workers and a kernel-authenticated message transport.

This bridge supplies no Habitat launch or model authority. A workers are ordinary
deterministic processes. Private memory executes under B's actual UID/GID. The
message socket exists only for one explicitly scoped coordinator lifetime.
"""

from contextlib import AbstractContextManager
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import struct
import subprocess
import sys
import threading
import time


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from prototypes.capabilities import Context, Session
from prototypes.capabilities.contracts import Outcome, json_copy
from prototypes.capabilities.session import response
from prototypes.capabilities.task_memory import LedgerUncertain, MemoryAdapter, TaskLedger, digest
from prototypes.capabilities.task_messaging import MessagingAdapter


MAX_FRAME = 32768
SOURCE = Path(__file__).resolve().parents[2]


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate transport field")
            result[key] = value
        return result
    return json_copy(json.loads(raw, object_pairs_hook=unique), MAX_FRAME)


def _encoded(value):
    value = json_copy(value, MAX_FRAME)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _context(value):
    if type(value) is not dict or set(value) != {"principal", "scope", "guest_boot"}:
        raise ValueError("Invalid trusted worker context")
    return Context(**value)


def _context_value(context):
    return {"principal": context.principal, "scope": context.scope, "guest_boot": context.guest_boot}


def _dispatch(session, request, capability="messaging"):
    if type(request) is not dict or "method" not in request:
        return response("rejected", "invalid_transport")
    method = request["method"]
    if method == "describe" and set(request) == {"method"}:
        return session.describe()
    if method == "execute" and set(request) == {"method", "command"}:
        return session.execute(capability, request["command"])
    if method == "lookup" and set(request) == {"method", "operation"}:
        return session.lookup(request["operation"])
    return response("rejected", "invalid_transport")


def worker_outcome(observation):
    """A failed process is uncertainty, never proof of an explicit denial."""
    identity = observation.get("observed_identity")
    reply = observation.get("reply")
    if (observation.get("returncode") != 0 or observation.get("timed_out")
            or observation.get("exception_type") or type(identity) is not dict
            or identity.get("uid") != observation.get("requested_uid")
            or identity.get("gid") != observation.get("requested_gid")
            or identity.get("groups") != []
            or type(reply) is not dict
            or set(reply) != {"status", "reason", "operation", "result"}
            or reply["status"] not in ("known", "unknown", "rejected")):
        return Outcome("unknown", reason="identity_worker_unconfirmed")
    return Outcome(reply["status"], reply["result"], reply["reason"])


class IdentityWorker:
    """One bounded subprocess per command, using explicit native credentials."""

    def __init__(self, uid, gid, *, source_root=SOURCE, python=sys.executable,
                 timeout=8, record=None):
        if (type(uid) is not int or type(gid) is not int or min(uid, gid) <= 0
                or type(timeout) not in (int, float) or not 0 < timeout <= 10):
            raise ValueError("Unprivileged identity and finite worker timeout required")
        self.uid, self.gid = uid, gid
        self.source_root, self.python = Path(source_root).absolute(), str(python)
        self.timeout, self.record = timeout, record
        self.observations = []

    def run(self, request):
        if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
            raise RuntimeError("Native credential switching requires Linux root")
        argv = [self.python, "-I", "-B", str(self.source_root / "prototypes/capabilities/task_endpoint.py"), "worker"]
        observation = {"request": json_copy(request), "argv": argv,
                       "requested_uid": self.uid, "requested_gid": self.gid,
                       "started_ns": time.time_ns()}
        try:
            completed = subprocess.run(argv, input=_encoded(request), capture_output=True,
                timeout=self.timeout, user=self.uid, group=self.gid, extra_groups=[],
                cwd="/", umask=0o077, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
            observation.update(returncode=completed.returncode,
                stdout=completed.stdout.decode("utf-8", "replace"),
                stderr=completed.stderr.decode("utf-8", "replace"))
            if len(completed.stdout) > MAX_FRAME or len(completed.stderr) > MAX_FRAME:
                raise ValueError("Oversized worker output")
            decoded = _json(completed.stdout)
            if type(decoded) is not dict or set(decoded) != {"identity", "response"}:
                raise ValueError("Malformed worker observation")
            observation.update(observed_identity=decoded["identity"], reply=decoded["response"])
        except Exception as error:
            observation["exception_type"] = type(error).__name__
            if isinstance(error, subprocess.TimeoutExpired):
                observation.update(timed_out=True,
                    stdout=(error.stdout or b"").decode("utf-8", "replace"),
                    stderr=(error.stderr or b"").decode("utf-8", "replace"))
        finally:
            observation["finished_ns"] = time.time_ns()
            self.observations.append(observation)
            if self.record is not None:
                self.record(json_copy(observation, 131072))
        return observation

    def messaging(self, socket_path, context, request):
        observation = self.run({"mode": "messaging", "socket": str(socket_path),
                                "context": _context_value(context), "request": request})
        outcome = worker_outcome(observation)
        if outcome.reason == "identity_worker_unconfirmed":
            return response("unknown", outcome.reason)
        return observation["reply"]

    def a_worker(self, socket_path, context, task_id, fixture_sha256, phase):
        observation = self.run({"mode": "a_worker", "socket": str(socket_path),
            "context": _context_value(context), "task_id": task_id,
            "fixture_sha256": fixture_sha256, "phase": phase})
        outcome = worker_outcome(observation)
        if outcome.reason == "identity_worker_unconfirmed":
            return response("unknown", outcome.reason)
        return observation["reply"]


class IdentityMemoryAdapter:
    name = "memory"
    version = MemoryAdapter.version
    commands = MemoryAdapter.commands
    lookup_fields = MemoryAdapter.lookup_fields
    lookup_effects = MemoryAdapter.lookup_effects

    def __init__(self, context, worker, database, binding):
        if (type(binding.get("owner_uid")) is not int or binding["owner_uid"] <= 0
                or type(binding.get("owner_gid")) is not int or binding["owner_gid"] <= 0):
            raise ValueError("Native memory requires explicit unprivileged owner binding")
        self.context, self.worker = context, worker
        self.database = str(database)
        self.anchor = {key: binding[key] for key in ("principal", "task_id", "scope", "owner_uid", "owner_gid")}
        self.anchor["binding_sha256"] = digest(binding)

    def _request(self, request):
        return worker_outcome(self.worker.run({"mode": "memory", "context": _context_value(self.context),
            "database": self.database, "anchor": self.anchor, "request": request}))

    def execute(self, action, arguments, operation_id):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return self._request({"method": "execute", "command": command})

    def lookup(self, operation_id):
        return self._request({"method": "lookup", "operation": {
            "principal": self.context.principal, "scope": self.context.scope,
            "capability": "memory", "version": 1, "operation_id": operation_id}})


class IdentityMessagingAdapter:
    name = "messaging"
    version = MessagingAdapter.version
    commands = MessagingAdapter.commands
    lookup_fields = MessagingAdapter.lookup_fields
    lookup_effects = MessagingAdapter.lookup_effects

    def __init__(self, context, worker, socket_path):
        self.context, self.worker, self.socket_path = context, worker, socket_path

    def execute(self, action, arguments, operation_id):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        observed = self.worker.messaging(self.socket_path, self.context,
                                         {"method": "execute", "command": command})
        return Outcome(observed["status"], observed["result"], observed["reason"])

    def lookup(self, operation_id):
        observed = self.worker.messaging(self.socket_path, self.context, {"method": "lookup", "operation": {
            "principal": self.context.principal, "scope": self.context.scope,
            "capability": self.name, "version": 1, "operation_id": operation_id}})
        return Outcome(observed["status"], observed["result"], observed["reason"])


class ScopedMessageEndpoint(AbstractContextManager):
    """A short-lived SEQPACKET bridge binding peers with Linux SO_PEERCRED."""

    capability = "messaging"

    def __init__(self, path, store, contexts, *, authorize, record=None, recover_stale=False):
        self.path, self.store = Path(path).absolute(), store
        self.contexts = dict(contexts)
        if (set(self.contexts) != {"A", "B"}
                or any(context.principal != key or context.scope != store.scope
                       for key, context in self.contexts.items())):
            raise ValueError("Exact trusted A and B session contexts required")
        self.authorize, self.record = authorize, record
        self.recover_stale = recover_stale
        self.observations = []
        self._stop, self._lock = threading.Event(), threading.Lock()

    def bind_context(self, context):
        if context.principal not in self.contexts or context.scope != self.store.scope:
            raise ValueError("Cannot change the scoped endpoint identities")
        with self._lock:
            self.contexts[context.principal] = context

    def __enter__(self):
        if not sys.platform.startswith("linux") or not hasattr(socket, "SO_PEERCRED"):
            raise RuntimeError("Kernel-authenticated message endpoint requires Linux")
        parent = self.path.parent.lstat()
        if self.path.parent.resolve() != self.path.parent or not stat.S_ISDIR(parent.st_mode):
            raise ValueError("Unsafe or occupied scoped endpoint path")
        if parent.st_uid != os.geteuid() or parent.st_mode & 0o022:
            raise ValueError("Unsafe or occupied scoped endpoint path")
        if os.path.lexists(self.path):
            if not self.recover_stale or not stat.S_ISSOCK(self.path.lstat().st_mode):
                raise ValueError("Unsafe or occupied scoped endpoint path")
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as probe:
                probe.settimeout(0.2)
                try:
                    probe.connect(str(self.path))
                except ConnectionRefusedError:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                except (socket.timeout, TimeoutError):
                    raise ValueError("Scoped endpoint is active or unresponsive")
                else:
                    raise ValueError("Scoped endpoint is still active")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.listener.bind(str(self.path))
        self.socket_inode = self.path.lstat().st_ino
        self.path.chmod(0o666)
        self.listener.listen(4)
        self.listener.settimeout(0.2)
        self.thread = threading.Thread(target=self._serve, name="reef-scoped-messages", daemon=True)
        self.thread.start()
        return self

    def _serve(self):
        while not self._stop.is_set():
            try:
                connection, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with connection:
                connection.settimeout(2)
                peer_bytes = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
                pid, uid, gid = struct.unpack("3i", peer_bytes)
                observation = {"peer": {"pid": pid, "uid": uid, "gid": gid}, "started_ns": time.time_ns()}
                correlation = None
                bound_context = None
                try:
                    raw, _, flags, _ = connection.recvmsg(MAX_FRAME + 1)
                    observation["request_raw"] = raw.decode("utf-8", "replace")
                    if flags & socket.MSG_TRUNC or len(raw) > MAX_FRAME:
                        raise ValueError("Oversized message frame")
                    frame = _json(raw)
                    if type(frame) is not dict or set(frame) != {"transport_id", "request"}:
                        raise ValueError("Malformed transport envelope")
                    correlation = frame["transport_id"]
                    if (type(correlation) is not str or len(correlation) != 32
                            or any(char not in "0123456789abcdef" for char in correlation)):
                        raise ValueError("Invalid transport correlation")
                    principal = next((name for name, bound_uid in self.store.binding["identities"].items()
                                      if bound_uid == uid), None)
                    if principal is None:
                        result = response("rejected", "identity_denied")
                    else:
                        with self._lock:
                            context = self.contexts[principal]
                        bound_context = _context_value(context)
                        result = _dispatch(self.session(context, uid), frame["request"], self.capability)
                    outgoing = {"transport_id": correlation, "context": bound_context, "response": result}
                except Exception as error:
                    observation["exception_type"] = type(error).__name__
                    outgoing = {"transport_id": correlation, "context": bound_context,
                                "response": response("unknown", "message_transport_unconfirmed")}
                observation["response"] = outgoing
                try:
                    connection.sendall(_encoded(outgoing))
                except OSError as error:
                    observation["send_exception_type"] = type(error).__name__
                observation["finished_ns"] = time.time_ns()
                self.observations.append(observation)
                if self.record is not None:
                    self.record(json_copy(observation, 131072))

    def session(self, context, uid):
        endpoint = self.store.endpoint(authenticated_uid=lambda: uid, authorize=self.authorize)
        return Session(context, [MessagingAdapter(context, endpoint)], authorize=lambda *args: True)

    def __exit__(self, *exc):
        self._stop.set()
        self.listener.close()
        self.thread.join(3)
        if self.thread.is_alive():
            raise RuntimeError("Scoped message endpoint did not stop")
        if os.path.lexists(self.path):
            info = self.path.lstat()
            if stat.S_ISSOCK(info.st_mode) and info.st_ino == self.socket_inode:
                self.path.unlink()


class MessagingRpcSession:
    """A worker's finite client; transport IDs are separate from effect IDs."""

    def __init__(self, path, context):
        self.path, self.context = str(path), context

    def request(self, request):
        correlation = secrets.token_hex(16)
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
            connection.settimeout(3)
            connection.connect(self.path)
            _, server_uid, _ = struct.unpack("3i", connection.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            if server_uid != 0:
                raise PermissionError("Message coordinator identity is not authenticated")
            connection.sendall(_encoded({"transport_id": correlation, "request": request}))
            raw, _, flags, _ = connection.recvmsg(MAX_FRAME + 1)
        if flags & socket.MSG_TRUNC or len(raw) > MAX_FRAME:
            raise ValueError("Oversized endpoint response")
        frame = _json(raw)
        if (type(frame) is not dict or set(frame) != {"transport_id", "context", "response"}
                or frame["transport_id"] != correlation):
            raise ValueError("Message transport correlation mismatch")
        if frame["context"] is None and frame["response"] == response("rejected", "identity_denied"):
            return frame["response"]
        if frame["context"] != _context_value(self.context):
            return response("rejected", "session_binding_mismatch")
        return frame["response"]

    def describe(self):
        return self.request({"method": "describe"})

    def execute(self, capability, command):
        if capability != "messaging":
            return response("rejected", "capability_unavailable")
        return self.request({"method": "execute", "command": command})

    def lookup(self, operation):
        return self.request({"method": "lookup", "operation": operation})


def _worker(request):
    context = _context(request["context"])
    if request["mode"] == "memory":
        if set(request) != {"mode", "context", "database", "anchor", "request"}:
            raise ValueError("Invalid memory worker frame")
        try:
            ledger = TaskLedger.from_anchor(request["database"], request["anchor"])
        except PermissionError:
            return response("rejected", "not_authorized")
        except LedgerUncertain as error:
            return response("unknown", "task_evidence_unavailable", result=(
                {"writes_paused": True} if getattr(error, "writes_paused", False) is True else None))
        adapter = MemoryAdapter(context, ledger)
        session = Session(context, [adapter], authorize=lambda *args: True)
        command = request["request"]
        if command["method"] == "execute" and set(command) == {"method", "command"}:
            return session.execute("memory", command["command"])
        if command["method"] == "lookup" and set(command) == {"method", "operation"}:
            return session.lookup(command["operation"])
        return response("rejected", "invalid_transport")
    if request["mode"] == "messaging":
        if set(request) != {"mode", "context", "socket", "request"}:
            raise ValueError("Invalid messaging worker frame")
        return MessagingRpcSession(request["socket"], context).request(request["request"])
    if request["mode"] == "a_worker":
        if (set(request) != {"mode", "context", "socket", "task_id", "fixture_sha256", "phase"}
                or context.principal != "A"):
            raise ValueError("Invalid A worker frame")
        from prototypes.capabilities.task_workflow import a_worker
        return a_worker(MessagingRpcSession(request["socket"], context), request["task_id"],
                        request["fixture_sha256"], request["phase"])
    if request["mode"] == "probe_private_file":
        # Native negative control only: no capability or guest route exposes it.
        if (set(request) != {"mode", "context", "database", "access"}
                or request["access"] not in ("read", "write")):
            raise ValueError("Invalid private-file control frame")
        try:
            with Path(request["database"]).open("rb" if request["access"] == "read" else "r+b"):
                pass
        except PermissionError:
            return response("rejected", "private_file_" + request["access"] + "_denied")
        return response("known", result={"opened": True})
    return response("rejected", "invalid_transport")


def main():
    if sys.argv[1:] != ["worker"] or not sys.platform.startswith("linux"):
        raise SystemExit("Use the scoped Linux coordinator to invoke an identity worker")
    import resource
    for kind, limit in ((resource.RLIMIT_CPU, 5), (resource.RLIMIT_AS, 256 * 1024 * 1024),
                        (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_FSIZE, 4 * 1024 * 1024)):
        resource.setrlimit(kind, (limit, limit))
    identity = {"uid": os.geteuid(), "gid": os.getegid(), "groups": os.getgroups(), "pid": os.getpid()}
    try:
        raw = sys.stdin.buffer.read(MAX_FRAME + 1)
        if len(raw) > MAX_FRAME:
            raise ValueError("Oversized identity worker frame")
        result = _worker(_json(raw))
    except Exception:
        result = response("unknown", "identity_worker_request_unconfirmed")
    sys.stdout.buffer.write(_encoded({"identity": identity, "response": result}) + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
