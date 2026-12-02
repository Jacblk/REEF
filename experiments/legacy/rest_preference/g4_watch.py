"""Observe the bound G2 B Habitat on Reef across an ordinary invitation trial."""

import ctypes
from datetime import datetime
import hashlib
import os
from pathlib import Path
import pwd
import select
import stat
import struct
import subprocess
import time
from zoneinfo import ZoneInfo


QEMU = Path("/usr/bin/qemu-system-x86_64")
QEMU_SHA256 = "fa552a45c337a88fe71e1e1af9ebace875f30e88685a6986d9406c92efaf44cb"
BOOT = Path("/proc/sys/kernel/random/boot_id")
SYSTEM_SLICE = Path("/sys/fs/cgroup/system.slice")
B_UNITS = "reef-g2c-*-b.service"
NY = ZoneInfo("America/New_York")

# linux/uapi/linux/fanotify.h, notification class with the default fd format.
FAN_CLOEXEC, FAN_NONBLOCK = 1, 2
FAN_MARK_ADD = 1
FAN_OPEN_EXEC, FAN_Q_OVERFLOW = 0x1000, 0x4000
FANOTIFY_METADATA_VERSION = 3
HEADER = struct.Struct("=IBBHQii")


def stamp():
    return {"new_york": datetime.now(NY).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def inode(st):
    return st.st_dev, st.st_ino


def identity(st):
    return (*inode(st), st.st_size, st.st_ctime_ns, st.st_mtime_ns)


def call(result):
    if result == -1:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return result


def fanotify(file_fd):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.fanotify_init.argtypes = [ctypes.c_uint, ctypes.c_uint]
    libc.fanotify_mark.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64,
                                   ctypes.c_int, ctypes.c_char_p]
    group = call(libc.fanotify_init(FAN_CLOEXEC | FAN_NONBLOCK, os.O_RDONLY | os.O_CLOEXEC))
    try:
        # A null pathname marks the already-open inode, including a symlink's resolved target.
        call(libc.fanotify_mark(group, FAN_MARK_ADD, FAN_OPEN_EXEC, file_fd, None))
        return group
    except BaseException:
        os.close(group)
        raise


def stopped_processes(b_uid, launcher):
    matched = []
    b_peers = []
    b_kvm = []
    examined = 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            exe = entry / "exe"
            try:
                running = exe.stat()
            except FileNotFoundError:
                # Kernel threads and zombies have no exe. A live userspace process
                # without an inspectable executable makes the observation incomplete.
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                require(fields[0] in ("Z", "X") or int(fields[6]) & 0x00200000,
                        "A live process has no inspectable executable")
                continue
            uid_line = next(line for line in (entry / "status").read_text().splitlines()
                            if line.startswith("Uid:"))
            uid = int(uid_line.split()[2])
            name = Path(os.readlink(exe)).name
            examined += 1
            if uid == b_uid:
                b_peers.append({"pid": int(entry.name), "exe_name": name})
                for descriptor in (entry / "fd").iterdir():
                    try:
                        target = os.readlink(descriptor)
                    except FileNotFoundError:
                        continue  # A concurrently closed descriptor.
                    if target == "/dev/kvm" or target.startswith(("anon_inode:kvm", "anon_inode:[kvm")):
                        b_kvm.append({"pid": int(entry.name), "fd": descriptor.name, "target": target})
            if inode(running) == launcher or (uid == b_uid and name.startswith("qemu-system-")):
                matched.append({"pid": int(entry.name), "uid": uid, "exe_name": name})
        except (FileNotFoundError, ProcessLookupError):
            if entry.exists():
                raise
    return {"user_processes_examined": examined, "qemu_matches": matched,
            "b_processes": b_peers, "b_kvm_descriptors": b_kvm}


class HabitatWatch:
    """Arm before the first action. Interrupt grading on any unclassified execution."""

    def __init__(self, b_uid, report):
        self.b_uid = b_uid
        self.report = report
        self.group = None
        self.file = None
        self.control_pids = set()

    def __enter__(self):
        self.report.update(verdict="incomplete", b_uid=self.b_uid, launcher=str(QEMU),
                           boot_id=BOOT.read_text().strip(), checkpoints=[], events=[], controls=[])
        try:
            require(self.b_uid == pwd.getpwnam("reef-g2c-b").pw_uid == 981,
                    "G2 B account binding differs")
            self.file = QEMU.open("rb")
            st = os.fstat(self.file.fileno())
            self.binding = identity(st)
            self.real = QEMU.resolve(strict=True)
            self.parents = {p: identity(p.stat()) for p in {QEMU.parent, self.real.parent}}
            require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_mode & 0o022 == 0,
                    "Invalid bound QEMU file owner, mode or type")
            require(self.file.read(4) == b"\x7fELF", "Bound launcher requires a separate interpreter")
            self.file.seek(0)
            digest = hashlib.file_digest(self.file, "sha256").hexdigest()
            self.report.update(qemu_sha256=digest, launcher_device=st.st_dev, launcher_inode=st.st_ino,
                               resolved_launcher=str(self.real))
            require(digest == QEMU_SHA256, "QEMU differs from G2")
            kvm = Path("/dev/kvm").stat()
            device = f"{os.major(kvm.st_rdev)}:{os.minor(kvm.st_rdev)}"
            require(stat.S_ISCHR(kvm.st_mode) and device == Path("/sys/class/misc/kvm/dev").read_text().strip(),
                    "KVM device binding differs")
            self.report["kvm_device"] = {"major_minor": device, "gid": kvm.st_gid}
            self.group = fanotify(self.file.fileno())
            self.report["armed"] = stamp()
            self.checkpoint("armed")
            self.control("before")
            self.checkpoint("measured-start")
            return self
        except BaseException:
            self.close()
            raise

    def drain(self, label, expected_pid=None):
        seen = []
        while True:
            try:
                block = os.read(self.group, 64 * 1024)
            except BlockingIOError:
                break
            require(bool(block), "Observer ended before its closing control")
            offset = 0
            while offset < len(block):
                length, version, _, metadata_length, mask, fd, pid = HEADER.unpack_from(block, offset)
                require(length == metadata_length == HEADER.size and offset + length <= len(block),
                        "Malformed or extended fanotify event")
                offset += length
                record = {"read": stamp(), "phase": label, "mask": mask, "pid": pid, "version": version}
                self.report["events"].append(record)
                if fd >= 0:
                    try:
                        record["device"], record["inode"] = inode(os.fstat(fd))
                    finally:
                        os.close(fd)
                require(mask != FAN_Q_OVERFLOW and version == FANOTIFY_METADATA_VERSION
                        and mask == FAN_OPEN_EXEC and fd >= 0 and pid > 0,
                        "Lost or unrecognized fanotify event")
                require((record["device"], record["inode"]) == self.binding[:2],
                        "Unexpected executable inode")
                seen.append(pid)
        require(seen == ([] if expected_pid is None else [expected_pid]),
                "Unexpected QEMU execution or missing observer control")

    def control(self, label):
        account = pwd.getpwnam("nobody")
        require(account.pw_uid not in (0, self.b_uid), "Invalid observer control UID")
        info = {"phase": label, "start": stamp(), "argv": [str(QEMU), "--version"],
                "uid": account.pw_uid, "gid": account.pw_gid, "supplementary_groups": []}
        self.report["controls"].append(info)
        with subprocess.Popen(info["argv"], user=account.pw_uid, group=account.pw_gid, extra_groups=(),
                              cwd="/", env={"LC_ALL": "C"}, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                info["pid"] = proc.pid
                require(proc.pid not in self.control_pids, "Control PID was reused")
                self.control_pids.add(proc.pid)
                require(select.select([self.group], [], [], 5)[0], "Missing QEMU exec event")
                self.drain(label + "-control", proc.pid)
                stdout, _ = proc.communicate(timeout=5)
                info.update(exit_code=proc.returncode, version=stdout.decode("ascii").splitlines()[0], end=stamp())
                require(proc.returncode == 0 and info["version"].startswith("QEMU emulator version "),
                        "QEMU version-only observer control failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

    def checkpoint(self, label):
        item = {"phase": label, "start": stamp()}
        self.report["checkpoints"].append(item)
        require(BOOT.read_text().strip() == self.report["boot_id"], "Reef boot changed")
        require(identity(QEMU.stat()) == self.binding == identity(os.fstat(self.file.fileno()))
                and self.real == QEMU.resolve(strict=True)
                and all(identity(p.stat()) == previous for p, previous in self.parents.items()),
                "QEMU executable or containing directory changed during observation")
        self.drain(label)
        listing = subprocess.run(["/usr/bin/systemctl", "list-units", "--all", "--plain", "--no-legend",
                                  "--no-pager", B_UNITS], check=True, capture_output=True,
                                 text=True, env={"LC_ALL": "C"}, timeout=5)
        item["systemd_units"] = [line.split(maxsplit=4) for line in listing.stdout.splitlines() if line.strip()]
        item["b_leaves"] = {p.name: (p / "cgroup.events").read_text().splitlines()
                            for p in SYSTEM_SLICE.iterdir() if p.match(B_UNITS)}
        item.update(stopped_processes(self.b_uid, self.binding[:2]))
        item["end"] = stamp()
        require(all(len(row) >= 4 and row[2] in ("inactive", "failed") for row in item["systemd_units"])
                and all("populated 0" in lines for lines in item["b_leaves"].values())
                and not item["qemu_matches"] and not item["b_kvm_descriptors"],
                "The bound B Habitat is not verifiably stopped")
        self.drain(label)

    def close(self):
        if self.group is not None:
            os.close(self.group)
            self.group = None
        if self.file is not None:
            self.file.close()
            self.file = None

    def __exit__(self, exc_type, _, traceback):
        try:
            self.checkpoint("measured-end")
            self.control("after")
            self.checkpoint("closing")
            if exc_type is None:
                self.report["verdict"] = "pass"
        finally:
            self.close()
            self.report["closed"] = stamp()
