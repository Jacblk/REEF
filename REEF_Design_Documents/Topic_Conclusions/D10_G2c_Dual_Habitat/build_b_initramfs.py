"""Build Habitat B's RAM-only newc image from the pinned Reef BusyBox."""

import argparse
import hashlib
import importlib.util
from pathlib import Path
import stat


HERE = Path(__file__).resolve().parent
G2B_BUILDER = HERE.parent / "D10_G2b_Fixture" / "build_initramfs.py"
BUSYBOX_SHA256 = "df12634c17fcdca839ae5dc47d7627b7558511f7645de7c99ccf097a0f28ed5b"
BUSYBOX_BYTES = 2190672


def build(binary):
    # Use the same ELF validation and newc writer as the archived A fixture.
    spec = importlib.util.spec_from_file_location("g2b_newc", G2B_BUILDER)
    newc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(newc)
    newc.check_busybox(binary, BUSYBOX_SHA256)
    init = (HERE / "b-guest-init").read_bytes()
    worker = (HERE / "b_worker.sh").read_bytes()
    for script, shebang in [(init, b"#!/bin/busybox sh\n"), (worker, b"#!/bin/sh\n")]:
        if not script.startswith(shebang) or b"\r" in script or not script.endswith(b"\n"):
            raise ValueError("The checked-in shell source must have its expected shebang and Unix line endings")
    return b"".join((
        newc.entry(1, "bin", stat.S_IFDIR | 0o755),
        newc.entry(2, "dev", stat.S_IFDIR | 0o755),
        newc.entry(3, "proc", stat.S_IFDIR | 0o755),
        newc.entry(4, "run", stat.S_IFDIR | 0o700),
        newc.entry(5, "dev/console", stat.S_IFCHR | 0o600, rdev=(5, 1)),
        newc.entry(6, "dev/ttyS0", stat.S_IFCHR | 0o600, rdev=(4, 64)),
        newc.entry(7, "dev/ttyS1", stat.S_IFCHR | 0o600, rdev=(4, 65)),
        newc.entry(8, "dev/null", stat.S_IFCHR | 0o600, rdev=(1, 3)),
        newc.entry(9, "bin/busybox", stat.S_IFREG | 0o755, binary),
        newc.entry(10, "b_worker.sh", stat.S_IFREG | 0o444, worker),
        newc.entry(11, "init", stat.S_IFREG | 0o755, init),
        newc.entry(0, "TRAILER!!!", 0),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--busybox", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    with args.busybox.open("rb") as src:
        binary = src.read(BUSYBOX_BYTES + 1)
    if len(binary) != BUSYBOX_BYTES:
        parser.error("Unexpected BusyBox length")
    image = build(binary)
    with args.out.open("xb") as dest:
        dest.write(image)
    print(f"{hashlib.sha256(image).hexdigest()}  {args.out}")


if __name__ == "__main__":
    main()
