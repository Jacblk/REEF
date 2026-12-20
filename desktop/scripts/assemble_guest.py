"""Assemble the offline BIOS disk inside the network-disabled build stage."""

import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess


ROOT = Path("/system")
GRUB = Path("/usr/lib/grub/i386-pc")
DISK_MB = 20480
START = 2048  # 1 MiB, in 512-byte sectors


def run(*args):
    subprocess.run(args, check=True)


def configure():
    run("tar", "-xf", "/reef.tar", "-C", ROOT)
    (ROOT / "etc/apt/apt.conf.d/99mmdebstrap").unlink(missing_ok=True)
    (ROOT / "etc/resolv.conf").symlink_to("../run/systemd/resolve/stub-resolv.conf")
    machine = ROOT / "var/lib/dbus/machine-id"
    machine.unlink(missing_ok=True)
    machine.symlink_to("/etc/machine-id")
    run("chroot", ROOT, "systemctl", "--root=/", "--no-reload", "enable",
        "systemd-networkd", "systemd-resolved", "reef-guest.service")
    run("chroot", ROOT, "update-initramfs", "-u", "-k", "all")
    (ROOT / "dev/null").unlink(missing_ok=True)
    for name in ("vmlinuz", "initrd.img"):
        run("chroot", ROOT, "test", "-s", "/" + name)
    modules = subprocess.check_output(["chroot", ROOT, "lsinitramfs", "/initrd.img"], text=True)
    if "virtio_blk.ko" not in modules or "ext4.ko" not in modules:
        raise ValueError("Missing guest boot modules")
    shutil.copytree(GRUB, ROOT / "boot/grub/i386-pc")


def boot_sectors():
    # GRUB's i386-pc image embeds a contiguous diskboot block list. Place it
    # immediately after the MBR, in the gap before the single ext4 partition.
    run("grub-mkimage", "-O", "i386-pc", "-p", "(hd0,msdos1)/boot/grub", "-o", "/core.img",
        "biosdisk", "part_msdos", "ext2", "normal", "linux", "configfile", "search", "search_label")
    core = Path("/core.img").read_bytes()
    mbr = bytearray((GRUB / "boot.img").read_bytes())
    sectors = (len(core) + 511) // 512
    if (len(mbr) != 512 or mbr[-2:] != b"\x55\xaa" or sectors >= START
            or struct.unpack_from("<Q", mbr, 0x5c) != (1,)
            or struct.unpack_from("<QHH", core, 500) != (2, sectors - 1, 0x820)):
        raise ValueError("Unexpected GRUB BIOS image layout")
    # Replace the entire partition table. GRUB's boot.img can contain nonzero
    # bytes in the three unused 16-byte slots that look like other partitions.
    struct.pack_into("<B3sB3sII48x", mbr, 446, 0x80, b"\x20\x21\x00", 0x83, b"\xfe\xff\xff",
                     START, DISK_MB * 2048 - START)
    return mbr + core


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def assemble():
    configure()
    output = Path("/output")
    output.mkdir()
    disk = Path("/debian.raw")
    with disk.open("xb") as stream:
        stream.write(boot_sectors())
        stream.truncate(DISK_MB * 1048576)
    blocks = (disk.stat().st_size - START * 512) // 4096
    run("mke2fs", "-q", "-t", "ext4", "-b", "4096", "-F", "-m", "0", "-L", "REEF_ROOT",
        "-d", ROOT, "/root.ext4", str(blocks))
    run("e2fsck", "-fn", "/root.ext4")
    run("dd", "if=/root.ext4", "of=/debian.raw", "bs=1M", "seek=1", "conv=sparse,notrunc", "status=none")
    archive = output / "trixie-amd64.tar.gz"
    run("tar", "--format=gnu", "--sparse", "--numeric-owner", "-C", "/", "-czf", archive, disk.name)
    manifest = {"version": 1, "disk_mb": DISK_MB, "image_sha256": sha256(disk), "archive_sha256": sha256(archive)}
    (output / "manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="ascii")
    disk.unlink()
    Path("/root.ext4").unlink()


if __name__ == "__main__":
    assemble()
