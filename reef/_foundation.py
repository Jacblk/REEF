"""Internal storage primitives shared by the member and brain modules.

These preserve the existing member registry encoding and directory checks.
Experiment-specific canonical encodings remain owned by their experiments.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time


class StatusReadDeadline(TimeoutError):
    """A status read must leave time for the caller's reply."""


_status_read_deadline = ContextVar("reef_status_read_deadline", default=None)


@contextmanager
def status_reads(deadline):
    """Share one monotonic deadline across nested status-store opens."""
    outer = _status_read_deadline.get()
    token = _status_read_deadline.set(deadline if outer is None else min(deadline, outer))
    try:
        yield
    finally:
        _status_read_deadline.reset(token)


control_waits = status_reads


def status_deadline(seconds):
    """Clamp a nested observer to the remaining control wait, if any."""
    outer = _status_read_deadline.get()
    own = time.monotonic() + seconds
    return own if outer is None else min(own, outer)


@contextmanager
def status_lock(lock):
    """Include in-process admission in the current control wait."""
    deadline = _status_read_deadline.get()
    if deadline is None:
        with lock:
            yield
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not lock.acquire(timeout=remaining):
        raise StatusReadDeadline
    try:
        yield
    finally:
        lock.release()


def sqlite_busy_timeout(default):
    """Use a zero busy timeout while a control wait owns the remaining time.

    SQLite counts requested sleeps, so a positive busy timeout can outlast the
    caller. Control reads and writes retry from the shared deadline instead.
    """
    deadline = _status_read_deadline.get()
    if deadline is None:
        return default
    if time.monotonic() >= deadline:
        raise StatusReadDeadline
    return 0


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def release_file_cache(descriptor):
    """Let Linux reclaim clean pages after one-off image reads and writes."""
    try:
        os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
    except (AttributeError, OSError):
        # Filesystems may decline this hint. Integrity and admission checks
        # always run independently of whether the kernel reclaimed any pages.
        pass


def safe_directory(path):
    path = Path(path).absolute()
    if path.resolve() != path or not path.is_dir():
        raise ValueError("Member directory must be an existing canonical directory")
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("Redirected member directories are not supported")
    return path


def trusted_ancestors(directory):
    """Reject a storage location another account could redirect on Linux."""
    for parent in (directory, *directory.parents):
        info = parent.stat()
        root_sticky = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if info.st_uid not in {0, os.geteuid()} or info.st_mode & 0o022 and not root_sticky:
            raise PermissionError("Storage ancestors must prevent replacement by other accounts")


@contextmanager
def unix_socket_address(path):
    """Address the same private Linux socket even under a long home directory."""
    if len(os.fsencode(path)) < 108:
        yield str(path)
        return
    # Pin the canonical directory for the syscall without changing cwd or
    # moving the socket outside its original private directory.
    parent = safe_directory(path.parent)
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield f"/proc/self/fd/{descriptor}/{path.name}"
    finally:
        os.close(descriptor)


def check_sqlite_sidecars(database, *, exact_mode=None):
    """Check the files currently named by SQLite, including dangling links."""
    for suffix in ("-journal", "-wal", "-shm"):
        path = database.with_name(database.name + suffix)
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 0:
                # A concurrent commit unlinked this inode. Check the name once
                # more, applying the same privacy rules to any replacement.
                info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.is_symlink():
            raise PermissionError("Invalid SQLite sidecar")
        if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077
                or exact_mode is not None and stat.S_IMODE(info.st_mode) != exact_mode):
            raise PermissionError("SQLite sidecar must be owner-private")


def allocated_storage(root):
    """Report filesystem blocks for regular files, including retained history.

    This is a point-in-time observation. Shared copy-on-write extents can be
    counted in several files. Never follow links or substitute zero on error.
    """
    try:
        pending = [safe_directory(root)]
        total = 0
        while pending:
            with os.scandir(safe_directory(pending.pop())) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(entry.path)
                    elif stat.S_ISREG(info.st_mode):
                        total += info.st_blocks * 512
                    elif stat.S_ISLNK(info.st_mode):
                        return None
        return total
    except (OSError, ValueError, AttributeError):
        return None


def recovery_rows(section, rows, emit):
    """Either return the projected rows or send them synchronously under the barrier."""
    if emit is None:
        return list(rows)
    count = 0
    for row in rows:
        emit(section, row)
        count += 1
    return count


def recovery_query(database, emit, json_copy):
    """Stream identically bounded metadata rows from an already reserved journal."""
    def rows(section, query, project=dict):
        projected = (json_copy(project(row), 1024**2) for row in database.execute(query))
        return recovery_rows(section, projected, emit)
    return rows


class RecoveryBusy(sqlite3.OperationalError):
    """A source barrier was busy before it yielded a projection."""


@contextmanager
def recovery_read(path):
    """Freeze one existing private database without modifying its contents.

    Capture composes these non-waiting barriers. A busy writer aborts the whole
    capture instead of waiting for a model turn or risking a lock-order cycle.
    The caller must keep every barrier until all covered projections are read.
    """
    path = Path(path).absolute()
    folder = safe_directory(path.parent)
    for item in (folder, path, *(path.with_name(path.name + suffix)
                                for suffix in ("-journal", "-wal", "-shm"))):
        try:
            value = item.lstat()
        except FileNotFoundError:
            if item in (folder, path):
                raise
            continue
        if (item != folder and (not stat.S_ISREG(value.st_mode) or value.st_nlink != 1)
                or os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077)):
            raise PermissionError("Recovery sources must be private canonical files")
    if path.resolve() != path:
        raise PermissionError("Redirected recovery source")
    # A read-only pin must succeed first. Opening a writable connection alone
    # can recover a hot rollback journal and modify the source. Its SHARED
    # lock also prevents recovery through the subsequent reservation connection.
    pin = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0,
                          isolation_level=None)
    database = None
    acquired = False
    try:
        pin.execute("PRAGMA trusted_schema=OFF")
        pin.execute("BEGIN")
        pin.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchall()
        if pin.execute("PRAGMA journal_mode").fetchone()[0] not in {"delete", "truncate", "persist"}:
            raise ValueError("Recovery capture requires rollback-journal storage")
        database = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True,
                                   timeout=0, isolation_level=None)
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA trusted_schema=OFF")
        database.execute("BEGIN IMMEDIATE")
        database.execute("PRAGMA query_only=ON")
        acquired = True
        yield database
    except sqlite3.OperationalError as error:
        if not acquired and getattr(error, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise RecoveryBusy("Recovery source is busy") from error
        raise
    finally:
        if database is not None:
            database.rollback()
            database.close()
        pin.rollback()
        pin.close()
