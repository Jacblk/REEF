"""Read-only Reef setup inventory. Run with /usr/bin/python3 -I -B after host-key pinning."""

import base64
import grp
import hashlib
import json
import os
import pwd
import socket
import stat
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
EXPECTED_BOOT = "55496689-b93a-4d71-8a00-9730dbb465c5"
PROVENANCE = "76a71e7588e3c02d456bc7b1d71bab8793fedbc1e346979696fa4ab135529b61"
B_DIGEST = "7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999"
STOCK = Path("/var/lib/reef-g2b/boot", PROVENANCE)
B_STORE = Path("/var/lib/reef-g2c-dual/boot", B_DIGEST)
CG = Path("/sys/fs/cgroup/system.slice")
ROLES = ("reef-g2c-a", "reef-g2c-b")


def stamp():
    return {"new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(),
            "reef_monotonic_ns": time.monotonic_ns()}


def bounded_text(path, limit=4096):
    with Path(path).open("rb") as stream:
        content = stream.read(limit+1)
    if len(content) > limit:
        raise ValueError("text exceeds read bound")
    return content.decode("ascii").strip()


def check(fn, *args):
    try:
        return {"status": "observed", "value": fn(*args)}
    except (FileNotFoundError, KeyError) as exc:
        return {"status": "not_found", "detail": str(exc)[:250]}
    except (OSError, ValueError, subprocess.SubprocessError, LookupError) as exc:
        return {"status": "unknown", "error": type(exc).__name__, "detail": str(exc)[:250]}


def host_fingerprint():
    fields = bounded_text("/etc/ssh/ssh_host_ed25519_key.pub").split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519":
        raise ValueError("unexpected host public-key format")
    digest = hashlib.sha256(base64.b64decode(fields[1], validate=True)).digest()
    return "SHA256:"+base64.b64encode(digest).decode().rstrip("=")


def info(st):
    return {"type_mode": stat.filemode(st.st_mode), "uid": st.st_uid, "gid": st.st_gid,
            "device": st.st_dev, "inode": st.st_ino, "bytes": st.st_size}


def path_info(path):
    path = Path(path)
    st = path.lstat()
    row = {"path": str(path), **info(st)}
    if stat.S_ISLNK(st.st_mode):
        row["symlink_target"] = os.readlink(path)
    if stat.S_ISCHR(st.st_mode):
        row["rdev_major_minor"] = [os.major(st.st_rdev), os.minor(st.st_rdev)]
    row["effective_access_reef_admin"] = {k: os.access(path, f, effective_ids=True)
                                          for k, f in (("read", os.R_OK), ("write", os.W_OK),
                                                       ("execute_or_search", os.X_OK))}
    return row


def digest_file(path, expected=None):
    path = Path(path)
    resolved = path.resolve(strict=True)
    # Bind bytes to the opened inode, then check both names again.
    fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as src:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 256*1024**2:
            raise ValueError("unexpected type or size")
        h = hashlib.sha256()
        size = 0
        while block := src.read(256*1024):
            h.update(block)
            size += len(block)
            if size > st.st_size:
                raise ValueError("file grew while hashing")
        def signature(v):
            return (v.st_dev, v.st_ino, v.st_size, v.st_mtime_ns, v.st_ctime_ns)
        if size != st.st_size or not all(signature(v) == signature(st)
                for v in (os.fstat(fd), path.stat(), resolved.lstat())):
            raise ValueError("file identity or contents changed during hash")
    row = {"path": str(path), "resolved_path": str(resolved), **info(st), "sha256": h.hexdigest(),
           "root_owned_and_mode_blocks_group_other_write": st.st_uid == 0 and not bool(st.st_mode & 0o022)}
    if expected is not None:
        row.update(expected_sha256=expected, matches_expected=h.hexdigest() == expected)
    return row


def group(name):
    record = grp.getgrnam(name)
    if len(record.gr_mem) > 128:
        raise ValueError("group exceeds membership output bound")
    return {"name": record.gr_name, "gid": record.gr_gid, "listed_members": sorted(record.gr_mem)}


def account(name):
    record = pwd.getpwnam(name)
    ids = sorted(set(os.getgrouplist(name, record.pw_gid)))
    if len(ids) > 128:
        raise ValueError("account exceeds group output bound")
    return {"name": record.pw_name, "uid": record.pw_uid, "primary_gid": record.pw_gid,
            "home": record.pw_dir, "shell": record.pw_shell, "group_ids": ids}


def member_checks(accounts, groups):
    result = {}
    for name in ROLES:
        observed = [r.get("value") for r in (accounts[name], groups[name], groups["kvm"])]
        if any(r is None for r in observed):
            result[name] = {"status": "unknown", "reason": "Required account/group readback missing."}
            continue
        a, primary, kvm = observed
        result[name] = {"status": "observed", "nonroot": a["uid"] > 0 and a["primary_gid"] > 0,
                        "dedicated_primary": a["primary_gid"] == primary["gid"] != kvm["gid"],
                        "nologin_shell": a["shell"] in ("/usr/sbin/nologin", "/sbin/nologin"),
                        "only_primary_and_kvm_in_grouplist": set(a["group_ids"]) == {primary["gid"], kvm["gid"]},
                        "foreign_explicit_primary_group_members": sorted(set(primary["listed_members"])-{name})}
    result["scope"] = "Exact NSS names and getgrouplist. Other users sharing a primary GID, effective service credentials, sudo/polkit, capabilities and ACL-based authority require separate readbacks."
    return result


def systemd_version():
    p = subprocess.run(["/usr/bin/systemctl", "--version"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3, check=True,
                       env={"LC_ALL": "C", "PATH": "/usr/bin:/usr/sbin"}, cwd="/")
    if len(p.stdout)+len(p.stderr) > 8192:
        raise ValueError("version output exceeds bound")
    return p.stdout.decode("ascii").strip()


def proposed_cgroups():
    found = []
    with os.scandir(CG) as entries:
        for i, entry in enumerate(entries):
            if i >= 4096 or len(found) >= 64:
                raise ValueError("cgroup enumeration exceeds bound")
            if entry.name.startswith("reef-g2c-") and entry.name.endswith(".service"):
                found.append({"leaf": entry.name, "events": check(bounded_text, Path(entry.path)/"cgroup.events")})
    return sorted(found, key=lambda x: x["leaf"])


def main():
    out = {"started": stamp(), "timezone": "America/New_York"}
    gate = out["identity"] = {
        "hostname": socket.gethostname(), "boot_id": check(bounded_text, "/proc/sys/kernel/random/boot_id"),
        "public_key_fingerprint": check(host_fingerprint), "resuid": list(os.getresuid()),
        "uid_name": check(lambda: pwd.getpwuid(os.geteuid()).pw_name),
        "expected_reef_boot": EXPECTED_BOOT, "expected_public_key_fingerprint": PIN}
    if not (gate["hostname"] == "reef-core-01" and gate["boot_id"].get("value") == EXPECTED_BOOT
            and gate["public_key_fingerprint"].get("value") == PIN and gate["resuid"] == [1000]*3
            and gate["uid_name"].get("value") == "reef-admin"):
        out["status"] = "stopped at identity gate"
        print(json.dumps(out))
        return 2
    accounts = out["accounts"] = {n: check(account, n) for n in ROLES}
    groups = out["groups"] = {n: check(group, n) for n in (*ROLES, "kvm")}
    out["membership_checks"] = member_checks(accounts, groups)
    out["files"] = {str(p): check(digest_file, p, digest) for p, digest in [
        (Path("/usr/bin/qemu-system-x86_64"), None), (STOCK/"provenance.json", PROVENANCE),
        (STOCK/"vmlinuz", "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"),
        (STOCK/"initramfs.cpio", "1ae1dbcacde22adeab2ec3505675cf4b1ee9b1f980cec7955dc83f21940f63c0"),
        (B_STORE/"b-initramfs.cpio", B_DIGEST)]}
    paths = ["/run", "/run/reef-g2c", "/var/lib", "/var/lib/reef-g2c-dual",
             "/var/lib/reef-g2c-dual/boot", B_STORE, STOCK, "/dev/kvm", "/usr/sbin/nologin",
             "/usr/bin/systemd-sysusers", "/usr/bin/systemctl", "/usr/bin/systemd-run"]
    out["paths"] = {str(p): check(path_info, p) for p in paths}
    out["systemctl_version"] = check(systemd_version)
    out["proposed_service_leaves"] = check(proposed_cgroups)
    legacy = CG/"reef-g2b-resources.service/habitat"
    out["legacy_leaves"] = {name: {f: check(bounded_text, legacy/name/f)
                                   for f in ("cgroup.events", "pids.current", "cgroup.procs")}
                            for name in ("workload", "observer")}
    out["scope"] = "Point-in-time NSS, pinned boot material, metadata and named cgroup observations as reef-admin. A not_found result applies to the exact lookup. Other process scopes and future grant/account availability remain unverified."
    out["ended"] = stamp()
    out["status"] = "collected"
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
