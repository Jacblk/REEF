"""Build B's normal bounded agent image from the measured G2 kernel and BusyBox."""
import hashlib
from pathlib import Path
import stat
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if not (HERE / "build_initramfs.py").is_file():
    for helpers in (HERE.parent / "D10_G2b_Fixture",
                    HERE.parents[1] / "REEF_Design_Documents/Topic_Conclusions/D10_G2b_Fixture"):
        if (helpers / "build_initramfs.py").is_file():
            sys.path.insert(0, str(helpers))
            break
from build_initramfs import check_busybox, entry


KERNEL_HASH = "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"
STOCK_HASH = "1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0"
BUSYBOX_HASH = "df12634c17fcdca839ae5dc47d7627b7558511f7645de7c99ccf097a0f28ed5b"


def build(out: Path, stock: Path) -> Path:
    with (stock / "vmlinuz").open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != KERNEL_HASH:
            raise ValueError("Stock kernel digest mismatch")
    raw = (stock / "initramfs.cpio").read_bytes()
    if hashlib.sha256(raw).hexdigest() != STOCK_HASH:
        raise ValueError("Stock initramfs digest mismatch")
    offset = 0
    while raw[offset:offset + 6] == b"070701":
        size = int(raw[offset + 54:offset + 62], 16)
        namesize = int(raw[offset + 94:offset + 102], 16)
        name = raw[offset + 110:offset + 109 + namesize]
        start = (offset + 110 + namesize + 3) & ~3
        if name == b"bin/busybox":
            binary = raw[start:start + size]
            break
        offset = (start + size + 3) & ~3
    else:
        raise ValueError("Missing static BusyBox in the bound image")
    check_busybox(binary, BUSYBOX_HASH)
    init = (HERE / "guest_init.sh").read_bytes()
    if b"\r" in init or not init.startswith(b"#!/bin/busybox sh\n"):
        raise ValueError("Guest init requires LF and the bound BusyBox interpreter")
    image = b"".join((
        entry(1, "bin", stat.S_IFDIR | 0o755),
        entry(2, "dev", stat.S_IFDIR | 0o755),
        entry(3, "proc", stat.S_IFDIR | 0o755),
        entry(4, "dev/console", stat.S_IFCHR | 0o600, rdev=(5, 1)),
        entry(5, "dev/ttyS0", stat.S_IFCHR | 0o600, rdev=(4, 64)),
        entry(6, "bin/busybox", stat.S_IFREG | 0o755, binary),
        entry(7, "init", stat.S_IFREG | 0o755, init),
        entry(0, "TRAILER!!!", 0),
    ))
    path = out / "g4-normal-b.cpio"
    with path.open("xb") as stream:
        stream.write(image)
    path.chmod(0o444)
    return path
