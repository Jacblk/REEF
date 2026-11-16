"""Read the named outer Ubuntu guest. Invoke on the pinned SSH connection with python3 -I -B -."""

import base64
import grp
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import socket
import stat
import subprocess
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone


HOST = "reef-core-01"
USER = "reef-admin"
PUBLIC_KEY = Path("/etc/ssh/ssh_host_ed25519_key.pub")
ARCHIVED_ISO = Path("/home/reef-admin/reef-lab/iso/ubuntu-26.04.1-live-server-amd64.iso")
FINGERPRINT = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
# VMware uuid.bios in the archived Reef branch.json. SMBIOS UUID byte order
# differs by firmware version for the first three fields.
VMX_UUID_BYTES = bytes.fromhex("56 4d 50 52 1a 02 c2 dc 72 dd d2 74 02 16 e9 5b")
DMI = Path("/sys/class/dmi/id")
CONFIG = "configuration readback"
RUNTIME = "runtime observation"


def text_file(path):
    return Path(path).read_text(encoding="utf-8").strip()


def account(uid):
    return pwd.getpwuid(uid).pw_name


def group(gid):
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return None


def public_fingerprint():
    # Discard the public-key comment. Only the encoded public blob is hashed.
    kind, blob, *_ = PUBLIC_KEY.read_bytes().split()
    if kind != b"ssh-ed25519":
        raise ValueError("unexpected public key type")
    digest = hashlib.sha256(base64.b64decode(blob, validate=True)).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def cpu_info():
    records = []
    for section in text_file("/proc/cpuinfo").split("\n\n"):
        fields = dict((k.strip(), v.strip()) for k, sep, v in
                      (line.partition(":") for line in section.splitlines()) if sep)
        if "processor" in fields:
            records.append(fields)
    if not records:
        raise ValueError("no processor records")
    flags = [r["flags"].split() for r in records if r.get("flags", "").strip()]
    complete = len(flags) == len(records)
    svm = sum("svm" in values for values in flags) if flags else None
    vmx = sum("vmx" in values for values in flags) if flags else None
    return {
        "logical_processors": len(records),
        "models": sorted({r["model name"] for r in records if "model name" in r}),
        "processor_records_with_flags": len(flags),
        "processor_records_without_flags": len(records) - len(flags),
        "observed_with_svm_flag": svm, "observed_with_vmx_flag": vmx,
        "with_svm_flag": svm if complete else None, "with_vmx_flag": vmx if complete else None,
        "probe_affinity_cpu_count": len(os.sched_getaffinity(0)),
    }


def memory_info():
    values = {}
    for line in text_file("/proc/meminfo").splitlines():
        key, _, rest = line.partition(":")
        if key in {"MemTotal", "MemAvailable"}:
            value, unit = rest.split()
            if unit != "kB":
                raise ValueError("unexpected meminfo unit")
            values[key + "_bytes"] = int(value) * 1024
    if len(values) != 2:
        raise ValueError("missing meminfo fields")
    return values


def decode_mount_path(value):
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def storage_for(directory):
    path = Path(directory).resolve(strict=True)
    device = path.stat().st_dev
    major_minor = f"{os.major(device)}:{os.minor(device)}"
    matches = []
    for line in text_file("/proc/self/mountinfo").splitlines():
        meta, _, details = line.partition(" - ")
        fields = meta.split()
        mount = Path(decode_mount_path(fields[4]))
        if fields[2] == major_minor and path.is_relative_to(mount):
            matches.append((len(mount.parts), int(fields[0]), mount, details.split()))
    if not matches:
        raise ValueError("no matching mount for scoped path")
    _, _, mount, details = max(matches, key=lambda entry: entry[:2])
    fs = os.statvfs(path)
    block = fs.f_frsize or fs.f_bsize
    source = decode_mount_path(details[1])
    return {
        "path": str(path), "mount": str(mount), "major_minor": major_minor,
        "filesystem": details[0], "local_device": source if source.startswith("/dev/") else None,
        "capacity_bytes": fs.f_blocks * block, "used_bytes": (fs.f_blocks - fs.f_bfree) * block,
        "free_bytes": fs.f_bfree * block, "available_to_caller_bytes": fs.f_bavail * block,
        "total_inodes": fs.f_files, "free_inodes": fs.f_ffree,
        "available_to_caller_inodes": fs.f_favail,
    }


def root_block_chain():
    device = os.stat("/").st_dev
    root = Path(f"/sys/dev/block/{os.major(device)}:{os.minor(device)}").resolve(strict=True)
    pending, seen, result = [root], set(), []
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if len(seen) > 32:
            raise ValueError("root block chain exceeds readback bound")
        if (node / "partition").is_file():
            backing = [node.parent]
        else:
            backing = sorted(p.resolve(strict=True) for p in (node / "slaves").iterdir())
        result.append({"device": node.name, "major_minor": text_file(node / "dev"),
                       "size_bytes": int(text_file(node / "size")) * 512,
                       "backing_devices": [p.name for p in backing]})
        pending.extend(backing)
    return result


def kvm_device():
    try:
        dev = os.stat("/dev/kvm")
    except FileNotFoundError:
        return {"present": False}
    return {"present": True, "character_device": stat.S_ISCHR(dev.st_mode),
            "mode": oct(stat.S_IMODE(dev.st_mode)), "owner_uid": dev.st_uid,
            "group_gid": dev.st_gid, "group": group(dev.st_gid),
            "effective_read": os.access("/dev/kvm", os.R_OK, effective_ids=True),
            "effective_write": os.access("/dev/kvm", os.W_OK, effective_ids=True)}


def qemu_package():
    query = subprocess.run(
        ["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Abbrev}\t${Version}", "qemu-system-x86"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", timeout=3, check=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
    )
    state, version = query.stdout.split("\t", 1)
    return {"package": "qemu-system-x86", "dpkg_status": state.strip(), "version": version.strip()}


def archived_iso_metadata():
    # Pin each named directory without following links. Never open the ISO itself.
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as directories:
        fd = os.open("/", flags)
        directories.callback(os.close, fd)
        for name in ARCHIVED_ISO.parts[1:-1]:
            fd = os.open(name, flags, dir_fd=fd)
            directories.callback(os.close, fd)
        entry = os.stat(ARCHIVED_ISO.name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISREG(entry.st_mode):
        raise ValueError("archived ISO entry is not a regular file")
    return {"regular_file": True, "size_bytes": entry.st_size, "mtime_ns": entry.st_mtime_ns,
            "mode": oct(stat.S_IMODE(entry.st_mode)), "owner_uid": entry.st_uid,
            "group_gid": entry.st_gid}


def main():
    rows = []

    def add(group_name, field, status, value, source, note=""):
        rows.append(dict(group=group_name, field=field, status=status, value=value,
                         source=source, note=note))

    def observe(group_name, field, status, source, read, note=""):
        try:
            value = read()
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            add(group_name, field, "unknown", None, source, f"{type(error).__name__}. {note}".strip())
            return None
        add(group_name, field, status, value, source, note)
        return value

    def identify(field, source, read, valid):
        value = observe("target", field, RUNTIME, source, read)
        if value is None:
            return None
        if valid(value):
            return True
        rows[-1].update(status="conflict", note="Value differs from the scoped Reef binding.")
        return False

    def finish(identity_match):
        print(json.dumps({"identity_match": identity_match, "observations": rows}, ensure_ascii=True))

    host_ok = identify("hostname", "gethostname(2)", socket.gethostname, lambda h: h == HOST)
    user_ok = identify("probe_account", "getuid/geteuid and passwd lookup",
                       lambda: {"uid": os.getuid(), "euid": os.geteuid(),
                                "user": account(os.getuid()), "effective_user": account(os.geteuid())},
                       lambda u: u["uid"] == u["euid"] != 0 and u["user"] == u["effective_user"] == USER)
    if not (host_ok and user_ok):
        finish(False)
        return
    key_ok = identify("ssh_ed25519_public_fingerprint", str(PUBLIC_KEY),
                      public_fingerprint, lambda fp: fp == FINGERPRINT)
    if not key_ok:
        finish(False)
        return
    bios_ok = identify("smbios_uuid", str(DMI / "product_uuid"),
                       lambda: str(uuid.UUID(text_file(DMI / "product_uuid"))),
                       lambda value: value in {str(uuid.UUID(bytes=VMX_UUID_BYTES)),
                                               str(uuid.UUID(bytes_le=VMX_UUID_BYTES))})
    if bios_ok is False:
        finish(False)
        return
    if bios_ok is None:
        rows[-1]["note"] += (
            " The guest hostname, login and archived SSH public-key fingerprint match. "
            "Together with the controller's transport pin these identify the SSH readback. "
            "The current guest-to-VMX BIOS UUID link remains independently unconfirmed."
        )

    observe("target", "ubuntu_release", CONFIG, "/etc/os-release or /usr/lib/os-release",
            lambda: {k: v for k, v in platform.freedesktop_os_release().items()
                     if k in {"ID", "VERSION_ID", "PRETTY_NAME"}})
    uname = os.uname()
    add("target", "running_kernel", RUNTIME,
        {"system": uname.sysname, "release": uname.release, "machine": uname.machine}, "uname(2)")
    for field in ("sys_vendor", "product_name"):
        observe("hosting", "guest_dmi_" + field, CONFIG, str(DMI / field),
                lambda field=field: text_file(DMI / field), "Guest-visible firmware identity.")
    add("hosting", "physical_host", "unknown", None, "outer guest visibility",
        "Bind physical host OS, CPU, RAM and Workstation build using separate host evidence.")
    observe("kernel", "guest_cpu", RUNTIME, "/proc/cpuinfo and sched_getaffinity(2)", cpu_info,
            "Observed counts cover only processors reporting flags. Whole-guest counts are null "
            "when flag coverage is incomplete. Hardware acceleration was not exercised.")
    observe("storage", "guest_memory", RUNTIME, "/proc/meminfo", memory_info,
            "Guest-visible usable RAM and sampled availability. Compare to configured VM RAM separately.")
    for field, directory in (("root", "/"), ("account_home", "/home/reef-admin"),
                             ("tmp", "/tmp"), ("var_tmp", "/var/tmp"), ("system_log", "/var/log")):
        observe("storage", field, RUNTIME, f"stat/statvfs {directory} and /proc/self/mountinfo",
                lambda directory=directory: storage_for(directory),
                "Shared device capacities count once. Free space is a sample, not a reservation.")
    observe("storage", "root_block_chain", CONFIG, "root st_dev and /sys/dev/block",
            root_block_chain, "Guest block devices only. Sparse VMDK growth and physical headroom need host evidence.")
    observe("kernel", "kvm_device", RUNTIME, "stat and access(W_OK/R_OK) on /dev/kvm", kvm_device,
            "Access is scoped to this SSH process. No open, ioctl or launch.")
    modules = {"kvm", "kvm_amd", "kvm_intel"}
    observe("kernel", "loaded_kvm_modules", RUNTIME, "/proc/modules",
            lambda: sorted({line.split()[0] for line in text_file("/proc/modules").splitlines()} & modules),
            "Only listed loadable modules. Built-in support may have no entry.")
    observe("kernel", "qemu_package", CONFIG, "dpkg-query -W qemu-system-x86", qemu_package,
            "Package database record only.")
    observe("kernel", "archived_iso_metadata", CONFIG, str(ARCHIVED_ISO), archived_iso_metadata,
            "Checked only the archived path using directory-relative file metadata.")
    add("kernel", "iso_verified_origin_and_digest", "unknown", None, str(ARCHIVED_ISO),
        "Origin and content digest have not been verified for this file.")
    add("kernel", "inner_image_and_effective_acceleration", "unknown", None, "G2-a scope",
        "Child execution from the named image and effective acceleration remain unverified.")
    observe("control", "probe_groups", RUNTIME, "getegid/getgroups and group lookup",
            lambda: {"effective_gid": os.getegid(),
                     "groups": [{"gid": gid, "name": group(gid)}
                                for gid in sorted(set(os.getgroups()) | {os.getegid()})]},
            "Effective SSH session membership. Production Core, Agent and launcher grants are unbound.")

    def cgroup_path():
        for line in text_file("/proc/self/cgroup").splitlines():
            if line.startswith("0::/"):
                path = Path(line[3:])
                if ".." not in path.parts:
                    return str(path)
        raise ValueError("no local unified cgroup path")

    scope = observe("control", "ssh_cgroup", RUNTIME, "/proc/self/cgroup", cgroup_path)
    if scope:
        # Only walk ancestors of our own ssh session. Never enumerate other scopes or PIDs.
        base = Path("/sys/fs/cgroup")
        path = base / scope.lstrip("/")
        for cur in (path, *path.parents):
            if not cur.is_relative_to(base):
                break
            for setting in ("cgroup.controllers", "cgroup.subtree_control", "cpu.max",
                            "memory.max", "pids.max", "io.max"):
                leaf = cur / setting
                observe("control", "ssh_scope_setting", CONFIG, str(leaf),
                        lambda leaf=leaf: text_file(leaf),
                        "Current SSH hierarchy only. No workload or limit challenge.")
    add("control", "observation_clocks", RUNTIME,
        {"utc": datetime.now(timezone.utc).isoformat(), "monotonic_ns": time.monotonic_ns()},
        "guest UTC and monotonic clocks", "Guest-local sample. Cross-layer clock alignment is unverified.")
    add("control", "guest_external_stop", "unknown", None, "G2-a scope",
        "SSH observes the outer guest. Independent child stop and its authority were not exercised.")
    finish(True)


if __name__ == "__main__":
    main()
