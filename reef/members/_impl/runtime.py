"""Bounded local-process member storage and first activity.

This profile trusts the embedding account and its private root. It provides
separate member stores, not operating-system account or Habitat isolation.
"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time


ID = re.compile(r"[0-9a-f]{32}")
DATABASE = "private.sqlite"
_CHILDREN = {}
LEGACY_MANAGED_SECONDS = 31 * 86400


def retention_deadline(binding, legacy_managed):
    """Interpret v1 Core and agent bindings without changing the original digest."""
    deadline = binding["retention_until_ns"]
    if (legacy_managed and type(deadline) is int and binding["storage_bytes"] == 1048576
            and deadline == binding["created_at_ns"] + LEGACY_MANAGED_SECONDS * 10**9):
        return None
    return deadline


def _identifier(value):
    if type(value) is not str or ID.fullmatch(value) is None:
        raise ValueError("Invalid member or activation identifier")
    return value


def _canonical(value, *, for_digest=False):
    def validate(item):
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise ValueError("JSON object keys must be strings")
            for child in item.values():
                validate(child)
        elif type(item) is list:
            for child in item:
                validate(child)
        elif item is not None and type(item) not in (str, int, float, bool):
            raise ValueError("Unsupported JSON value")
    validate(value)
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    if len(encoded) > 32768:
        # The seed and the first-activity observation can contain the same
        # supplementary characters. Keep the v1 ASCII digest even when the
        # stored JSON needs UTF-8 to fit the private record budget.
        compact = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        if len(compact.encode("utf-8")) > 32768:
            raise ValueError("Private initialization exceeds the local profile limit")
        if not for_digest:
            return compact
    return encoded


def _digest(value):
    return hashlib.sha256(_canonical(value, for_digest=True).encode("ascii")).hexdigest()


def _directory(path):
    path = Path(path).absolute()
    if path.resolve(strict=True) != path or not stat.S_ISDIR(path.lstat().st_mode):
        raise ValueError("Private path must be a real directory without links")
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError("Private path cannot be a link or junction")
    if os.name == "posix":
        info = path.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Local member directory must be private to the embedding account")
    return path


def _sync_directory(path):
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _rollback_header(path, journal, prior, *, readonly):
    """Admit committed reads of cold journals and writable recovery of hot ones.

    SQLite owns writer exclusion, recovery and removal. Never unlink a sidecar
    to make a read succeed. No WAL or attached database is used by this runtime.
    """
    main_size = path.lstat().st_size
    if not main_size:
        return False
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(journal, flags), "rb") as source:
        info = os.fstat(source.fileno())
        if not os.path.samestat(prior, info) or not os.path.samestat(info, journal.lstat()):
            return False
        size = info.st_size
        if size == 0:
            return True
        header = source.read(28)
        if header == bytes(28):
            return (512 <= size <= 65536 and not size & (size - 1)
                    and source.read(size - 28) == bytes(size - 28))
    if len(header) != 28:
        return False
    count = int.from_bytes(header[8:12], "big")
    pages = int.from_bytes(header[16:20], "big")
    sector = int.from_bytes(header[20:24], "big")
    page = int.from_bytes(header[24:28], "big")
    if not (512 <= sector <= 65536 and not sector & (sector - 1) and size >= sector
            and 512 <= page <= 65536 and not page & (page - 1) and pages > 0):
        return False
    if header[:12] == bytes(12):
        # No synced header. Never open the main file outside SQLite while
        # another connection may hold a writer lock in this process.
        return pages * page == main_size
    if readonly or header[:8] != bytes.fromhex("d9d505f920a163d7"):
        return False
    with path.open("rb") as source:
        main = source.read(100)
    if len(main) != 100 or main[:16] != b"SQLite format 3\x00" or main[18:20] != b"\x01\x01":
        return False
    declared = int.from_bytes(main[16:18], "big")
    if page != (65536 if declared == 1 else declared):
        return False
    if size == sector and count in (0, 0xffffffff):
        return pages * page == main_size
    return count > 0 and size >= sector + (1 if count == 0xffffffff else count) * (page + 8)


def _sidecars(path, readonly):
    journal = path.with_name(path.name + "-journal")
    recovery = None
    for candidate in (path, journal, path.with_name(path.name + "-wal"),
                      path.with_name(path.name + "-shm")):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            if candidate == path:
                raise ValueError("Private member database is missing") from None
            continue
        if candidate not in (path, journal) or candidate == path and readonly and info.st_size == 0:
            raise ValueError("Private member database is unavailable")
        if (candidate.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or candidate.resolve(strict=True) != candidate):
            raise ValueError("Invalid private database object")
        if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
            raise ValueError("Private database permissions differ")
        if candidate == journal:
            recovery = info
    if recovery and not _rollback_header(path, journal, recovery, readonly=readonly):
        raise ValueError("Private rollback evidence is unavailable")
    return recovery is not None


def _connect(path, *, readonly=False):
    path = Path(path).absolute()
    _directory(path.parent)
    for attempt in range(2):
        try:
            recover = _sidecars(path, readonly)
            break
        except FileNotFoundError:
            # A writer may retire the journal after lstat. Repeat the full
            # evidence check once. Never infer a missing database from this.
            if attempt:
                raise ValueError("Private rollback evidence changed") from None
    mode = "ro" if readonly else "rw"
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=0.1 if readonly else 5,
                         isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if recover and db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise ValueError("Recovered private database failed integrity checks")
        return db
    except BaseException:
        db.close()
        raise


def _initialize(*, path, member_id, seed, bound, expected):
    with closing(_connect(path)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE meta (member_id TEXT PRIMARY KEY, version INTEGER NOT NULL, seed TEXT NOT NULL, "
                   "seed_sha256 TEXT NOT NULL, binding TEXT NOT NULL, binding_sha256 TEXT NOT NULL)")
        db.execute("CREATE TABLE activation (activation_id TEXT PRIMARY KEY, expires_ns INTEGER NOT NULL, "
                   "host_boot TEXT NOT NULL, reserved_ns INTEGER NOT NULL, launcher_pid INTEGER NOT NULL, "
                   "launcher_start TEXT NOT NULL, worker_delay REAL NOT NULL, state TEXT NOT NULL, "
                   "pid INTEGER, process_start TEXT, started_ns INTEGER, completion TEXT)")
        db.execute("CREATE TABLE observations (activation_id TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO meta VALUES (?,1,?,?,?,?)",
                   (member_id, seed, expected["seed_sha256"], bound, expected["binding_sha256"]))
        db.execute("COMMIT")


def _metadata(db, member_id):
    if db.execute("PRAGMA user_version").fetchone()[0] != 0:
        raise ValueError("Unknown private runtime version")
    rows = db.execute("SELECT * FROM meta").fetchall()
    if len(rows) != 1 or rows[0]["member_id"] != member_id or rows[0]["version"] != 1:
        raise ValueError("Private member binding differs")
    meta = dict(rows[0])
    seed, binding = json.loads(meta["seed"]), json.loads(meta["binding"])
    if (type(seed) is not dict or type(binding) is not dict or _digest(seed) != meta["seed_sha256"]
            or _digest(binding) != meta["binding_sha256"]):
        raise ValueError("Private initialization digest differs")
    return meta


def _receipt(meta):
    return {key: meta[key] for key in ("member_id", "seed_sha256", "binding_sha256")}


def _process_start(pid):
    if type(pid) is not int or pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        try:
            raw = (Path("/proc") / str(pid) / "stat").read_text(encoding="ascii")
            fields = raw[raw.rfind(") ") + 2:].split()
            return None if fields[0] == "Z" else fields[19]
        except (OSError, IndexError):
            return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, wintypes.LPDWORD]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.LPVOID,
                                           wintypes.LPVOID, wintypes.LPVOID]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
                return None
            times = (wintypes.FILETIME * 4)()
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):
                return None
            return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    return None


def _boot():
    if sys.platform.startswith("linux"):
        return {"kind": "linux", "value": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
    if os.name == "nt":
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetTickCount64.restype = ctypes.c_ulonglong
        uptime = kernel.GetTickCount64() * 1_000_000
        return {"kind": "windows", "boot_ns": time.time_ns() - uptime, "uptime_ns": uptime}
    raise ValueError("Local member runtime requires Windows or Linux")


def _same_boot(record):
    if type(record) is not dict:
        return False
    current = _boot()
    if record.get("kind") == "linux":
        return record == current
    return (record.get("kind") == current["kind"] == "windows"
            and current["uptime_ns"] >= record["uptime_ns"]
            and abs(current["boot_ns"] - record["boot_ns"]) <= 2_000_000_000)


def _reap():
    for key, child in list(_CHILDREN.items()):
        if child.poll() is not None:
            # Another observer can have reaped this same activation.
            _CHILDREN.pop(key, None)


def _authorize(authorize, expires_ns):
    if authorize is not None:
        try:
            allowed = authorize() is True
        except Exception:
            allowed = False
        if not allowed:
            raise PermissionError("Current first-activity authority is unavailable")
    if time.time_ns() >= expires_ns:
        raise PermissionError("First-activity authority expired before dispatch")


class LocalRuntime:
    """Use only an explicitly provisioned, trusted local private directory."""

    def __init__(self, root, *, hook=None, worker_delay_seconds=0, legacy_managed=False):
        self.root = _directory(root)
        if type(worker_delay_seconds) not in (int, float) or not 0 <= worker_delay_seconds <= 5:
            raise ValueError("Local worker delay must be between zero and five seconds")
        if hook is not None and not callable(hook):
            raise ValueError("Runtime checkpoint must be callable")
        self.hook = hook
        self.legacy_managed = legacy_managed is True
        self.worker_delay_seconds = worker_delay_seconds

    def _path(self, member_id):
        _directory(self.root)
        return self.root / _identifier(member_id) / DATABASE

    def prepare(self, member_id, initial_state, binding):
        path = self._path(member_id)
        if type(initial_state) is not dict or type(binding) is not dict:
            raise ValueError("Initial state and binding must be objects")
        seed, bound = _canonical(initial_state), _canonical(binding)
        expected = {"member_id": member_id, "seed_sha256": _digest(initial_state), "binding_sha256": _digest(binding)}
        if binding.get("initial_sha256", expected["seed_sha256"]) != expected["seed_sha256"]:
            raise ValueError("Initial state does not match its registry binding")
        if os.path.lexists(path.parent):
            with closing(_connect(path)) as db:
                if _receipt(_metadata(db, member_id)) != expected:
                    raise ValueError("Existing member initialization differs")
            return expected
        temporary = Path(tempfile.mkdtemp(prefix="." + member_id + "-", suffix=".preparing", dir=self.root))
        temporary_path = temporary / DATABASE
        try:
            descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)
            _initialize(path=temporary_path, member_id=member_id, seed=seed, bound=bound, expected=expected)
            _sync_directory(temporary)
            try:
                if os.path.lexists(path.parent):
                    raise FileExistsError(path.parent)
                temporary.rename(path.parent)
            except OSError:
                if not os.path.lexists(path.parent):
                    raise
                with closing(_connect(path, readonly=True)) as db:
                    if _receipt(_metadata(db, member_id)) != expected:
                        raise ValueError("Concurrent member initialization differs")
            _sync_directory(self.root)
            return expected
        finally:
            if temporary.exists():
                # Only this invocation's known staging database is disposable.
                if temporary_path.exists():
                    temporary_path.unlink()
                journal = temporary_path.with_name(DATABASE + "-journal")
                if journal.exists():
                    journal.unlink()
                temporary.rmdir()

    def inspect_prepared(self, member_id, binding):
        with closing(_connect(self._path(member_id), readonly=True)) as db:
            meta = _metadata(db, member_id)
            if _digest(binding) != meta["binding_sha256"]:
                raise ValueError("Private member binding differs")
        return True

    def recover_prepared(self, member_id, binding):
        """Allow SQLite rollback and verify the binding without starting activity."""
        if type(binding) is not dict or binding.get("member_id") != member_id:
            raise ValueError("Private member binding differs")
        with closing(_connect(self._path(member_id))) as db:
            if _digest(binding) != _metadata(db, member_id)["binding_sha256"]:
                raise ValueError("Private member binding differs")
        return True

    def inspect_private_state(self, member_id, binding):
        """Inspect local private runtime health without mutating or creating files."""
        path = self._path(member_id)
        if type(binding) is not dict or binding.get("member_id") != member_id:
            raise ValueError("Binding must identify the inspected member")
        return self._inspect_database(path, member_id, binding)

    @staticmethod
    def _inspect_database(path, member_id, binding):
        expected_binding = _digest(binding)
        # The isolated first-activity worker imports this module without reef.
        from reef._state_storage import inspect_database

        def read(db, _version):
            meta = _metadata(db, member_id)
            if meta["binding_sha256"] != expected_binding:
                raise ValueError("Private member binding differs")
            db.execute("SELECT COUNT(*) FROM activation").fetchone()
            db.execute("SELECT COUNT(*) FROM observations").fetchone()
            seed = json.loads(meta["seed"])
            post_loss = seed.get("state") == "post_total_state_loss"
            return {"baseline": "post_total_state_loss" if post_loss else "birth_initial",
                    "loss_disclosure": seed.get("loss_disclosure") if post_loss else None}

        return {"baseline": None, "loss_disclosure": None, **inspect_database(path, "private", read)}

    def reinitialize_after_loss(self, member_id, binding, disclosure, *, recovery=None):
        """Reinitialize an active member's lost private store with explicit disclosure.

        Never overwrites a healthy store, never deletes pre-existing corrupt bytes
        (preserving them in a private sibling directory), and never forges a
        birth-initial state or claims private content was reconstructed.
        """
        path = self._path(member_id)
        if type(binding) is not dict or binding.get("member_id") != member_id:
            raise ValueError("Binding must identify the continuing member")
        if (type(disclosure) is not dict
                or not {"event_id", "what_lost", "detected_at_ns", "continued_from"} <= set(disclosure)):
            raise ValueError("Explicit state-loss disclosure metadata is required")
        event_id = _identifier(disclosure["event_id"])
        from reef._state_storage import replace_after_loss

        continuation_seed = {
            "state": "post_total_state_loss",
            "is_fresh_birth": False,
            "is_historical_recovery": False,
            "reconstructed_private_state": False,
            "continued_from": disclosure["continued_from"],
            "loss_disclosure": {
                "event_id": event_id,
                "what_lost": disclosure["what_lost"],
                "detected_at_ns": disclosure["detected_at_ns"],
                "continued_from": disclosure["continued_from"],
            },
        }
        seed_text, bound_text = _canonical(continuation_seed), _canonical(binding)
        expected = {
            "member_id": member_id,
            "seed_sha256": _digest(continuation_seed),
            "binding_sha256": _digest(binding),
        }
        result = replace_after_loss(
            path, event_id, recovery, lambda candidate: self._inspect_database(candidate, member_id, binding),
            lambda stage: _initialize(path=stage, member_id=member_id, seed=seed_text,
                                      bound=bound_text, expected=expected),
        )
        if result["reinitialized"]:
            return {**result, "baseline": "post_total_state_loss", "receipt": expected}
        return {**result, "baseline": self.inspect_private_state(member_id, binding)["baseline"]}

    def start(self, member_id, activation_id, *, expires_ns, authorize=None):
        """Reserve once and recheck the trusted caller's authority before dispatch.

        The embedding registry supplies authorize. Omitting it is intended only
        for a trusted local profile and does not establish external authority.
        Replay only observes the original worker, including a denied dispatch.
        """
        path = self._path(member_id)
        _identifier(activation_id)
        if type(expires_ns) is not int or not 0 < expires_ns < 2 ** 63:
            raise ValueError("Invalid activation deadline")
        if authorize is not None and not callable(authorize):
            raise ValueError("Current-authority callback must be callable")
        with closing(_connect(path)) as db:
            db.execute("BEGIN IMMEDIATE")
            meta = _metadata(db, member_id)
            rows = db.execute("SELECT * FROM activation").fetchall()
            if rows:
                if (len(rows) != 1 or rows[0]["activation_id"] != activation_id
                        or rows[0]["expires_ns"] != expires_ns):
                    raise ValueError("First activity already has a different reservation")
                db.execute("COMMIT")
                return self.observe(member_id, activation_id)
            _authorize(authorize, expires_ns)
            binding = json.loads(meta["binding"])
            deadline = retention_deadline(binding, self.legacy_managed) if "retention_until_ns" in binding else None
            if deadline is not None and expires_ns > deadline:
                raise ValueError("Activation exceeds the member retention arrangement")
            launcher_start = _process_start(os.getpid())
            if launcher_start is None:
                raise ValueError("Launcher process identity is unavailable")
            db.execute("INSERT INTO activation (activation_id,expires_ns,host_boot,reserved_ns,launcher_pid,"
                       "launcher_start,worker_delay,state) VALUES (?,?,?,?,?,?,?,'reserved')",
                       (activation_id, expires_ns, _canonical(_boot()), time.time_ns(), os.getpid(),
                        launcher_start, self.worker_delay_seconds))
            db.execute("COMMIT")
        if self.hook:
            self.hook("reserved")
        worker = Path(__file__).with_name("worker.py").resolve(strict=True)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        _authorize(authorize, expires_ns)
        child = subprocess.Popen([sys.executable, "-I", "-B", str(worker), str(self.root), member_id, activation_id],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 close_fds=True, creationflags=flags, start_new_session=os.name == "posix")
        _CHILDREN[(str(self.root), member_id, activation_id)] = child
        if self.hook:
            self.hook("dispatched")
        return self.observe(member_id, activation_id)

    def observe(self, member_id, activation_id):
        """Read original durable facts; missing evidence never starts a replacement."""
        _identifier(member_id)
        _identifier(activation_id)
        result = {"member_id": member_id, "activation_id": activation_id, "state": "unknown"}
        _reap()
        try:
            with closing(_connect(self._path(member_id), readonly=True)) as db:
                db.execute("BEGIN")
                meta = _metadata(db, member_id)
                rows = db.execute("SELECT * FROM activation").fetchall()
                if not rows:
                    return {**result, "state": "not_started"}
                if len(rows) != 1 or rows[0]["activation_id"] != activation_id:
                    return {**result, "reason": "activation_binding_differs"}
                row = dict(rows[0])
                if (row["state"] not in ("reserved", "running", "completed")
                        or any(type(row[key]) is not int or not 0 < row[key] < 2 ** 63
                               for key in ("reserved_ns", "expires_ns", "launcher_pid"))
                        or row["reserved_ns"] >= row["expires_ns"]
                        or type(row["launcher_start"]) is not str
                        or re.fullmatch(r"[0-9]{1,32}", row["launcher_start"]) is None
                        or type(row["worker_delay"]) not in (int, float) or not 0 <= row["worker_delay"] <= 5):
                    return {**result, "reason": "activation_record_invalid"}
                if not _same_boot(json.loads(row["host_boot"])):
                    return {**result, "reason": "outer_boot_unconfirmed"}
                if row["state"] == "reserved":
                    if any(row[key] is not None for key in ("pid", "process_start", "started_ns", "completion")):
                        return {**result, "reason": "activation_record_invalid"}
                else:
                    if (type(row["pid"]) is not int or row["pid"] <= 0
                            or type(row["process_start"]) is not str
                            or re.fullmatch(r"[0-9]{1,32}", row["process_start"]) is None
                            or type(row["started_ns"]) is not int
                            or not row["reserved_ns"] <= row["started_ns"] < row["expires_ns"]):
                        return {**result, "reason": "activation_record_invalid"}
                    result["process"] = {"pid": row["pid"], "start": row["process_start"]}
                if row["state"] == "completed":
                    receipt = json.loads(row["completion"])
                    observations = db.execute("SELECT * FROM observations").fetchall()
                    if type(receipt) is not dict or len(observations) != 1:
                        return {**result, "reason": "completion_binding_differs"}
                    observation = json.loads(observations[0]["value"])
                    if (type(observation) is not dict or observations[0]["activation_id"] != activation_id
                            or observation != {"kind": "first_activity", "member_id": member_id,
                                               "activation_id": activation_id, "initial_state": json.loads(meta["seed"]),
                                               "observed_ns": observation.get("observed_ns")}
                            or receipt != {**_receipt(meta), "activation_id": activation_id,
                                           "process": result.get("process"), "started_ns": row["started_ns"],
                                           "completed_ns": receipt.get("completed_ns"),
                                           "observation_sha256": _digest(observation)}
                            or type(receipt["completed_ns"]) is not int
                            or type(observation["observed_ns"]) is not int
                            or not row["started_ns"] <= observation["observed_ns"] <= receipt["completed_ns"]):
                        return {**result, "reason": "completion_binding_differs"}
                    return {**result, "state": "completed", "receipt": receipt}
                if row["state"] == "running":
                    if (time.time_ns() < row["expires_ns"] and row["process_start"] is not None
                            and _process_start(row["pid"]) == row["process_start"]):
                        return {**result, "state": "running"}
                    return {**result, "reason": "original_worker_unavailable"}
                if row["state"] == "reserved":
                    child = _CHILDREN.get((str(self.root), member_id, activation_id))
                    if child is not None and child.poll() is None and time.time_ns() < row["expires_ns"]:
                        return {**result, "state": "pending"}
                    return {**result, "reason": "dispatch_outcome_unconfirmed"}
                return {**result, "reason": "activation_state_unconfirmed"}
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError):
            return {**result, "reason": "private_evidence_unavailable"}


def run_worker(root, member_id, activation_id):
    """Record one initial private observation using the original durable admission."""
    runtime = LocalRuntime(root)
    path = runtime._path(member_id)
    _identifier(activation_id)
    with closing(_connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        meta = _metadata(db, member_id)
        rows = db.execute("SELECT * FROM activation").fetchall()
        if len(rows) != 1:
            raise ValueError("Original activation is missing")
        row = dict(rows[0])
        if (row["activation_id"] != activation_id or row["state"] != "reserved"
                or not _same_boot(json.loads(row["host_boot"])) or time.time_ns() >= row["expires_ns"]):
            raise ValueError("Original activation is not eligible")
        pid, started = os.getpid(), _process_start(os.getpid())
        if started is None:
            raise ValueError("Worker process identity is unavailable")
        began = time.time_ns()
        db.execute("UPDATE activation SET state='running',pid=?,process_start=?,started_ns=? WHERE activation_id=?",
                   (pid, started, began, activation_id))
        db.execute("COMMIT")
    # The finite delay is a local profile/test control, never caller-supplied code.
    time.sleep(row["worker_delay"])
    with closing(_connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        current = dict(db.execute("SELECT * FROM activation WHERE activation_id=?", (activation_id,)).fetchone())
        current_meta = _metadata(db, member_id)
        if (current["state"] != "running" or current["pid"] != pid or current["process_start"] != started
                or current_meta != meta or not _same_boot(json.loads(current["host_boot"]))
                or time.time_ns() >= current["expires_ns"]):
            raise ValueError("Original worker authority or private binding changed")
        observation = {"kind": "first_activity", "member_id": member_id, "activation_id": activation_id,
                       "initial_state": json.loads(meta["seed"]), "observed_ns": time.time_ns()}
        receipt = {**_receipt(meta), "activation_id": activation_id, "process": {"pid": pid, "start": started},
                   "started_ns": began, "completed_ns": time.time_ns(), "observation_sha256": _digest(observation)}
        db.execute("INSERT INTO observations VALUES (?,?)", (activation_id, _canonical(observation)))
        db.execute("UPDATE activation SET state='completed',completion=? WHERE activation_id=?",
                   (_canonical(receipt), activation_id))
        db.execute("COMMIT")
