"""Assemble the multi-user Core Debian package from the reviewed release and a pinned guest."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.release.manifest import BASE, GUEST_IMAGE_SHA256, encoded, git, manifest, sha256

TOOLS = ("reef_account_service.py", "reef_desktop_bridge.py", "reef_maintenance.py", "setup_reef_access.py")
CONTROL = """Package: reef-core
Version: {version}
Architecture: amd64
Section: net
Priority: optional
Maintainer: Jacblk <299012456+Jacblk@users.noreply.github.com>
Homepage: https://github.com/Jacblk/REEF
Depends: python3 (>= 3.11), python3-tk, passwd, ca-certificates, e2fsprogs, tar, gzip, coreutils
Recommends: qemu-system-x86, seabios
Suggests: openssh-server, systemd (>= 254)
Description: Reef Core server with local maintenance and a managed SSH bridge
 Run the Linux host for the Reef Remote clients. Includes a verified offline
 Debian guest template, the local operator GUI and optional account tools.
 Managed access requires separate setup on a configured OpenSSH host.
"""
DESKTOP = """[Desktop Entry]
Type=Application
Name=Reef Maintenance
Name[zh_CN]=Reef 本机维护
Comment=Manage a local Reef Core as its Linux owner
Comment[zh_CN]=使用运行 Core 的 Linux 账户管理本机服务
Exec=/usr/bin/reef-maintenance
TryExec=/usr/bin/reef-maintenance
Icon=reef-core
Terminal=false
Categories=System;
"""
CORE = """#!/bin/sh
set -eu
umask 077
exec /usr/bin/python3 -IB -c 'import runpy, sys
sys.path.insert(0, "/usr/lib/reef-core")
runpy.run_module("reef.core", run_name="__main__", alter_sys=True)' "$@"
"""
MAINTENANCE = """#!/bin/sh
set -eu
umask 077
if [ "$#" -eq 0 ] && [ -d "$HOME/.reef-server/core" ]; then
    set -- --root "$HOME/.reef-server/core"
fi
exec /usr/bin/python3 -IB /usr/lib/reef-core/tools/reef_maintenance.py "$@"
"""
ACCESS = """#!/bin/sh
exec /usr/bin/python3 -IB /usr/lib/reef-core/tools/setup_reef_access.py "$@"
"""
SERVE = """#!/bin/sh
set -eu
if [ "$#" -ne 0 ]; then
    echo 'Run reef-core-serve without arguments for the default profile or reef-core --help for other options.' >&2
    exit 2
fi
if [ ! -S /run/reef-access/accounts.sock ] || [ ! -d /run/reef-access/core ]; then
    echo 'Check managed SSH setup and reef-accounts.service. See /usr/share/reef-core/README.Debian.' >&2
    exit 1
fi
exec /usr/bin/reef-core --root "$HOME/.reef-server/core" serve \\
    --socket /run/reef-access/core/control.sock --socket-mode 0660 \\
    --account-socket /run/reef-access/accounts.sock
"""


def checked(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Incorrect SHA-256 for {path}")
    return path


def write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data.encode() if isinstance(data, str) else data)
    path.chmod(mode)


def prepare_guest(original, target):
    """Repair only the pinned release disk, preserving its GNU sparse map."""
    metadata = json.loads(checked(original / "manifest.json", BASE["manifest_sha256"]).read_bytes())
    source = checked(original / "trixie-amd64.tar.gz", BASE["guest_archive_sha256"])
    with tarfile.open(source, "r:gz") as bundle:
        disk = bundle.next()
        if (not disk or disk.name != "debian.raw" or not disk.isfile()
                or disk.size != metadata["disk_mb"] * 1048576
                or (disk.sparse is not None and (not disk.sparse or disk.sparse[0][0] != 0 or disk.sparse[0][1] < 512))):
            raise ValueError("Unexpected baseline guest layout")
        # The first extent contains the entire MBR. Keep the tar headers,
        # including extended sparse headers, and all other disk bytes intact.
        offset = disk.offset_data + 462
    target.mkdir()
    archive = target / source.name
    with (gzip.open(source, "rb") as src, archive.open("xb") as output,
          gzip.GzipFile(filename="", mode="wb", fileobj=output, compresslevel=6, mtime=0) as dst):
        dst.write(src.read(offset))
        unused = 3 * 16
        src.read(unused)
        dst.write(bytes(unused))
        shutil.copyfileobj(src, dst, 1048576)
    with tarfile.open(archive, "r:gz") as bundle, bundle.extractfile(bundle.next()) as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != GUEST_IMAGE_SHA256:
            raise ValueError("Unexpected repaired guest image")
    metadata.update(image_sha256=GUEST_IMAGE_SHA256, archive_sha256=sha256(archive))
    write(target / "manifest.json", json.dumps(metadata, sort_keys=True) + "\n")


def build(previous, output, work):
    record = manifest()
    revision = record["application_commit"]
    if output.name != record["artifacts"]["linux-amd64-core"]:
        raise ValueError("Unexpected output name")

    def source(name):
        return git("show", revision + ":" + name)

    epoch = str(record["source_date_epoch"])
    os.environ["SOURCE_DATE_EPOCH"] = epoch
    os.umask(0o022)
    root = work / "deb"
    lib = root / "usr/lib/reef-core"
    doc = root / "usr/share/doc/reef-core"
    for name in git("ls-tree", "-r", "--name-only", revision, "--", "reef").decode().splitlines():
        if name.endswith(".py") and name != "reef/_build.py":
            write(lib / name, source(name))
    for name in TOOLS:
        write(lib / "tools" / name, source("tools/" + name))
    write(lib / "tools/__init__.py", b"")
    write(lib / "REVISION", revision + "\n")
    write(lib / "reef/_build.py", f'COMMIT = "{revision}"\nMODIFIED = False\n')
    write(lib / "RELEASE.json", encoded(record))

    # Reuse the pinned Debian filesystem and its notices, never the old application.
    subprocess.run(["dpkg-deb", "-x", checked(previous, BASE["sha256"]), work / "baseline"], check=True)
    original = work / "baseline/opt/Reef/resources"
    prepare_guest(original / "guest", lib / "guest")
    notices = (original / "THIRD_PARTY_NOTICES.md").read_bytes()
    # The first 4521 bytes were the project's own notice file at v0.2.1.
    if hashlib.sha256(notices[:4521]).hexdigest() != "d83aa003a25117c6bdd224868afb266f494ffd885924b71c3c0b6e8b432edb5f":
        raise ValueError("Unexpected baseline notices")
    write(doc / "copyright", source("LICENSE") + b"\n" + source("THIRD_PARTY_NOTICES.md") + notices[4521:])
    # Keep first-use help available even on systems that exclude /usr/share/doc.
    help_dir = root / "usr/share/reef-core"
    write(help_dir / "README.Debian", source("tools/release/README.Debian")
          .replace(b"@VERSION@", record["version"].encode("ascii")).replace(b"@COMMIT@", revision.encode("ascii")))
    (doc / "README.Debian").symlink_to("../../reef-core/README.Debian")
    for name in ("managed-ssh.md", "habitat-operations.md", "core-habitats.md", "desktop-entry-points.md",
                 "desktop-service.md", "model-authentication.md"):
        write(help_dir / name, source("docs/" + name))
    write(root / "usr/share/applications/reef-maintenance.desktop", DESKTOP)
    write(root / "usr/share/icons/hicolor/scalable/apps/reef-core.svg", source("desktop/icon.svg"))
    for name, script in {"reef-core": CORE, "reef-setup-access": ACCESS, "reef-maintenance": MAINTENANCE,
                         "reef-core-serve": SERVE, "reef-core-init": source("tools/release/init_server.py")}.items():
        write(root / "usr/bin" / name, script, 0o755)
    files = sorted(path for path in root.rglob("*") if path.is_file())
    size = sum((path.stat().st_size + 1023) // 1024 for path in files)
    write(root / "DEBIAN/control", f"Installed-Size: {size}\n" + CONTROL.format(version=record["debian_version"]))
    for path in [root, *root.rglob("*")]:
        os.utime(path, (int(epoch), int(epoch)), follow_symlinks=False)
    # The dominant payload is already compressed. Avoid recompressing it.
    subprocess.run(["dpkg-deb", "--build", "--root-owner-group", "-Znone", root, output], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_deb", type=Path)
    parser.add_argument("directory", type=Path, help="Output directory outside the checkout")
    options = parser.parse_args()
    options.directory.mkdir(exist_ok=True, parents=True)
    output = options.directory / manifest()["artifacts"]["linux-amd64-core"]
    if os.path.lexists(output):
        parser.error("Choose an unused output path")
    with TemporaryDirectory() as work:
        build(options.previous_deb, output, Path(work))


if __name__ == "__main__":
    main()
