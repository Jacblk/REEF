"""Prepare a separate Stage 2 raw template without mounting or booting a guest."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.build_debian_guest import CAPABILITY_FILES, SOURCE
from tools.release.manifest import GUEST_IMAGE_SHA256


DISK_MB = 20480
MIB = 1048576
DISPATCHER = "/opt/reef/guest_runtime.py"


def guest_sources():
    """Match the Python payload of the normal Debian guest overlay."""
    return {DISPATCHER: (SOURCE / "core/_impl/guest_runtime.py").read_bytes(),
            **{"/opt/reef-source/reef/" + name: (SOURCE / name).read_bytes()
               for name in CAPABILITY_FILES}}


def _private_file(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def _copy_partition(source, target, digest):
    empty = bytes(MIB)
    for _ in range(DISK_MB - 1):
        block = source.read(MIB)
        if len(block) != MIB:
            raise ValueError("Truncated guest partition")
        digest.update(block)
        if block == empty:
            target.seek(MIB, os.SEEK_CUR)
        else:
            target.write(block)
    if source.read(1):
        raise ValueError("Unexpected trailing guest data")
    target.truncate()


def _unpack(image, directory):
    if not stat.S_ISREG(image.lstat().st_mode) or image.stat().st_size != DISK_MB * MIB:
        raise ValueError("Expected a regular raw Debian template")
    with image.open("rb") as source, _private_file(directory / "partition") as target:
        boot = source.read(MIB)
        if (len(boot) != MIB or boot[510:512] != b"\x55\xaa" or any(boot[462:510])
                or struct.unpack_from("<B3xB3xII", boot, 446) != (128, 131, 2048, (DISK_MB - 1) * 2048)):
            raise ValueError("Invalid Debian guest MBR")
        digest = sha256(boot)
        _copy_partition(source, target, digest)
    return boot, digest.hexdigest()


def _debug(directory, command, *, write=False):
    # Commands contain only fixed guest paths and internal filenames.
    args = ["debugfs", *(["-w"] if write else []), "-R", command, "partition"]
    result = subprocess.run(args, cwd=directory, capture_output=True, check=True)
    # debugfs can report a failed request on stderr despite exiting zero.
    if any(not line.startswith(b"debugfs ") for line in result.stderr.splitlines()):
        raise ValueError("Guest filesystem operation failed")
    return result.stdout


def _check(directory, sources):
    subprocess.run(["e2fsck", "-fn", "partition"], cwd=directory, capture_output=True, check=True)
    for name, data in sources.items():
        if _debug(directory, "cat " + name) != data:
            raise ValueError("Guest Python payload differs from candidate source")


def _report(digest, sources):
    return {"image_sha256": digest, "disk_mb": DISK_MB,
            "guest_runtime_sha256": sha256(sources[DISPATCHER]).hexdigest(),
            "files": {name: sha256(data).hexdigest() for name, data in sources.items()}}


def verify(image):
    """Check a trusted, stopped candidate and return only its hash inventory."""
    with TemporaryDirectory(dir=image.parent) as scratch:
        directory = Path(scratch)
        _, digest = _unpack(image, directory)
        sources = guest_sources()
        _check(directory, sources)
        return _report(digest, sources)


def build(base, output):
    """Publish exclusively after checking the pinned base and final Python files."""
    if os.path.lexists(output):
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as scratch:
        directory = Path(scratch)
        boot, digest = _unpack(base, directory)
        if digest != GUEST_IMAGE_SHA256:
            raise ValueError("Expected the pinned MBR-corrected base")
        sources = guest_sources()
        for index, (name, data) in enumerate(sources.items()):
            if _debug(directory, "cat " + name) == data:
                continue
            filename = f"source-{index}"
            with _private_file(directory / filename) as payload:
                payload.write(data)
            for command in ("rm " + name, f"write {filename} {name}",
                            "set_inode_field " + name + " mode 0100644",
                            "set_inode_field " + name + " uid 0",
                            "set_inode_field " + name + " gid 0"):
                _debug(directory, command, write=True)
        _check(directory, sources)
        candidate = directory / "candidate.raw"
        with (directory / "partition").open("rb") as source, _private_file(candidate) as target:
            target.write(boot)
            final = sha256(boot)
            _copy_partition(source, target, final)
            target.flush()
            os.fsync(target.fileno())
        os.link(candidate, output)
        return _report(final.hexdigest(), sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Trusted offline raw template")
    parser.add_argument("--output", type=Path, help="Build a new candidate instead of verifying")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        parser.error("Use a non-root Linux builder")
    report = build(args.image, args.output) if args.output else verify(args.image)
    print(json.dumps(report, sort_keys=True))
