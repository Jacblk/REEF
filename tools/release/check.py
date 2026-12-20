"""Verify build metadata, attributions and staged distributions without starting a service."""

import argparse
from email.parser import BytesParser
import gzip
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import zipfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.release.manifest import BASE, DESKTOP, ROOT, encoded, fields, identity, manifest, sha256
from tools.release.package_core import TOOLS


def same(observed, expected, label):
    if observed != expected:
        raise ValueError(f"Missing or mismatched {label}")


def stamp(source):
    return {"COMMIT": source["commit"], "MODIFIED": source["modified"]}


def check_package(names, read, source):
    expected = {path.relative_to(ROOT).as_posix() for path in (ROOT / "reef").rglob("*.py")} | {"reef/_build.py"}
    same(sorted(names), sorted(expected), "installed Python package")
    same(fields(read("reef/_build.py")), stamp(source), "installed revision")
    for name in expected - {"reef/_build.py"}:
        same(read(name), (ROOT / name).read_bytes(), name)


def check_sdist(path, source):
    with tarfile.open(path, "r:gz") as archive:
        prefix = "reef-" + source["version"].replace("-dev.", ".dev") + "/"
        names = [item.name.removeprefix(prefix) for item in archive if item.isfile()]

        def read(name):
            with archive.extractfile(prefix + name) as stream:
                return stream.read()

        check_package((name for name in names if name.startswith("reef/")), read, source)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            same(read(name), (ROOT / name).read_bytes(), name)


def check_wheel(path, source):
    with zipfile.ZipFile(path) as package:
        metadata, = (name for name in package.namelist() if name.endswith(".dist-info/METADATA"))
        message = BytesParser().parsebytes(package.read(metadata))
        same(message["Name"], "reef", "wheel name")
        same(message["Version"], source["version"].replace("-dev.", ".dev"), "wheel version")
        same(message["License-Expression"], "MIT", "wheel license")
        check_package((name for name in package.namelist() if name.startswith("reef/")), package.read, source)
        for item in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            data = package.read(metadata.removesuffix("METADATA") + "licenses/" + item)
            same(data, (ROOT / item).read_bytes(), item)


def check_desktop(source):
    build = DESKTOP / "build"
    lock = json.loads((DESKTOP / "package-lock.json").read_bytes())["packages"]
    graph = json.loads((build / "desktop.cdx.json").read_bytes())
    same(graph["bomFormat"], "CycloneDX", "desktop inventory")
    same(graph["metadata"]["component"]["version"], source["version"], "inventory version")
    expected = {(row.get("name") or folder.split("node_modules/")[-1], row["version"])
                for folder, row in lock.items() if folder and not row.get("dev")}
    same({(row["name"], row["version"]) for row in graph["components"]}, expected, "production dependencies")
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text("utf-8")
    licenses = (build / "DEPENDENCY_LICENSES.txt").read_text("utf-8").splitlines()
    for name in lock[""]["dependencies"]:
        version = lock["node_modules/" + name]["version"]
        if name != "ssh2" and f"### {name} {version} (" not in notices:
            raise ValueError(f"Missing central notice for {name}")
        if f"{name}@{version}" not in licenses:
            raise ValueError(f"Missing license for {name}")
    same(json.loads((DESKTOP / "dist-electron/build.json").read_bytes()), source, "Electron revision")
    same(fields((build / "_build.py").read_bytes()), stamp(source), "local Core revision")


def check_guest(folder, *, disk_mb=20480, tar_sha256=None):
    """Read the sparse disk as a bounded stream. Never extract or boot it."""
    image = json.loads((folder / "manifest.json").read_bytes())
    same(image["version"], 1, "guest manifest version")
    same(image["disk_mb"], disk_mb, "guest size")
    archive = folder / "trixie-amd64.tar.gz"
    same(sha256(archive), image["archive_sha256"], "compressed guest")
    if tar_sha256 is not None:
        digest = hashlib.sha256()
        with gzip.open(archive, "rb") as stream:
            while data := stream.read(1048576):
                if stream.tell() > 512 * 1048576:
                    raise ValueError("Oversized pinned guest tar")
                digest.update(data)
        same(digest.hexdigest(), tar_sha256, "guest tar")
    with tarfile.open(archive, mode="r:gz") as bundle:
        member = bundle.next()
        if not member or not member.isfile() or member.name != "debian.raw" or member.size != disk_mb * 1048576:
            raise ValueError("Unexpected guest archive layout")
        with bundle.extractfile(member) as stream:
            start = stream.read(512)
            same(start[510:], b"\x55\xaa", "guest boot signature")
            same(struct.unpack_from("<B3xB3xII", start, 446),
                 (0x80, 0x83, 2048, member.size // 512 - 2048), "guest Linux partition")
            same(start[462:510], bytes(48), "unused guest partitions")
            digest = hashlib.sha256(start)
            while data := stream.read(1048576):
                digest.update(data)
            same(digest.hexdigest(), image["image_sha256"], "uncompressed guest")
        if bundle.next() is not None:
            raise ValueError("Unexpected guest archive member")
    return image["image_sha256"]


def check_python(folder, source, tools):
    installed = (path.relative_to(folder).as_posix() for path in (folder / "reef").rglob("*") if path.is_file())
    check_package(installed, lambda name: (folder / name).read_bytes(), source)
    for tool in tools:
        name = Path("tools") / tool
        same((folder / name).read_bytes(), (ROOT / name).read_bytes(), name)


def check_combined(folder, source):
    check_python(folder, source, ("reef_local_setup.py", "reef_desktop_bridge.py"))
    build = DESKTOP / "build"
    guest = (build / "debian-notices.md").read_bytes()
    if b"/usr/share/doc/grub-pc-bin/copyright" not in guest:
        raise ValueError("Missing Debian guest notices")
    same((folder / "THIRD_PARTY_NOTICES.md").read_bytes(), (ROOT / "THIRD_PARTY_NOTICES.md").read_bytes() + guest,
         "combined attribution")
    same((folder / "guest/manifest.json").read_bytes(), (build / "guest/manifest.json").read_bytes(),
         "installed guest manifest")
    check_guest(folder / "guest")


def check_deb(path):
    record = manifest()
    revision = record["application_commit"]
    same(path.name, record["artifacts"]["linux-amd64-core"], "Debian filename")
    for key, value in {"Package": "reef-core", "Version": record["debian_version"], "Architecture": "amd64"}.items():
        same(subprocess.check_output(["dpkg-deb", "-f", path, key]).decode().strip(), value, key)
    with TemporaryDirectory() as temp:
        root = Path(temp)
        subprocess.run(["dpkg-deb", "-R", path, root], check=True)
        same([p.name for p in (root / "DEBIAN").iterdir()], ["control"], "Debian control files")
        lib = root / "usr/lib/reef-core"
        same((lib / "REVISION").read_text().strip(), revision, "Core revision")
        same((lib / "RELEASE.json").read_bytes(), encoded(record), "release manifest")
        same(check_guest(lib / "guest", tar_sha256=record["packaged_tar_sha256"]),
             record["packaged_image_sha256"], "packaged guest image")
        check_python(lib, identity(), TOOLS)
        for name in ("reef-core", "reef-core-init", "reef-core-serve", "reef-setup-access", "reef-maintenance"):
            if not os.access(root / "usr/bin" / name, os.X_OK):
                raise ValueError(f"Missing command {name}")
        readme = (root / "usr/share/reef-core/README.Debian").read_text("utf-8")
        for item in (revision, record["version"], BASE["debian_sources_sha256"], BASE["debian_sources_url"]):
            if item not in readme:
                raise ValueError("Incomplete package source references")
        notices = (root / "usr/share/doc/reef-core/copyright").read_bytes()
        for body in ((ROOT / "LICENSE").read_bytes(), (ROOT / "THIRD_PARTY_NOTICES.md").read_bytes(),
                     b"/usr/share/doc/grub-pc-bin/copyright"):
            if body not in notices:
                raise ValueError("Incomplete Debian copyright file")


def inventory(directory):
    record = manifest()
    expected = set(record["artifacts"].values())
    same({p.name for p in directory.iterdir()}, expected, "four staged package names")
    record["sha256"] = {name: sha256(directory / name) for name in sorted(expected)}
    (directory / "RELEASE.json").write_bytes(encoded(record))
    lines = [f"{digest}  {name}\n" for name, digest in record["sha256"].items()]
    lines.append(f"{sha256(directory / 'RELEASE.json')}  RELEASE.json\n")
    (directory / "SHA256SUMS").write_bytes("".join(lines).encode("ascii"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--sdist", type=Path)
    parser.add_argument("--deb", type=Path)
    parser.add_argument("--desktop", action="store_true")
    clients = parser.add_mutually_exclusive_group()
    clients.add_argument("--remote-resources", type=Path, help="Extracted remote client's resources folder")
    clients.add_argument("--combined-resources", type=Path, help="Extracted Linux desktop resources folder")
    parser.add_argument("--inventory", type=Path, help="Write checksums for the four inspected packages")
    args = parser.parse_args()
    source = identity()
    if args.sdist:
        check_sdist(args.sdist, source)
    if args.wheel:
        check_wheel(args.wheel, source)
    if args.deb:
        check_deb(args.deb)
    folder = args.remote_resources or args.combined_resources
    if args.desktop or folder:
        check_desktop(source)
    if folder:
        manifest()
        mode = "combined" if args.combined_resources else "remote"
        if args.combined_resources:
            check_combined(folder, source)
        subprocess.run(["node", "scripts/check-client.cjs", mode, folder.resolve()], cwd=DESKTOP, check=True)
    if args.inventory:
        inventory(args.inventory)
    print("Verified distribution inputs", json.dumps(source))


if __name__ == "__main__":
    main()
