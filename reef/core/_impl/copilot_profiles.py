"""Exclusive per-account SDK homes. A login stays isolated until identity verification."""

from contextlib import suppress
import os
import re
import shutil
import stat
from uuid import uuid4

from reef._foundation import safe_directory, trusted_ancestors
from reef.brains import AuthRequired
from .api_keys import _sync_directory


_SESSION = re.compile(r"session-[0-9a-f]{32}\Z")


def _private(folder):
    trusted_ancestors(safe_directory(folder))
    info = folder.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError("Private Copilot storage required")


def _current(root):
    try:
        fd = os.open(root / "active", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise PermissionError("Invalid SDK home pointer")
        name = os.read(fd, 41).decode("ascii")
        if not _SESSION.fullmatch(name):
            raise ValueError("Invalid SDK home")
        home = root / name
        _private(home)
        return home
    finally:
        os.close(fd)


class CopilotProfile:
    """Hold the account lock from reading its active home through SDK shutdown."""

    def __init__(self, root, *, login):
        import fcntl
        self.root = root
        self.staged = None
        root.mkdir(mode=0o700, exist_ok=True)
        _private(root)
        self.fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            current = _current(root)
            if current is not None:
                self._cleanup(current)
            if login:
                home = root / ("session-" + uuid4().hex)
                home.mkdir(mode=0o700)
                self.staged = home
                (home / "copilot-sdk").mkdir(mode=0o700)
            elif current is not None:
                home = current
            else:
                raise AuthRequired("copilot_login_required")
            _private(home / "copilot-sdk")
            self.home = home
        except BaseException:
            self.close()
            raise

    def _cleanup(self, current):
        # Only remove superseded homes after the active pointer is durable.
        _sync_directory(self.root)
        for item in self.root.iterdir():
            if item != current and _SESSION.fullmatch(item.name):
                _private(item)
                shutil.rmtree(item)

    def publish(self):
        if self.staged is None:
            raise ValueError("No pending login")
        _private(self.home / "copilot-sdk")
        _sync_directory(self.home / "copilot-sdk")
        _sync_directory(self.home)
        tmp = self.root / (self.home.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(self.home.name.encode("ascii"))
                output.flush()
                os.fsync(output.fileno())
            os.replace(tmp, self.root / "active")
            self.staged = None
            self._cleanup(self.home)
        finally:
            tmp.unlink(missing_ok=True)

    def close(self):
        if self.fd is not None:
            if self.staged is not None:
                with suppress(OSError):
                    shutil.rmtree(self.staged)
            os.close(self.fd)
            self.fd = None
