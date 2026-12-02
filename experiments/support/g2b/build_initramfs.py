"""Pack the guest /init and a pinned static x86-64 Linux BusyBox as Linux newc."""

import argparse
import hashlib
from pathlib import Path
import re
import stat
import struct


def check_busybox(data, expected):
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("BusyBox SHA-256 differs from the supplied digest.")
    if len(data) < 64 or data[:6] != b"\x7fELF\x02\x01":
        raise ValueError("A little-endian ELF64 executable is required.")
    kind, machine = struct.unpack_from("<HH", data, 16)
    offset, = struct.unpack_from("<Q", data, 32)
    stride, count = struct.unpack_from("<HH", data, 54)
    if kind not in (2, 3) or machine != 62 or stride < 56 or not 0 < count <= 512 or offset + stride * count > len(data):
        raise ValueError("Invalid x86-64 ELF executable or program table.")
    segments = {struct.unpack_from("<I", data, offset + i * stride)[0] for i in range(count)}
    if 1 not in segments or 3 in segments:
        raise ValueError("This initramfs requires a static BusyBox without an ELF interpreter.")


def entry(ino, name, mode, contents=b"", rdev=(0, 0)):
    path = name.encode("ascii") + b"\0"
    fields = (ino, mode, 0, 0, 1, 0, len(contents), 0, 0, *rdev, len(path), 0)
    header = b"070701" + "".join(f"{n:08x}" for n in fields).encode("ascii") + path
    return header + bytes(-len(header) % 4) + contents + bytes(-len(contents) % 4)


def build(busybox, digest):
    check_busybox(busybox, digest)
    script = Path(__file__).with_name("guest-init").read_bytes()
    if not script.startswith(b"#!/bin/busybox sh\n") or b"\r" in script:
        raise ValueError("guest-init must have the checked-in Unix line endings.")
    return b"".join((
        entry(1, "bin", stat.S_IFDIR | 0o755),
        entry(2, "dev", stat.S_IFDIR | 0o755),
        entry(3, "proc", stat.S_IFDIR | 0o755),
        entry(4, "dev/console", stat.S_IFCHR | 0o600, rdev=(5, 1)),
        entry(5, "dev/ttyS0", stat.S_IFCHR | 0o600, rdev=(4, 64)),
        entry(6, "bin/busybox", stat.S_IFREG | 0o755, busybox),
        entry(7, "init", stat.S_IFREG | 0o755, script),
        entry(0, "TRAILER!!!", 0),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--busybox", type=Path, required=True)
    parser.add_argument("--busybox-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        limit = 32 * 1024 * 1024
        with args.busybox.open("rb") as stream:
            binary = stream.read(limit + 1)
        if len(binary) > limit:
            raise ValueError("BusyBox exceeds the 32 MiB build input limit.")
        image = build(binary, args.busybox_sha256)
        with args.out.open("xb") as stream:
            stream.write(image)
        print(f"{hashlib.sha256(image).hexdigest()}  {args.out}")
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Image build failed: {exc}\n")


if __name__ == "__main__":
    main()
