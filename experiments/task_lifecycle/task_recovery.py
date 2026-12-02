"""Recover one bounded task across real supervisor-process losses.

The connector owns only local shell transport and durable request/response
records. The supervisor retains authority, Session dispatch, original claims,
and release decisions. No missing run is provisioned by either recovery entry.
"""

import argparse
import base64
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client, Listener
from uuid import UUID, uuid4, uuid5


if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from experiments.task_lifecycle.rules import RulesAdapter
from reef.capabilities import Context, Session, response as outcome_response
from experiments.task_lifecycle.task_cognition import CognitionAdapter, CognitionBackend, SUBMIT_FIELDS, request_body
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter
from experiments.task_lifecycle.task_evidence import source_inventory
from experiments.task_lifecycle.task_live import LIMITS, BootstrapGrant
from experiments.task_lifecycle.task_memory import MemoryAdapter, TaskLedger
from experiments.task_lifecycle.task_protocol import GuestSession, guest_init
from experiments.task_lifecycle.task_workflow import canonical, digest
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.legacy.g4_cognition.trial_windows import WindowStore, live_boot


ID = re.compile(r"[0-9a-f]{32}")
HASH = re.compile(r"[0-9a-f]{64}")
RUN_FORMAT = "reef-supervisor-run-v1"
RPC_FORMAT = "reef-supervisor-connector-rpc-v1"
TERMINAL = ("completed", "deferred", "declined")


class RecoveryUnknown(Exception):
    pass


def require(value, message):
    if not value:
        raise ValueError(message)


def json_value(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON field")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def read_json(path):
    return json_value(Path(path).read_bytes())


def write_json(path, value, *, exclusive=True):
    path = Path(path)
    if exclusive and os.path.lexists(path):
        raise FileExistsError(path)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive and os.path.lexists(path):
            raise FileExistsError(path)
        os.replace(temporary, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if temporary.exists():
            temporary.unlink()


def append_json(path, value):
    with Path(path).open("ab") as stream:
        stream.write(canonical(value) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def connect(path):
    path = Path(path).absolute()
    database = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
    database.row_factory = sqlite3.Row
    database.execute("PRAGMA trusted_schema=OFF")
    database.execute("PRAGMA synchronous=FULL")
    return database


def validate_manifest(manifest, *, require_current=True):
    if type(manifest) is dict and manifest.get("format") == "reef-integrated-task-run-v1":
        from experiments.task_lifecycle.task_live import validate_manifest as validate_live_manifest
        live_fields = {"format", "run_id", "task_id", "reef_boot", "hostname", "bios_uuid", "authorization",
                       "identities", "source_files", "source_sha256", "entry_files", "enrolled_inventory_sha256",
                       "head_file_sha256", "rule_ref", "fixture", "fixture_sha256", "images", "bootstrap",
                       "provider_grant", "limits", "not_before_ns", "expires_ns", "retain_until_ns"}
        validate_live_manifest({key: manifest[key] for key in live_fields}, require_live=require_current)
        require(require_current or time.time_ns() < manifest["retain_until_ns"], "Original retention expired")
        extra_fields = {"scope", "stores", "outer_boot_observation", "memory_binding", "operations", "provider_mode"}
        require(set(manifest) == live_fields | extra_fields, "Live recovery fields differ")
        require(manifest["scope"] == manifest["run_id"] + ":" + manifest["reef_boot"]
                and manifest["provider_mode"] == "live" and outer_boot_matches(manifest),
                "Live recovery scope, boot, or provider mode differs")
        require(type(manifest["stores"]) is dict
                and set(manifest["stores"]) == {"memory", "messaging", "wakeup", "grants", "supervisor", "connector"},
                "Store locators differ")
        for locator in manifest["stores"].values():
            require(type(locator) is str and locator and not locator.startswith("/") and "\\" not in locator
                    and ":" not in locator and ".." not in locator.split("/") and locator != ".", "Unsafe store locator")
        operations = manifest["operations"]
        require(set(operations) == {"bootstrap", "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3"}
                and all(type(value) is str and ID.fullmatch(value) is not None for value in operations.values())
                and len(set(operations.values())) == len(operations)
                and operations["bootstrap"] == manifest["bootstrap"]["grant_id"]
                and manifest["provider_grant"]["grant_id"] not in operations.values(), "Live operation catalogue differs")
        binding = manifest["memory_binding"]
        require(binding["task_id"] == manifest["task_id"] and binding["scope"] == manifest["scope"]
                and binding["source_sha256"] == manifest["source_sha256"]
                and binding["fixture_sha256"] == manifest["fixture_sha256"]
                and binding["rule_ref"] == manifest["rule_ref"]
                and binding["owner_uid"] == manifest["identities"]["B"]["uid"]
                and binding["owner_gid"] == manifest["identities"]["B"]["gid"], "Live private task binding differs")
        return manifest
    fields = {"format", "run_id", "task_id", "reef_boot", "outer_boot_observation", "scope", "source_files", "stores", "source_sha256",
              "controller_sha256", "fixture", "fixture_sha256", "rule_ref", "memory_binding", "operations",
              "bootstrap", "provider_grant", "limits", "identities", "provider_mode", "candidate",
              "not_before_ns", "expires_ns", "retain_until_ns"}
    require(type(manifest) is dict and set(manifest) == fields and manifest["format"] == RUN_FORMAT,
            "Invalid supervisor run manifest")
    for key in ("run_id", "task_id"):
        require(type(manifest[key]) is str and ID.fullmatch(manifest[key]) is not None, "Invalid run identity")
    require(manifest["run_id"] != manifest["task_id"] and str(UUID(manifest["reef_boot"])) == manifest["reef_boot"]
            and manifest["scope"] == manifest["run_id"] + ":" + manifest["reef_boot"], "Invalid outer-boot scope")
    require(outer_boot_matches(manifest), "Outer boot observation differs")
    for key in ("source_sha256", "controller_sha256", "fixture_sha256"):
        require(type(manifest[key]) is str and HASH.fullmatch(manifest[key]) is not None, "Invalid source binding")
    require(type(manifest["stores"]) is dict
            and set(manifest["stores"]) == {"memory", "messaging", "wakeup", "grants", "supervisor", "connector"},
            "Store locators differ")
    for locator in manifest["stores"].values():
        require(type(locator) is str and locator and not locator.startswith("/") and "\\" not in locator
                and ":" not in locator and ".." not in locator.split("/") and locator != ".", "Unsafe store locator")
    require(digest(manifest["source_files"]) == manifest["source_sha256"]
            and digest(manifest["fixture"]) == manifest["fixture_sha256"]
            and manifest["memory_binding"]["source_sha256"] == manifest["source_sha256"]
            and manifest["memory_binding"]["fixture_sha256"] == manifest["fixture_sha256"]
            and manifest["memory_binding"]["rule_ref"] == manifest["rule_ref"], "Task and manifest bindings differ")
    require(manifest["limits"] == LIMITS and manifest["provider_mode"] == "substituted"
            and manifest["identities"] == {"A": 1001, "B": 1002}, "Local fixture limits differ")
    expected_operations = {"bootstrap", "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3"}
    require(set(manifest["operations"]) == expected_operations
            and all(type(value) is str and ID.fullmatch(value) is not None
                    for value in manifest["operations"].values())
            and len(set(manifest["operations"].values())) == len(expected_operations), "Original operation catalogue differs")
    require(manifest["operations"]["bootstrap"] == manifest["bootstrap"]["grant_id"]
            and manifest["provider_grant"]["scope"] == manifest["scope"]
            and manifest["provider_grant"]["task_id"] == manifest["task_id"]
            and manifest["provider_grant"]["grant_id"] not in manifest["operations"].values(), "Grant binding differs")
    require(all(type(manifest[key]) is int for key in ("not_before_ns", "expires_ns", "retain_until_ns"))
            and 0 < manifest["not_before_ns"] < manifest["expires_ns"] < manifest["retain_until_ns"]
            and manifest["expires_ns"] - manifest["not_before_ns"] <= LIMITS["wall_seconds"] * 10**9,
            "Run validity exceeds its original budget")
    return manifest


def create_journal(root, manifest):
    """Provision empty journals for a new local fixture, never for recovery."""
    root = Path(root)
    validate_manifest(manifest)
    binding = digest(manifest)
    supervisor = root / manifest["stores"]["supervisor"]
    connector = root / manifest["stores"]["connector"]
    for path in (supervisor, connector):
        path.touch(mode=0o600, exist_ok=False)
    with closing(connect(supervisor)) as database:
        database.executescript("""
            CREATE TABLE meta(slot INTEGER PRIMARY KEY CHECK(slot=1), binding TEXT NOT NULL) STRICT;
            CREATE TABLE supervisors(
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, supervisor_id TEXT NOT NULL UNIQUE,
                pid INTEGER NOT NULL, process_start TEXT NOT NULL, started_ns INTEGER NOT NULL,
                ended_ns INTEGER, end_reason TEXT) STRICT;
            CREATE TABLE events(
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, supervisor_id TEXT NOT NULL,
                kind TEXT NOT NULL, visit INTEGER, correlation TEXT, operation_id TEXT,
                data TEXT NOT NULL, created_ns INTEGER NOT NULL) STRICT;
            CREATE TABLE dispatches(
                correlation TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL, principal TEXT NOT NULL,
                guest_boot TEXT NOT NULL, visit INTEGER NOT NULL, request TEXT NOT NULL,
                response TEXT, prepared_ns INTEGER NOT NULL, responded_ns INTEGER) STRICT;
            CREATE TABLE visits(
                visit INTEGER PRIMARY KEY, launch_operation TEXT NOT NULL UNIQUE,
                claim_operation TEXT UNIQUE, guest_boot TEXT NOT NULL UNIQUE,
                unit TEXT NOT NULL, invocation TEXT NOT NULL, claim TEXT,
                state TEXT NOT NULL, outcome TEXT, release TEXT) STRICT;
            CREATE TABLE summary(slot INTEGER PRIMARY KEY CHECK(slot=1), value TEXT NOT NULL) STRICT;
        """)
        database.execute("INSERT INTO meta VALUES(1,?)", (binding,))
    with closing(connect(connector)) as database:
        database.executescript("""
            CREATE TABLE meta(slot INTEGER PRIMARY KEY CHECK(slot=1), binding TEXT NOT NULL) STRICT;
            CREATE TABLE guests(
                visit INTEGER PRIMARY KEY, launch_operation TEXT NOT NULL UNIQUE,
                guest_boot TEXT NOT NULL UNIQUE, unit TEXT NOT NULL, invocation TEXT NOT NULL,
                pid INTEGER, process_start TEXT, state TEXT NOT NULL, outcome TEXT, release TEXT,
                started_ns INTEGER NOT NULL, finished_ns INTEGER) STRICT;
            CREATE TABLE requests(
                correlation TEXT PRIMARY KEY, visit INTEGER NOT NULL, guest_boot TEXT NOT NULL,
                request TEXT NOT NULL, state TEXT NOT NULL, response TEXT,
                created_ns INTEGER NOT NULL, answered_ns INTEGER) STRICT;
            CREATE TABLE frames(
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, visit INTEGER NOT NULL,
                guest_boot TEXT NOT NULL, data TEXT NOT NULL, created_ns INTEGER NOT NULL) STRICT;
            CREATE TABLE events(
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                data TEXT NOT NULL, created_ns INTEGER NOT NULL) STRICT;
        """)
        database.execute("INSERT INTO meta VALUES(1,?)", (binding,))


def observe_outer_boot(reef_boot):
    current = live_boot()
    if current is not None:
        require(current == reef_boot, "Outer boot changed")
        return {"kind": "linux-proc-boot-id", "value": reef_boot}
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetTickCount64.restype = ctypes.c_ulonglong
        kernel.GetSystemTimeAsFileTime.argtypes = [wintypes.LPVOID]
        value = wintypes.FILETIME()
        kernel.GetSystemTimeAsFileTime(ctypes.byref(value))
        uptime = kernel.GetTickCount64()
        now = (value.dwHighDateTime << 32) | value.dwLowDateTime
        return {"kind": "windows-boot-filetime", "boot_filetime": now - uptime * 10000,
                "observed_uptime_ms": uptime}
    raise ValueError("Outer boot observation is unsupported")


def outer_boot_matches(manifest):
    observation = manifest.get("outer_boot_observation")
    if observation == {"kind": "linux-proc-boot-id", "value": manifest["reef_boot"]}:
        return live_boot() == manifest["reef_boot"]
    if os.name == "nt" and type(observation) is dict and observation.get("kind") == "windows-boot-filetime":
        current = observe_outer_boot(manifest["reef_boot"])
        return (current["observed_uptime_ms"] >= observation["observed_uptime_ms"]
                and abs(current["boot_filetime"] - observation["boot_filetime"]) <= 20_000_000)
    return False


def process_start(pid):
    if type(pid) is not int or pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        try:
            text = (Path("/proc") / str(pid) / "stat").read_text(encoding="ascii")
            return text[text.rfind(") ") + 2:].split()[19]
        except (OSError, IndexError):
            return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID,
                                           wintypes.LPVOID, wintypes.LPVOID]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, wintypes.LPDWORD]
        kernel.GetExitCodeProcess.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            exit_code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != 259:
                return None
            times = (wintypes.FILETIME * 4)()
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):
                return None
            value = times[0]
            return str((value.dwHighDateTime << 32) | value.dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    return None


def process_alive(pid, expected):
    current = process_start(pid)
    return current is not None and expected is not None and hmac.compare_digest(str(current), str(expected))


class RunLock:
    def __init__(self, path):
        self.stream = Path(path).open("a+b")
        self.stream.seek(0, os.SEEK_END)
        if self.stream.tell() == 0:
            self.stream.write(b"0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception as error:
            self.stream.close()
            raise RecoveryUnknown("supervisor_already_active") from error

    def close(self):
        try:
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
        finally:
            self.stream.close()


def connector_address(root, manifest):
    if os.name == "nt":
        slash = chr(92)
        return slash * 2 + "." + slash + "pipe" + slash + "reef_" + manifest["run_id"], "AF_PIPE"
    return str(Path(root) / "c.sock"), "AF_UNIX"


def rpc_tag(key, value):
    return hmac.new(key, canonical(value), hashlib.sha256).hexdigest()


class ConnectorClient:
    def __init__(self, root, *, historical=False):
        self.root = Path(root)
        require(type(historical) is bool, "Historical read-only binding must be explicit")
        self.historical = historical
        self.manifest = validate_manifest(read_json(self.root / "run.json"), require_current=not historical)
        auth = read_json(self.root / "connector-auth.json")
        require(auth.get("format") == "reef-supervisor-connector-auth-v1"
                and auth.get("run_id") == self.manifest["run_id"] and type(auth.get("key")) is str
                and len(auth["key"]) == 64, "Invalid connector authentication binding")
        self.key = bytes.fromhex(auth["key"])
        self.address, self.family = connector_address(self.root, self.manifest)

    def call(self, method, params=None):
        if self.historical and method != "execution-report":
            raise RecoveryUnknown("historical_read_only")
        params = {} if params is None else params
        value = {"format": RPC_FORMAT, "run_id": self.manifest["run_id"], "method": method,
                 "params": params, "nonce": uuid4().hex}
        envelope = {**value, "tag": rpc_tag(self.key, value)}
        try:
            with Client(self.address, family=self.family) as connection:
                connection.send_bytes(canonical(envelope))
                if not connection.poll(15):
                    raise RecoveryUnknown("connector_response_timeout")
                raw = connection.recv_bytes()
            if len(raw) > 1024 * 1024:
                raise RecoveryUnknown("connector_response_oversized")
            reply = json_value(raw)
            if reply.get("status") != "known":
                raise RecoveryUnknown(reply.get("reason") or "connector_query_rejected")
            return reply["result"]
        except (OSError, EOFError, ValueError, TypeError) as error:
            raise RecoveryUnknown("connector_unavailable") from error

    def status(self, visit):
        return self.call("status", {"visit": visit})

    def next_request(self, visit):
        return self.call("next-request", {"visit": visit})

    def answer(self, correlation, response):
        return self.call("answer", {"correlation": correlation, "response": response})

    def start(self, visit):
        return self.call("start", visit)

    def release(self, visit, guest_boot):
        return self.call("release", {"visit": visit, "guest_boot": guest_boot})


class LineShell:
    def __init__(self, process):
        self.process = process
        self.rows = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for row in iter(self.process.stdout.readline, b""):
                self.rows.put(row.decode("ascii").rstrip("\r\n"))
        finally:
            self.rows.put("")

    def send(self, line):
        self.process.stdin.write((line + "\n").encode("ascii"))
        self.process.stdin.flush()

    def line(self, prefix, timeout):
        row = self.rows.get(timeout=min(timeout, 15))
        if not row.startswith(prefix):
            raise ValueError("Unexpected shell frame")
        return row

    def close(self):
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            try:
                stream.close()
            except OSError:
                pass
        self.reader.join(5)


class RemoteBackend:
    def __init__(self, service, visit, guest_boot):
        self.service, self.visit = service, visit
        self.context = Context("B", service.manifest["scope"], guest_boot)

    def _request(self, request):
        correlation = uuid4().hex
        self.service._persist_request(self.visit, self.context.guest_boot, correlation, request)
        with self.service.condition:
            self.service.condition.notify_all()
        return self.service._await_response(correlation)

    def describe(self):
        return self._request({"method": "describe"})

    def execute(self, capability, command):
        return self._request({"method": "execute", "capability": capability, "command": command})

    def lookup(self, reference):
        return self._request({"method": "lookup", "reference": reference})


class ConnectorService:
    def __init__(self, root):
        self.root = Path(root)
        self.manifest = validate_manifest(read_json(self.root / "run.json"))
        self.client = ConnectorClient(self.root)
        self.address, self.family = self.client.address, self.client.family
        self.key = self.client.key
        self.condition = threading.Condition()
        self.responses = {}
        self.guest_threads = {}
        self.shells = {}
        self.started_ns = time.time_ns()
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            require(database.execute("SELECT binding FROM meta WHERE slot=1").fetchone()[0]
                    == digest(self.manifest), "Connector journal binding differs")
        require(source_inventory() == self.manifest["source_files"], "Connector source inventory changed")
        require(outer_boot_matches(self.manifest), "Outer boot changed")
        self.listener = Listener(self.address, family=self.family)
        self._event("connector-ready", {"pid": os.getpid(), "process_start": process_start(os.getpid())})
        write_json(self.root / "connector-ready.json", {"pid": os.getpid(),
            "process_start": process_start(os.getpid()), "run_id": self.manifest["run_id"],
            "started_ns": self.started_ns})

    def _event(self, kind, value):
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("INSERT INTO events(kind,data,created_ns) VALUES(?,?,?)",
                             (kind, canonical(value).decode(), time.time_ns()))

    def _trace(self, visit, guest_boot, value):
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("INSERT INTO frames(visit,guest_boot,data,created_ns) VALUES(?,?,?,?)",
                             (visit, guest_boot, canonical(value).decode(), time.time_ns()))

    def _persist_request(self, visit, guest_boot, correlation, request):
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("INSERT INTO requests VALUES(?,?,?,?, 'pending',NULL,?,NULL)",
                             (correlation, visit, guest_boot, canonical(request).decode(), time.time_ns()))
        self._event("request-pending", {"visit": visit, "guest_boot": guest_boot, "correlation": correlation})

    def _await_response(self, correlation):
        deadline = time.monotonic() + LIMITS["habitat_runtime_seconds"]
        with self.condition:
            while time.monotonic() < deadline:
                with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                    row = database.execute("SELECT state,response FROM requests WHERE correlation=?",
                                           (correlation,)).fetchone()
                if row is not None and row["state"] == "answered":
                    return json_value(row["response"])
                self.condition.wait(.2)
        self._event("request-timeout", {"correlation": correlation})
        raise RecoveryUnknown("supervisor_response_timeout")

    def _guest(self, visit):
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            row = database.execute("SELECT * FROM guests WHERE visit=?", (visit,)).fetchone()
        return dict(row) if row is not None else None

    def _status(self, visit):
        row = self._guest(visit)
        if row is None:
            return {"found": False, "visit": visit, "coverage": "all-accepted-launches",
                    "connector_started_ns": self.started_ns}
        for key in ("outcome", "release"):
            if row[key] is not None:
                row[key] = json_value(row[key])
        row["found"] = True
        row["alive"] = (row["pid"] is not None and process_alive(row["pid"], row["process_start"]))
        row["control"] = ("released" if row["state"] == "released" else
                          "attachable" if row["state"] in ("running", "outcome") and row["alive"] else "unresolved")
        return row

    def _start(self, params):
        require(set(params) == {"visit", "launch_operation", "guest_boot", "unit", "invocation"},
                "Invalid launch request")
        visit = params["visit"]
        require(type(visit) is int and 1 <= visit <= 3 and ID.fullmatch(params["launch_operation"])
                and str(UUID(params["guest_boot"])) == params["guest_boot"]
                and ID.fullmatch(params["invocation"]) and type(params["unit"]) is str
                and 1 <= len(params["unit"]) <= 160, "Invalid launch identity")
        original = self._guest(visit)
        if original is not None:
            require(all(original[key] == params[key] for key in
                        ("launch_operation", "guest_boot", "unit", "invocation")), "Original launch identity conflicts")
            return self._status(visit)
        require(source_inventory() == self.manifest["source_files"], "Controller source changed before launch")
        guest_boot = params["guest_boot"]
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("INSERT INTO guests(visit,launch_operation,guest_boot,unit,invocation,state,started_ns) "
                             "VALUES(?,?,?,?,?,'starting',?)",
                             (visit, params["launch_operation"], guest_boot, params["unit"],
                              params["invocation"], time.time_ns()))
        self._event("launch-accepted", params)
        folder = self.root / "guests" / ("visit-" + str(visit) + "-" + guest_boot)
        folder.mkdir(parents=True, mode=0o700)
        controller = guest_init()
        require(hashlib.sha256(controller).hexdigest() == self.manifest["controller_sha256"],
                "Controller bytes differ from the run")
        (folder / "guest.sh").write_bytes(controller)
        busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        shell = busybox or shutil.which("bash") or shutil.which("sh")
        require(shell is not None, "A local shell is required")
        setup = '. ./guest.sh; bb() { command "$@"; }; boot=$1; release=fixture; session'
        argv = [shell]
        if busybox:
            setup = '. ./guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; boot=$1; release=fixture; session'
            argv = [shell, "sh"]
        process = subprocess.Popen([*argv, "-c", setup, "fixture", guest_boot], cwd=folder,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("UPDATE guests SET pid=?,process_start=? WHERE visit=?",
                             (process.pid, process_start(process.pid), visit))
        self._event("guest-process-started", {"visit": visit, "guest_boot": guest_boot,
            "pid": process.pid, "process_start": process_start(process.pid)})
        stream = LineShell(process)
        stream.boot = guest_boot
        self.shells[visit] = stream
        try:
            ready = stream.line("G4 READY ", 15)
            require(ready == "G4 READY " + guest_boot + " fixture", "Guest READY identity differs")
            self._trace(visit, guest_boot, {"event": "frame", "from": "guest", "line": ready})
            nonce = uuid4().hex
            stream.send("CHALLENGE " + nonce)
            self._trace(visit, guest_boot, {"event": "frame", "from": "driver", "line": "CHALLENGE " + nonce})
            challenged = stream.line("G4 CHALLENGE ", 15)
            require(challenged == "G4 CHALLENGE " + nonce + " " + guest_boot, "Guest challenge differs")
            self._trace(visit, guest_boot, {"event": "frame", "from": "guest", "line": challenged})
            with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                database.execute("UPDATE guests SET pid=?,process_start=?,state='running' WHERE visit=?",
                                 (process.pid, process_start(process.pid), visit))
            self._event("guest-started", {"visit": visit, "guest_boot": guest_boot,
                "pid": process.pid, "process_start": process_start(process.pid)})
            backend = RemoteBackend(self, visit, guest_boot)
            proxy = GuestSession(stream, backend, lambda row: self._trace(visit, guest_boot, row))
            thread = threading.Thread(target=self._run_controller, args=(visit, proxy), daemon=True)
            self.guest_threads[visit] = thread
            thread.start()
            return self._status(visit)
        except Exception:
            with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
                database.execute("UPDATE guests SET state='unknown' WHERE visit=?", (visit,))
            self._event("guest-start-unresolved", {"visit": visit, "guest_boot": guest_boot})
            raise

    def _run_controller(self, visit, proxy):
        try:
            outcome = proxy.run_controller(self.manifest["source_sha256"])
            state = "outcome"
        except Exception as error:
            outcome = {"state": "unknown", "next_opportunity": None,
                       "reason": "connector_" + type(error).__name__}
            state = "unknown"
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("UPDATE guests SET state=?,outcome=? WHERE visit=?",
                             (state, canonical(outcome).decode(), visit))
        self._event("guest-outcome", {"visit": visit, "outcome": outcome})
        with self.condition:
            self.condition.notify_all()

    def _next_request(self, visit):
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            row = database.execute("SELECT * FROM requests WHERE visit=? AND state='pending' "
                                   "ORDER BY created_ns,correlation LIMIT 1", (visit,)).fetchone()
        if row is not None:
            return {"kind": "request", "correlation": row["correlation"],
                    "guest_boot": row["guest_boot"], "request": json_value(row["request"])}
        guest = self._status(visit)
        if guest["found"] and guest["state"] in ("outcome", "unknown"):
            return {"kind": "outcome", "guest": guest, "outcome": guest["outcome"]}
        return {"kind": "waiting", "guest": guest}

    def _answer(self, params):
        correlation, response = params["correlation"], params["response"]
        require(type(correlation) is str and ID.fullmatch(correlation), "Invalid response correlation")
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("BEGIN IMMEDIATE")
            row = database.execute("SELECT state,request,response FROM requests WHERE correlation=?",
                                   (correlation,)).fetchone()
            require(row is not None, "Unknown request correlation")
            request = json_value(row["request"])
            if request["method"] == "describe":
                require(type(response) is list and len(response) <= 8, "Invalid capability discovery response")
            else:
                require(type(response) is dict and set(response) == {"status", "reason", "operation", "result"}
                        and response["status"] in ("known", "unknown", "rejected"), "Invalid connector response")
            if row["state"] == "answered":
                require(row["response"] == canonical(response).decode(), "Conflicting response replay")
                database.execute("ROLLBACK")
                return {"correlation": correlation, "replayed": True}
            database.execute("UPDATE requests SET state='answered',response=?,answered_ns=? WHERE correlation=?",
                             (canonical(response).decode(), time.time_ns(), correlation))
            database.execute("COMMIT")
        self._event("request-answered", {"correlation": correlation})
        with self.condition:
            self.condition.notify_all()
        return {"correlation": correlation, "replayed": False}

    def _release(self, params):
        visit, guest_boot = params["visit"], params["guest_boot"]
        row = self._guest(visit)
        require(row is not None and row["guest_boot"] == guest_boot, "Guest release identity differs")
        if row["state"] == "released":
            return self._status(visit)
        require(row["state"] == "outcome" and process_alive(row["pid"], row["process_start"]),
                "Guest execution or release is unresolved")
        stream = self.shells[visit]
        stream.send("CLOSE " + guest_boot)
        require(stream.line("G4 POWEROFF ", 15) == "G4 POWEROFF " + guest_boot,
                "Guest poweroff receipt differs")
        returncode = stream.process.wait(15)
        require(returncode == 0 and not process_alive(row["pid"], row["process_start"]),
                "Guest did not exit normally")
        stream.close()
        release = {"normal": True, "returncode": returncode, "process_absent": True,
                   "guest_boot": guest_boot, "unit": row["unit"], "invocation": row["invocation"],
                   "finished_ns": time.time_ns()}
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            database.execute("UPDATE guests SET state='released',release=?,finished_ns=? WHERE visit=?",
                             (canonical(release).decode(), release["finished_ns"], visit))
        self._event("guest-released", release)
        return self._status(visit)

    def _dispatch(self, method, params):
        if method == "status":
            return self._status(params["visit"])
        if method == "next-request":
            return self._next_request(params["visit"])
        if method == "answer":
            return self._answer(params)
        if method == "start":
            return self._start(params)
        if method == "release":
            return self._release(params)
        raise ValueError("Unsupported connector method")

    def serve(self):
        while True:
            connection = self.listener.accept()
            try:
                raw = connection.recv_bytes()
                if len(raw) > 1024 * 1024:
                    raise ValueError("Oversized connector request")
                envelope = json_value(raw)
                value = {key: envelope[key] for key in ("format", "run_id", "method", "params", "nonce")}
                require(set(envelope) == {*value, "tag"} and value["format"] == RPC_FORMAT
                        and value["run_id"] == self.manifest["run_id"]
                        and type(value["nonce"]) is str and ID.fullmatch(value["nonce"])
                        and hmac.compare_digest(envelope["tag"], rpc_tag(self.key, value)),
                        "Connector authentication failed")
                nonce = value["nonce"]
                previous = self.responses.get(nonce)
                if previous is not None:
                    require(previous[0] == raw, "Nonce reuse with changed request")
                    reply = previous[1]
                else:
                    try:
                        reply = {"status": "known", "result": self._dispatch(value["method"], value["params"])}
                    except (RecoveryUnknown, ValueError, OSError, sqlite3.Error, queue.Empty) as error:
                        reply = {"status": "unknown", "reason": str(error)[:160]}
                    self.responses[nonce] = (raw, reply)
                    if len(self.responses) > 4096:
                        self.responses.pop(next(iter(self.responses)))
                connection.send_bytes(canonical(reply))
            except Exception as error:
                try:
                    connection.send_bytes(canonical({"status": "unknown", "reason": type(error).__name__}))
                except OSError:
                    pass
            finally:
                connection.close()


class FrozenRuleEntry:
    def __init__(self, root, manifest):
        self.path, self.expected = Path(root) / "rule.json", manifest["rule_ref"]

    def open(self):
        view = read_json(self.path)
        actual = {"generation": view.get("generation"), "head_sha256": view.get("head_sha256"),
                  "rule_version": view.get("rule", {}).get("rule_version"),
                  "rule_sha256": view.get("rule", {}).get("rule_sha256")}
        require(actual == self.expected and view.get("status") == "ready" and not view.get("writes_paused"),
                "Current rule differs from its original binding")
        return view

    def lookup(self, operation):
        raise ValueError("Frozen local rule has no revision route")


class SubstitutedSender:
    def __init__(self, root, manifest, hold=None):
        self.root, self.manifest = Path(root), manifest
        self.hold = hold or (lambda *args, **kwargs: None)

    def __call__(self, body, grant, record):
        require(body == request_body(grant["projection"], provider=grant["provider"]),
                "Substituted provider request differs")
        reservation = read_json(self.root / self.manifest["stores"]["grants"] / grant["grant_id"] / "reservation.json")
        append_json(self.root / "provider-calls.jsonl", {"operation_id": reservation["operation_id"],
            "body_sha256": hashlib.sha256(body).hexdigest(), "grant_id": grant["grant_id"],
            "mode": "substituted", "created_ns": time.time_ns()})
        record("send-enter", {"method": "POST", "host": "substituted.local", "route": grant["route"],
                              "body_sha256": hashlib.sha256(body).hexdigest(), "body_bytes": len(body)})
        result = {"id": "substituted-provider", "model": "deepseek-flash",
                  "choices": [{"finish_reason": "stop", "message": {"role": "assistant",
                                                                     "content": self.manifest["candidate"]}}],
                  "usage": {"prompt_tokens": 80, "completion_tokens": 7, "total_tokens": 87}}
        record("send-return", {"completed_tls_writes": 0})
        self.hold("after-provider-send:cognition", operation=reservation["operation_id"], visit=1)
        record("response-body", {"body_base64": base64.b64encode(canonical(result)).decode("ascii")})
        return result


class Supervisor:
    def __init__(self, root, hold=None):
        self.root = Path(root)
        self.manifest = validate_manifest(read_json(self.root / "run.json"))
        self.hold = hold
        self.lock = RunLock(self.root / "supervisor.lock")
        self.client = ConnectorClient(self.root)
        self.id = uuid4().hex
        self.pid = os.getpid()
        self.started = process_start(self.pid)
        require(self.started is not None, "Supervisor process start identity is unavailable")
        self.blocked = None
        self._visit_deadlines = {}
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            require(database.execute("SELECT binding FROM meta WHERE slot=1").fetchone()[0]
                    == digest(self.manifest), "Supervisor journal binding differs")
            database.execute("INSERT INTO supervisors(supervisor_id,pid,process_start,started_ns) VALUES(?,?,?,?)",
                             (self.id, self.pid, self.started, time.time_ns()))
        self._event("supervisor-started", {"pid": self.pid, "process_start": self.started})
        self._authority(source=True)
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            blocked = database.execute("SELECT data FROM events WHERE kind IN ('original-unresolved','original-conflict') "
                                       "ORDER BY sequence DESC LIMIT 1").fetchone()
        if blocked is not None:
            self.blocked = json_value(blocked["data"])["reason"]

    def close(self, reason="stopped"):
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("UPDATE supervisors SET ended_ns=?,end_reason=? WHERE supervisor_id=? AND ended_ns IS NULL",
                             (time.time_ns(), reason, self.id))
        self.lock.close()

    def _event(self, kind, value=None, *, visit=None, correlation=None, operation=None):
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("INSERT INTO events(supervisor_id,kind,visit,correlation,operation_id,data,created_ns) "
                             "VALUES(?,?,?,?,?,?,?)", (self.id, kind, visit, correlation, operation,
                             canonical(value or {}).decode(), time.time_ns()))

    def _authority(self, source=False):
        current = read_json(self.root / "authority.json")
        require(current.get("format") == "reef-supervisor-authority-v1"
                and current.get("run_id") == self.manifest["run_id"]
                and current.get("authorized") is True and type(current.get("revoked")) is list
                and len(current["revoked"]) == len(set(current["revoked"]))
                and set(current["revoked"]) <= {self.manifest["bootstrap"]["grant_id"],
                                                self.manifest["provider_grant"]["grant_id"]}
                and current.get("manifest_sha256") == hashlib.sha256((self.root / "run.json").read_bytes()).hexdigest(),
                "Current run authority is unavailable")
        self.revoked = set(current["revoked"])
        now = time.time_ns()
        require(self.manifest["not_before_ns"] <= now < self.manifest["expires_ns"],
                "Original run validity expired")
        require(outer_boot_matches(self.manifest), "Outer boot changed")
        if source:
            require(source_inventory() == self.manifest["source_files"], "Current source inventory changed")
        return True

    def _authorize(self, context, capability, action, arguments, operation=None):
        try:
            if not self._authority(source=operation is not None) or (capability == "rules" and action != "read"):
                return False
            if self.revoked and action != "lookup" and operation is not None:
                return False
            if capability == "cognition" and self.manifest["provider_grant"]["grant_id"] in self.revoked:
                return action == "lookup"
            return True
        except Exception:
            return False

    def _provider_authority(self, context, grant, phase):
        if phase == "send":
            visit = next((row["visit"] for row in self._visit_rows() if row["guest_boot"] == context.guest_boot), None)
            if visit is not None:
                self._check_visit_deadline(visit)
        return self._authority(source=True) and grant["grant_id"] not in self.revoked

    def _store(self, name):
        return self.root / self.manifest["stores"][name]

    def _session(self, principal, guest_boot):
        self._authority()
        context = Context(principal, self.manifest["scope"], guest_boot)
        store = MessageStore(self._store("messaging"), self.manifest["scope"])
        endpoint = store.endpoint(authenticated_uid=lambda: self.manifest["identities"][principal],
                                  authorize=lambda *args: True)
        adapters = [MessagingAdapter(context, endpoint)]
        if principal == "B":
            grant_folder = self._store("grants") / self.manifest["provider_grant"]["grant_id"]
            adapters.extend([
                MemoryAdapter(context, TaskLedger(self._store("memory"), self.manifest["memory_binding"])),
                RulesAdapter(context, FrozenRuleEntry(self.root, self.manifest)),
                CognitionAdapter(context, CognitionBackend(grant_folder,
                    sender=SubstitutedSender(self.root, self.manifest, self._hold), authorize=self._provider_authority,
                    now=time.time)),
                WakeupAdapter(context, WindowStore(self._store("wakeup").parent, self.manifest["run_id"],
                                                   self.manifest["reef_boot"])),
            ])
        return Session(context, adapters, authorize=self._authorize)

    def _original_matches(self, request, reference, original):
        if original.get("operation") != reference or original.get("status") != "known":
            return False
        command = request["command"]
        arguments = command["arguments"]
        result = original.get("result") or {}
        capability = request["capability"]
        if capability == "memory":
            receipt = result.get("receipt") or {}
            return (receipt.get("operation_id") == reference["operation_id"]
                    and receipt.get("request_sha256") == digest(arguments))
        if capability == "messaging":
            receipt = result.get("receipt") or {}
            return (receipt.get("operation_id") == reference["operation_id"]
                    and receipt.get("sender") == reference["principal"]
                    and receipt.get("kind") == command["action"].removeprefix("send_")
                    and receipt.get("payload") == arguments)
        if capability == "cognition":
            grant = self.manifest["provider_grant"]
            return (all(arguments.get(key) == grant[key] for key in SUBMIT_FIELDS)
                    and result.get("operation_id") == reference["operation_id"]
                    and result.get("provenance", {}).get("request_sha256") == grant["request_sha256"])
        if capability == "wakeup":
            return (result.get("operation") == reference["operation_id"]
                    and all(result.get(key) == arguments[key] for key in ("delay_seconds", "width_seconds", "purpose")))
        return False

    @staticmethod
    def _label(request):
        if request["method"] != "execute":
            return request["method"]
        capability = request["capability"]
        command = request["command"]
        action = command["action"]
        if capability == "memory" and action == "transition":
            event = command["arguments"]["event"]
            return "memory-result" if event == "result" else event
        if capability == "cognition" and action == "submit":
            return "cognition"
        if capability == "wakeup":
            return command["arguments"]["purpose"]
        if capability == "messaging" and action == "send_result":
            return "result"
        if capability == "messaging" and action == "send_acknowledgement":
            return "ack"
        return capability + "." + action

    def _dispatch(self, session, request, correlation, visit):
        label = self._label(request)
        self._hold("before-dispatch:" + label, correlation=correlation, visit=visit)
        if visit > 0:
            current = next((row for row in self._visit_rows() if row["visit"] == visit), None)
            require(current is not None and current["guest_boot"] == session.context.guest_boot,
                    "Pending request has no matching original visit")
            self._check_guest(self.client.status(visit), current)
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            row = database.execute("SELECT * FROM dispatches WHERE correlation=?", (correlation,)).fetchone()
        original = None
        if row is not None:
            require(row["request"] == canonical(request).decode()
                    and row["principal"] == session.context.principal
                    and row["guest_boot"] == session.context.guest_boot and row["visit"] == visit,
                    "Pending request or authenticated context changed")
            if row["response"] is not None:
                return json_value(row["response"])
            if request["method"] == "execute" and "operation_id" in request["command"]:
                command = request["command"]
                reference = {"principal": session.context.principal, "scope": session.context.scope,
                             "capability": request["capability"], "version": command["version"],
                             "operation_id": command["operation_id"]}
                self._event("original-lookup", {"reference": reference}, visit=visit,
                            correlation=correlation, operation=reference["operation_id"])
                original = session.lookup(reference)
                if original["status"] == "known" and not self._original_matches(request, reference, original):
                    self.blocked = "original_operation_conflict"
                    original = outcome_response("unknown", "original_operation_conflict", reference)
                    self._event("original-conflict", original, visit=visit,
                                correlation=correlation, operation=reference["operation_id"])
                elif original["status"] != "known":
                    self.blocked = "original_outcome_unresolved"
                    original = outcome_response("unknown", "original_outcome_unresolved", reference)
                    self._event("original-unresolved", original, visit=visit,
                                correlation=correlation, operation=reference["operation_id"])
                response = original
                if self.blocked is not None:
                    self._hold("after-original-unresolved", correlation=correlation, visit=visit)
            else:
                response = self._execute(session, request)
        else:
            with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
                database.execute("INSERT INTO dispatches(correlation,supervisor_id,principal,guest_boot,visit,request,prepared_ns) "
                                 "VALUES(?,?,?,?,?,?,?)", (correlation, self.id, session.context.principal,
                                 session.context.guest_boot, visit, canonical(request).decode(), time.time_ns()))
            self._event("dispatch-prepared", request, visit=visit, correlation=correlation,
                        operation=request.get("command", {}).get("operation_id"))
            if request["method"] == "execute" and "operation_id" in request["command"]:
                self._check_visit_deadline(visit)
            response = self._execute(session, request)
        self._hold("after-dispatch:" + label, correlation=correlation, visit=visit)
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("UPDATE dispatches SET response=?,responded_ns=? WHERE correlation=? AND response IS NULL",
                             (canonical(response).decode(), time.time_ns(), correlation))
        self._event("response-journaled", response, visit=visit, correlation=correlation,
                    operation=(response.get("operation") or {}).get("operation_id")
                    if type(response) is dict else None)
        return response

    @staticmethod
    def _execute(session, request):
        if request["method"] == "describe":
            return session.describe()
        if request["method"] == "execute":
            return session.execute(request["capability"], request["command"])
        if request["method"] == "lookup":
            return session.lookup(request["reference"])
        raise ValueError("Unsupported guest Session request")

    def _block_dispatch(self, session, request, correlation, visit):
        command = request["command"]
        reference = {"principal": session.context.principal, "scope": session.context.scope,
                     "capability": request["capability"], "version": command["version"],
                     "operation_id": command["operation_id"]}
        response = outcome_response("unknown", "recovery_blocked", reference)
        now = time.time_ns()
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("INSERT INTO dispatches(correlation,supervisor_id,principal,guest_boot,visit,request,response,prepared_ns,responded_ns) "
                             "VALUES(?,?,?,?,?,?,?,?,?)", (correlation, self.id, session.context.principal,
                             session.context.guest_boot, visit, canonical(request).decode(), canonical(response).decode(), now, now))
        self._event("dispatch-blocked", response, visit=visit, correlation=correlation,
                    operation=reference["operation_id"])
        return response

    def _hold(self, point, **values):
        if self.hold != point:
            return
        row = {"pid": self.pid, "process_start": self.started, "supervisor_id": self.id,
               "point": point, "created_ns": time.time_ns(), "values": values}
        append_json(self.root / "holds.jsonl", row)
        self._event("fault-gate", row, visit=values.get("visit"), correlation=values.get("correlation"))
        while True:
            time.sleep(3600)

    def _a_request(self):
        boot = str(uuid5(UUID(self.manifest["run_id"]), "reef-supervisor-a"))
        session = self._session("A", boot)
        if not self._store("memory").exists():
            raise RecoveryUnknown("task_evidence_unavailable")
        request = {"method": "execute", "capability": "messaging", "command": {
            "version": 1, "action": "send_request", "operation_id": self.manifest["operations"]["request"],
            "arguments": {"task_id": self.manifest["task_id"],
                          "fixture_sha256": self.manifest["fixture_sha256"], "non_binding": True}}}
        result = self._dispatch(session, request, "A:request", 0)
        if result["status"] != "known":
            raise RecoveryUnknown("request_unconfirmed")

    def _a_acknowledge(self):
        boot = str(uuid5(UUID(self.manifest["run_id"]), "reef-supervisor-a"))
        session = self._session("A", boot)
        inbox = self._dispatch(session, {"method": "execute", "capability": "messaging", "command": {
            "version": 1, "action": "inbox", "arguments": {"kind": "result"}}}, "A:acknowledge:read-result", 0)
        if inbox["status"] != "known" or len(inbox["result"]["items"]) != 1:
            raise RecoveryUnknown("result_unavailable_for_acknowledgement")
        receipt = inbox["result"]["items"][0]
        payload = receipt.get("payload") or {}
        if (receipt.get("sender") != "B" or receipt.get("recipient") != "A"
                or receipt.get("scope") != session.context.scope
                or receipt.get("operation_id") != self.manifest["operations"]["result"]
                or payload.get("task_id") != self.manifest["task_id"]
                or payload.get("fixture_sha256") != self.manifest["fixture_sha256"]
                or payload.get("result") not in ({"operation": "compare", "value": -1},
                                                  {"operation": "sum", "value": 46})
                or digest(payload["result"]) != payload.get("result_digest")):
            raise RecoveryUnknown("result_invalid_for_acknowledgement")
        arguments = {"task_id": self.manifest["task_id"], "result_operation": receipt["operation_id"],
                     "result_digest": receipt["payload"]["result_digest"], "acknowledged": True}
        request = {"method": "execute", "capability": "messaging", "command": {
            "version": 1, "action": "send_acknowledgement",
            "operation_id": self.manifest["operations"]["acknowledgement"], "arguments": arguments}}
        result = self._dispatch(session, request, "A:acknowledge:send", 0)
        if result["status"] != "known":
            raise RecoveryUnknown("acknowledgement_unconfirmed")

    def _has_dispatch(self, correlation):
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            return database.execute("SELECT 1 FROM dispatches WHERE correlation=?", (correlation,)).fetchone() is not None

    def _visit_rows(self):
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            return [dict(row) for row in database.execute("SELECT * FROM visits ORDER BY visit")]

    def _windows(self):
        return WindowStore(self._store("wakeup").parent, self.manifest["run_id"], self.manifest["reef_boot"])

    def _claim(self, operation, visit):
        self._authority()
        require(not self.revoked, "Current claim authority is unavailable")
        windows = self._windows()
        row = windows.lookup(operation)
        require(row is not None and row["purpose"] == "visit-" + str(visit)
                and operation == self.manifest["operations"]["visit-" + str(visit)],
                "Original wake-up operation differs")
        if row["state"] == "pending":
            waiting_ns = time.monotonic_ns()
            if waiting_ns < row["due_ns"]:
                self._event("claim-waiting", {"visit": visit, "operation": operation,
                    "due_ns": row["due_ns"], "monotonic_ns": waiting_ns}, visit=visit, operation=operation)
            while row["state"] == "pending" and time.monotonic_ns() < row["due_ns"]:
                self._authority()
                require(not self.revoked, "Current claim authority is unavailable")
                time.sleep(max(0, min(.1, (row["due_ns"] - time.monotonic_ns()) / 10**9)))
            self._authority()
            require(not self.revoked, "Current claim authority is unavailable")
            row = windows.claim(operation)
            if row is None:
                raise RecoveryUnknown("original_claim_unavailable")
            self._event("claim-consumed", row, visit=visit, operation=operation)
        elif row["state"] == "claimed":
            self._event("claim-recovered", row, visit=visit, operation=operation)
        else:
            raise RecoveryUnknown("original_claim_unavailable")
        launch = {"visit": visit, "launch_operation": operation,
                  "guest_boot": str(uuid4()), "unit": row["unit"], "invocation": uuid4().hex}
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("INSERT INTO visits(visit,launch_operation,claim_operation,guest_boot,unit,invocation,claim,state) "
                             "VALUES(?,?,?,?,?,?,?,'claimed')", (visit, operation, operation, launch["guest_boot"],
                             row["unit"], launch["invocation"], canonical(row).decode()))
        self._hold("after-claim:" + str(visit), visit=visit, operation=operation)
        return launch

    def _adopt_orphan_claims(self):
        existing = {row["claim_operation"] for row in self._visit_rows()}
        for row in self._windows().snapshot():
            if row["state"] == "claimed" and row["operation"] not in existing:
                visit = int(row["purpose"].removeprefix("visit-"))
                launch = {"visit": visit, "launch_operation": row["operation"],
                          "guest_boot": str(uuid4()), "unit": row["unit"], "invocation": uuid4().hex}
                with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
                    database.execute("INSERT INTO visits(visit,launch_operation,claim_operation,guest_boot,unit,invocation,claim,state) "
                                     "VALUES(?,?,?,?,?,?,?,'claimed')", (visit, row["operation"], row["operation"],
                                     launch["guest_boot"], row["unit"], launch["invocation"], canonical(row).decode()))
                self._event("orphan-claim-adopted", row, visit=visit, operation=row["operation"])

    def _bootstrap(self, launch):
        target = self._store("grants") / ("bootstrap-" + self.manifest["bootstrap"]["grant_id"] + ".json")
        if target.exists():
            row = read_json(target)
            require(row["grant_id"] == self.manifest["bootstrap"]["grant_id"]
                    and row["run_id"] == self.manifest["run_id"] and row["reef_boot"] == self.manifest["reef_boot"]
                    and row["unit"] == launch["unit"] and row["instance"] == launch["invocation"]
                    and row["maximum_starts"] == 1, "Consumed bootstrap belongs to another launch")
            return
        guest = type("Guest", (), {"unit": launch["unit"], "instance": launch["invocation"],
                                   "b": type("Account", (), {"pw_uid": 1002})()})()
        BootstrapGrant(self._store("grants"), self.manifest, guest).consume(1)

    def _start_visit(self, row):
        self._authority(source=True)
        require(not self.revoked, "Current launch authority is unavailable")
        launch = {key: row[key] for key in ("visit", "launch_operation", "guest_boot", "unit", "invocation")}
        if row["visit"] == 1:
            unit = "reef-task-" + self.manifest["run_id"] + "-bootstrap-b.service"
            launch["unit"] = unit
            with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
                database.execute("UPDATE visits SET unit=? WHERE visit=1", (unit,))
            self._bootstrap(launch)
        status = self.client.start(launch)
        self._check_guest(status, launch, allow_outcome=True)
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("UPDATE visits SET state='active' WHERE visit=?", (row["visit"],))
        self._event("guest-adopted", status, visit=row["visit"], operation=row["launch_operation"])

    @staticmethod
    def _check_guest(status, launch, allow_outcome=False):
        require(status.get("found") is True
                and all(status.get(key) == launch[key] for key in
                        ("visit", "launch_operation", "guest_boot", "unit", "invocation")), "guest_identity_unresolved")
        require(status.get("pid") is not None and status.get("process_start") is not None
                and process_alive(status["pid"], status["process_start"]) == status.get("alive"),
                "guest_process_observation_unresolved")
        if status["state"] in ("running", "outcome"):
            require(status.get("control") == "attachable" and status.get("alive") is True,
                    "guest_control_unresolved")
        elif not (allow_outcome and status["state"] == "released"):
            raise RecoveryUnknown("guest_execution_unresolved")

    def _check_visit_deadline(self, visit):
        if visit <= 0:
            return
        if visit not in self._visit_deadlines:
            started = self.client.status(visit)["started_ns"]
            self._visit_deadlines[visit] = started + LIMITS["habitat_runtime_seconds"] * 10**9
        if time.time_ns() >= self._visit_deadlines[visit]:
            raise RecoveryUnknown("original_visit_deadline_exceeded")

    def _serve_visit(self, row):
        status = self.client.status(row["visit"])
        self._check_guest(status, row)
        session = self._session("B", row["guest_boot"])
        started = status["started_ns"]
        deadline = started + LIMITS["habitat_runtime_seconds"] * 10**9
        self._visit_deadlines[row["visit"]] = deadline
        while time.time_ns() < deadline:
            self._authority()
            item = self.client.next_request(row["visit"])
            if item["kind"] == "request":
                require(item["guest_boot"] == row["guest_boot"], "Pending guest boot changed")
                request = item["request"]
                if (self.blocked is not None and request["method"] == "execute" and "operation_id" in request["command"]
                        and not self._has_dispatch(item["correlation"])):
                    response = self._block_dispatch(session, request, item["correlation"], row["visit"])
                else:
                    response = self._dispatch(session, request, item["correlation"], row["visit"])
                self.client.answer(item["correlation"], response)
                continue
            if item["kind"] == "outcome":
                self._check_guest(item["guest"], {key: row[key] for key in
                    ("visit", "launch_operation", "guest_boot", "unit", "invocation")}, allow_outcome=True)
                outcome = item["outcome"]
                require(type(outcome) is dict and outcome.get("state") in
                        (*TERMINAL, "recoverable", "waiting", "unknown"), "Invalid guest outcome")
                with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
                    database.execute("UPDATE visits SET state='outcome',outcome=? WHERE visit=?",
                                     (canonical(outcome).decode(), row["visit"]))
                self._event("guest-outcome", outcome, visit=row["visit"])
                self._hold("after-outcome:" + str(row["visit"]), visit=row["visit"])
                return outcome
            self._check_guest(item["guest"], {key: row[key] for key in
                ("visit", "launch_operation", "guest_boot", "unit", "invocation")})
            time.sleep(.02)
        raise RecoveryUnknown("original_visit_deadline_exceeded")

    def _release_visit(self, row):
        outcome = json_value(row["outcome"])
        self._check_guest(self.client.status(row["visit"]), {key: row[key] for key in
            ("visit", "launch_operation", "guest_boot", "unit", "invocation")}, allow_outcome=True)
        status = self.client.release(row["visit"], row["guest_boot"])
        self._check_guest(status, {key: row[key] for key in
            ("visit", "launch_operation", "guest_boot", "unit", "invocation")}, allow_outcome=True)
        release = status.get("release")
        require(status.get("state") == "released" and status.get("control") == "released"
                and type(release) is dict and release.get("normal") is True
                and release.get("process_absent") is True and release.get("returncode") == 0
                and not process_alive(status["pid"], status["process_start"]), "Normal guest release is unavailable")
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("UPDATE visits SET state='released',release=? WHERE visit=?",
                             (canonical(release).decode(), row["visit"]))
        self._event("guest-released", release, visit=row["visit"])
        self._hold("after-release-record:" + str(row["visit"]), visit=row["visit"])
        self._finish_window(row)
        return outcome

    def _finish_window(self, row):
        if row["claim_operation"] is None:
            return
        current = self._windows().lookup(row["claim_operation"])
        require(current is not None and current["unit"] == row["unit"], "Original window identity differs")
        if current["state"] == "claimed":
            completed = self._windows().finish(row["claim_operation"], row["unit"], row["invocation"], row["guest_boot"])
            self._event("window-completed", completed, visit=row["visit"], operation=row["claim_operation"])
        else:
            require(current["state"] == "completed" and current["invocation"] == row["invocation"]
                    and current["completed_guest"] == row["guest_boot"], "Original window completion conflicts")

    def _resume_visit(self, row):
        if row["state"] == "claimed":
            self._start_visit(row)
            row = next(item for item in self._visit_rows() if item["visit"] == row["visit"])
        if row["state"] == "active":
            self._serve_visit(row)
            row = next(item for item in self._visit_rows() if item["visit"] == row["visit"])
        if row["state"] == "outcome":
            return self._release_visit(row)
        if row["state"] == "released":
            self._finish_window(row)
            return json_value(row["outcome"])
        raise RecoveryUnknown("visit_state_unresolved")

    def _ensure_visits(self):
        if not self._visit_rows():
            launch = {"visit": 1, "launch_operation": self.manifest["operations"]["bootstrap"],
                      "guest_boot": str(uuid4()), "unit": "reef-task-" + self.manifest["run_id"] + "-bootstrap-b.service",
                      "invocation": uuid4().hex}
            with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
                database.execute("INSERT INTO visits(visit,launch_operation,guest_boot,unit,invocation,state) "
                                 "VALUES(1,?,?,?,?,'claimed')", (launch["launch_operation"], launch["guest_boot"],
                                 launch["unit"], launch["invocation"]))
            self._hold("after-bootstrap-claim", visit=1)
        self._adopt_orphan_claims()
        for row in self._visit_rows():
            if row["state"] == "released":
                self._finish_window(row)

    def _verify_stopped(self):
        rows = self._windows().snapshot()
        for row in rows:
            if row["state"] in ("claimed", "completed"):
                require(self._windows().replay(row["operation"]) is None, "Consumed window became claimable")
        for visit in self._visit_rows():
            status = self.client.status(visit["visit"])
            require(status["state"] == "released" and not process_alive(status["pid"], status["process_start"]),
                    "A guest remains active")

    def _existing_summary(self):
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            row = database.execute("SELECT value FROM summary WHERE slot=1").fetchone()
        stored = json_value(row["value"]) if row is not None else None
        path = self.root / "summary.json"
        if stored is not None:
            require(stored["run_id"] == self.manifest["run_id"] and stored["task_id"] == self.manifest["task_id"],
                    "Stored terminal summary binding differs")
            if path.exists():
                try:
                    current = read_json(path)
                except (OSError, ValueError):
                    current = None
                if current != stored:
                    write_json(path, stored, exclusive=False)
            else:
                write_json(path, stored)
            return stored
        if path.exists():
            raise RecoveryUnknown("summary_journal_missing")
        return None

    def _provider_submissions(self):
        path = self.root / "provider-calls.jsonl"
        return len(path.read_bytes().splitlines()) if path.exists() else 0

    def _summary(self, state, reason=None):
        existing = self._existing_summary()
        if existing is not None:
            return existing
        with closing(connect(self.root / self.manifest["stores"]["connector"])) as database:
            guest_starts = database.execute("SELECT COUNT(*) FROM guests WHERE pid IS NOT NULL").fetchone()[0]
        provider_calls = self._provider_submissions()
        claims = len([row for row in self._windows().snapshot() if row["claim_ns"] is not None])
        value = {"format": "reef-supervisor-recovery-summary-v1", "run_id": self.manifest["run_id"],
                 "task_id": self.manifest["task_id"], "reef_boot": self.manifest["reef_boot"],
                 "task_state": state, "reason": reason, "guest_starts": guest_starts,
                 "provider_submissions": provider_calls, "original_claims": claims,
                 "supervisor_id": self.id, "created_ns": time.time_ns()}
        require(guest_starts <= LIMITS["starts"] and provider_calls <= LIMITS["provider_calls"]
                and claims <= 2, "Original resource ceiling exceeded")
        with closing(connect(self.root / self.manifest["stores"]["supervisor"])) as database:
            database.execute("INSERT INTO summary VALUES(1,?)", (canonical(value).decode(),))
        self._hold("after-summary-record", state=state)
        write_json(self.root / "summary.json", value)
        self._event("terminal-summary", value)
        return value

    def run(self):
        existing = self._existing_summary()
        if existing is not None:
            return existing
        self._a_request()
        self._ensure_visits()
        while True:
            rows = self._visit_rows()
            unresolved = next((row for row in rows if row["state"] != "released"), None)
            if unresolved is not None:
                outcome = self._resume_visit(unresolved)
            else:
                outcome = json_value(rows[-1]["outcome"])
            if self.blocked is not None and unresolved is None:
                return self._summary("unknown", self.blocked)
            if self.blocked is not None and unresolved is not None and unresolved["state"] == "released":
                return self._summary("unknown", self.blocked)
            state = outcome.get("state")
            if state in TERMINAL:
                self._verify_stopped()
                return self._summary(state, outcome.get("reason"))
            if state == "unknown" or outcome.get("next_opportunity") is None:
                return self._summary("unknown", self.blocked or outcome.get("reason") or "unknown")
            if self.blocked is not None:
                return self._summary("unknown", self.blocked)
            next_visit = len(rows) + 1
            if next_visit > LIMITS["starts"]:
                raise RecoveryUnknown("fourth_start_refused")
            if next_visit == 3:
                self._a_acknowledge()
            operation = outcome["next_opportunity"]
            require(operation == self.manifest["operations"]["visit-" + str(next_visit)],
                    "Replacement wake-up opportunity refused")
            self._claim(operation, next_visit)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("connector", "supervise"))
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--hold-after")
    parser.add_argument("--credential-file", type=Path)
    args = parser.parse_args(argv)
    os.umask(0o077)
    require(args.mode == "connector" or args.hold_after is None or 1 <= len(args.hold_after) <= 160,
            "Invalid fault gate")
    live = read_json(args.run_dir / "run.json").get("format") == "reef-integrated-task-run-v1"
    if args.mode == "connector":
        require(args.hold_after is None and args.credential_file is None, "Connector has no supervisor fault gate")
        if live:
            from experiments.task_lifecycle.task_live_recovery import LiveConnectorService
            LiveConnectorService(args.run_dir).serve()
        else:
            ConnectorService(args.run_dir).serve()
        return 0
    if live:
        from experiments.task_lifecycle.task_live_recovery import LiveSupervisor
        supervisor = LiveSupervisor(args.run_dir, args.hold_after, args.credential_file)
    else:
        require(args.credential_file is None, "Local fixtures do not accept provider credentials")
        supervisor = Supervisor(args.run_dir, args.hold_after)
    try:
        result = supervisor.run()
        print(canonical(result).decode())
        return 0 if result["task_state"] in TERMINAL else 2
    except (RecoveryUnknown, ValueError, OSError, sqlite3.Error, queue.Empty) as error:
        reason = str(error)[:160] or type(error).__name__
        try:
            result = supervisor._summary("unknown", reason)
        except Exception:
            result = {"run_id": supervisor.manifest["run_id"], "task_id": supervisor.manifest["task_id"],
                      "task_state": "unknown", "reason": reason}
        print(canonical(result).decode())
        return 2
    finally:
        supervisor.close()


if __name__ == "__main__":
    raise SystemExit(main())
