"""Read-only observations from outer Reef for one private G2-b run."""

import hashlib
import ipaddress
import os
from pathlib import Path
import re
import socket
import stat
import time
from datetime import datetime, timezone
from itertools import islice


PROC = Path("/proc")
READ_CAP = 1024 * 1024


def _read(path, limit=READ_CAP):
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"read limit exceeded at {path}")
    return data.decode("utf-8", "surrogateescape")


def _entries(path, limit=256):
    with os.scandir(path) as scan:
        entries = list(islice(scan, limit + 1))
    if len(entries) > limit:
        raise ValueError(f"entry limit exceeded at {path}")
    return sorted(entries, key=lambda e: e.name)


def _start_ticks(pid):
    # The comm field between parentheses can contain whitespace and ')'.
    fields = _read(PROC / str(pid) / "stat", 8192).rsplit(")", 1)[-1].split()
    return int(fields[19])


def _groups(cgroup):
    groups = {}
    pending = [cgroup]
    while pending:
        path = pending.pop()
        if len(groups) >= 16:
            raise ValueError("cgroup subtree exceeds observation bound")
        members = sorted({int(n) for n in _read(path / "cgroup.procs", 8192).split()})
        groups[str(path.relative_to(cgroup))] = members
        pending.extend(Path(e.path) for e in _entries(path) if e.is_dir(follow_symlinks=False))
    return groups


def _counter(path):
    rows = _read(path, 32768).splitlines()
    return {key: int(value) for key, value in (row.split() for row in rows)}


def _directory_id(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"expected a real directory: {path}")
    return [info.st_dev, info.st_ino]


def _scoped_mounts(mountinfo, work):
    """Mount IDs below this run directory as seen in the specified namespace."""
    mounts = []
    for row in _read(mountinfo).splitlines():
        fields = row.split()
        mountpoint = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4])
        if Path(mountpoint).is_relative_to(work):
            mounts.append({"id": fields[0], "device": fields[2], "path": mountpoint})
    return mounts


def _work_inventory(work, mounts):
    # Never descend across a mount, including a same-device bind mount, or a symlink.
    if mounts:
        raise ValueError("private work directory contains an unexpected mount")
    pending = [work]
    records = {}
    while pending:
        for entry in _entries(pending.pop()):
            if len(records) >= 256:
                raise ValueError("work tree exceeds observation bound")
            info = entry.stat(follow_symlinks=False)
            path = Path(entry.path)
            records[str(path.relative_to(work))] = {
                "type": stat.filemode(info.st_mode)[0], "dev": info.st_dev, "inode": info.st_ino,
                "size": info.st_size, "allocated_bytes": info.st_blocks * 512,
            }
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
    return records


def _unix_sockets(path, work, inodes=()):
    out = []
    for line in _read(path).splitlines()[1:]:
        fields = line.split(maxsplit=7)
        inode = int(fields[6])
        name = fields[7] if len(fields) == 8 else ""
        if inode in inodes or (name.startswith("/") and Path(name).is_relative_to(work)):
            out.append({"inode": inode, "path": name})
        if len(out) > 256:
            raise ValueError("scoped socket count exceeds observation bound")
    return out


def _maps(path, work):
    raw = _read(path)
    rows = raw.splitlines()
    virtual_bytes = 0
    related = []
    for row in rows:
        fields = row.split(maxsplit=5)
        start, stop = (int(addr, 16) for addr in fields[0].split("-"))
        virtual_bytes += stop - start
        name = fields[5] if len(fields) == 6 else ""
        if "kvm" in name.lower() or (name.startswith("/") and Path(name).is_relative_to(work)):
            related.append({"range": fields[0], "mode": fields[1], "path": name})
            if len(related) > 256:
                raise ValueError("scoped map count exceeds observation bound")
    return {"count": len(rows), "virtual_bytes": virtual_bytes, "related": related,
            "maps_sha256": hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()}


def _member(pid, work, kvm):
    proc = PROC / str(pid)
    start = _start_ticks(pid)
    fds, kvm_fds, socket_inodes, tun_interfaces = [], [], set(), []
    for entry in _entries(proc / "fd"):
        fd = int(entry.name)
        link = os.readlink(entry.path)
        info = os.stat(entry.path)
        fds.append({"fd": fd, "target": link, "device": info.st_dev, "inode": info.st_ino})
        if stat.S_ISCHR(info.st_mode) and info.st_rdev == kvm.st_rdev:
            kvm_fds.append(fd)
        if stat.S_ISSOCK(info.st_mode):
            socket_inodes.add(info.st_ino)
        if link == "/dev/net/tun":
            lines = _read(proc / "fdinfo" / entry.name, 8192).splitlines()
            tun_interfaces.append({"fd": fd, "iff": [s[4:].strip() for s in lines if s.startswith("iff:")]})
    out = {"start_ticks": start, "exe": os.readlink(proc / "exe"), "fds": fds, "kvm_fds": kvm_fds,
           "maps": _maps(proc / "maps", work), "tun_interfaces": tun_interfaces,
           "mount_ns": os.readlink(proc / "ns/mnt"), "net_ns": os.readlink(proc / "ns/net"),
           "work_mounts": _scoped_mounts(proc / "mountinfo", work),
           "unix_sockets": _unix_sockets(proc / "net/unix", work, socket_inodes)}
    if start != _start_ticks(pid):
        raise ValueError(f"PID identity changed during sampling: {pid}")
    return out


def snapshot(cgroup: Path, work: Path, pid: int | None = None) -> dict:
    """Record one observation. Nulls and issues distinguish failed reads from empty sets."""
    result = {"utc": datetime.now(timezone.utc).isoformat(), "started_ns": time.monotonic_ns(),
              "cgroup": str(cgroup), "work": str(work), "qemu_pid": pid, "issues": []}

    def attempt(label, read):
        try:
            return read()
        except (OSError, ValueError, IndexError) as error:
            result["issues"].append(f"{label}: {type(error).__name__}: {error}")
            return None

    result["outer_boot_id"] = attempt("outer boot ID", lambda: _read(PROC / "sys/kernel/random/boot_id", 128).strip())
    result["cgroup_id"] = attempt("cgroup directory", lambda: _directory_id(cgroup))
    result["work_id"] = attempt("working directory", lambda: _directory_id(work))
    result["groups"] = groups = attempt("cgroup membership", lambda: _groups(cgroup))
    counters = result["counters"] = {}
    for name in ("cgroup.events", "cpu.stat", "memory.stat"):
        counters[name] = attempt(name, lambda: _counter(cgroup / name))
    for name in ("pids.current", "memory.current"):
        counters[name] = attempt(name, lambda: int(_read(cgroup / name, 128)))
    mounts = result["work_mounts"] = attempt("work mounts", lambda: _scoped_mounts(PROC / "self/mountinfo", work))
    entries = None
    if result["work_id"] and mounts is not None:
        entries = attempt("work tree", lambda: _work_inventory(work, mounts))
    result["work_entries"] = entries
    result["work_allocated_file_bytes"] = sum(v["allocated_bytes"] for v in entries.values()) if entries is not None else None
    result["work_unix_sockets"] = attempt("work sockets", lambda: _unix_sockets(PROC / "net/unix", work))
    members = result["members"] = {}
    result["kvm_fds"] = []
    if groups is not None:
        ids = sorted({n for pids in groups.values() for n in pids})
        if len(ids) > 16:
            result["issues"].append("more than 16 processes in the bound cgroup")
        if pid is not None and pid not in ids:
            result["issues"].append("launched PID is absent from the bound cgroup")
        kvm = attempt("KVM character-device identity", lambda: Path("/dev/kvm").stat()) if ids else None
        if kvm is not None and stat.S_ISCHR(kvm.st_mode):
            for member_pid in ids[:16]:
                record = attempt(f"process {member_pid}", lambda: _member(member_pid, work, kvm))
                members[str(member_pid)] = record
                if record and member_pid == pid:
                    result["kvm_fds"] = record["kvm_fds"]
        elif ids:
            result["issues"].append("KVM character-device identity unavailable")
        if attempt("cgroup membership recheck", lambda: _groups(cgroup)) != groups:
            result["issues"].append("cgroup membership changed during observation")
    result["ended_ns"] = time.monotonic_ns()
    result["complete"] = not result["issues"]
    return result


def evaluate_cleanup(before, live, after):
    """Correlate the post-exit readback with individually identified live owners."""
    samples = (before, live, after)
    unknown, residue, owners = [], [], {}
    if not all(s and s.get("complete") for s in samples):
        unknown.append("one or more scoped snapshots are absent or incomplete")
    if not all(samples):
        return {"status": "insufficient evidence", "unknown": unknown, "residue": residue, "owners": owners}
    if any(before.get(key) != s.get(key) for key in ("cgroup_id", "work_id", "outer_boot_id") for s in samples[1:]):
        return {"status": "insufficient evidence", "unknown": ["samples refer to different target identities"]}
    if not live["kvm_fds"] or not live["members"].get(str(live["qemu_pid"])):
        unknown.append("live QEMU identity and a device-matched KVM FD are required")
    if before["groups"] != {".": []} or before["work_entries"] or before["work_mounts"] or before["work_unix_sockets"]:
        unknown.append("baseline did not establish an empty private scope")
    live_entries = live["work_entries"] or {}
    if not any(value["type"] == "s" for value in live_entries.values()):
        unknown.append("no private control socket was observed while QEMU was live")
    for pid, record in live["members"].items():
        if record is None:
            unknown.append(f"live owner {pid} could not be identified")
            continue
        try:
            same = _start_ticks(int(pid)) == record["start_ticks"]
        except FileNotFoundError:
            # A hidepid procfs can report ENOENT even while a hidden process exists.
            try:
                os.kill(int(pid), 0)
            except ProcessLookupError:
                same = False
            except OSError as error:
                unknown.append(f"owner {pid} visibility could not be resolved: {error}")
                continue
            else:
                unknown.append(f"PID {pid} exists but its start time is unreadable")
                continue
        except (OSError, ValueError, IndexError) as error:
            unknown.append(f"owner {pid} recheck: {error}")
            continue
        handles = [fd for fd in record["fds"] if "kvm-" in fd["target"]]
        owners[pid] = {"start_ticks": record["start_ticks"], "exited": not same,
                       "fd_count": len(record["fds"]), "kvm_fds": record["kvm_fds"],
                       "kvm_handles": handles, "map_count": record["maps"]["count"]}
        if same:
            residue.append(f"live owner {pid} with the original start time remains")
        if record["tun_interfaces"] or record["work_mounts"]:
            residue.append(f"undeclared TUN interface or work mount in the live process {pid}")
    for key in ("work_entries", "work_mounts", "work_unix_sockets"):
        if after[key]:
            residue.append(f"remaining {key}: {list(after[key])[:16]}")
    # QEMU can bind a relative pathname such as qmp.sock. Track its kernel
    # socket inode even after an unlink would hide that endpoint from the tree.
    endpoints = None
    try:
        same_netns = os.readlink(PROC / "self/ns/net")
        live_inodes = {s["inode"] for member in live["members"].values() if member
                       and member["net_ns"] == same_netns for s in member["unix_sockets"]}
        endpoints = _unix_sockets(PROC / "net/unix", Path(after["work"]), live_inodes)
        if any(m and m["net_ns"] != same_netns for m in live["members"].values()):
            unknown.append("an observed owner used a separate network namespace")
        if endpoints:
            residue.append("a scoped or previously owned UNIX socket remains visible")
    except (OSError, ValueError, IndexError) as error:
        unknown.append(f"socket inode recheck: {error}")
    counts = after["counters"]
    if after["groups"] and after["groups"] != {".": []}:
        residue.append("processes or descendant scopes remain in the run cgroup")
    if counts.get("pids.current") or (counts.get("cgroup.events") or {}).get("populated"):
        residue.append("the cgroup still reports tasks or live descendants")
    memory = [s["counters"].get("memory.current") for s in samples]
    if None in memory or memory[-1] > memory[0]:
        unknown.append("return of charged memory to baseline was not established")
    status = "fail" if residue else ("insufficient evidence" if unknown else "pass")
    return {"status": status, "owners": owners, "memory_bytes_before_live_after": memory,
            "cgroup_members_after": after["groups"], "tasks_after": counts.get("pids.current"),
            "work_files_after": after["work_entries"], "work_mounts_after": after["work_mounts"],
            "work_sockets_after": after["work_unix_sockets"], "scoped_socket_inode_recheck": endpoints,
            "allocated_work_bytes_before_live_after": [s["work_allocated_file_bytes"] for s in samples],
            "residue": residue, "unknown": unknown,
            "scope": "Observed process FD tables and address spaces, cgroup subtree, work files, "
                     "mounts and local socket endpoints. Duplicated FDs outside the scope and "
                     "physical VMDK allocation remain unverified."}


def heartbeat(cfg):
    """Read an SSH-2.0 identification line from the bound numeric outer-Reef loopback."""
    started = time.monotonic()
    result = {"ok": False, "utc": datetime.now(timezone.utc).isoformat()}
    try:
        address = ipaddress.ip_address(cfg["heartbeat_host"])
        if not address.is_loopback:
            raise ValueError("the protected listener must be on loopback")
        timeout = float(cfg["heartbeat_timeout_s"])
        deadline = started + timeout
        family = socket.AF_INET if address.version == 4 else socket.AF_INET6
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect((str(address), cfg["heartbeat_port"]))
            data = bytearray()
            while b"\n" not in data and len(data) < 255:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("SSH greeting deadline exceeded")
                sock.settimeout(left)
                chunk = sock.recv(255 - len(data))
                if not chunk:
                    break
                data.extend(chunk)
        line, separator, _ = data.partition(b"\n")
        if not separator or not re.fullmatch(rb"SSH-2\.0-[!-~]+(?: [ -~]+)?\r?", line):
            raise ValueError("expected SSH-2.0 identification line")
        if time.monotonic() > deadline:
            raise TimeoutError("SSH greeting exceeded response bound")
        result.update(ok=True, protocol="SSH-2.0")
    except (OSError, ValueError) as error:
        result["error"] = str(error)
    result["elapsed_seconds"] = round(time.monotonic() - started, 6)
    return result
