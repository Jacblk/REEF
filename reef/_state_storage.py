"""Conservative SQLite inspection for member runtime and memory continuation."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile

from reef._foundation import safe_directory, sqlite_busy_timeout


LOSS = frozenset({"missing", "empty", "corrupt"})


def private_directory(path):
    info = path.lstat()
    safe_directory(path)
    if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise PermissionError("State directory must be owner-private")


def private_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
        raise ValueError("Invalid private database object")
    if os.name == "posix" and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
        raise PermissionError("Private database permissions differ")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _cold_journal(path, database_size):
    """Recognize SQLite's unsynced DELETE journal for an unchanged database.

    A writer can hold this journal until commit, or die before syncing it.
    SQLite has not published a rollback header. The committed snapshot can
    be read and the next writer still has to acquire SQLite's writer lock.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                not os.path.samestat(info, path.lstat())):
            return False
        if info.st_size == 0:
            return True
        header = stream.read(28)
        if header == bytes(28):
            size = info.st_size
            return (512 <= size <= 65536 and not size & (size - 1)
                    and stream.read(size - 28) == bytes(size - 28))
    if len(header) != 28 or header[:12] != bytes(12):
        return False
    pages = int.from_bytes(header[16:20], "big")
    sector = int.from_bytes(header[20:24], "big")
    page = int.from_bytes(header[24:28], "big")
    return (512 <= sector <= 65536 and sector & (sector - 1) == 0 and info.st_size >= sector
            and 512 <= page <= 65536 and page & (page - 1) == 0
            and pages > 0 and pages * page == database_size)


def database_files(path, *, allow_snapshot=False):
    # Only ENOENT establishes absence. exists()/lexists() can also hide I/O errors.
    try:
        path.parent.lstat()
    except FileNotFoundError:
        safe_directory(path.parent.parent)
        return None, False
    private_directory(path.parent)
    identity = private_file(path)
    try:
        sidecars = [private_file(path.with_name(path.name + suffix))
                    for suffix in ("-journal", "-wal", "-shm")]
        journal, wal, shm = sidecars
        if (allow_snapshot and identity and identity[2] and journal and not wal and not shm
                and _cold_journal(path.with_name(path.name + "-journal"), identity[2])):
            return identity, False
        return identity, any(sidecars)
    except FileNotFoundError:
        # A writer can retire its journal after lstat but before resolve or
        # open. Treat this observation as unstable, forcing a full recheck
        # before use. It is never evidence of a missing main database.
        return identity, True


def failure_state(error):
    code = getattr(error, "sqlite_errorcode", 0) & 255
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return "busy"
    if isinstance(error, PermissionError) or code in (sqlite3.SQLITE_PERM, sqlite3.SQLITE_AUTH,
                                                       sqlite3.SQLITE_READONLY):
        return "permission_denied"
    if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
        return "corrupt"
    if code in (sqlite3.SQLITE_ERROR, sqlite3.SQLITE_FORMAT, sqlite3.SQLITE_SCHEMA):
        return "incompatible"
    return "unavailable"


def inspect_database(path, prefix, read):
    """Probe one read-only snapshot. Only SQLite can confirm physical corruption."""
    def failure(state):
        suffix = "unreadable" if state == "corrupt" else state
        return {"state": state, "healthy": False, "reason": prefix + "_store_" + suffix}

    try:
        original, sidecars = database_files(path, allow_snapshot=True)
        # Even a read-only SQLite connection can remove a journal next to
        # an empty main file or change WAL shared memory. Leave the set alone.
        if sidecars:
            return failure("unavailable")
        if original is None:
            return failure("missing")
        try:
            # A writable connection may replay a hot journal on the first read.
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=sqlite_busy_timeout(0.1),
                                         isolation_level=None)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if original[2] == 0:
                    result = failure("empty")
                else:
                    result = {"state": "ok", "healthy": True, "reason": None, **read(db, version)}
        except sqlite3.Error as error:
            result = failure(failure_state(error))
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            result = failure("incompatible")
        if result["state"] in LOSS:
            if database_files(path) != (original, False):
                return failure("unavailable")
            result["original"] = original
        return result
    except OSError as error:
        return failure(failure_state(error))


def sync_directory(path):
    if os.name == "posix":
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def publish(source, destination):
    """Move a private file without replacing a name that appeared after inspection."""
    if os.name == "nt":
        source.rename(destination)  # Windows refuses an existing target.
        return
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        # Both paths are absolute. RENAME_NOREPLACE is atomic across processes.
        result = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(os.fsencode(source), os.fsencode(destination), 4)  # RENAME_EXCL
    else:
        raise OSError("Atomic no-replace publication unavailable")
    if result:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), destination)


def _ensure_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    private_directory(path)
    sync_directory(path.parent)


def _installed(path, token):
    identity, sidecars = database_files(path)
    if identity is None or sidecars:
        raise OSError("Cannot confirm the continuation baseline")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='loss_baseline'").fetchone():
            return False
        return db.execute("SELECT token FROM loss_baseline").fetchall() == [(token,)]


def replace_after_loss(path, event_id, expected, inspect, initialize):
    """Resume only the original replacement, under the caller's custody lock."""
    status = inspect(path)
    if expected is None:
        if status["state"] not in LOSS:
            return {"reinitialized": False, "quarantined": False}
        raise ValueError("Recovery requires a durable state-loss intent")
    original, token = expected["original"], expected["token"]
    if status["healthy"]:
        # A healthy database might be the original one after a transient
        # failure. Its mere existence never proves this operation replaced it.
        installed = _installed(path, token)
        if installed:
            sync_directory(path.parent)
        return {"reinitialized": installed, "quarantined": installed and original is not None}
    if status["state"] not in LOSS:
        raise OSError(status["reason"])

    root = path.parent
    _ensure_directory(root)
    with tempfile.TemporaryDirectory(prefix=".continuing-", dir=root) as folder:
        stage = Path(folder) / path.name
        os.close(os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        initialize(stage)
        with closing(sqlite3.connect(stage, timeout=sqlite_busy_timeout(5))) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=EXTRA")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE loss_baseline (token TEXT PRIMARY KEY)")
            db.execute("INSERT INTO loss_baseline VALUES (?)", (token,))
            db.commit()
        if not inspect(stage)["healthy"] or not _installed(stage, token):
            raise OSError("Invalid staged continuation baseline")
        sync_directory(folder)

        status = inspect(path)
        if status["healthy"]:
            return {"reinitialized": _installed(path, token), "quarantined": False}
        if status["state"] not in LOSS:
            raise OSError(status["reason"])
        if original is not None:
            parent = root / "preserved_corrupt"
            target = parent / event_id
            _ensure_directory(parent)
            _ensure_directory(target)
            saved = target / path.name
            if status["state"] == "missing":
                # A crash after preservation can leave only the original copy.
                if private_file(saved) != original:
                    raise OSError("Original database is unaccounted for")
            else:
                if (status["state"] != expected["state"] or private_file(saved) is not None
                        or database_files(path) != (original, False)):
                    raise OSError("Private database changed before preservation")
                publish(path, saved)
                if private_file(saved) != original:
                    raise OSError("Unexpected preserved database")
            sync_directory(target)
            sync_directory(root)
        if database_files(path) != (None, False):
            raise FileExistsError(path)
        publish(stage, path)
        sync_directory(root)
        if not inspect(path)["healthy"] or not _installed(path, token):
            raise OSError("Continuation baseline could not be verified")
    return {"reinitialized": True, "quarantined": original is not None}
