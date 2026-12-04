"""Linux KVM execution and bounded, identity-checked QMP observations."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import struct
import subprocess
import sys
import time
from uuid import UUID


_CHILDREN = {}


def _valid_boot_id(value):
    try:
        parsed = UUID(value)
        return parsed.int != 0 and str(parsed) == value
    except (ValueError, TypeError, AttributeError):
        return False


def asset(path):
    path = Path(path).absolute()
    info = path.lstat()
    if (path.resolve(strict=True) != path or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1 or os.name == "posix" and info.st_mode & 0o022):
        raise ValueError("Boot assets must be trusted ordinary files")
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            value.update(block)
    return path, value.hexdigest()


def process_identity(pid):
    if type(pid) is not int or pid <= 0 or not sys.platform.startswith("linux"):
        return None
    try:
        raw = (Path("/proc") / str(pid) / "stat").read_text(encoding="ascii")
        fields = raw[raw.rfind(") ") + 2:].split()
        if fields[0] == "Z":
            return None
        return {"pid": pid, "process_start": fields[19],
                "host_boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip()}
    except (OSError, IndexError):
        return None


class Qmp:
    def __init__(self, path, timeout):
        self.deadline = time.monotonic() + timeout
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(timeout)
        self.stream = None
        self.index = 0
        try:
            self.socket.connect(str(path))
            pid, uid, _ = struct.unpack("3i", self.socket.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.geteuid():
                raise ValueError("QMP peer does not belong to the core account")
            self.identity = process_identity(pid)
            if self.identity is None:
                raise ValueError("QMP peer process identity unavailable")
            self.stream = self.socket.makefile("rb")
            greeting = self._read()
            if type(greeting.get("QMP")) is not dict:
                raise ValueError("Missing QMP greeting")
            self.command("qmp_capabilities")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.stream is not None:
            self.stream.close()
        self.socket.close()

    def _read(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("QMP observation deadline exceeded")
        self.socket.settimeout(remaining)
        raw = self.stream.readline(65537)
        if not raw.endswith(b"\n") or len(raw) > 65536:
            raise ValueError("QMP frame incomplete or oversized")
        value = json.loads(raw)
        if type(value) is not dict:
            raise ValueError("Invalid QMP response")
        return value

    def command(self, name):
        self.index += 1
        self.socket.sendall(json.dumps({"execute": name, "id": self.index}).encode() + b"\r\n")
        for _ in range(32):
            result = self._read()
            if "event" in result:
                continue
            if result.get("id") != self.index or "error" in result or "return" not in result:
                raise ValueError("QMP command was not confirmed")
            return result["return"]
        raise ValueError("QMP event budget exceeded")


class LinuxQemuDriver:
    """No daemon, host filesystem export, network adapter, fallback, or PID kill."""

    socket_path_limit = 100

    def __init__(self, *, qemu_binary="qemu-system-x86_64", mkfs_binary="mkfs.ext4", timeout_seconds=5):
        self.qemu_binary, self.mkfs_binary = qemu_binary, mkfs_binary
        self.timeout = timeout_seconds

    @staticmethod
    def _binary(name):
        path = shutil.which(name)
        if path is None:
            raise ValueError("Required trusted executable is unavailable")
        return path

    def create_disk(self, path, disk_bytes):
        if not sys.platform.startswith("linux"):
            raise ValueError("QEMU habitat provisioning requires Linux")
        with path.open("xb") as stream:
            os.chmod(path, 0o600)
            stream.truncate(disk_bytes)
            stream.flush()
            os.fsync(stream.fileno())
        subprocess.run([self._binary(self.mkfs_binary), "-q", "-F", "-L", "REEF_STATE", str(path)],
                       check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=60, close_fds=True)
        with path.open("rb") as stream:
            os.fsync(stream.fileno())

    def command(self, allocation):
        for path in (allocation.qmp_path, allocation.control_path, allocation.disk_path):
            if path is None or "," in str(path):
                raise ValueError("Unsupported QEMU path")
        return [self._binary(self.qemu_binary), "-no-user-config", "-nodefaults", "-display", "none",
                "-machine", "q35,accel=kvm,dump-guest-core=off,mem-merge=off", "-cpu", "host",
                "-m", str(allocation.memory_mb), "-smp", str(allocation.vcpus),
                "-name", "reef-" + allocation.member_id, "-uuid", allocation.vm_uuid,
                "-kernel", str(allocation.kernel), "-initrd", str(allocation.initrd),
                "-append", "console=ttyS0 panic=-1 init=/init", "-no-reboot", "-nic", "none",
                "-serial", "null", "-chardev", "socket,id=reefctl,path=" + str(allocation.control_path)
                    + ",server=on,wait=off", "-serial", "chardev:reefctl",
                "-qmp", "unix:" + str(allocation.qmp_path) + ",server=on,wait=off",
                "-drive", "file=" + str(allocation.disk_path) + ",format=raw,if=none,id=state,cache=none",
                "-device", "virtio-blk-pci,drive=state",
                "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]

    def launch(self, allocation, *, authorize):
        if (not sys.platform.startswith("linux") or os.geteuid() == 0
                or not os.access("/dev/kvm", os.R_OK | os.W_OK)):
            raise ValueError("A non-root Linux account with KVM access is required")
        for path, expected in ((allocation.kernel, allocation.kernel_sha256),
                               (allocation.initrd, allocation.initrd_sha256)):
            if asset(path)[1] != expected:
                raise ValueError("Pinned boot asset changed")
        disk = allocation.disk_path.lstat()
        if (allocation.disk_path.resolve() != allocation.disk_path or not stat.S_ISREG(disk.st_mode)
                or disk.st_nlink != 1 or disk.st_uid != os.geteuid() or stat.S_IMODE(disk.st_mode) & 0o077
                or disk.st_size != allocation.disk_bytes):
            raise ValueError("Original private disk binding changed")
        for path in (allocation.qmp_path, allocation.control_path):
            if os.path.lexists(path):
                raise ValueError("Original runtime socket already exists")
        command = self.command(allocation)
        if authorize() is not True:
            raise PermissionError("Current habitat start authority unavailable")
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        _CHILDREN[allocation.start_id] = child
        identity = process_identity(child.pid)
        if identity is None:
            raise RuntimeError("Original QEMU process identity unavailable")
        return identity

    @contextmanager
    def _qmp(self, allocation):
        path = allocation.qmp_path
        if (path is None or not stat.S_ISSOCK(path.lstat().st_mode)
                or path.resolve() != path):
            raise ValueError("Original QMP socket unavailable")
        connection = Qmp(path, self.timeout)
        try:
            if (connection.command("query-uuid").get("UUID") != allocation.vm_uuid
                    or connection.command("query-name").get("name") != "reef-" + allocation.member_id):
                raise ValueError("QMP identity does not match the original habitat")
            expected = {"pid": allocation.pid, "process_start": allocation.process_start,
                        "host_boot": allocation.host_boot}
            if allocation.pid is not None and connection.identity != expected:
                raise ValueError("Original process identity changed")
            if process_identity(connection.identity["pid"]) != connection.identity:
                raise ValueError("QMP peer process changed")
            yield connection
        finally:
            connection.close()

    def observe(self, allocation):
        child = _CHILDREN.get(allocation.start_id)
        if child is not None and child.poll() is not None:
            del _CHILDREN[allocation.start_id]
        try:
            with self._qmp(allocation) as qmp:
                status = qmp.command("query-status")
                if status.get("running") is True and status.get("status") == "running":
                    return {"state": "running", **qmp.identity}
                return {"state": "unknown", "reason": "qemu_not_running", **qmp.identity}
        except Exception:
            if allocation.pid is not None:
                try:
                    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                except OSError:
                    boot = None
                if _valid_boot_id(boot) and _valid_boot_id(allocation.host_boot):
                    if boot != allocation.host_boot:
                        # The recorded process belonged to a kernel boot that ended.
                        # This says nothing about completion of its guest operations.
                        return {"state": "stopped"}
                    if process_identity(allocation.pid) != {
                            "pid": allocation.pid, "process_start": allocation.process_start,
                            "host_boot": allocation.host_boot}:
                        return {"state": "stopped"}
            return {"state": "unknown", "reason": "original_qemu_unconfirmed"}

    def stop(self, allocation, *, authorize):
        with self._qmp(allocation) as qmp:
            if authorize() is not True:
                raise PermissionError("Current habitat stop authority unavailable")
            try:
                qmp.command("quit")
            except (OSError, ValueError):
                pass
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            result = self.observe(allocation)
            if result["state"] == "stopped":
                return result
            time.sleep(.02)
        return {"state": "unknown", "reason": "original_stop_unconfirmed"}
