"""Private QEMU disks and single-slot, offline boot disk snapshots."""

from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile

from reef._foundation import digest, release_file_cache, safe_directory
from . import copy_space


def data_volumes(profile):
    """Decode only host-generated IDs and sizes, never a stored file path."""
    volumes = profile.get("data_disks", [])
    if type(volumes) is not list:
        raise ValueError("Invalid habitat disk inventory")
    seen = set()
    for item in volumes:
        if type(item) is not list or len(item) != 2:
            raise ValueError("Invalid habitat disk")
        identity, size = item
        if (type(identity) is not str or not re.fullmatch("[0-9a-f]{32}", identity) or identity in seen
                or type(size) is not int or not 32 * 1048576 <= size <= 1024**4 or size % 1048576):
            raise ValueError("Invalid habitat disk binding")
        seen.add(identity)
        yield identity, size


def checked_file(path, size, *, private=True):
    info = path.lstat()
    if (path.resolve(strict=True) != path or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or (size is not None and info.st_size != size)
            or info.st_mode & 0o022
            or private and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        raise ValueError("Invalid habitat file binding")
    return info


def check_disks(allocation):
    checked_file(allocation.disk_path, allocation.disk_bytes)
    for path, size in allocation.data_disks:
        checked_file(path, size)


def _copy_sparse(source, target, size):
    """Try a Linux copy-on-write clone, then copy extents without filling holes."""
    import fcntl

    try:
        fcntl.ioctl(target.fileno(), getattr(fcntl, "FICLONE", 0x40049409), source.fileno())
        return
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL, errno.ENOSYS):
            raise
    target.truncate(size)
    for pos, chunk in _disk_chunks(source, size, include_holes=False):
        target.seek(pos)
        target.write(chunk)


def _disk_chunks(source, size, *, include_holes):
    """Read allocated extents without filling the page cache with sparse holes."""
    zeros = bytes(1048576)
    pos = 0
    while pos < size:
        start, end = pos, size
        if hasattr(os, "SEEK_DATA") and hasattr(os, "SEEK_HOLE"):
            try:
                start = source.seek(pos, os.SEEK_DATA)
            except OSError as exc:
                if exc.errno == errno.ENXIO:  # All remaining bytes are holes.
                    start = size
                elif exc.errno not in (errno.EINVAL, errno.EOPNOTSUPP):
                    raise
            else:
                end = source.seek(start, os.SEEK_HOLE)
        if not pos <= start <= end <= size or start == end < size:
            raise ValueError("Disk extents changed during read")
        if include_holes:
            while pos < start:
                chunk = zeros[:start - pos]
                yield pos, chunk
                pos += len(chunk)
        pos = start
        source.seek(pos)
        while pos < end:
            chunk = source.read(min(len(zeros), end - pos))
            if not chunk:
                raise ValueError("Disk was truncated during read")
            if include_holes or chunk != zeros[:len(chunk)]:
                yield pos, chunk
            pos += len(chunk)


def _unchanged(first, current):
    return os.path.samestat(first, current) and first.st_ctime_ns == current.st_ctime_ns


def pin_content(source, size, *, template=False):
    """Bind SHA-256 to the same source inode through publication."""
    before = checked_file(source, size, private=not template)
    with source.open("rb", buffering=0) as stream:
        if not _unchanged(before, os.fstat(stream.fileno())):
            raise ValueError("Changed disk source")
        if template:
            # The installer produces a BIOS disk. Never impose its layout
            # on a saved disk that the member is free to repartition.
            stream.seek(510)
            if stream.read(2) != b"\x55\xaa":
                raise ValueError("Debian template lacks an MBR signature")
        hasher = hashlib.sha256()
        for _, chunk in _disk_chunks(stream, size, include_holes=True):
            hasher.update(chunk)
        content = hasher.hexdigest()
        release_file_cache(stream.fileno())
    if not _unchanged(before, checked_file(source, size, private=not template)):
        raise ValueError("Disk changed while hashing")
    return content, before


def review(allocation, profile, action):
    """Bind the loss decision to both versions and the stopped incarnation."""
    working = allocation.disk_path
    saved = allocation.runtime_dir / "snapshot.raw"
    work_hash, work_pin = pin_content(working, allocation.disk_bytes)
    save_hash, save_pin = pin_content(saved, allocation.disk_bytes)
    if save_hash != profile.get("snapshot_sha256"):
        raise ValueError("Unverified saved disk")
    if not _unchanged(work_pin, checked_file(working, allocation.disk_bytes)):
        raise ValueError("Working disk changed during review")
    restore = action == "restore"
    review = {"action": action, "disk_bytes": allocation.disk_bytes, "identical": work_hash == save_hash,
              "replace": "working_boot_disk" if restore else "only_saved_snapshot",
              "excluded": ["added_disks", "private_memory", "external_effects", "ram"],
              "added_disks": len(allocation.data_disks), "boot_tested": False, "automatic_recovery": False}
    # Like UID and resourceVersion preconditions, a review is a comparison,
    # never authority. Replacing the same bytes also invalidates the old pin.
    pins = [[item.st_dev, item.st_ino, item.st_ctime_ns] for item in (work_pin, save_pin)]
    review["confirmation"] = digest(["disk-review-v1", allocation.scope, allocation.member_id,
        allocation.start_id, profile, review, work_hash, save_hash, pins])
    return review, work_hash, (save_pin, work_pin) if restore else (work_pin, save_pin)


def copy_disk(source: Path, target: Path, disk_bytes: int, *, replace=False, authorize=None,
              source_pin=None, target_pin=None, birth_bytes=None):
    """Publish a complete private disk in one step, retaining the old one on copy failure."""
    parent = safe_directory(target.parent).stat()
    if (parent.st_uid != os.geteuid() or parent.st_mode & 0o077
            or source == target or type(disk_bytes) is not int or disk_bytes <= 0):
        raise ValueError("Invalid private disk destination")
    if birth_bytes is not None and (replace or type(birth_bytes) is not int or birth_bytes < disk_bytes):
        raise ValueError("Only a new birth disk may extend the template")
    original = checked_file(source, disk_bytes, private=replace)
    if source_pin is not None and not _unchanged(source_pin, original):
        raise ValueError("Disk no longer matches verified content")
    if replace:
        previous = checked_file(target, None)
        if target_pin is not None and not _unchanged(target_pin, previous):
            raise ValueError("Disk destination changed since loss review")
    elif os.path.lexists(target):
        raise FileExistsError(target)
    with source.open("rb", buffering=0) as reader:
        if not os.path.samestat(original, os.fstat(reader.fileno())):
            raise ValueError("Disk source changed")
        with copy_space.staging():
            fd, name = tempfile.mkstemp(prefix=".disk-", dir=target.parent)
        try:
            with copy_space.staging(), os.fdopen(fd, "wb") as writer:
                os.fchmod(fd, 0o600)
                _copy_sparse(reader, writer, disk_bytes)
                if birth_bytes is not None:
                    writer.truncate(birth_bytes)
                writer.flush()
                os.fsync(fd)
                release_file_cache(fd)
                release_file_cache(reader.fileno())
                staged = os.fstat(fd)
            if authorize is not None and authorize() is not True:
                raise PermissionError("Current disk operation authority unavailable")
            current = checked_file(source, disk_bytes, private=replace)
            if not _unchanged(original, current):
                raise ValueError("Disk changed during copy")
            if not _unchanged(staged, checked_file(Path(name), birth_bytes or disk_bytes)):
                raise ValueError("Staged disk changed before publication")
            if replace:
                if not _unchanged(previous, checked_file(target, previous.st_size)):
                    raise ValueError("Disk destination changed")
                os.replace(name, target)
            else:
                os.link(name, target)
        finally:
            Path(name).unlink(missing_ok=True)
    _sync_directory(target.parent)


def create_data_disk(path, size):
    """Create a private sparse volume. Never reopen or truncate an existing file."""
    parent = safe_directory(path.parent).stat()
    if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        raise ValueError("Invalid private disk destination")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.ftruncate(fd, size)
        os.fsync(fd)
    finally:
        os.close(fd)
    _sync_directory(path.parent)


def _sync_directory(path):
    directory = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@contextmanager
def disk_lock(directory):
    """Exclude start reservations and disk replacements for just this member."""
    import fcntl

    descriptor = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(descriptor)
