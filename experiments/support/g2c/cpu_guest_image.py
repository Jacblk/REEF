"""Create a RAM-only CPU exercise image from a verified dual-Habitat image."""

import argparse
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASE_HASHES = {
    "1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0",
    "7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999",
}
BUSYBOX_SHA256 = "df12634c17fcdca839ae5dc47d7627b7558511f7645de7c99ccf097a0f28ed5b"
NAMES = ("bin", "dev", "proc", "dev/console", "dev/ttyS0", "bin/busybox", "init", "TRAILER!!!")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def members(data):
    """Index a hash-checked newc without extracting any filesystem paths."""
    result = {}
    offset = 0
    while offset < len(data):
        header = data[offset:offset + 110]
        if len(header) != 110 or header[:6] != b"070701":
            raise ValueError("Invalid newc header")
        fields = [int(header[n:n + 8], 16) for n in range(6, 110, 8)]
        size = fields[6]
        name_end = offset + 110 + fields[11]
        name = data[offset + 110:name_end - 1].decode("ascii")
        begin = (name_end + 3) & ~3
        end = begin + size
        if data[name_end - 1:name_end] != b"\0" or end > len(data) or name in result:
            raise ValueError("Invalid or duplicate member")
        result[name] = fields, data[begin:end]
        offset = (end + 3) & ~3
        if name == "TRAILER!!!":
            if any(data[offset:]):
                raise ValueError("Unexpected bytes after trailer")
            return result
    raise ValueError("Missing newc trailer")


def build(base, init):
    base_digest = sha(base)
    if base_digest not in BASE_HASHES:
        raise ValueError("Unknown base image SHA-256")
    source = members(base)
    if sha(source["bin/busybox"][1]) != BUSYBOX_SHA256:
        raise ValueError("Unexpected BusyBox member")
    if not init.startswith(b"#!/bin/busybox sh\n") or b"\r" in init or not init.endswith(b"\n"):
        raise ValueError("Invalid CPU guest init source")
    parts = []
    for index, name in enumerate(NAMES, 1):
        fields, contents = source[name]
        fields = list(fields)
        if name == "init":
            contents = init
        fields[0] = 0 if name == "TRAILER!!!" else index
        fields[6] = len(contents)
        header = b"070701" + "".join(f"{v:08x}" for v in fields).encode() + name.encode() + b"\0"
        parts.extend((header, bytes(-len(header) % 4), contents, bytes(-len(contents) % 4)))
    packed = b"".join(parts)
    verified = members(packed)
    if tuple(verified) != NAMES or verified["init"][1] != init or sha(verified["bin/busybox"][1]) != BUSYBOX_SHA256:
        raise ValueError("Repacked newc differs from its sources")
    report = {"base_sha256": base_digest, "busybox_sha256": BUSYBOX_SHA256,
              "init_sha256": sha(init), "image_sha256": sha(packed), "image_bytes": len(packed)}
    return packed, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    with args.base.open("rb") as stream:
        base = stream.read(3 * 1024 * 1024 + 1)
    packed, report = build(base, (HERE / "cpu_guest_init.sh").read_bytes())
    with args.out.open("xb") as stream:
        stream.write(packed)
    if sha(args.out.read_bytes()) != report["image_sha256"]:
        raise ValueError("Written image digest differs")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
