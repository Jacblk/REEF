#!/usr/bin/python3 -I
"""Prepare one new server profile with the bundled, verified Debian disk."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from uuid import uuid4

BASE = Path("/usr/lib/reef-core")
sys.dont_write_bytecode = True
sys.path.insert(0, str(BASE))
from reef.core import Core


def check(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Checksum mismatch for {path}")


def prepare():
    home = Path.home()
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        raise ValueError("Run as the non-root Linux account that will own Core")
    if not home.is_absolute() or home.resolve(strict=True) != home or home.stat().st_uid != os.getuid():
        raise ValueError("Use a canonical home directory owned by the Core account")
    for path in (home, *home.parents):
        info = path.stat()
        if info.st_uid not in (0, os.getuid()) or (
                info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)):
            raise ValueError(f"Check ownership and write access to {path}")
    target = home / ".reef-server"
    if os.path.lexists(target):
        raise ValueError(f"Refusing to replace {target}. Reuse your existing profile or review the directory.")
    os.umask(0o077)
    guest = BASE / "guest"
    manifest = json.loads((guest / "manifest.json").read_bytes())
    archive = guest / "trixie-amd64.tar.gz"
    check(archive, manifest["archive_sha256"])
    target.mkdir(mode=0o700)
    print("Preparing and checking the sparse 20 GiB Debian template...", flush=True)
    subprocess.run(["/usr/bin/tar", "--extract", "--gzip", "--sparse", "--no-same-owner",
                    "--no-same-permissions", "--file", archive, "--", "debian.raw"],
                   cwd=target, check=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    disk = target / "debian.raw"
    disk.chmod(0o600)
    check(disk, manifest["image_sha256"])
    profile = Core.provision(target / "core", image=disk, disk_mb=manifest["disk_mb"])
    print(f"Core profile created at {profile}", flush=True)
    operation_id = uuid4().hex
    print(f"Measuring local resources with operation {operation_id}", flush=True)
    if Core(profile).measure_resources(operation_id)["status"] != "known":
        raise ValueError("Review resource history in Reef Maintenance before admitting work.")
    print("Ready. Review the SSH setup in /usr/share/reef-core/README.Debian.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        prepare()
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as error:
        parser.error(str(error))
