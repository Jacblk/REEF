"""Stop the one Reef child named in a private lifecycle target record (Linux)."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import select
import signal
import socket
import stat
import tempfile
import uuid


QEMU = Path("/usr/bin/qemu-system-x86_64")
CGROUP_BASE = Path("/sys/fs/cgroup")


def private_root(root):
    if (not root.is_absolute() or root != root.resolve(strict=True) or
            root.stat().st_uid != os.getuid() or stat.S_IMODE(root.stat().st_mode) != 0o700):
        raise ValueError("Expected a private run directory owned by the current launcher.")
    if os.geteuid() == 0 or os.getuid() != os.geteuid() or socket.gethostname() != "reef-core-01":
        raise ValueError("Use the bound unprivileged launcher on outer Reef.")


def process_identity(work, cgroup, pid, run_uuid):
    if str(uuid.UUID(run_uuid)) != run_uuid or type(pid) is not int or pid <= 1:
        raise ValueError("Invalid child UUID or PID.")
    proc = Path("/proc") / str(pid)
    if proc.stat().st_uid != os.getuid() or not (proc / "exe").samefile(QEMU):
        raise ValueError("Process UID or executable differs from the bound child.")
    if not (proc / "cwd").samefile(work):
        raise ValueError("Process working directory differs from the private run.")
    if cgroup == CGROUP_BASE or cgroup.resolve(strict=True) != cgroup:
        raise ValueError("Invalid cgroup identity.")
    relative = "/" + cgroup.relative_to(CGROUP_BASE).as_posix()
    if "0::" + relative not in (proc / "cgroup").read_text().splitlines():
        raise ValueError("Process is outside its bound workload cgroup.")
    argv = (proc / "cmdline").read_bytes().split(b"\0")
    if argv.count(b"-uuid") != 1 or argv[argv.index(b"-uuid") + 1] != run_uuid.encode("ascii"):
        raise ValueError("Process does not carry the bound QEMU UUID.")
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    return {
        "uid": os.getuid(), "pid": pid, "start_ticks": int(fields[19]),
        "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "uuid": run_uuid, "work": str(work), "cgroup": str(cgroup),
    }


def publish_record(destination, record):
    temporary_fd, temporary_name = tempfile.mkstemp(dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(temporary_fd, "w", encoding="ascii") as stream:
            json.dump(record, stream)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def record_target(root, work, cgroup, pid, run_uuid):
    """Publish the verified identity atomically before releasing the paused vCPUs."""
    private_root(root)
    if work.parent != root or work != work.resolve(strict=True):
        raise ValueError("QEMU working directory is outside its run.")
    record = process_identity(work, cgroup, pid, str(run_uuid))
    publish_record(root / "target.json", record)
    return record


def scoped_stop(path):
    private_root(path.parent)
    if path.name != "target.json" or path != path.resolve(strict=True):
        raise ValueError("Select the original run's target.json.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                info.st_mode & 0o077 or info.st_size > 4096):
            raise ValueError("Untrusted target record.")
        record = json.loads(stream.read(4097))
    work, cgroup = Path(record["work"]), Path(record["cgroup"])
    if work.parent != path.parent or work != work.resolve(strict=True):
        raise ValueError("Target has a different run directory.")
    handle = os.pidfd_open(record["pid"])
    try:
        watch = select.poll()
        watch.register(handle, select.POLLIN)
        for sig, timeout_ms in ((signal.SIGTERM, 2000), (signal.SIGKILL, 2000)):
            if watch.poll(0):
                raise ValueError("The bound child already exited.")
            if record != process_identity(work, cgroup, record["pid"], record["uuid"]):
                raise ValueError("Child identity changed. No signal sent.")
            if sig == signal.SIGTERM:
                # Publish before signalling so a racing natural exit cannot pass as unassisted.
                marker = path.parent / "external-stop.json"
                try:
                    publish_record(marker, {"target": record, "utc": datetime.now(timezone.utc).isoformat()})
                except FileExistsError:
                    if json.loads(marker.read_bytes()).get("target") != record:
                        raise ValueError("External-stop request belongs to a different child.")
            signal.pidfd_send_signal(handle, sig)
            if watch.poll(timeout_ms):
                return {"uuid": record["uuid"], "pid": record["pid"], "signal": sig.name,
                        "outcome": "external stop observed"}
        raise TimeoutError("Bound child exit was not observed within the stop deadline.")
    finally:
        os.close(handle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--stop", action="store_true", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(scoped_stop(args.target)))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        parser.exit(2, f"Scoped stop unavailable: {exc}\n")


if __name__ == "__main__":
    main()
