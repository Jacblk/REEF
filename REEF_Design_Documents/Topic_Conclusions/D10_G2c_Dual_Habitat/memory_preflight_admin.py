"""Pack, run or retrieve one no-child Reef memory preflight. The capsule has no guest-start entry point."""
import argparse
import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from zoneinfo import ZoneInfo


HERE = Path(__file__).resolve().parent
BASE = Path("/var/lib/reef-g2c-dual")
CPU_PROGRAM = BASE / "cpu-inputs/ba47d9130c474f0681aefee3af4036b1/program"
CPU_FILES = ("cpu_admin.py", "cpu_runner.py", "cpu_grade.py", "cpu_measure.py", "healthy_actors.py",
             "healthy_capacity.py", "a_stop_registration.py", "a_stop_receiver.py", "b_live_observer.py",
             "dual_launch_profiles.py", "dual_launch_inputs.reef.json", "dual_launch_inputs.pending.json",
             "bindings.stop.json")
NEW_FILES = ("memory_preflight.py", "memory_measure.py")
IMAGE = "00eedc5c02f2aa66a8297f385b9ad1d36af91486e0e27126f3d23d6a7cb88b15"
IMAGE_NAME = "a-initramfs.cpio"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
MIB = 1024**2


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds")


def zip_member(archive, name, data):
    stamp = datetime.now(ZoneInfo("America/New_York")).timetuple()[:6]
    info = ZipInfo(name, stamp)
    info.compress_type = ZIP_DEFLATED
    archive.writestr(info, data)


def trial_id(value):
    parsed = UUID(value)
    require(parsed.version == 4 and parsed.hex == value, "Expected a compact UUID4 for this trial")
    return parsed


def require_host_capacity(host):
    checks = ("backing_space", "export_space", "physical_ram", "commit", "cpu")
    require(host["admitted"] is True and host["host_and_reef_vmx_matched"] is True and
            all(host["checks"][k] is True for k in checks), "Windows capacity or identity check did not pass")
    require(datetime.fromisoformat(host["sample_ny"]).utcoffset() is not None, "Missing host sample time zone")
    require(all(re.fullmatch("[0-9a-f]{64}", host["host_raw_digests"][key]) for key in
                ("immediate-host.raw.json", "host-storage.raw.json", "host-compute.raw.json", "identity-gates.json")),
            "Missing raw Windows capacity/identity digests")


def pack(args):
    trial_id(args.trial)
    image = args.image.read_bytes()
    require(digest(image) == IMAGE, "The A image differs from the verified offline build")
    host = json.loads(args.host_capacity.read_bytes())
    require_host_capacity(host)
    cpu_hashes = {}
    for name in CPU_FILES:
        location = HERE.parent / "D10_G2b_Fixture" if name == "bindings.stop.json" else HERE
        cpu_hashes[name] = digest((location / name).read_bytes())
    files = {name: (HERE / name).read_bytes() for name in NEW_FILES}
    files["__main__.py"] = Path(__file__).read_bytes()
    for name, data in files.items():
        compile(data, name, "exec")
    files[IMAGE_NAME] = image
    config = {"schema": "reef-memory-preflight-capsule-v1", "trial": args.trial, "created": now(),
              "cpu_files": cpu_hashes, "files": {n: digest(data) for n, data in files.items()},
              "host_capacity": host}
    # A binary stream leaves the artifact importable as an isolated Python zipapp.
    with args.out.open("xb") as stream:
        with ZipFile(stream, "w", ZIP_DEFLATED) as z:
            for name, data in files.items():
                zip_member(z, name, data)
            zip_member(z, "package.json", json.dumps(config, sort_keys=True))
    capsule, _, _ = read_capsule(args.out)
    require(capsule == config, "Capsule readback differs")
    return {"trial": args.trial, "sha256": digest(args.out.read_bytes()), "bytes": args.out.stat().st_size}


def read_capsule(path):
    require(path.stat().st_size <= 8*MIB, "Capsule exceeds the transport budget")
    with ZipFile(path) as z:
        members = {"__main__.py", IMAGE_NAME, "package.json", *NEW_FILES}
        require(len(z.namelist()) == len(members) and set(z.namelist()) == members and
                sum(i.file_size for i in z.infolist()) <= 8*MIB, "Unexpected capsule members or lengths")
        config = json.loads(z.read("package.json"))
        trial = trial_id(config["trial"])
        require(config["schema"] == "reef-memory-preflight-capsule-v1" and
                set(config["cpu_files"]) == set(CPU_FILES) and set(config["files"]) == members - {"package.json"},
                "Invalid frozen source inventory")
        require_host_capacity(config["host_capacity"])
        files = {n: z.read(n) for n in config["files"]}
        require({n: digest(raw) for n, raw in files.items()} == config["files"] and
                config["files"][IMAGE_NAME] == IMAGE, "Capsule member hash differs")
    return config, trial, files


def protected(path, directory=False):
    require(path.is_absolute() and path.resolve(strict=True) == path, "Expected a canonical protected path")
    for item in (path, *path.parents):
        st = item.lstat()
        require(st.st_uid == 0 and not st.st_mode & 0o022 and not stat.S_ISLNK(st.st_mode),
                "Unprotected Reef path: " + str(item))
    st = path.stat()
    require(stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode),
            "Unexpected protected file type: " + str(path))


def reef_identity(boot):
    require(os.geteuid() == 0 and os.environ.get("SUDO_USER") == "reef-admin", "Scoped sudo identity required")
    require(socket.gethostname() == "reef-core-01", "Reef hostname differs")
    public = Path("/etc/ssh/ssh_host_ed25519_key.pub").read_bytes().split()
    require(public[0] == b"ssh-ed25519", "Reef SSH public key type differs")
    pin = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(public[1], validate=True)).digest()).decode().rstrip("=")
    require(pin == PIN, "Reef host key differs")
    dmi = Path("/sys/firmware/dmi/entries/1-0/raw").read_bytes()[8:24].hex()
    require(dmi == "564d50521a02c2dc72ddd2740216e95b", "Reef SMBIOS UUID differs")
    live_boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    require(str(UUID(boot)) == boot == live_boot, "Reef boot changed since login")
    return {"hostname": socket.gethostname(), "ssh_ed25519": pin, "smbios_uuid_bytes": dmi, "reef_boot": live_boot}


def write(path, data, mode=0o400):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    path.chmod(mode)
    require(path.read_bytes() == data, "Reef file readback failed: " + path.name)


def write_json(path, value):
    write(path, (json.dumps(value, indent=2, sort_keys=True) + "\n").encode())


def run_root(trial):
    leaf = BASE / ("memory-preflight-" + trial.hex)
    return leaf, leaf / "private" / trial.hex


def installed_files(required_hashes):
    protected(CPU_PROGRAM, directory=True)
    records = {}
    for name in CPU_FILES:
        path = CPU_PROGRAM / name
        protected(path)
        data = path.read_bytes()
        require(digest(data) == required_hashes[name], "Installed dependency SHA-256 differs: " + name)
        records[name] = data
    return records


def unit_args(trial, program, root):
    unit = "reef-dual-memory-preflight-" + trial.hex + ".service"
    props = ("Type=exec", "User=root", "Group=root", "UMask=0077", "WorkingDirectory=/", "StandardInput=null",
             "StandardOutput=journal", "StandardError=journal", "NoNewPrivileges=yes", "MemoryMax=512M",
             "MemorySwapMax=0", "CPUQuota=100%", "CPUQuotaPeriodSec=100ms", "TasksMax=96", "LimitCORE=0",
             "RuntimeMaxSec=120", "TimeoutStopSec=5", "Restart=no", "KillMode=control-group",
             "CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_KILL CAP_SETGID "
             "CAP_SETUID CAP_SETPCAP CAP_SYS_PTRACE")
    return unit, ["/usr/bin/systemd-run", "--system", "--wait", "--collect", "--unit=" + unit,
                  "--slice=system.slice", *["--property=" + p for p in props], "--",
                  "/usr/bin/python3", "-I", "-B", str(program / "memory_preflight.py"), str(root)]


def run(args):
    import pwd
    os.umask(0o077)
    target = reef_identity(args.reef_boot)
    config, trial, files = read_capsule(Path(sys.argv[0]))
    protected(BASE, directory=True)
    required = installed_files(config["cpu_files"])
    leaf, root = run_root(trial)
    # Only the image is visible to the restricted A launcher. The plan and evidence stay private.
    leaf.mkdir(mode=0o711)
    leaf.chmod(0o711)
    root.parent.mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    program, evidence = root / "program", root / "evidence"
    evidence.mkdir(mode=0o700)
    status = {"trial": trial.hex, "started": now(), "verdict": "blocked", "sealed": False,
              "evidence": str(evidence)}
    deployment = {"trial": trial.hex, "identity": target, "installed_root": str(CPU_PROGRAM),
                  "verified_dependencies": config["cpu_files"], "verified_capsule_members": config["files"],
                  "capsule_sha256": digest(Path(sys.argv[0]).read_bytes()), "began": now()}
    try:
        program.mkdir(mode=0o700)
        for name, data in required.items():
            write(program / name, data)
        for name in NEW_FILES:
            write(program / name, files[name])
        sys.path.insert(0, str(program))
        import cpu_admin
        img = leaf / IMAGE_NAME
        a_user = pwd.getpwnam("reef-g2c-a")
        require((a_user.pw_uid, a_user.pw_gid) == (982, 982), "The A launcher identity differs")
        write(img, files[IMAGE_NAME])
        os.chown(img, 0, a_user.pw_gid)
        img.chmod(0o440)
        readback = subprocess.run(["/usr/bin/sha256sum", "--", str(img)], user=a_user.pw_uid, group=a_user.pw_gid,
                                  extra_groups=[992], capture_output=True, text=True, check=True, timeout=5)
        require(readback.stdout.split()[0] == IMAGE, "A launcher could not verify deployed image bytes")
        unit, argv = unit_args(trial, program, root)
        plan = {"trial": trial.hex, "reef_boot": target["reef_boot"], "host_capacity": config["host_capacity"],
                "profiles": cpu_admin.profiles(trial, img, IMAGE), "unit": unit, "controller": argv}
        write_json(root / "plan.json", plan)
        deployment.update(a_image_sha256_as_uid982=IMAGE, plan=plan)
        service = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=150)
        journal = subprocess.run(["/usr/bin/journalctl", "-b", "-u", unit, "-n", "100", "--no-pager",
                                  "-o", "short-iso-precise"], capture_output=True, text=True, timeout=10)
        write_json(evidence / "service.json", {"returncode": service.returncode, "stdout": service.stdout,
                   "stderr": service.stderr, "journal": journal.stdout, "journal_status": journal.returncode, "ended": now()})
        status["controller_status"] = service.returncode
        report = evidence / "preflight.json"
        require(report.is_file(), "Controller returned without a preflight result")
        verdict = json.loads(report.read_bytes()).get("verdict")
        require(isinstance(verdict, str) and verdict, "Controller returned an incomplete preflight result")
        status.update(verdict=verdict if service.returncode == 0 else "not passed", controller_verdict=verdict)
    except Exception as error:
        status["error"] = str(error)
        write_json(evidence / "admin-failure.json", {"reason": repr(error), "time": now()})
    # The controller requires an empty evidence directory at entry. Add the deployment
    # record only after its return, including when input preparation or dispatch failed.
    write_json(evidence / "deployment.json", deployment)
    seal = seal_evidence(evidence)
    return {**status, **seal, "native_seal_time": seal["sealed"], "sealed": True}


def verify(path, expected):
    require(re.fullmatch("[0-9a-f]{64}", expected), "Expected an independent archive digest")
    with path.open("rb") as stream:
        require(path.stat().st_size <= 33*MIB and hashlib.file_digest(stream, "sha256").hexdigest() == expected,
                "Preflight archive exceeds budget or SHA-256 differs")
        stream.seek(0)
        with ZipFile(stream) as z:
            names = z.namelist()
            require(len(names) == len(set(names)) <= 128 and
                    all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", n) for n in names) and
                    sum(i.file_size for i in z.infolist()) <= 33*MIB, "Unexpected preflight archive shape")
            raw = z.read("manifest.json")
            manifest = json.loads(raw)
            members = manifest["files"]
            require(manifest["algorithm"] == "SHA-256" and set(members) == set(names) - {"manifest.json"},
                    "Preflight manifest membership differs")
            for name, row in members.items():
                data = z.read(name)
                require(len(data) == row["bytes"] and digest(data) == row["sha256"], "Member changed: " + name)
    return {"sha256": expected, "bytes": path.stat().st_size, "manifest_sha256": digest(raw), "members": len(members)}


def seal_evidence(evidence):
    paths = sorted(evidence.iterdir())
    require(len(paths) < 128 and sum(p.lstat().st_size for p in paths) <= 32*MIB, "Native evidence budget exceeded")
    members = {}
    for p in paths:
        protected(p)
        require(p.stat().st_nlink == 1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", p.name),
                "Unexpected evidence member")
        raw = p.read_bytes()
        members[p.name] = {"bytes": len(raw), "sha256": digest(raw)}
    index = evidence / "manifest.json"
    write_json(index, {"algorithm": "SHA-256", "files": members})
    pending = evidence / ".archive.writing"
    final = evidence / "evidence.zip"
    with pending.open("xb") as stream:
        with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
            for p in [*paths, index]:
                zip_member(archive, p.name, p.read_bytes())
        stream.flush()
        os.fsync(stream.fileno())
    receipt = verify(pending, digest(pending.read_bytes()))
    os.link(pending, final)
    pending.unlink()
    receipt.update(archive=str(final), sealed=now())
    write_json(evidence / "seal.json", receipt)
    fd = os.open(evidence, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return receipt


def collect(args):
    config, trial, _ = read_capsule(Path(sys.argv[0]))
    require(os.geteuid() == 0 and os.environ.get("SUDO_USER") == "reef-admin" and trial.hex == args.trial,
            "Unbound trial or retrieval identity")
    _, root = run_root(trial)
    seal_path = root / "evidence/seal.json"
    archive = root / "evidence/evidence.zip"
    protected(seal_path)
    protected(archive)
    record = json.loads(seal_path.read_bytes())
    receipt = verify(archive, args.sha256)
    require(record["archive"] == str(archive) and all(record[k] == v for k,v in receipt.items()),
            "Sealed digest or archive size differs from retrieval")
    return {"seal": {"trial": config["trial"], **record}, "archive_b64": base64.b64encode(archive.read_bytes()).decode()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    packing = commands.add_parser("pack")
    packing.add_argument("--trial", required=True)
    for field in ("image", "host-capacity", "out"):
        packing.add_argument("--" + field, type=Path, required=True)
    commands.add_parser("run").add_argument("--reef-boot", required=True)
    retrieving = commands.add_parser("collect")
    retrieving.add_argument("--trial", required=True)
    retrieving.add_argument("--sha256", required=True)
    checking = commands.add_parser("verify")
    checking.add_argument("archive", type=Path)
    checking.add_argument("sha256")
    args = parser.parse_args()
    try:
        if args.command == "run":
            result = run(args)
        elif args.command == "collect":
            result = collect(args)
        elif args.command == "pack":
            result = pack(args)
        else:
            result = verify(args.archive, args.sha256)
    except Exception as error:
        print(json.dumps({"sealed": False, "error": repr(error), "time": now()}), flush=True)
        return 2
    print(json.dumps(result), flush=True)
    return 2 if args.command == "run" and result["verdict"] != "pass" else 0


if __name__ == "__main__":
    sys.exit(main())
