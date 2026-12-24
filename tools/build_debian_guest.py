#!/usr/bin/env python3
"""Build a reusable Debian 13 amd64 guest disk on a separate, trusted Linux host."""

import argparse
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile


SOURCE = Path(__file__).resolve().parents[1] / "reef"
CAPABILITY_FILES = (
    "__init__.py", "capabilities/__init__.py", "capabilities/contracts.py",
    "capabilities/_impl/__init__.py", "capabilities/_impl/session.py",
    "capabilities/_impl/workspace.py",
)
PACKAGES = (
    "apt", "ca-certificates", "linux-image-amd64", "initramfs-tools", "grub2-common",
    "grub-pc-bin", "e2fsprogs", "zstd", "systemd-sysv", "systemd-resolved", "dbus", "udev", "kmod", "python3",
)
GUEST_FILES = {
    "etc/machine-id": "",
    "etc/hostname": "reef\n",
    "etc/hosts": "127.0.0.1 localhost\n127.0.1.1 reef\n::1 localhost ip6-localhost\n",
    "etc/fstab": "LABEL=REEF_ROOT / ext4 defaults 0 1\n",
    "etc/initramfs-tools/modules": "virtio_pci\nvirtio_blk\next4\n",
    "etc/modules-load.d/reef.conf": "qemu_fw_cfg\nvirtio_net\n",
    "boot/grub/grub.cfg": """set timeout=0
menuentry 'Debian GNU/Linux' {
    linux /vmlinuz root=LABEL=REEF_ROOT rw
    initrd /initrd.img
}
""",
    "etc/systemd/network/10-reef.network": """[Match]
Driver=virtio_net

[Network]
DHCP=ipv4
""",
    "etc/systemd/system/reef-guest.service": """[Unit]
Description=REEF guest serial dispatcher
After=systemd-modules-load.service

[Service]
User=root
Delegate=yes
ExecStart=/usr/bin/python3 -I -B /opt/reef/guest_runtime.py
Restart=no

[Install]
WantedBy=multi-user.target
""",
}


def guest_sources():
    """One guest Python inventory for installation and offline qualification."""
    return {"/opt/reef/guest_runtime.py": (SOURCE / "core/_impl/guest_runtime.py").read_bytes(),
            **{"/opt/reef-source/reef/" + name: (SOURCE / name).read_bytes() for name in CAPABILITY_FILES}}


def write_overlay(path):
    """Ship only guest Python sources and fixed configuration, never a host tree."""
    files = {name: content.encode() for name, content in GUEST_FILES.items()}
    files.update({name.lstrip("/"): data for name, data in guest_sources().items()})
    with tarfile.open(path, "x") as archive:
        for name, data in files.items():
            entry = tarfile.TarInfo(name)
            entry.mode = 0o644
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))


def build_image(output, *, disk_mb=20480):
    """Publish a fresh sparse raw disk only after bootstrap and GRUB installation."""
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise RuntimeError("Use a non-root Linux builder with mmdebstrap unshare support")
    if type(disk_mb) is not int or not 32 <= disk_mb <= 1048576:
        raise ValueError("Invalid disk size in MiB")
    output = Path(output).absolute()
    if output.parent.resolve(strict=True) != output.parent or os.path.lexists(output):
        raise ValueError("Use a new output file under a canonical directory")

    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        directory = Path(temp)
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": temp, "LANG": "C.UTF-8",
               "LIBGUESTFS_BACKEND": "direct", "DEBIAN_FRONTEND": "noninteractive"}
        write_overlay(directory / "reef.tar")
        subprocess.run([
            "mmdebstrap", "--mode=unshare", "--variant=minbase", "--architectures=amd64",
            "--format=tar", "--include=" + ",".join(PACKAGES),
            # Remove mmdebstrap's host data before writing any guest blocks.
            '--customize-hook=rm -f "$1"/etc/hostname "$1"/etc/resolv.conf '
            '"$1"/etc/.resolv.conf.systemd-resolved.bak "$1"/run/systemd/resolve/stub-resolv.conf',
            "trixie", "system.tar", "deb https://deb.debian.org/debian trixie main",
            "deb https://deb.debian.org/debian trixie-updates main",
            "deb https://deb.debian.org/debian-security trixie-security main",
        ], env=env, cwd=directory, check=True)

        disk = directory / "guest.raw"
        with disk.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.truncate(disk_mb * 1048576)
        # The appliance sees just this disk. Boot by filesystem label so its
        # temporary /dev/sda name need not match the member VM's virtio bus.
        subprocess.run([
            "guestfish", "--format=raw", "-a", disk.name, "--",
            "run", ":", "part-disk", "/dev/sda", "mbr",
            ":", "part-set-bootable", "/dev/sda", "1", "true",
            ":", "mkfs", "ext4", "/dev/sda1",
            ":", "set-label", "/dev/sda1", "REEF_ROOT",
            ":", "mount", "/dev/sda1", "/",
            ":", "tar-in", "system.tar", "/", "xattrs:true",
            ":", "tar-in", "reef.tar", "/",
            ":", "mkdir-p", "/var/lib/dbus",
            ":", "rm-f", "/var/lib/dbus/machine-id",
            ":", "ln-s", "/etc/machine-id", "/var/lib/dbus/machine-id",
            ":", "ln-s", "../run/systemd/resolve/stub-resolv.conf", "/etc/resolv.conf",
            ":", "command", "/usr/bin/systemctl --root=/ --no-reload enable "
                            "systemd-networkd systemd-resolved reef-guest.service",
            ":", "command", "/usr/bin/env PATH=/usr/sbin:/usr/bin:/sbin:/bin /usr/sbin/update-initramfs -u -k all",
            ":", "command", "/usr/bin/test -s /vmlinuz",
            ":", "command", "/usr/bin/test -s /initrd.img",
            ":", "command", "/usr/sbin/grub-install --target=i386-pc /dev/sda",
            ":", "sync", ":", "umount-all", ":", "shutdown",
        ], env=env, cwd=directory, check=True)
        with disk.open("rb") as stream:
            stream.seek(510)
            if stream.read(2) != b"\x55\xaa" or disk.stat().st_size != disk_mb * 1048576:
                raise ValueError("Invalid raw disk size or missing MBR signature")
            os.fsync(stream.fileno())
        os.link(disk, output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New raw disk, outside the repository")
    parser.add_argument("--disk-mb", type=int, default=20480, help="Guest disk size in MiB")
    args = parser.parse_args()
    print(build_image(args.output, disk_mb=args.disk_mb))
