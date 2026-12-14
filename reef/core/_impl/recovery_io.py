"""Private, canonical, bounded recovery files shared across recovery stores."""

import json
import os
import stat
from uuid import uuid4

from reef._foundation import safe_directory


MAX_BYTES = 64 * 1024**2  # Legacy fixed payload, never a cumulative archive limit.


def staging_margin(profile, volume, host_floor):
    """Protect both the working margin and a colocated conversation store."""
    margin = 8 * 1024**2
    chat = profile / "conversations"
    if chat.is_dir() and volume.stat().st_dev in (profile.stat().st_dev, chat.stat().st_dev):
        margin += host_floor
    return margin


def _private(path, *, directory=False):
    value = path.lstat()
    if (not (stat.S_ISDIR(value.st_mode) if directory else stat.S_ISREG(value.st_mode))
            or not directory and value.st_nlink != 1
            or os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077)):
        raise PermissionError("Recovery material must be private and unredirected")
    if path.resolve() != path:
        raise PermissionError("Redirected recovery material")


def _read(path, limit=MAX_BYTES):
    safe_directory(path.parent)
    _private(path)
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise ValueError("Recovery material exceeds its finite budget")
    return value


def _json(value):
    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate recovery field")
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid number")))


def _sync(folder):
    if os.name == "posix":
        descriptor = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _write(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _replace(path, value):
    temporary = path.parent / (".publish-" + uuid4().hex)
    try:
        _write(temporary, value)
        os.replace(temporary, path)
        _sync(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def _append(path, line):
    """Append to a checked private segment while the caller owns its writer claim."""
    _private(path)
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "ab") as stream:
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())
