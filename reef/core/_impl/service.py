"""Private local control with durable receipts and detached execution.

The transport authenticates the OS peer. The service accepts only explicit
commands, stores no prompts or model output, and never replays interrupted work.
"""

from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import struct
import sys
import threading
import time
from uuid import uuid4

from reef._foundation import canonical, digest, safe_directory


FRAME_BYTES = 131072
_ID = re.compile(r"[0-9a-f]{32}\Z")
_RETENTION_NS = 30 * 86400 * 1_000_000_000
_LEDGER_BYTES = 16 * 1024 * 1024
_MUTATIONS = {"run", "resume", "interrupt", "allocate", "start", "stop"}


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _private(path, *, directory=False):
    info = path.lstat()
    if (path.is_symlink() or info.st_nlink != 1 and not directory
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise PermissionError("Invalid service storage")
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Service storage must be owner-private")


def _summary(outcome):
    """Do not place member prompts, tool data, credentials or outputs in UI receipts."""
    result = outcome.get("result") or {}
    brain = result.get("brain") or {}
    member = result.get("member") or {}
    habitat = result.get("habitat") or {}
    state = result.get("operation_state", result.get("state"))
    reason = outcome.get("reason") or brain.get("reason")
    if not isinstance(reason, str) or re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
        reason = None
    return {"status": outcome.get("status", "unknown"), "reason": reason,
            "operation_state": state if isinstance(state, str) else None,
            "brain_state": brain.get("state"), "generation": brain.get("generation"),
            "turn_id": brain.get("turn_id"), "identity_state": member.get("identity_state"),
            "habitat_state": habitat.get("state")}


class CoreService:
    """One execution owner; clients observe receipts without owning worker lifetime.

    Enter this context before using request() or serve_forever(). Shutdown stops
    admission and waits for accepted workers; a forced process death leaves an
    unresolved receipt. It never means a remote operation was cancelled.
    """

    def __init__(self, core):
        self.core = core
        self.root = core.root
        self._lock = threading.RLock()
        self._workers = {}
        self._active = {}
        self._controls = set()
        self._opened = False
        self._closing = False
        self._epoch = uuid4().hex
        self._started_ns = time.time_ns()

    @contextmanager
    def _database(self):
        _private(self._path)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self._path) + suffix)
            if sidecar.exists() or sidecar.is_symlink():
                _private(sidecar)
        database = sqlite3.connect(self._path, timeout=10)
        database.row_factory = sqlite3.Row
        try:
            database.execute("PRAGMA synchronous=FULL")
            page_size = database.execute("PRAGMA page_size").fetchone()[0]
            database.execute("PRAGMA max_page_count=" + str(_LEDGER_BYTES // page_size))
            with database:
                yield database
        finally:
            database.close()

    def __enter__(self):
        if self._opened:
            raise RuntimeError("Service is already open")
        self._owner = self.core.execution_owner()
        self._owner.__enter__()
        try:
            folder = self.root / "service"
            folder.mkdir(mode=0o700, exist_ok=True)
            safe_directory(folder)
            _private(folder, directory=True)
            self._path = folder / "receipts.sqlite3"
            try:
                descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(descriptor)
            with self._database() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                    operation_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
                    action TEXT NOT NULL, member_id TEXT NOT NULL, state TEXT NOT NULL,
                    created_ns INTEGER NOT NULL, updated_ns INTEGER NOT NULL,
                    outcome TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
                    member_id TEXT NOT NULL, state TEXT NOT NULL, at_ns INTEGER NOT NULL)""")
                now = time.time_ns()
                for row in db.execute("SELECT * FROM receipts WHERE state IN ('accepted','running')").fetchall():
                    self._update(db, row["operation_id"], row["member_id"], "unknown",
                                 {"status": "unknown", "reason": "service_execution_interrupted"}, now)
                cutoff = now - _RETENTION_NS
                db.execute("DELETE FROM receipts WHERE state='settled' AND updated_ns<?", (cutoff,))
                db.execute("DELETE FROM events WHERE at_ns<?", (cutoff,))
            self._opened = True
            self._closing = False
            return self
        except BaseException:
            self._owner.__exit__(*sys.exc_info())
            raise

    def __exit__(self, *error):
        with self._lock:
            self._closing = True
            workers = list(self._workers.values())
        for worker in workers:
            worker.join()
        self._opened = False
        return self._owner.__exit__(*error)

    @staticmethod
    def _view(row):
        return {"operation_id": row["operation_id"], "member_id": row["member_id"],
                "action": row["action"], "state": row["state"],
                "created_at_ns": row["created_ns"], "updated_at_ns": row["updated_ns"],
                "outcome": json.loads(row["outcome"])}

    @staticmethod
    def _update(db, op, member, state, outcome, now=None):
        now = time.time_ns() if now is None else now
        db.execute("UPDATE receipts SET state=?,outcome=?,updated_ns=? WHERE operation_id=?",
                   (state, canonical(outcome), now, op))
        db.execute("INSERT INTO events(operation_id,member_id,state,at_ns) VALUES (?,?,?,?)",
                   (op, member, state, now))

    def _validate(self, action, arguments):
        fields = {
            "snapshot": set(), "events": {"cursor"}, "lookup": {"operation_id"},
            "read": {"member_id"}, "habitat": {"member_id"},
            "run": {"member_id", "operation_id", "objective"},
            "resume": {"member_id", "operation_id"},
            "interrupt": {"member_id", "operation_id", "target_operation_id"},
            "allocate": {"member_id", "operation_id"}, "start": {"member_id", "operation_id"},
            "stop": {"member_id", "operation_id"}}
        if action not in fields or set(arguments) != fields[action]:
            raise ValueError("Invalid command fields")
        if len(canonical(arguments).encode("ascii")) > FRAME_BYTES // 2:
            raise ValueError("Command is too large")
        for name in ("member_id", "operation_id", "target_operation_id"):
            if name in arguments and (type(arguments[name]) is not str or not _ID.fullmatch(arguments[name])):
                raise ValueError("Invalid identifier")
        if action == "run" and (type(arguments["objective"]) is not str
                                or not arguments["objective"].strip()):
            raise ValueError("Objective is required")
        if action == "events":
            cursor = arguments["cursor"]
            if (type(cursor) is not dict or set(cursor) != {"epoch", "after"}
                    or type(cursor["epoch"]) is not str or type(cursor["after"]) is not int
                    or cursor["after"] < 0):
                raise ValueError("Invalid event cursor")

    def request(self, action, **arguments):
        if not self._opened:
            raise RuntimeError("Service is not open")
        try:
            self._validate(action, arguments)
            if action in _MUTATIONS:
                return self._submit(action, arguments)
            with self._lock:
                if action == "snapshot":
                    return self._snapshot()
                if action == "lookup":
                    with self._database() as db:
                        row = db.execute("SELECT * FROM receipts WHERE operation_id=?",
                                         (arguments["operation_id"],)).fetchone()
                    return (_reply("known", self._view(row)) if row else
                            _reply("unknown", reason="operation_not_found"))
                if action == "events":
                    return self._events(arguments["cursor"])
                if action == "read":
                    outcome = self.core.brain(arguments["member_id"], "read")
                else:
                    outcome = self.core.execute("habitats", "read", arguments)
                return _reply(outcome["status"], _summary(outcome), outcome.get("reason"))
        except (ValueError, TypeError, KeyError, RecursionError):
            return _reply("rejected", reason="invalid_service_request")
        except PermissionError:
            return _reply("rejected", reason="service_access_unavailable")
        except (OSError, sqlite3.Error):
            return _reply("unknown", reason="service_storage_unavailable")

    def _snapshot(self):
        members, cursor = [], ""
        while True:
            page = self.core.execute("members", "list", {"cursor": cursor, "limit": 32})
            if page["status"] != "known":
                return _reply(page["status"], reason=page.get("reason"))
            for item in page["result"]["members"]:
                member = item["member_id"]
                brain = _summary(self.core.brain(member, "read"))
                habitat = _summary(self.core.execute("habitats", "read", {"member_id": member}))
                members.append({"member_id": member, "display_name": item["name"],
                    "identity_state": item["identity_state"],
                    "brain_state": brain["brain_state"] or brain["reason"] or "unavailable",
                    "habitat_state": habitat["habitat_state"] or habitat["reason"] or "unavailable"})
            cursor = page["result"]["next_cursor"]
            if not cursor:
                break
            if len(members) >= 1000:
                return _reply("rejected", reason="snapshot_capacity_exceeded")
        with self._database() as db:
            rows = db.execute("SELECT * FROM receipts ORDER BY updated_ns DESC LIMIT 50").fetchall()
            sequence = self._event_end(db)
        return _reply("known", {"service": {"state": "stopping" if self._closing else "ready",
                      "started_at_ns": self._started_ns, "epoch": self._epoch,
                      "instance_id": self._epoch, "pid": os.getpid()},
                      "members": members, "conversations": [], "conversations_available": False,
                      "operations": [self._view(row) for row in rows],
                      "cursor": {"epoch": self._epoch, "after": sequence}})

    def _events(self, cursor):
        if cursor["epoch"] != self._epoch:
            return _reply("unknown", reason="snapshot_required")
        with self._database() as db:
            oldest = db.execute("SELECT MIN(sequence) FROM events").fetchone()[0]
            newest = self._event_end(db)
            if (cursor["after"] > newest or (oldest and cursor["after"] < oldest - 1)
                    or (oldest is None and cursor["after"] < newest)):
                return _reply("unknown", reason="snapshot_required")
            rows = db.execute("SELECT * FROM events WHERE sequence>? ORDER BY sequence LIMIT 100",
                              (cursor["after"],)).fetchall()
        return _reply("known", {"events": [dict(row) for row in rows],
            "cursor": {"epoch": self._epoch, "after": rows[-1]["sequence"] if rows else cursor["after"]}})

    @staticmethod
    def _event_end(db):
        row = db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
        return row[0] if row else 0

    def _submit(self, action, arguments):
        op, member = arguments["operation_id"], arguments["member_id"]
        fingerprint = digest([action, arguments])
        with self._lock:
            with self._database() as db:
                cutoff = time.time_ns() - _RETENTION_NS
                db.execute("DELETE FROM receipts WHERE state='settled' AND updated_ns<?", (cutoff,))
                db.execute("DELETE FROM events WHERE at_ns<?", (cutoff,))
                row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
                if row:
                    return (_reply("known", self._view(row)) if row["request_hash"] == fingerprint else
                            _reply("rejected", reason="operation_conflict"))
                if self._closing:
                    return _reply("rejected", reason="service_stopping")
                if action == "interrupt":
                    if self._active.get(member) != arguments["target_operation_id"]:
                        return _reply("rejected", reason="target_activity_not_active")
                    if member in self._controls:
                        return _reply("rejected", reason="member_busy")
                elif member in self._active or member in self._controls:
                    return _reply("rejected", reason="member_busy")
                elif db.execute("SELECT 1 FROM receipts WHERE member_id=? AND state IN ('unknown','accepted','running') LIMIT 1",
                                (member,)).fetchone():
                    return _reply("rejected", reason="original_operation_unresolved")
                if action in {"run", "resume"}:
                    observed = self.core.brain(member, "read")
                    if observed["status"] != "known":
                        return _reply(observed["status"], reason=observed.get("reason"))
                    binding = (observed.get("result") or {}).get("brain", {}).get("connection")
                    connection_id = binding["connection_id"] if binding else self.core._member_connection(member)
                    connection = self.core.connection(connection_id)
                    if connection["provider"] != "OpenAI" or connection["auth_method"] != "oauth":
                        return _reply("rejected", reason="subscription_route_required")
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                free = db.execute("PRAGMA freelist_count").fetchone()[0]
                size = db.execute("PRAGMA page_size").fetchone()[0]
                if (pages - free) * size > _LEDGER_BYTES - 131072:
                    return _reply("rejected", reason="service_receipt_capacity_unavailable")
                now = time.time_ns()
                db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                    (op, fingerprint, action, member, "accepted", now, now, canonical({})))
                self._update(db, op, member, "accepted", {}, now)
                row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
            if action != "interrupt":
                self._active[member] = op
            else:
                self._controls.add(member)
            worker = threading.Thread(target=self._perform, args=(action, arguments),
                                      name="reef-operation-" + op, daemon=False)
            self._workers[op] = worker
            try:
                worker.start()
            except RuntimeError:
                self._workers.pop(op, None)
                if self._active.get(member) == op:
                    self._active.pop(member, None)
                if action == "interrupt":
                    self._controls.discard(member)
                with self._database() as db:
                    self._update(db, op, member, "settled",
                                 {"status": "rejected", "reason": "worker_unavailable"})
                    row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
            return _reply("known", self._view(row))

    def _perform(self, action, arguments):
        op, member = arguments["operation_id"], arguments["member_id"]
        try:
            with self._lock, self._database() as db:
                self._update(db, op, member, "running", {})
            if action in {"run", "resume", "interrupt"}:
                outcome = self.core.brain(member, action, operation_id=op,
                                          objective=arguments.get("objective"), wait_seconds=None)
                while (outcome.get("result") or {}).get("operation_state") in {"running", "queued"}:
                    time.sleep(.03)
                    outcome = self.core.brain(member, "lookup", operation_id=op)
            else:
                outcome = self.core.execute("habitats", action, {"member_id": member}, op)
            summary = _summary(outcome)
            uncertain = summary["status"] == "unknown" or summary["operation_state"] in {"unknown", "running", "queued"}
            state = "unknown" if uncertain else "settled"
        except BaseException:
            summary, state = {"status": "unknown", "reason": "service_execution_interrupted"}, "unknown"
        finally:
            with self._lock:
                try:
                    with self._database() as db:
                        self._update(db, op, member, state, summary)
                except (OSError, sqlite3.Error):
                    # The previous durable receipt remains unresolved on restart.
                    pass
                if self._active.get(member) == op:
                    self._active.pop(member, None)
                if action == "interrupt":
                    self._controls.discard(member)
                self._workers.pop(op, None)

    def serve_forever(self, *, stop_event=None):
        """Serve same-UID Linux peers; one bounded JSON exchange per connection."""
        if not self._opened:
            raise RuntimeError("Service is not open")
        if not sys.platform.startswith("linux") or not hasattr(socket, "SO_PEERCRED"):
            raise OSError("The protected service transport requires Linux")
        if os.geteuid() == 0:
            raise PermissionError("The service requires a non-root owner")
        stop_event = stop_event or threading.Event()
        path = self.root / "control.sock"
        if len(os.fsencode(path)) >= 108:
            raise ValueError("Core path is too long for the local socket")
        if path.exists() or path.is_symlink():
            info = path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
                raise PermissionError("Invalid previous control socket")
            path.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        identity = None
        try:
            listener.bind(str(path))
            path.chmod(0o600)
            identity = (path.stat().st_dev, path.stat().st_ino)
            listener.listen(16)
            listener.settimeout(.2)
            while not stop_event.is_set():
                try:
                    peer, _ = listener.accept()
                except TimeoutError:
                    continue
                with peer:
                    peer.settimeout(3)
                    try:
                        _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                        if uid != os.geteuid():
                            continue
                        request = _receive(peer)
                        if (type(request) is not dict or set(request) != {"version", "request_id", "action", "arguments"}
                                or type(request["version"]) is not int or request["version"] != 1
                                or type(request["request_id"]) is not str
                                or not _ID.fullmatch(request["request_id"]) or type(request["arguments"]) is not dict):
                            raise ValueError("Invalid service envelope")
                        result = self.request(request["action"], **request["arguments"])
                        _send(peer, {"request_id": request["request_id"], **result})
                    except (OSError, ValueError, TypeError, KeyError, RecursionError):
                        continue
        finally:
            listener.close()
            if identity and path.exists() and (path.stat().st_dev, path.stat().st_ino) == identity:
                path.unlink()


def _receive(peer):
    data = bytearray()
    while b"\n" not in data:
        part = peer.recv(min(8192, FRAME_BYTES + 1 - len(data)))
        if not part:
            raise ValueError("Incomplete service frame")
        data.extend(part)
        if len(data) > FRAME_BYTES:
            raise ValueError("Service frame exceeds limit")
    if data[-1:] != b"\n" or b"\n" in data[:-1]:
        raise ValueError("Multiple service frames are not accepted")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate field")
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=unique,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Invalid number")))


def _send(peer, value):
    frame = (canonical(value) + "\n").encode("ascii")
    if len(frame) > FRAME_BYTES:
        raise ValueError("Service frame exceeds limit")
    peer.sendall(frame)


class CoreServiceClient:
    """A local GUI/CLI client. A failed reply never implies a cancelled command."""

    def __init__(self, root, *, timeout_seconds=3):
        self.root = Path(root).absolute()
        if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .1 <= timeout_seconds <= 30):
            raise ValueError("Invalid client wait")
        self.timeout_seconds = timeout_seconds

    def request(self, action, **arguments):
        if not sys.platform.startswith("linux") or not hasattr(socket, "SO_PEERCRED"):
            raise OSError("The protected service transport requires Linux")
        safe_directory(self.root)
        _private(self.root, directory=True)
        path = self.root / "control.sock"
        info = path.lstat()
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise PermissionError("Untrusted local service socket")
        request_id = uuid4().hex
        sent = False
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                peer.settimeout(self.timeout_seconds)
                peer.connect(str(path))
                _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.geteuid():
                    raise PermissionError("Untrusted service owner")
                sent = True
                _send(peer, {"version": 1, "request_id": request_id, "action": action, "arguments": arguments})
                result = _receive(peer)
            if (type(result) is not dict or result.get("request_id") != request_id
                    or result.get("status") not in {"known", "unknown", "rejected"}):
                raise ValueError("Invalid service reply")
        except (OSError, ValueError):
            return _reply("unknown" if sent else "rejected",
                          {"operation_id": arguments.get("operation_id")},
                          "service_reply_unknown" if sent else "service_unavailable")
        return {name: result.get(name) for name in ("status", "result", "reason")}
