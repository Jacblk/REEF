"""Provision the two local launch identities and the B image without starting a guest."""

import base64
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess
import time
from datetime import datetime
from zoneinfo import ZoneInfo


IMAGE_HASH = "7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999"
IMAGE_SIZE = 2198188
ROOT = Path("/var/lib/reef-g2c-dual")
BOOT = "55496689-b93a-4d71-8a00-9730dbb465c5"
PIN = "SHA256:sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
DMI = "564d50521a02c2dc72ddd2740216e95b"
SYSUSERS = b"""# Apply these two entries only after checking the proposed names on Reef.
# Numeric IDs are allocated locally and must be read back after creation.
u reef-g2c-a - "Reef Habitat A test launcher" /nonexistent /usr/sbin/nologin
u reef-g2c-b - "Reef Habitat B test launcher" /nonexistent /usr/sbin/nologin
"""
SYSUSERS_HASH = "1bcbf00d6823c0de1daa08d088510b239cfc1add58a28eed786beb63dc50c0c6"
DIR_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_DIRECTORY
SAFE_ENV = {"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}


class ProvisionFailure(RuntimeError):
    def __init__(self, receipt):
        super().__init__(receipt["error"])
        self.receipt = receipt


def require(test, message):
    if not test:
        raise ValueError(message)


def stamp():
    return {"new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(),
            "monotonic_ns": time.monotonic_ns()}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity():
    hostname = socket.gethostname()
    root_ids = list(os.getresuid())
    require(hostname == "reef-core-01" and root_ids == [0, 0, 0]
            and os.environ.get("SUDO_USER") == "reef-admin" and os.environ.get("SUDO_UID") == "1000"
            and pwd.getpwnam("reef-admin").pw_uid == 1000, "Unexpected sudo origin or hostname")
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    key = Path("/etc/ssh/ssh_host_ed25519_key.pub").read_bytes().split()
    require(len(key) >= 2 and key[0] == b"ssh-ed25519", "Unexpected SSH public key type")
    pin = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(key[1], validate=True)).digest()).decode().rstrip("=")
    with open("/sys/firmware/dmi/entries/1-0/raw", "rb") as stream:
        hdr = stream.read(24)
    require(boot == BOOT and pin == PIN and len(hdr) == 24 and hdr[0] == 1
            and hdr[1] >= 24 and hdr[8:24].hex() == DMI, "Reef boot, host key or BIOS identity changed")
    return {"hostname": hostname, "boot": boot, "ed25519": pin, "bios_uuid_bytes": DMI,
            "sudo_origin": "reef-admin", "sudo_origin_uid": 1000, "resuid": root_ids}


def metadata(path, st):
    return {"path": str(path), "mode": format(stat.S_IMODE(st.st_mode), "04o"),
            "uid": st.st_uid, "gid": st.st_gid, "device": st.st_dev, "inode": st.st_ino}


def protected(path, create=False):
    for parent in (*reversed(path.parents), path):
        created = False
        try:
            st = parent.lstat()
        except FileNotFoundError:
            if not create or parent != path:
                raise
            parent.mkdir(mode=0o755)
            created = True
            st = parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == st.st_gid == 0 and not st.st_mode & 0o022,
                "Unexpected root directory owner, type or write permissions at " + str(parent))
        if created:
            parent.chmod(0o755)
            fsync_dir(parent.parent)
    return metadata(path, path.lstat())


def fsync_dir(path):
    fd = os.open(path, DIR_FLAGS)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, data, mode):
    # The source inode is private until the complete fsynced contents are linked once.
    dfd = os.open(path.parent, DIR_FLAGS)
    try:
        fd = os.open(".", os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600, dir_fd=dfd)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
            os.link(f"/proc/self/fd/{fd}", path.name, dst_dir_fd=dfd, follow_symlinks=True)
            os.fsync(dfd)
    finally:
        os.close(dfd)


def read_protected(path, mode, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as src:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == mode
                and st.st_uid == st.st_gid == 0 and st.st_nlink == 1 and st.st_size <= limit,
                "Unexpected protected file metadata at " + str(path))
        data = src.read(limit + 1)
        after = path.lstat()
        require(len(data) == st.st_size and os.path.samestat(st, after)
                and st.st_ctime_ns == after.st_ctime_ns, "File changed during readback")
        return data, metadata(path, st)


def lookup(func, name):
    try:
        return func(name)
    except KeyError:
        return None


def account_record(role):
    name = "reef-g2c-" + role
    pw = pwd.getpwnam(name)
    gr = grp.getgrnam(name)
    groups = sorted(set(os.getgrouplist(name, pw.pw_gid)))
    require(pw.pw_name == name and gr.gr_name == name and pw.pw_uid > 0 and
            pw.pw_gid == gr.gr_gid > 0 and groups == [pw.pw_gid] and set(gr.gr_mem) <= {name}
            and all(u.pw_name == name for u in pwd.getpwall() if u.pw_gid == pw.pw_gid or u.pw_uid == pw.pw_uid)
            and pw.pw_shell == "/usr/sbin/nologin" and pw.pw_dir == "/nonexistent"
            and pw.pw_gecos == f"Reef Habitat {role.upper()} test launcher",
            "Unexpected launcher identity or additional group: " + name)
    # Keep only the lock observation. Never export shadow entries or password material.
    with open("/etc/shadow", encoding="utf-8") as src:
        locked = [line.split(":", 2)[1].startswith(("!", "*")) for line in src if line.startswith(name + ":")]
    require(locked == [True], "Launcher password is not locked: " + name)
    result = subprocess.run(["/usr/bin/sudo", "-n", "-l", "-U", name], cwd="/", env=SAFE_ENV,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=12)
    stdout = result.stdout.decode("utf-8", "replace")
    stderr = result.stderr.decode("utf-8", "replace")
    denial = f"User {name} is not allowed to run sudo on {socket.gethostname()}."
    # sudo-rs can complete a root's list query successfully with this exact
    # no-grants response. Classic sudo also uses status 1 for that outcome.
    require(result.returncode in (0, 1) and (stdout + stderr).strip() == denial,
            "Unexpected sudo policy: " + name + " " + repr((result.returncode, stdout[:256], stderr[:256])))
    return {"name": name, "uid": pw.pw_uid, "gid": pw.pw_gid, "gids": groups,
            "shell": pw.pw_shell, "home": pw.pw_dir, "home_exists": False, "password_locked": True,
            "sudo_list": {"exit": result.returncode, "stdout": stdout[:1024], "stderr": stderr[:1024]}}


def ensure_roles(receipt):
    require(not os.path.lexists("/nonexistent"), "The configured nonexistent home path already exists")
    require(os.access("/usr/sbin/nologin", os.X_OK), "Missing nologin executable")
    marker = ROOT / "launcher-setup-v1.json"
    complete = ROOT / "launcher-identities-v1.json"
    names = ["reef-g2c-a", "reef-g2c-b"]
    plan = {"purpose": "dual Habitat restricted launcher setup", "names": names,
            "bios_uuid": DMI, "host_key": PIN, "sysusers_sha256": SYSUSERS_HASH}
    observed = {n: {"account": lookup(pwd.getpwnam, n) is not None,
                    "group": lookup(grp.getgrnam, n) is not None} for n in names}
    receipt["names_before"] = observed
    if os.path.lexists(marker):
        require(json.loads(read_protected(marker, 0o600, 4096)[0]) == plan, "Conflicting setup provenance")
    else:
        require(not any(any(row.values()) for row in observed.values()) and not os.path.lexists(complete),
                "Unowned pre-existing launcher name, group or receipt")
        publish(marker, (json.dumps(plan) + "\n").encode(), 0o600)
    if not os.path.lexists(complete):
        # A retry can finish a previous partial sysusers call. Inspect existing
        # accounts before requesting any missing entries.
        for role in "ab":
            if observed["reef-g2c-"+role]["account"]:
                account_record(role)
        result = subprocess.run(["/usr/bin/systemd-sysusers", "-"], input=SYSUSERS, cwd="/",
                                env=SAFE_ENV, capture_output=True, timeout=25)
        receipt["sysusers"] = {"exit": result.returncode, "stdout": result.stdout.decode(errors="replace")[:4096],
                              "stderr": result.stderr.decode(errors="replace")[:4096]}
        require(result.returncode == 0, "systemd-sysusers failed")
    rows = {r: account_record(r) for r in "ab"}
    ids = {r: [a["uid"], a["gid"]] for r,a in rows.items()}
    require(ids["a"][0] != ids["b"][0] and ids["a"][1] != ids["b"][1], "Overlapping launcher IDs")
    if os.path.lexists(complete):
        require(json.loads(read_protected(complete, 0o600, 4096)[0]) == ids, "Assigned IDs changed")
    else:
        publish(complete, (json.dumps(ids) + "\n").encode(), 0o600)
    receipt.update(accounts=rows, users=ids)


def provision(trial_hex, image_bytes):
    receipt = {"started": stamp(), "phases": []}
    try:
        require(isinstance(trial_hex, str) and re.fullmatch(r"[0-9a-f]{32}", trial_hex),
                "Invalid run directory ID")
        receipt["trial_hex"] = trial_hex
        receipt["identity"] = identity()
        require(sha(SYSUSERS) == SYSUSERS_HASH and isinstance(image_bytes, bytes)
                and len(image_bytes) == IMAGE_SIZE and sha(image_bytes) == IMAGE_HASH,
                "Input declaration or B image does not match its pinned bytes")
        receipt["phases"].append({"event": "identity and inputs verified", **stamp()})
        protected(ROOT, create=True)
        lock_fd = os.open(ROOT, DIR_FLAGS)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            ensure_roles(receipt)
            receipt["phases"].append({"event": "restricted launch accounts verified", **stamp()})
            for p in (ROOT/"boot", ROOT/"boot"/IMAGE_HASH):
                protected(p, create=True)
            dest = ROOT/"boot"/IMAGE_HASH/"b-initramfs.cpio"
            existing = os.path.lexists(dest)
            if not existing:
                publish(dest, image_bytes, 0o444)
            data, meta = read_protected(dest, 0o444, IMAGE_SIZE)
            require(data == image_bytes and sha(data) == IMAGE_HASH, "Installed B image readback differs")
            receipt["image"] = {**meta, "bytes": len(data), "sha256": sha(data), "existed": existing}
            receipt["phases"].append({"event": "installed image read back", **stamp()})
            trial = Path("/run/reef-g2c") / trial_hex
            protected(trial.parent, create=True)
            protected(trial, create=True)
            receipt["directories"] = {"run_parent": metadata(trial, trial.lstat())}
            for role,(uid,gid) in receipt["users"].items():
                work = trial/role
                if not os.path.lexists(work):
                    work.mkdir(mode=0o700)
                # Parent is root-owned. An interrupted mkdir/chown can only leave a
                # root-owned empty directory here. Preserve every existing entry.
                fd = os.open(work, DIR_FLAGS)
                try:
                    before = os.fstat(fd)
                    require(stat.S_IMODE(before.st_mode) == 0o700, "Unexpected private directory mode")
                    if before.st_uid == before.st_gid == 0:
                        require(not os.listdir(fd), "Root-owned partial directory contains data")
                        os.fchown(fd, uid, gid)
                    actual = os.fstat(fd)
                    require((actual.st_uid, actual.st_gid) == (uid, gid)
                            and os.path.samestat(actual, work.lstat()), "Unexpected private directory identity")
                    receipt["directories"][role] = metadata(work, actual)
                finally:
                    os.close(fd)
            fsync_dir(trial)
            receipt["phases"].append({"event": "private run directories verified", **stamp()})
        finally:
            os.close(lock_fd)
        receipt["status"] = "provisioned"
        receipt["ended"] = stamp()
        return receipt
    except Exception as exc:
        receipt.update(status="stopped", ended=stamp(), error=f"{type(exc).__name__}: {exc}")
        raise ProvisionFailure(receipt) from exc
