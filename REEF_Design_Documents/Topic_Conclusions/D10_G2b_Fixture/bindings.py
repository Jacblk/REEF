"""Offline bindings and read-only Linux admission checks for the G2-b lifecycle."""

import base64
from contextlib import ExitStack, contextmanager
import errno
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import socket
import stat
import sys
import tempfile
import uuid


HOST = "reef-core-01"
SSH_PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
CGROOT = Path("/sys/fs/cgroup")
QEMU = Path("/usr/bin/qemu-system-x86_64")
MIB = 1024 * 1024
TEMPLATE = Path(__file__).with_name("bindings.example.json")
AUTHORITY_FIELDS = ("launcher_user", "launcher_uid", "launcher_gid", "cgroup", "scratch_parent")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_json(data):
    def unique_pairs(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "Duplicate JSON keys")
        return result
    return json.loads(data, object_pairs_hook=unique_pairs)


def load_bindings(path):
    """Validate a filled copy without contacting Reef or opening any bound path."""
    cfg = read_json(Path(path).read_bytes())
    shape = read_json(TEMPLATE.read_bytes())
    problems = []

    def inspect(value, template, field):
        if value is None or (isinstance(value, str) and value.strip().lower() in ("", "unknown")):
            problems.append(f"{field} is unknown")
        elif isinstance(template, dict):
            if not isinstance(value, dict):
                problems.append(f"{field} needs a JSON object")
                return
            for key in sorted(value.keys() - template.keys()):
                problems.append(f"unexpected {field}{key}")
            for key, example in template.items():
                inspect(value.get(key), example, f"{field}{key}" + ("." if isinstance(example, dict) else ""))

    inspect(cfg, shape, "")
    require(not problems, "Incomplete or invalid bindings: " + ", ".join(problems))
    require(cfg["outer_hostname"] == HOST and cfg["outer_ssh_fingerprint"] == SSH_PIN,
            "Outer host differs from the G2-a binding")
    for key in ("launcher_user", "kernel_release", "kernel.source", "initramfs.source"):
        parts = key.split(".")
        value = cfg[parts[0]] if len(parts) == 1 else cfg[parts[0]][parts[1]]
        require(isinstance(value, str) and value.isprintable() and len(value) <= 1024,
                f"{key} needs a printable binding")
    require(re.fullmatch(r"[A-Za-z0-9._+-]+", cfg["kernel_release"]), "Invalid kernel release")
    require(cfg["launcher_user"] not in ("root", "reef-admin"), "A dedicated launcher is required")
    require(cfg["heartbeat_host"] == "127.0.0.1", "Bind a protected loopback TCP listener on Reef")
    locations = [cfg[k] for k in ("cgroup", "scratch_parent", "launcher_authority_ref")]
    for key in ("kernel", "initramfs", "provenance_manifest"):
        item = cfg[key]
        locations.append(item["path"])
        require(isinstance(item["sha256"], str) and re.fullmatch("[0-9a-f]{64}", item["sha256"]),
                f"{key}.sha256 needs a full lowercase SHA-256")
    for value in locations:
        require(isinstance(value, str) and value.startswith("/") and not value.startswith("//")
                and str(PurePosixPath(value)) == value and ".." not in PurePosixPath(value).parts
                and value != "/" and value.isprintable(), "An absolute canonical Linux path is required")
    require(len(set(locations)) == len(locations), "Bind distinct paths for the run inputs and directories")
    integers = {
        "launcher_uid": (1, 2**32 - 2), "launcher_gid": (1, 2**32 - 2),
        "vcpus": (1, 4), "ram_mib": (32, 4096), "memory_max_mib": (64, 6144),
        "cpu_quota_us": (1000, 400000), "pids_max": (2, 1024),
        "evidence_max_bytes": (MIB, 64 * MIB), "storage_reserve_bytes": (1, 2**63 - 1),
        "heartbeat_port": (1, 65535),
    }
    for key, (lower, upper) in integers.items():
        require(type(cfg[key]) is int and lower <= cfg[key] <= upper, f"Invalid {key}")
    for key in ("boot_timeout_s", "stop_timeout_s", "cleanup_timeout_s", "idle_s",
                "sample_interval_s", "heartbeat_timeout_s"):
        value = cfg[key]
        require(type(value) in (float, int) and 0.01 <= value <= 3600 and math.isfinite(value),
                f"Invalid {key}")
    require(cfg["sample_interval_s"] <= cfg["idle_s"], "Idle observation needs a sampling interval")
    require(cfg["memory_max_mib"] > cfg["ram_mib"], "Bind overhead for QEMU above guest memory")
    return cfg


def protected_path(path, owners, *, directory=False):
    """Require stable entries, including ancestors, with no group/other write grants."""
    for entry in (path, *path.parents):
        info = entry.lstat()
        expected_type = stat.S_ISDIR if directory or entry != path else stat.S_ISREG
        require(expected_type(info.st_mode) and info.st_uid in owners and not info.st_mode & 0o022,
                f"Unsafe ownership, permissions, link or type at {entry}")
    return path


def open_input(stack, name):
    path = protected_path(Path(name), {0})
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
            f"Untrusted input {name}")
    return fd


def review_record(stack, path, expected_digest=None):
    fd = open_input(stack, path)
    with os.fdopen(os.dup(fd), "rb") as stream:
        data = stream.read(65537)
    require(len(data) <= 65536, f"Binding record exceeds its limit at {path}")
    digest = hashlib.sha256(data).hexdigest()
    require(expected_digest is None or digest == expected_digest, f"Binding record hash changed at {path}")
    record = read_json(data)
    require(isinstance(record, dict), f"Expected a binding record at {path}")
    return record, digest


def verify_launcher(cfg):
    import grp
    import pwd

    uid, gid = cfg["launcher_uid"], cfg["launcher_gid"]
    require(os.getresuid() == (uid,) * 3 and os.getresgid() == (gid,) * 3,
            "Launcher real, effective or saved IDs differ from the binding")
    user = pwd.getpwuid(uid)
    require(user.pw_name == cfg["launcher_user"] and user.pw_gid == gid and uid != 1000,
            "Expected the dedicated launcher, separate from the recorded Reef observer")
    kvm_gid = grp.getgrnam("kvm").gr_gid
    groups = set(os.getgroups()) | {gid}
    require(gid != kvm_gid and groups == {gid, kvm_gid},
            "Launcher requires its private primary group and the KVM device group only")
    require(grp.getgrgid(gid).gr_name not in {"root", "sudo", "adm", "lxd", "docker", "disk"},
            "A user-private primary group is required")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    require(all(int(status[k], 16) == 0 for k in ("CapPrm", "CapEff", "CapAmb", "CapInh")),
            "The launcher has additional Linux capabilities")
    device = Path("/dev/kvm").stat()
    require(stat.S_ISCHR(device.st_mode) and device.st_uid == 0 and device.st_gid == kvm_gid
            and stat.S_IMODE(device.st_mode) == 0o660 and os.access("/dev/kvm", os.R_OK | os.W_OK),
            "KVM device identity or launcher access differs from the binding")
    return {"name": user.pw_name, "uid": uid, "gid": gid, "groups": sorted(groups)}


def stop_grant_uuid(authority, path):
    """Read the single-run protocol from the protected grant file during admission."""
    expected_path = "/etc/reef-g2b/stop-authority.json"
    if authority.get("protocol") != "reef-g2b-single-run-v1":
        require(path != expected_path and "grant_uuid" not in authority,
                "Unrecognized stop grant protocol")
        return None
    require(path == expected_path and authority.get("hostname") == HOST
            and authority.get("socket") == "/run/reef-g2b-stop.sock",
            "Unexpected stop grant location, host or endpoint")
    tag = authority.get("grant_uuid")
    require(isinstance(tag, str), "The stop grant is missing its UUID")
    parsed = uuid.UUID(tag)
    require(str(parsed) == tag and parsed.version == 4, "Expected a canonical version-4 grant UUID")
    return tag


def check_cgroup(cfg, leaf):
    require(any(line.split()[3:5] == ["/", str(CGROOT)] and " - cgroup2 " in line
                for line in Path("/proc/self/mountinfo").read_text().splitlines()),
            "Expected the unified cgroup v2 mount at /sys/fs/cgroup")
    require(CGROOT in leaf.parents and leaf.parent != CGROOT, "Expected a dedicated delegated subtree")
    protected_path(leaf, {0}, directory=True)
    current = Path("/proc/self/cgroup").read_text().splitlines()
    paths = [line[4:] for line in current if line.startswith("0::/")]
    require(len(paths) == 1, "Cannot establish the launcher's current cgroup")
    own = CGROOT / paths[0]
    require(own.parent == leaf.parent and own != leaf, "Launch from a sibling of the target cgroup")
    for group in (leaf, leaf.parent):
        procs = group / "cgroup.procs"
        info = procs.stat()
        require(info.st_uid == cfg["launcher_uid"] and not info.st_mode & 0o022,
                f"Delegate {procs} to the dedicated UID with no group or other write permission")
        require(os.access(procs, os.W_OK), f"Missing cgroup migration grant at {procs}")
    require(not any(p.is_dir() for p in leaf.iterdir()) and
            (leaf / "cgroup.type").read_text().strip() == "domain" and
            (leaf / "cgroup.events").read_text().splitlines().count("populated 0") == 1 and
            not (leaf / "cgroup.procs").read_text().strip(), "Target cgroup is not an empty domain leaf")
    expected = {"cpu.max": f"{cfg['cpu_quota_us']} 100000",
                "memory.max": str(cfg["memory_max_mib"] * MIB),
                "memory.swap.max": "0", "pids.max": str(cfg["pids_max"])}
    actual = {}
    for name, value in expected.items():
        file = protected_path(leaf / name, {0})
        require(not os.access(file, os.W_OK), f"Launcher could change the {name} limit")
        actual[name] = file.read_text().strip()
        require(actual[name] == value, f"{file}: expected {value}, read {actual[name]}")
    return {"leaf": str(leaf), "observer": str(own), "limits": actual}


def checked_image(stack, name, cfg, provenance):
    item = cfg[name]
    entry = provenance.get(name)
    require(isinstance(entry, dict) and all(entry.get(k) == item[k] for k in ("source", "sha256")),
            f"{name} differs from the reviewed provenance manifest")
    fd = open_input(stack, item["path"])
    before = os.fstat(fd)
    require(0 < before.st_size <= 1024 * MIB, f"{name} must be a bounded direct-boot artifact")
    with os.fdopen(os.dup(fd), "rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    os.lseek(fd, 0, os.SEEK_SET)
    after = os.fstat(fd)
    require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns) and digest == item["sha256"],
            f"{name} content changed or SHA-256 differs")
    return fd, dict(item, bytes=after.st_size, inode=after.st_ino, device=after.st_dev)


@contextmanager
def prepare_run(cfg):
    """Prepare one exclusive run after active selection; evidence persists on return."""
    require(sys.platform == "linux", "Active G2-b requires the bound outer Reef system")
    import fcntl

    require(socket.gethostname() == HOST, "Outer host name differs from the Reef binding")
    public = protected_path(Path("/etc/ssh/ssh_host_ed25519_key.pub"), {0}).read_bytes().split()
    require(len(public) >= 2 and public[0] == b"ssh-ed25519", "Missing Reef host public key")
    fingerprint = base64.b64encode(hashlib.sha256(base64.b64decode(public[1], validate=True)).digest())
    require("SHA256:" + fingerprint.decode("ascii").rstrip("=") == SSH_PIN, "Reef host key differs")
    principal = verify_launcher(cfg)
    protected_path(QEMU, {0})
    require(os.access(QEMU, os.X_OK), "QEMU is not executable for the launcher")
    require(not QEMU.stat().st_mode & (stat.S_ISUID | stat.S_ISGID),
            "QEMU must be a regular unprivileged executable")
    try:
        require(not os.getxattr(QEMU, "security.capability"), "QEMU has executable capabilities")
    except OSError as error:
        if error.errno not in (errno.ENODATA, errno.ENOTSUP):
            raise
    parent = protected_path(Path(cfg["scratch_parent"]), {0, principal["uid"]}, directory=True)
    require(parent.stat().st_uid == principal["uid"] and stat.S_IMODE(parent.stat().st_mode) == 0o700,
            "The scratch parent must be mode 0700 and owned by the launcher")
    leaf = Path(cfg["cgroup"])
    with ExitStack() as stack:
        # Lock the cgroup as well as scratch so two bindings cannot select the same child scope.
        for directory in (protected_path(leaf, {0}, directory=True), parent):
            fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cg = check_cgroup(cfg, leaf)
        authority, authority_hash = review_record(stack, cfg["launcher_authority_ref"])
        require(all(authority.get(k) == cfg[k] for k in AUTHORITY_FIELDS) and
                isinstance(authority.get("review"), str) and authority["review"].strip().lower()
                not in ("", "unknown"), "Launcher and paths need a matching independent grant review")
        grant_uuid = stop_grant_uuid(authority, cfg["launcher_authority_ref"])
        manifest = cfg["provenance_manifest"]
        provenance, _ = review_record(stack, manifest["path"], manifest["sha256"])
        kernel_fd, kernel = checked_image(stack, "kernel", cfg, provenance)
        initrd_fd, initrd = checked_image(stack, "initramfs", cfg, provenance)
        require((kernel["device"], kernel["inode"]) != (initrd["device"], initrd["inode"]),
                "Kernel and initramfs refer to the same file")
        sample = os.statvfs(parent)
        free = sample.f_bavail * sample.f_frsize
        require(free >= cfg["storage_reserve_bytes"] + cfg["evidence_max_bytes"],
                "Insufficient local free space for retained evidence and the bound reserve")
        run = Path(tempfile.mkdtemp(prefix="g2b-", dir=parent))
        work = run / "work"
        work.mkdir(mode=0o700)
        preflight = {"host": HOST, "ssh_public_fingerprint": SSH_PIN, "launcher": principal,
                     "launcher_authority_sha256": authority_hash, "provenance_manifest": manifest,
                     "cgroup": cg, "local_free_bytes": free, "kernel": kernel, "initramfs": initrd,
                     "qemu": str(QEMU), "binding": cfg}
        yield {"root": run, "work": work, "cgroup": leaf, "kernel_fd": kernel_fd,
               "initrd_fd": initrd_fd, "preflight": preflight, "stop_grant_uuid": grant_uuid}


def child_setup(cgroup, expected_parent):
    """Run in the single-threaded driver's fork child, before exec of the fixed QEMU."""
    import ctypes
    import resource
    import signal

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    require(os.getppid() == expected_parent, "Launcher exited before parent-death binding")
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # Writing zero enrolls this writer, never a PID supplied by an operator.
    (Path(cgroup) / "cgroup.procs").write_text("0", encoding="ascii")
