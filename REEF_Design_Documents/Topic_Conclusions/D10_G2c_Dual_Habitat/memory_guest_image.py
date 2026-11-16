"""Compile a static x86-64 guest worker and pack a deterministic RAM-only A image."""

import argparse
import importlib.util
import json
from pathlib import Path
import stat
import struct
import subprocess
import tempfile

from cpu_guest_image import BASE_HASHES, BUSYBOX_SHA256, HERE, members, sha
from build_b_initramfs import G2B_BUILDER


def build(base, worker):
    if sha(base) not in BASE_HASHES:
        raise ValueError("Unrecognized base initramfs")
    busybox = members(base)["bin/busybox"][1]
    newc_spec = importlib.util.spec_from_file_location("g2b_newc", G2B_BUILDER)
    newc = importlib.util.module_from_spec(newc_spec)
    newc_spec.loader.exec_module(newc)
    newc.check_busybox(busybox, BUSYBOX_SHA256)
    newc.check_busybox(worker, sha(worker))
    phoff = struct.unpack_from("<Q", worker, 32)[0]
    entsize, count = struct.unpack_from("<HH", worker, 54)
    # Require an ordinary static ET_EXEC with no dynamic loader or dynamic section.
    if struct.unpack_from("<H", worker, 16)[0] != 2 or any(
        struct.unpack_from("<I", worker, phoff + i * entsize)[0] in (2, 3) for i in range(count)
    ):
        raise ValueError("The workload requires a static x86-64 ELF executable")
    init = (HERE / "memory_guest_init.sh").read_bytes()
    if not init.startswith(b"#!/bin/busybox sh\n") or b"\r" in init or not init.endswith(b"\n"):
        raise ValueError("Unexpected init source or line endings")
    files = (("bin", stat.S_IFDIR | 0o755), ("dev", stat.S_IFDIR | 0o755),
             ("proc", stat.S_IFDIR | 0o755), ("dev/console", stat.S_IFCHR | 0o600, b"", (5, 1)),
             ("dev/ttyS0", stat.S_IFCHR | 0o600, b"", (4, 64)),
             ("bin/busybox", stat.S_IFREG | 0o755, busybox),
             ("bin/memory-worker", stat.S_IFREG | 0o755, worker), ("init", stat.S_IFREG | 0o755, init))
    packed = b"".join(newc.entry(i, *item) for i, item in enumerate(files, 1)) + newc.entry(0, "TRAILER!!!", 0)
    indexed = members(packed)
    if list(indexed) != [f[0] for f in files] + ["TRAILER!!!"]:
        raise ValueError("Unrecognized archive layout after packing")
    for name, _, *extra in files:
        if indexed[name][1] != (extra[0] if extra else b""):
            raise ValueError(f"Archived member differs: {name}")
    return packed, {"base_sha256": sha(base), "busybox_sha256": sha(busybox), "init_sha256": sha(init),
                    "worker_sha256": sha(worker), "image_sha256": sha(packed), "image_bytes": len(packed)}


def compile_worker(cc, directory, target=None):
    source = HERE / "memory_worker.c"
    obj = Path(directory) / "memory-worker"
    flags = ["-std=c11", "-Os", "-Wall", "-Wextra", "-Werror", "-fno-ident", "-static",
             "-Wl,--build-id=none", "-s"]
    if target:
        flags.insert(0, "--target=" + target)
    version = subprocess.check_output([str(cc), "--version"], text=True, timeout=10).splitlines()[0]
    subprocess.run([str(cc), *flags, str(source), "-o", str(obj)], check=True, timeout=60)
    return obj.read_bytes(), {"compiler": version, "flags": flags, "source_sha256": sha(source.read_bytes())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="Pinned original A or B newc image")
    parser.add_argument("--cc", default="cc", help="Compiler with a static x86-64 Linux userspace toolchain")
    parser.add_argument("--target", help="Optional Clang target triple")
    parser.add_argument("--out", type=Path, required=True, help="New output path")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        worker, compiler = compile_worker(args.cc, scratch, args.target)
    packed, report = build(args.base.read_bytes(), worker)
    with args.out.open("xb") as output:
        output.write(packed)
    if sha(args.out.read_bytes()) != report["image_sha256"]:
        raise ValueError("Output readback differs from the packed image")
    print(json.dumps({**compiler, **report}, sort_keys=True))
