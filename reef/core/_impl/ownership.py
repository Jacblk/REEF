"""Process-backed execution ownership for one private Core profile."""

from contextlib import contextmanager
from functools import wraps
import os
import stat
import threading

from reef._foundation import safe_directory
from reef.capabilities import Session


READ_ACTIONS = frozenset({"read", "list", "lookup", "events", "capacity", "catalog",
                          "source_snapshot", "discover", "connect"})


def _private_file(value):
    if not stat.S_ISREG(value.st_mode) or value.st_nlink != 1:
        raise PermissionError("Invalid Core execution lock")
    if os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077):
        raise PermissionError("Core execution lock must be private")


def _windows_lock(descriptor, *, exclusive=False, unlock=False):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    class Overlapped(ctypes.Structure):
        _fields_ = [("internal", ctypes.c_size_t), ("internal_high", ctypes.c_size_t),
                    ("offset", wintypes.DWORD), ("offset_high", wintypes.DWORD),
                    ("event", wintypes.HANDLE)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    method = kernel.UnlockFileEx if unlock else kernel.LockFileEx
    method.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                       wintypes.DWORD, ctypes.POINTER(Overlapped)] if unlock else [
                           wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                           wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
    method.restype = wintypes.BOOL
    offset = Overlapped()
    handle = msvcrt.get_osfhandle(descriptor)
    arguments = (handle, 0, 1, 0, ctypes.byref(offset)) if unlock else (
        handle, 1 | (2 if exclusive else 0), 0, 1, 0, ctypes.byref(offset))
    if not method(*arguments):
        raise ctypes.WinError(ctypes.get_last_error())


def _release(descriptor):
    try:
        if os.name == "nt":
            _windows_lock(descriptor, unlock=True)
    finally:
        os.close(descriptor)


def _acquire(root, *, exclusive, name="execution.lock"):
    root = safe_directory(root)
    if os.name == "posix" and (root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077):
        raise PermissionError("Core execution directory must be private")
    path = root / name
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        _private_file(path.lstat())
        descriptor = os.open(path, flags)
    try:
        opened, present = os.fstat(descriptor), path.lstat()
        _private_file(opened)
        _private_file(present)
        if (opened.st_dev, opened.st_ino) != (present.st_dev, present.st_ino):
            raise PermissionError("Core execution lock changed")
        os.set_inheritable(descriptor, False)
        try:
            if os.name == "nt":
                _windows_lock(descriptor, exclusive=exclusive)
            else:
                import fcntl
                fcntl.flock(descriptor, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except OSError:
            raise PermissionError("Core execution is owned by another operator") from None
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


@contextmanager
def exclusive_file_lock(path):
    descriptor = _acquire(path.parent, exclusive=True, name=path.name)
    try:
        yield
    finally:
        _release(descriptor)


class ExecutionOwnership:
    """Share one process lock among the owning facade's concurrent operations."""

    def __init__(self, root):
        self.root = root
        self._mutex = threading.RLock()
        self._pid = os.getpid()
        self._descriptor = None
        self._users = 0
        self._owner = False

    @property
    def owned(self):
        with self._mutex:
            return self._pid == os.getpid() and self._owner

    @contextmanager
    def hold(self, *, owner=False):
        with self._mutex:
            if self._pid != os.getpid() or owner and self._users:
                raise PermissionError("Core execution owner is already active or inherited")
            if self._descriptor is None:
                # Existing foreground facades may cooperate through their own
                # transactional contracts. An explicit service owner excludes
                # all such mutation claims for its entire execution lifetime.
                self._descriptor = _acquire(self.root, exclusive=owner)
            self._users += 1
            if owner:
                self._owner = True
        try:
            yield
        finally:
            with self._mutex:
                if owner:
                    self._owner = False
                self._users -= 1
                if not self._users:
                    _release(self._descriptor)
                    self._descriptor = None


def owned_mutation(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._execution.hold():
            return method(self, *args, **kwargs)
    return guarded


def owned_command(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        action = args[1] if len(args) > 1 else kwargs.get("action")
        if type(action) is str and action in READ_ACTIONS:
            return method(self, *args, **kwargs)
        with self._execution.hold():
            return method(self, *args, **kwargs)
    return guarded


class OwnedSession(Session):
    """Keep the facade's execution claim across a delegated mutation as well."""

    def __init__(self, *args, ownership, **kwargs):
        self._ownership = ownership
        super().__init__(*args, **kwargs)

    def execute(self, capability, command):
        # Only this status query is a verified lookup. Other capabilities
        # own their own status semantics and still take the execution claim.
        action = command.get("action") if type(command) is dict else None
        if type(action) is str and (action in READ_ACTIONS or capability == "workspace" and action == "status"):
            return super().execute(capability, command)
        with self._ownership.hold():
            return super().execute(capability, command)
