"""Extract the pinned Reef transfer or seal and independently verify this private run."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import zipfile


MANIFEST = "archive-manifest.json"
MIB = 1024 * 1024


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def record(data):
    return {"bytes": len(data), "sha256": digest(data)}


def check_type(path, directory):
    st = path.lstat()
    good = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    require(good and not getattr(st, "st_file_attributes", 0) & 0x400, "Unexpected link or type: " + str(path))
    return st


def validate_name(name):
    parts = name.split("/")
    for part in parts:
        require(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", part) and not part.endswith(".")
                and not re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:[.].*)?", part, re.I),
                "Unsafe member name: " + repr(name))
    return PurePosixPath(*parts)


def raw(path, cap):
    st = check_type(path, False)
    require(st.st_size <= cap, "File exceeds its bound: " + str(path))
    with path.open("rb") as handle:
        data = handle.read(cap + 1)
    require(len(data) == st.st_size, "File size changed: " + str(path))
    return data


def read_transfer(root):
    session = json.loads(raw(root / "session.json", MIB))
    data = raw(root / "reef-transfer.zip", 48 * MIB)
    require(len(data) == session["bytes"] and digest(data) == session["archive_sha256"],
            "Session-to-transfer size or SHA-256 mismatch")
    payload = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = z.infolist()
        require(len(entries) <= 256 and sum(m.file_size for m in entries) <= 49 * MIB,
                "Oversized Reef transfer")
        spellings = {}
        files = set()
        for entry in entries:
            name = entry.filename
            path = validate_name(name)
            require(name == "process.json" or (len(path.parts) > 1 and path.parts[0] == "reef"),
                    "Unexpected transfer member: " + name)
            require(not entry.is_dir() and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG)
                    and not entry.flag_bits & 1 and entry.file_size <= 17 * MIB, "Invalid transfer member: " + name)
            for part in (*reversed(path.parents), path):
                key = str(part).casefold()
                require(spellings.setdefault(key, str(part)) == str(part), "Ambiguous path: " + name)
            require(name not in files, "Duplicate transfer member: " + name)
            files.add(name)
            payload[name] = z.read(entry)
        for name in files:
            require(all(str(parent) not in files for parent in PurePosixPath(name).parents),
                    "Transfer file shadows a directory: " + name)
    require("process.json" in payload and json.loads(payload["process.json"])["exit"] == session["runner_exit"],
            "Process receipt missing or exit mismatch")
    return session, payload


def loose_files(root):
    files = {}
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=raise_error):
        directory = Path(directory)
        check_type(directory, True)
        for sub in dirs:
            check_type(directory / sub, True)
        for name in names:
            path = directory / name
            rel = path.relative_to(root).as_posix()
            validate_name(rel)
            check_type(path, False)
            files[rel] = path
    return files


def raise_error(error):
    raise error


def materialize(root, payload, extract):
    existing = loose_files(root)
    extras = {p for p in existing if p == "process.json" or p.startswith("reef/")} - set(payload)
    require(not extras, "Unexpected loose Reef files: " + str(sorted(extras)))
    for name, data in payload.items():
        path = root / name
        if name in existing:
            require(raw(path, 17 * MIB) == data, "Loose file differs from transfer: " + name)
        else:
            require(extract, "Missing loose file: " + name)
    if extract:
        for name, data in payload.items():
            if name in existing:
                continue
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:
                handle.write(data)
            require(raw(path, 17 * MIB) == data, "Exclusive extraction readback failed: " + name)


def sealed_inputs(root):
    sealed = json.loads(raw(root / "sealed-inputs.json", MIB))
    inputs = {**sealed["sources"], sealed.get("config_file", "ssh-healthy.conf"): sealed["config_sha256"],
              "experiment.json": sealed["plan_sha256"]}
    for name, expected in inputs.items():
        require(validate_name(name).name == name and digest(raw(root / name, MIB)) == expected,
                "Bound source/configuration SHA-256 mismatch: " + name)


def publish(path, data):
    if path.exists():
        require(raw(path, len(data)) == data, "Existing output differs: " + str(path))
    else:
        with path.open("xb") as handle:
            handle.write(data)


def verify_zip(root, archive, manifest_bytes, files, outputs):
    require({name for name in loose_files(root) if name not in outputs} == set(files),
            "Loose payload membership changed")
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        require(len(names) == len(files) + 1 and set(names) == set(files) | {MANIFEST} and
                z.read(MANIFEST) == manifest_bytes, "Final archive membership or manifest mismatch")
        for name, entry in files.items():
            member = z.read(name)
            require(entry == record(member) and member == raw(root / name, 64 * MIB),
                    "Archive/manifest/loose file mismatch: " + name)


def seal(root, session):
    sealed_inputs(root)
    plan = json.loads(raw(root / "experiment.json", MIB))
    branch = {"healthy only": "healthy", "guest panic": "panic"}[plan["tested_branch"]]
    archive_name = f"G2c-{branch}-stop.zip"
    sidecar = f"G2c-{branch}-stop.sha256"
    outputs = {archive_name, MANIFEST, sidecar}
    loose = {n: p for n, p in sorted(loose_files(root).items()) if n not in outputs}
    require(len(loose) <= 512 and sum(p.stat().st_size for p in loose.values()) <= 192 * MIB,
            "Unexpected loose evidence volume")
    files = {n: record(raw(p, 64 * MIB)) for n, p in loose.items()}
    manifest = (json.dumps({"algorithm": "SHA-256", "transfer_sha256": session["archive_sha256"],
                            "files": files}, indent=2, sort_keys=True) + "\n").encode()
    publish(root / MANIFEST, manifest)
    archive = root / archive_name
    if not archive.exists():
        # A failed ZIP build cannot publish a partial final ZIP.
        with io.BytesIO() as buffer:
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
                for name, path in loose.items():
                    z.write(path, name)
                z.writestr(MANIFEST, manifest)
            verify_zip(root, buffer, manifest, files, outputs)
            with tempfile.TemporaryDirectory(dir=root) as temp:
                staged = Path(temp) / archive_name
                staged.write_bytes(buffer.getbuffer())
                os.link(staged, archive)
    check_type(archive, False)
    verify_zip(root, archive, manifest, files, outputs)
    checksum = digest(raw(archive, 200 * MIB))
    publish(root / sidecar, (checksum + "  " + archive_name + "\n").encode())
    return {"archive": str(archive), "sha256": checksum, "payloads": len(files),
            "manifest_sha256": digest(manifest), "verified_members": len(files) + 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--extract", action="store_true")
    mode.add_argument("--seal", action="store_true")
    args = parser.parse_args()
    root = args.evidence.absolute()
    check_type(root, True)
    session, payload = read_transfer(root)
    materialize(root, payload, args.extract)
    result = {"transfer_sha256": session["archive_sha256"], "verified_members": len(payload)}
    if args.seal:
        result = seal(root, session)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
