"""Bind and stop the single G2-b QEMU process selected by the trusted run claim."""

from contextlib import ExitStack
from datetime import datetime, timezone
import grp
import json
import os
from pathlib import Path
import pwd
import re
import select
import signal
import socket
import stat
import uuid


LAUNCHER = "reef-g2b"
UID, GID = 999, 983
SCRATCH = Path("/var/lib/reef-g2b/runs")
CGROOT = Path("/sys/fs/cgroup")
LEAF = CGROOT / "system.slice/reef-g2b-resources.service/habitat/workload"
QEMU = Path("/usr/bin/qemu-system-x86_64")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def authorized(config, claim):
    require(socket.gethostname() == "reef-core-01", "Unexpected host")
    require(os.getresuid() == (UID,) * 3 and os.getresgid() == (GID,) * 3
            and pwd.getpwuid(UID).pw_name == LAUNCHER and grp.getgrgid(GID).gr_name == LAUNCHER,
            "Target checks require the dedicated unprivileged identity")
    require(config["launcher_uid"] == UID and config["launcher_gid"] == GID
            and config["cgroup"] == str(LEAF) and config["scratch_parent"] == str(SCRATCH),
            "Unexpected system binding")
    tag = claim["grant_uuid"]
    require(type(tag) is str and str(uuid.UUID(tag)) == tag and config["grant_uuid"] == tag,
            "Unexpected run UUID")
    require(type(claim["run"]) is str and re.fullmatch(r"g2b-[A-Za-z0-9_-]{1,64}", claim["run"]),
            "Invalid run directory name")
    require(type(claim["driver_pid"]) is int and claim["driver_pid"] > 1
            and type(claim["driver_start_ticks"]) is int and claim["driver_start_ticks"] > 0,
            "Invalid driver identity")
    require(BOOT_ID.read_text().strip() == claim["boot_id"], "Claim from a different boot")


def directory(stack, parent_fd, name, *, private):
    fd = os.open(name, DIR, dir_fd=parent_fd)
    stack.callback(os.close, fd)
    meta = os.fstat(fd)
    if private:
        require((meta.st_uid, meta.st_gid, stat.S_IMODE(meta.st_mode)) == (UID, GID, 0o700),
                "Untrusted private directory")
    else:
        require(meta.st_uid == 0 and not meta.st_mode & 0o022, "Untrusted system directory")
    return fd


def locate_run(stack, name):
    parent = directory(stack, None, "/", private=False)
    for part in SCRATCH.parts[1:-1]:
        parent = directory(stack, parent, part, private=False)
    parent = directory(stack, parent, SCRATCH.name, private=True)
    run = directory(stack, parent, name, private=True)
    work = directory(stack, run, "work", private=True)
    return run, work


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate record fields")
    return obj


def file_identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def private_json(run_fd, filename):
    with os.fdopen(os.open(filename, READ, dir_fd=run_fd), "rb") as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_uid == UID and before.st_gid == GID
                and not before.st_mode & 0o077 and before.st_nlink == 1 and 0 < before.st_size <= 4096,
                "Invalid private record")
        data = stream.read(4097)
        after = os.stat(filename, dir_fd=run_fd, follow_symlinks=False)
        require(len(data) == before.st_size and file_identity(before) == file_identity(after)
                == file_identity(os.fstat(stream.fileno())), "Record changed during read")
    obj = json.loads(data, object_pairs_hook=unique_object)
    require(type(obj) is dict, "Expected record object")
    return obj


def proc_times(pid):
    fields = (Path("/proc") / str(pid) / "stat").read_bytes().rsplit(b")", 1)[1].split()
    return int(fields[1]), int(fields[19])


def in_cgroup(proc, group):
    return (proc / "cgroup").read_text().splitlines().count("0::/" + str(group.relative_to(CGROOT))) == 1


def process_view(pid, claim, work_fd, *, registration):
    proc = Path("/proc") / str(pid)
    require(proc.stat().st_uid == UID, "Process belongs to another UID")
    with ExitStack() as stack:
        parent_fd = directory(stack, None, "/", private=False)
        for part in QEMU.parts[1:-1]:
            parent_fd = directory(stack, parent_fd, part, private=False)
        exe_fd = os.open(QEMU.name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent_fd)
        stack.callback(os.close, exe_fd)
        exe = os.fstat(exe_fd)
        require(stat.S_ISREG(exe.st_mode) and exe.st_uid == 0 and not exe.st_mode & 0o6022
                and os.path.samestat(exe, (proc / "exe").stat()), "Process is not the bound QEMU executable")
    require(os.path.samestat(os.fstat(work_fd), (proc / "cwd").stat()), "Process has a different working directory")
    require(in_cgroup(proc, LEAF), "Process is outside the bound workload")
    with (proc / "cmdline").open("rb") as stream:
        args = stream.read(65537)
    require(len(args) <= 65536 and args.endswith(b"\0"), "Unbounded or missing arguments")
    argv = args[:-1].split(b"\0")
    tag = claim["grant_uuid"].encode("ascii")
    for option, value in ((b"-uuid", tag), (b"-name", b"g2b-" + tag)):
        require(argv.count(option) == 1 and argv[argv.index(option)+1:argv.index(option)+2] == [value],
                "Unexpected process UUID or name")
    parent, ticks = proc_times(pid)
    if registration:
        require(parent == claim["driver_pid"] and parent != pid
                and proc_times(parent)[1] == claim["driver_start_ticks"]
                and in_cgroup(Path("/proc") / str(parent), LEAF.parent / "observer"),
                "Process is not the current driver's child")
    return {"uid": UID, "pid": pid, "start_ticks": ticks, "boot_id": claim["boot_id"],
            "uuid": claim["grant_uuid"], "work": str(SCRATCH / claim["run"] / "work"), "cgroup": str(LEAF)}


def binding(record, run_fd, work_fd, pid_fd):
    run, work = os.fstat(run_fd), os.fstat(work_fd)
    proc = os.fstat(pid_fd)
    own_fd = os.pidfd_open(os.getpid())
    try:
        # Legacy anonymous pidfds can share an inode across unrelated processes.
        require(not os.path.samestat(proc, os.fstat(own_fd)), "Kernel lacks a distinct target pidfd identity")
    finally:
        os.close(own_fd)
    return {"process": record, "run_device": run.st_dev, "run_inode": run.st_ino,
            "work_device": work.st_dev, "work_inode": work.st_ino,
            "pidfs_device": proc.st_dev, "pidfs_inode": proc.st_ino}


def same_record(left, right):
    # The JSON encoding distinguishes true/false from the integers 1/0.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def pin(stack, pid):
    require(type(pid) is int and 1 < pid <= 2**31-1, "Invalid process identifier")
    fd = os.pidfd_open(pid)
    stack.callback(os.close, fd)
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    require(not poller.poll(0), "Process already exited")
    return fd, poller


def capture(config, claim, pid):
    """Register the kernel identity and directory inodes while the driver owns the child."""
    authorized(config, claim)
    with ExitStack() as stack:
        run, work = locate_run(stack, claim["run"])
        handle, poller = pin(stack, pid)
        record = private_json(run, "target.json")
        actual = process_view(pid, claim, work, registration=True)
        require(same_record(record, actual), "Target differs from the live child")
        result = binding(actual, run, work, handle)
        second, _ = pin(stack, pid)
        require(os.path.samestat(os.fstat(handle), os.fstat(second)) and not poller.poll(0),
                "Unstable target pidfd identity")
        return result


def publish_marker(run_fd, record):
    marker = "external-stop.json"
    value = {"target": record, "utc": datetime.now(timezone.utc).isoformat()}
    # Link the completed anonymous inode into the anchored run directory. No filename
    # supplied by the launcher can replace the source between writing and publication.
    with os.fdopen(os.open(".", os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600, dir_fd=run_fd), "wb") as out:
        out.write((json.dumps(value) + "\n").encode("ascii"))
        out.flush()
        os.fsync(out.fileno())
        try:
            os.link(f"/proc/self/fd/{out.fileno()}", marker, dst_dir_fd=run_fd, follow_symlinks=True)
        except FileExistsError:
            prior = private_json(run_fd, marker)
            require(same_record(prior.get("target"), record), "Stop marker belongs to a different target")
    os.fsync(run_fd)


def stop(config, claim, target):
    """Signal only the live pidfd that matches the broker's immutable registered record."""
    authorized(config, claim)
    record = target["process"]
    with ExitStack() as stack:
        run, work = locate_run(stack, claim["run"])
        fd, poller = pin(stack, record["pid"])
        for sig in (signal.SIGTERM, signal.SIGKILL):
            actual = process_view(record["pid"], claim, work, registration=False)
            require(same_record(target, binding(actual, run, work, fd)) and not poller.poll(0),
                    "Registered target changed or exited")
            if sig == signal.SIGTERM:
                publish_marker(run, actual)
            signal.pidfd_send_signal(fd, sig)
            if poller.poll(2000):
                return {"outcome": "external stop observed", "signal": sig.name}
        raise TimeoutError("Registered target exit not observed within the stop deadline")
