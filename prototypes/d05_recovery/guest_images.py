"""Image construction and kernel executable-event evidence for the D05 guest trial."""
import hashlib
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if not (HERE / "build_initramfs.py").is_file():
    sys.path.extend([str(HERE.parents[1] / "REEF_Design_Documents/Topic_Conclusions/D10_G2b_Fixture"),
                     str(HERE.parent / "rest_preference")])
from build_initramfs import check_busybox, entry
from g4_watch import FAN_OPEN_EXEC, HEADER, fanotify, require, stamp

STOCK = Path("/var/lib/reef-g2b/boot/76a71e7588e3c02d456bc7b1d71bab8793fedbc1e346979696fa4ab135529b61")
KERNEL_HASH = "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"
STOCK_HASH = "1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0"
BUSYBOX_HASH = "df12634c17fcdca839ae5dc47d7627b7558511f7645de7c99ccf097a0f28ed5b"
QEMU = Path("/usr/bin/qemu-system-x86_64")
QEMU_HASH = "fa552a45c337a88fe71e1e1af9ebace875f30e88685a6986d9406c92efaf44cb"

def digest(path):
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()

def images(out):
    raw = (STOCK / "initramfs.cpio").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == STOCK_HASH, "Archived source initramfs mismatch")
    require(digest(STOCK / "vmlinuz") == KERNEL_HASH, "Archived kernel mismatch")
    offset = 0
    while raw[offset:offset + 6] == b"070701":
        size = int(raw[offset + 54:offset + 62], 16)
        namesize = int(raw[offset + 94:offset + 102], 16)
        name = raw[offset + 110:offset + 109 + namesize]
        start = (offset + 110 + namesize + 3) & ~3
        if name == b"bin/busybox":
            break
        offset = (start + size + 3) & ~3
    else:
        raise ValueError("Missing static BusyBox")
    binary = raw[start:start + size]
    check_busybox(binary, BUSYBOX_HASH)
    init = (HERE / "guest_init.sh").read_bytes()
    require(b"\r" not in init and init.startswith(b"#!/bin/busybox sh\n"), "Invalid guest init")
    paths = {}
    for role in ("K1", "K2"):
        image = b"".join([
            *(entry(i, n, stat.S_IFDIR | 0o755) for i, n in enumerate(["bin", "dev", "proc"], 1)),
            entry(4, "dev/console", stat.S_IFCHR | 0o600, rdev=(5, 1)),
            entry(5, "dev/ttyS0", stat.S_IFCHR | 0o600, rdev=(4, 64)),
            entry(6, "bin/busybox", stat.S_IFREG | 0o755, binary),
            entry(7, "init", stat.S_IFREG | 0o755, init),
            entry(8, "role", stat.S_IFREG | 0o444, (role + "\n").encode("ascii")),
            entry(0, "TRAILER!!!", 0)])
        path = out / (role + ".cpio")
        with path.open("xb") as fp:
            fp.write(image)
        path.chmod(0o444)
        paths[role] = path
    return paths

class ExecObserver:
    def __init__(self, log):
        self.log = log
        self.want = []
        self.seen = []

    def __enter__(self):
        self.file = QEMU.open("rb")
        try:
            self.ident = os.fstat(self.file.fileno())
            require(self.ident.st_uid == 0 and self.ident.st_mode & 0o022 == 0 and
                    hashlib.file_digest(self.file, "sha256").hexdigest() == QEMU_HASH, "QEMU identity mismatch")
            self.group = fanotify(self.file.fileno())
        except BaseException:
            self.file.close()
            raise
        self.log("observer_armed", executable_sha256=QEMU_HASH, inode=self.ident.st_ino)
        return self

    def __exit__(self, *_):
        os.close(self.group)
        self.file.close()

    def expect(self, pid, role):
        self.want.append(pid)
        self.log("expected_exec", pid=pid, role=role)

    def drain(self):
        while True:
            try:
                block = os.read(self.group, 65536)
            except BlockingIOError:
                break
            require(block, "Observer closed")
            for offset in range(0, len(block), HEADER.size):
                length, version, _, meta, mask, fd, pid = HEADER.unpack_from(block, offset)
                try:
                    require(length == meta == HEADER.size and version == 3 and mask == FAN_OPEN_EXEC
                            and fd >= 0, "Observer overflow or malformed event")
                    st = os.fstat(fd)
                    require(os.path.samestat(st, self.ident), "Unbound observed executable")
                finally:
                    if fd >= 0:
                        os.close(fd)
                self.seen.append(pid)
                self.log("kernel_open_exec", pid=pid, inode=st.st_ino, mask=mask)
        require(os.path.samestat(QEMU.stat(), self.ident) and self.seen == self.want,
                "Unaccounted guest launch or observer gap")

    def calibrate(self, name):
        account = pwd.getpwnam("nobody")
        with subprocess.Popen([str(QEMU), "--version"], user=account.pw_uid, group=account.pw_gid,
                              extra_groups=(), cwd="/", env={"LC_ALL": "C"}, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, stdin=subprocess.DEVNULL) as p:
            self.expect(p.pid, name)
            stdout, _ = p.communicate(timeout=5)
            require(p.returncode == 0 and stdout.startswith(b"QEMU emulator version"), "Calibration failed")
        self.drain()