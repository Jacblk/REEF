"""Prepare a separate Stage 2 raw template without mounting or booting a guest."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.build_debian_guest import SOURCE, guest_sources
from tools.release.manifest import GUEST_IMAGE_SHA256, identity, sha256 as file_digest


DISK_MB = 20480
MIB = 1048576
DISPATCHER = "/opt/reef/guest_runtime.py"


def _host_files(root):
    if not root.is_dir() or root.resolve(strict=True) != root.absolute():
        raise ValueError("Invalid host package directory")
    result = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Redirected host source")
        if path.is_file() and path.suffix == ".py" and path != root / "_build.py":
            result[path.relative_to(root).as_posix()] = file_digest(path)
    return result


def qualify(base, candidate, installed, selected, *, kind, revision, candidate_sha256, selected_sha256):
    """Read back each supplied offline object against independent review pins."""
    if kind not in {"template", "saved", "existing"}:
        raise ValueError("Select a stopped guest copy")
    checkout = identity()
    if (type(revision) is not str or not re.fullmatch("[0-9a-f]{40}", revision)
            or checkout["commit"] != revision or checkout["modified"] is not False):
        raise ValueError("Expected the reviewed host revision")
    expected = _host_files(SOURCE)
    stamp = f'COMMIT = "{revision}"\nMODIFIED = False\n'.encode("ascii")
    if _host_files(installed) != expected or (installed / "_build.py").read_bytes() != stamp:
        raise ValueError("Installed host differs from reviewed sources")
    if not stat.S_ISREG(base.lstat().st_mode) or file_digest(base) != GUEST_IMAGE_SHA256:
        raise ValueError("Expected the pinned guest base")
    if kind != "template" and (selected.samefile(candidate) or selected.samefile(base)):
        raise ValueError("Expected a separate stopped guest disk")
    checked = verify(candidate)
    if checked["image_sha256"] != candidate_sha256:
        raise ValueError("Candidate digest differs")
    observed = verify(selected)
    if (observed["image_sha256"] != selected_sha256 or observed["files"] != checked["files"]
            or kind == "template" and selected_sha256 != candidate_sha256):
        raise ValueError("Selected guest differs")
    if (identity() != checkout or _host_files(SOURCE) != expected or _host_files(installed) != expected
            or (installed / "_build.py").read_bytes() != stamp):
        raise ValueError("Host files changed during qualification")
    return {"selection": kind, "base_sha256": GUEST_IMAGE_SHA256, "revision": revision,
            "installed_host_files": expected, "candidate": checked, "selected": observed}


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
        parent = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        return _report(final.hexdigest(), sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Trusted offline raw template")
    parser.add_argument("--output", type=Path, help="Build a new candidate instead of verifying")
    parser.add_argument("--selection", choices=("template", "saved", "existing"))
    parser.add_argument("--base", type=Path)
    parser.add_argument("--installed-reef", type=Path)
    parser.add_argument("--selected-disk", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--selected-sha256")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        parser.error("Use a non-root Linux builder")
    checks = (args.selection, args.base, args.installed_reef, args.selected_disk, args.revision,
              args.candidate_sha256, args.selected_sha256)
    if any(checks):
        if args.output or not all(checks):
            parser.error("Qualification requires all selection fields and no build output")
        report = qualify(args.base, args.image, args.installed_reef, args.selected_disk,
                         kind=args.selection, revision=args.revision, candidate_sha256=args.candidate_sha256,
                         selected_sha256=args.selected_sha256)
    else:
        report = build(args.image, args.output) if args.output else verify(args.image)
    print(json.dumps(report, sort_keys=True))
