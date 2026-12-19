"""Live peak accounting for disk replacement, shared across profiles on a host."""

from contextlib import contextmanager
import errno
import os
import re
import shutil
import sqlite3
import stat
from uuid import uuid4

from reef._foundation import allocated_storage, safe_directory
from . import network


STORAGE_BLOCK_RATIO = 0.95


class SpaceUnavailable(OSError):
    def __init__(self, reason="habitat_disk_space_unavailable", **details):
        super().__init__(reason)
        self.reason, self.details = reason, details


def storage_pressure(directory, *, threshold=STORAGE_BLOCK_RATIO, include_own=True):
    """Measure REEF's own allocated blocks and host filesystem pressure at directory."""
    own_bytes = allocated_storage(directory) if include_own else None
    try:
        usage = shutil.disk_usage(safe_directory(directory))
        total, free = usage.total, usage.free
        if type(total) is not int or type(free) is not int or total <= 0 or free < 0:
            raise ValueError("Invalid filesystem usage")
        used_ratio = (total - free) / total
        exceeded = used_ratio >= threshold
    except (OSError, ValueError, TypeError):
        return {
            "own_allocated_bytes": own_bytes,
            "filesystem_total_bytes": None,
            "filesystem_free_bytes": None,
            "filesystem_used_ratio": None,
            "storage_threshold_ratio": threshold,
            "storage_threshold_exceeded": None,
        }
    return {
        "own_allocated_bytes": own_bytes,
        "filesystem_total_bytes": total,
        "filesystem_free_bytes": free,
        "filesystem_used_ratio": round(used_ratio, 6),
        "storage_threshold_ratio": threshold,
        "storage_threshold_exceeded": exceeded,
    }


def check_resume_space(directory, floor, *, threshold=STORAGE_BLOCK_RATIO):
    """Verify host storage headroom before resuming an io-error paused guest via QMP cont."""
    pressure = storage_pressure(directory, threshold=threshold)
    if pressure["storage_threshold_exceeded"] is None:
        raise SpaceUnavailable("habitat_disk_space_unavailable")
    if pressure["storage_threshold_exceeded"] is True:
        raise SpaceUnavailable("habitat_storage_threshold_exceeded", **pressure)
    try:
        margin, pending = floor(directory) if floor is not None else (256 * 1024**2, 0)
        if any(type(n) is not int or n < 0 for n in (margin, pending)):
            raise SpaceUnavailable("habitat_disk_space_unavailable")
    except SpaceUnavailable:
        raise
    except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
        raise SpaceUnavailable("habitat_disk_space_unavailable") from exc
    protected = margin + pending
    short = protected - pressure["filesystem_free_bytes"]
    if short > 0:
        raise SpaceUnavailable(
            "habitat_disk_space_insufficient",
            shortfall_bytes=short,
            reserve_bytes=protected,
        )
    return pressure


@contextmanager
def staging():
    """Only classify space loss while writing a still-private temporary disk."""
    try:
        yield
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
            raise SpaceUnavailable("habitat_disk_space_insufficient") from exc
        raise


@contextmanager
def _gate(root):
    import fcntl

    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise SpaceUnavailable()
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _others(root, device, own):
    """Only a process holding its receipt open and locked can still copy."""
    import fcntl

    pending, margin, controls = 0, 0, {}
    prefix = f".reef-copy-{device}-"
    for name in os.listdir(root):
        if not name.startswith(prefix) or name == own:
            continue
        match = re.fullmatch(r"([0-9]+)-([0-9]+)-([0-9]+)-([0-9]+\.[0-9]+)-[0-9a-f]{32}", name[len(prefix):])
        if not match:
            raise SpaceUnavailable()
        path = root / name
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size
                    or info.st_uid != os.geteuid() or info.st_mode & 0o077):
                raise SpaceUnavailable()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pending += int(match[1])
                margin = max(margin, int(match[2]))
                controls[match[4]] = max(controls.get(match[4], 0), int(match[3]))
            else:
                # Process death releases the lock. Orphan disk data, if any,
                # is already charged by the filesystem's free-space reading.
                if not os.path.samestat(info, path.lstat()):
                    raise SpaceUnavailable()
                path.unlink()
        finally:
            os.close(fd)
    return pending, margin, controls


@contextmanager
def reserve(directory, size, profile_root, floor):
    """Check and claim the fallback copy size. Never assume reflink will work."""
    import fcntl

    descriptor = name = None
    nonce = uuid4().hex

    def admit(*, remaining=None):
        nonlocal descriptor, name, size
        if remaining is not None:
            if type(remaining) is not int or not 0 <= remaining <= size:
                raise SpaceUnavailable()
            # Once a birth disk is published, the filesystem already charges
            # those blocks. Only outstanding copies need an additional claim.
            size = remaining
        try:
            margin, pending = floor(directory) if floor is not None else (256 * 1024**2, 0)
            if (any(type(n) is not int or n < 0 for n in (margin, pending))
                    or directory.stat().st_dev != device):
                raise SpaceUnavailable()
            with _gate(root):
                other, minimum, controls = _others(root, device, name)
                # The volume shares one margin. Each profile owes its own
                # outstanding control writes even when two of its guests copy.
                controls[profile] = max(controls.get(profile, 0), pending)
                protected = max(margin, minimum) + sum(controls.values())
                free = shutil.disk_usage(directory).free
                if type(free) is not int or free < 0:
                    raise SpaceUnavailable()
                short = size + other + protected - free
                if short > 0:
                    raise SpaceUnavailable("habitat_disk_space_insufficient", shortfall_bytes=short,
                                           staging_bytes=size, pending_bytes=other, reserve_bytes=protected)
                receipt = f".reef-copy-{device}-{size}-{margin}-{pending}-{profile}-{nonce}"
                if descriptor is None:
                    descriptor = os.open(root / receipt, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                    name = receipt
                    fcntl.flock(descriptor, fcntl.LOCK_EX)
                elif not os.path.samestat(os.fstat(descriptor), (root / name).lstat()):
                    raise SpaceUnavailable()
                elif receipt != name:
                    os.rename(root / name, root / receipt)
                    name = receipt
        except SpaceUnavailable:
            raise
        except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
            raise SpaceUnavailable() from exc

    try:
        # Use the common operator directory above the network namespaces.
        # A filesystem can be shared even when port assignments cannot.
        root = safe_directory(network.host_directory().parent)
        device = safe_directory(directory).stat().st_dev
        identity = safe_directory(profile_root).stat()
        profile = f"{identity.st_dev}.{identity.st_ino}"
    except (OSError, ValueError) as exc:
        raise SpaceUnavailable() from exc
    try:
        admit()
        yield admit
    finally:
        if descriptor is not None:
            try:
                with _gate(root):
                    path = root / name
                    if os.path.samestat(os.fstat(descriptor), path.lstat()):
                        path.unlink()
            except (OSError, SpaceUnavailable):
                # The next admission reaps the unlocked receipt.
                pass
            finally:
                os.close(descriptor)
