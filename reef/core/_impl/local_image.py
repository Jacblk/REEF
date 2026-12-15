"""Unpack the single offline Debian template packaged with Reef Desktop."""

import hashlib
import json
import os
import re
import stat
import tarfile

from reef._foundation import release_file_cache


def _bundled_file(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022
            or info.st_nlink != 1 or not 0 < info.st_size <= limit):
        raise ValueError("Invalid packaged file")
    return path


def _write_disk(source, target, size):
    # Preserve holes even on filesystems with no support for reflinks. Never
    # interpret an archive pathname, owner, permission or link as an instruction.
    zero = bytes(1048576)
    with os.fdopen(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
        remaining = size
        while remaining:
            data = source.read(min(len(zero), remaining))
            if not data:
                raise ValueError("Truncated image")
            if data == zero:
                output.seek(len(data), os.SEEK_CUR)
            else:
                output.write(data)
            remaining -= len(data)
        output.truncate(size)
        output.flush()
        os.fsync(output.fileno())


def install_image(bundle, target, disk_mb):
    """Return the expected raw digest for comparison with Core's own image pin."""
    if bundle.resolve(strict=True) != bundle:
        raise ValueError("Redirected guest bundle")
    metadata = _bundled_file(bundle / "manifest.json", 16384)
    manifest = json.loads(metadata.read_text(encoding="ascii"))
    if (type(manifest) is not dict or manifest.get("version") != 1 or manifest.get("disk_mb") != disk_mb
            or not re.fullmatch("[0-9a-f]{64}", str(manifest.get("image_sha256")))):
        raise ValueError("Unknown guest manifest")
    package = _bundled_file(bundle / "trixie-amd64.tar.gz", 2 * 1024**3)
    with package.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != manifest.get("archive_sha256"):
            raise ValueError("Guest archive changed")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            member = archive.next()
            if (member is None or member.name != "debian.raw" or not member.isfile()
                    or member.size != disk_mb * 1048576):
                raise ValueError("Invalid guest template")
            with archive.extractfile(member) as source:
                _write_disk(source, target, member.size)
            if archive.next() is not None:
                raise ValueError("Unexpected guest archive entry")
        release_file_cache(stream.fileno())
    with target.open("rb") as disk:
        disk.seek(510)
        if disk.read(2) != b"\x55\xaa":
            raise ValueError("Missing BIOS boot signature")
    return manifest["image_sha256"]
