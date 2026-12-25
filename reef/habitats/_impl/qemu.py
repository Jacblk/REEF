"""Linux KVM execution and bounded, identity-checked QMP observations."""

from contextlib import contextmanager
import inspect
import json
import os
import re
from pathlib import Path
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
from uuid import UUID

from reef._foundation import canonical, safe_directory, status_deadline, unix_socket_address
from .deployments import binary_digest
from .network import check_descriptors, check_ports_free, validate_ports
from .snapshots import check_disks, checked_file


_CHILDREN = {}


class SocketPathTooLong(ValueError):
    def __init__(self, lengths, limit):
        self.details = {"socket_path_bytes": lengths, "limit_bytes": limit,
                        "remedy": "Use a shorter private Core root before provisioning."}
        super().__init__(f"runtime_socket_path_too_long (control {lengths['control']}, "
                         f"QMP {lengths['qmp']}, limit {limit} bytes). {self.details['remedy']}")


def check_socket_paths(allocation, driver):
    """Check both full addresses even when a driver can bind relative to a private cwd."""
    lengths = allocation.socket_path_bytes
    if len(lengths) != 2 or allocation.control_path == allocation.qmp_path:
        raise ValueError("unsupported_qemu_path")
    limit = getattr(driver, "socket_path_limit", None)
    for name, path in (("control", allocation.control_path), ("qmp", allocation.qmp_path)):
        if path.parent != allocation.runtime_dir or not path.is_absolute() or "," in path.name:
            raise ValueError("unsupported_qemu_path")
        if limit is not None and lengths[name] > limit:
            if getattr(driver, "relative_sockets", False) is not True:
                raise SocketPathTooLong(lengths, limit)
            # The observer must also be able to reach this exact socket.
            with unix_socket_address(path) as address:
                if max(len(os.fsencode(path.name)), len(os.fsencode(address))) > limit:
                    raise SocketPathTooLong(lengths, limit)
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ValueError("runtime_socket_in_use")


def check_launch_files(allocation, driver):
    """Validate the same private files at admission and immediately before launch."""
    try:
        folder = safe_directory(allocation.runtime_dir).stat()
        if folder.st_uid != os.geteuid() or stat.S_IMODE(folder.st_mode) != 0o700:
            raise ValueError("Unsafe runtime directory")
    except (OSError, ValueError) as exc:
        raise ValueError("habitat_directory_unavailable") from exc
    check_socket_paths(allocation, driver)
    try:
        check_disks(allocation)
        for disk in (allocation.disk_path, *(path for path, _ in allocation.data_disks)):
            if disk.stat().st_mode & 0o600 != 0o600:
                raise ValueError("Disk is not writable")
    except (OSError, ValueError) as exc:
        raise ValueError("habitat_disk_changed") from exc
    try:
        binding = allocation.runtime_dir / "member.json"
        expected = canonical({"principal": allocation.member_id, "scope": allocation.scope}).encode("ascii")
        checked_file(binding, len(expected))
        if binding.read_bytes() != expected:
            raise ValueError("Member binding differs")
    except (OSError, ValueError) as exc:
        raise ValueError("habitat_binding_changed") from exc


def _valid_boot_id(value):
    try:
        parsed = UUID(value)
        return parsed.int != 0 and str(parsed) == value
    except (ValueError, TypeError, AttributeError):
        return False


def process_identity(pid):
    """Return None only for a confirmed absent process or a zombie."""
    if type(pid) is not int or pid <= 0 or not sys.platform.startswith("linux"):
        raise ValueError("Process identity unavailable")
    try:
        raw = (Path("/proc") / str(pid) / "stat").read_text(encoding="ascii")
    except (FileNotFoundError, ProcessLookupError):
        return None
    name, _, state = raw.rpartition(") ")
    fields = state.split()
    if (not name.startswith(f"{pid} (") or len(fields) < 20 or not fields[19].isdecimal()
            or len(fields[0]) != 1):
        raise ValueError("Malformed process identity")
    if fields[0] == "Z":
        return None
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not _valid_boot_id(boot):
        raise ValueError("Invalid host boot identity")
    return {"pid": pid, "process_start": fields[19], "host_boot": boot}


class Qmp:
    def __init__(self, path, timeout):
        self.deadline = time.monotonic() + timeout
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(timeout)
        self.stream = None
        self.index = 0
        try:
            with unix_socket_address(path) as address:
                self.socket.connect(address)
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
    """A bootable private raw disk, user NAT and isolated control sockets."""

    # Preparation is side-effect free. Only a positive authorization can
    # hand the command to Popen or the independent systemd user manager.
    dispatch_on_authorize = True
    relative_sockets = True
    socket_path_limit = 107  # Linux sockaddr_un.sun_path includes the trailing NUL.

    def __init__(self, *, qemu_binary="qemu-system-x86_64", timeout_seconds=5, managed_guests=False,
                 graceful_stop_seconds=None, restrict_network=False):
        if type(managed_guests) is not bool or type(restrict_network) is not bool:
            raise ValueError("Invalid guest management mode")
        self.restrict_network = restrict_network
        if graceful_stop_seconds is not None and (
                type(graceful_stop_seconds) not in (int, float) or graceful_stop_seconds <= 0):
            raise ValueError("Invalid graceful stop timeout")
        self.managed_guests = managed_guests
        self.qemu_binary = qemu_binary
        self.timeout = timeout_seconds
        self.graceful_stop_seconds = timeout_seconds if graceful_stop_seconds is None else graceful_stop_seconds

    @staticmethod
    def _binary(name):
        path = shutil.which(name)
        if path is None:
            raise ValueError("qemu_binary_unavailable")
        return path

    def _relative_paths(self, allocation):
        # Both launch modes can bind relative to the same private directory.
        return ("," in str(allocation.runtime_dir)
                or any(size > self.socket_path_limit for size in allocation.socket_path_bytes.values()))

    def command(self, allocation):
        relative = self._relative_paths(allocation)

        def option(path):
            if path is None or path.parent != allocation.runtime_dir or "," in path.name:
                raise ValueError("unsupported_qemu_path")
            if not relative and "," in str(path):
                raise ValueError("unsupported_qemu_path")
            return path.name if relative else str(path)

        binding = allocation.runtime_dir / "member.json"
        # One controller keeps the boot disk's bus and guest device unchanged
        # and avoids consuming a new PCI slot for each additional volume.
        volumes = []
        if allocation.data_disks:
            volumes.extend(["-boot", "strict=on", "-device", "virtio-scsi-pci,id=reefdata"])
        for index, (path, _) in enumerate(allocation.data_disks):
            volumes.extend(["-drive", f"file={option(path)},format=raw,if=none,id=data{index},cache=none,discard=unmap,werror=enospc",
                            "-device", f"scsi-hd,drive=data{index},bus=reefdata.0,scsi-id=0,lun={index},"
                            f"serial=reefdata{index}"])
        validate_ports(allocation.host_port_start, allocation.host_port_width)
        rules = (f"hostfwd={protocol}:0.0.0.0:{port}-:{port}"
                 for port in range(allocation.host_port_start, allocation.host_port_end + 1)
                 for protocol in ("tcp", "udp"))
        binary = self._binary(allocation.qemu_binary or self.qemu_binary)
        if relative:
            binary = os.path.abspath(binary)
        if allocation.deployment_version is not None and allocation.qemu_sha256 is None:
            raise ValueError("qemu_binary_unverified")
        if allocation.qemu_sha256 is not None and binary_digest(binary) != allocation.qemu_sha256:
            raise ValueError("qemu_binary_changed")
        cpu = "host" if allocation.nested_virtualization else "host,-vmx,-svm"
        network = "user,id=reefnet," + ("restrict=on," if self.restrict_network else "")
        return [binary, "-no-user-config", "-nodefaults", "-display", "none",
                "-machine", "q35,accel=kvm,dump-guest-core=off,mem-merge=off", "-cpu", cpu,
                "-m", str(allocation.memory_mb), "-smp", str(allocation.vcpus),
                "-name", "reef-" + allocation.member_id, "-uuid", allocation.vm_uuid,
                "-fw_cfg", "name=opt/reef/member,file=" + option(binding),
                "-netdev", network + ",".join(rules),
                "-device", "virtio-net-pci,netdev=reefnet",
                "-serial", "null", "-chardev", "socket,id=reefctl,path=" + option(allocation.control_path)
                    + ",server=on,wait=off", "-serial", "chardev:reefctl",
                "-qmp", "unix:" + option(allocation.qmp_path) + ",server=on,wait=off",
                "-drive", "file=" + option(allocation.disk_path) + ",format=raw,if=none,id=state,cache=none,werror=enospc",
                "-device", "virtio-blk-pci,drive=state,bootindex=1",
                *volumes,
                "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]

    def check_launch(self, allocation):
        """Reject known launch failures before Core records a start intent."""
        self._prepare(allocation)

    def _prepare(self, allocation):
        if (not sys.platform.startswith("linux") or os.geteuid() == 0
                or not os.access("/dev/kvm", os.R_OK | os.W_OK)):
            raise ValueError("non_root_linux_kvm_required")
        check_descriptors(len(allocation.data_disks), allocation.host_port_width)

        if (not re.fullmatch("[a-f0-9]{32}", allocation.start_id or "")
                or allocation.vm_uuid != str(UUID(allocation.start_id))):
            raise ValueError("invalid_original_guest_start")
        check_launch_files(allocation, self)
        command = self.command(allocation)
        check_ports_free(allocation.host_port_start, allocation.host_port_width)
        if self.managed_guests:
            try:
                version = self._manager(["/usr/bin/systemctl", "--user", "show", "--property=Version", "--value"])
                major = re.match(r"([0-9]+)\b", version)
                if not major or int(major[1]) < 254 or not os.access("/usr/bin/systemd-run", os.X_OK):
                    raise ValueError("guest_manager_unavailable")
                linger = self._manager(["/usr/bin/loginctl", "show-user", str(os.geteuid()),
                                        "--property=Linger", "--value"])
                if linger != "yes":
                    raise ValueError("guest_manager_unavailable")
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("guest_manager_unavailable") from exc
        return command

    def _manager(self, command):
        return subprocess.run(command, check=True, stdin=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
                              close_fds=True, timeout=self.timeout,
                              env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                                   "XDG_RUNTIME_DIR": "/run/user/" + str(os.geteuid())}).stdout.strip()

    def _managed_launch(self, start_id, command, cwd):
        # Use the independent, lingering user manager. No automatic guest
        # restart, inherited host secrets, or fallback into Core's cgroup.
        working_directory = ["--working-directory=" + str(cwd)] if cwd else []
        unit = "reef-guest-" + start_id + ".service"
        self._manager(["/usr/bin/systemd-run", "--user", "--no-ask-password", "--quiet", "--collect",
                       "--unit=" + unit, "--service-type=exec", "--expand-environment=no", *working_directory,
                       "--property=Restart=no", "--property=LimitNOFILE=4096:524288",
                       "--property=NoNewPrivileges=yes", "--property=UMask=0077",
                       "--property=LimitCORE=0", "--property=StandardOutput=null",
                       "--property=StandardError=null", "--", "/usr/bin/env", "-i",
                       "PATH=/usr/bin:/bin", "LANG=C.UTF-8", *command])
        pid = self._manager(["/usr/bin/systemctl", "--user", "show", "--property=MainPID", "--value", unit])
        if not pid.isdecimal() or int(pid) <= 1:
            raise RuntimeError("Original guest manager process unavailable")
        return int(pid)

    def launch(self, allocation, *, authorize):
        command = self._prepare(allocation)
        cwd = allocation.runtime_dir if self._relative_paths(allocation) else None
        if authorize() is not True:
            raise PermissionError("Current habitat start authority unavailable")
        if self.managed_guests:
            pid = self._managed_launch(allocation.start_id, command, cwd)
        else:
            child = subprocess.Popen(command, cwd=cwd,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                                     env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, umask=0o077)
            _CHILDREN[allocation.start_id] = child
            pid = child.pid
        identity = process_identity(pid)
        if identity is None:
            raise RuntimeError("Original QEMU process identity unavailable")
        return identity

    @contextmanager
    def _qmp(self, allocation, timeout=None):
        path = allocation.qmp_path
        if (path is None or not stat.S_ISSOCK(path.lstat().st_mode)
                or path.resolve() != path):
            raise ValueError("Original QMP socket unavailable")
        connection = Qmp(path, self.timeout if timeout is None else timeout)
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

    @staticmethod
    def resident_memory_mb(allocation):
        """Count proportional anonymous pages only for the same observed QEMU process."""
        pid = allocation.pid
        expected = {"pid": pid, "process_start": allocation.process_start, "host_boot": allocation.host_boot}
        try:
            if pid is None or process_identity(pid) != expected:
                return 0
            rollup = (Path("/proc") / str(pid) / "smaps_rollup").read_text(encoding="ascii")
            values = re.findall(r"^Pss_Anon:[ \t]+([0-9]+) kB$", rollup, re.MULTILINE)
            if len(values) == 1 and process_identity(pid) == expected:
                return min(allocation.memory_mb, int(values[0]) // 1024)
        except (OSError, ValueError):
            pass
        return 0

    def observe(self, allocation, timeout=None):
        child = _CHILDREN.get(allocation.start_id)
        if child is not None and child.poll() is not None:
            del _CHILDREN[allocation.start_id]
        try:
            ceiling = self.timeout if timeout is None else min(self.timeout, timeout)
            remaining = status_deadline(ceiling) - time.monotonic()
            if remaining <= 0:
                return {"state": "unknown", "reason": "original_qemu_unconfirmed"}
            with self._qmp(allocation, timeout=remaining) as qmp:
                status = qmp.command("query-status")
                if status.get("running") is True and status.get("status") == "running":
                    return {"state": "running", **qmp.identity}
                if status.get("status") == "io-error":
                    return {"state": "unknown", "reason": "qemu_io_error", "io_error": True, **qmp.identity}
                return {"state": "unknown", "reason": "qemu_not_running", **qmp.identity}
        except Exception:
            if allocation.pid is not None:
                try:
                    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                except (OSError, ValueError):
                    boot = None
                if _valid_boot_id(boot) and _valid_boot_id(allocation.host_boot):
                    if boot != allocation.host_boot:
                        # The recorded process belonged to a kernel boot that ended.
                        # This says nothing about completion of its guest operations.
                        return {"state": "stopped"}
                    try:
                        identity = process_identity(allocation.pid)
                    except (OSError, ValueError):
                        return {"state": "unknown", "reason": "original_qemu_unconfirmed"}
                    if identity is None or (isinstance(allocation.process_start, str)
                            and allocation.process_start.isdecimal() and identity["host_boot"] == boot
                            and identity["process_start"] != allocation.process_start):
                        return {"state": "stopped"}
            return {"state": "unknown", "reason": "original_qemu_unconfirmed"}

    def _observe_until(self, allocation, deadline):
        # Each QMP session otherwise receives a fresh driver timeout and can
        # outlast the outer wait. Substitute drivers keep the one-argument
        # observe contract.
        remaining = min(self.timeout, deadline - time.monotonic())
        if remaining <= 0:
            return {"state": "unknown", "reason": "original_qemu_unconfirmed"}
        try:
            parameters = inspect.signature(self.observe).parameters
        except (TypeError, ValueError):
            return self.observe(allocation)
        if ("timeout" in parameters
                or any(parameter.kind is inspect.Parameter.VAR_KEYWORD
                       for parameter in parameters.values())):
            return self.observe(allocation, timeout=remaining)
        return self.observe(allocation)

    def _wait_stopped(self, allocation, duration):
        deadline = time.monotonic() + duration
        last = {"state": "unknown"}
        observed = False
        while True:
            if observed and time.monotonic() >= deadline:
                return last
            last = self._observe_until(allocation, deadline)
            observed = True
            if last["state"] == "stopped":
                return last
            if time.monotonic() >= deadline:
                return last
            time.sleep(.02)

    def _send_qmp_stop(self, allocation, command, *, authorize, timeout=None):
        with self._qmp(allocation, timeout=timeout) as qmp:
            if authorize() is not True:
                raise PermissionError("Current habitat stop authority unavailable")
            try:
                qmp.command(command)
            except (OSError, ValueError):
                pass

    @staticmethod
    def _pidfd_supported(pid):
        return (type(pid) is int and pid > 1 and pid != os.getpid()
                and callable(getattr(os, "pidfd_open", None))
                and callable(getattr(signal, "pidfd_send_signal", None)))

    def matches_process(self, allocation, *, proc=Path("/proc")):
        """Rebind a lost QMP connection to the original executable and VM identity."""
        pid = allocation.pid
        if (not self._pidfd_supported(pid) or type(allocation.start_id) is not str
                or not allocation.process_start or not allocation.host_boot):
            return False
        expected = {"pid": pid, "process_start": allocation.process_start, "host_boot": allocation.host_boot}
        try:
            if (process_identity(pid) != expected or str(UUID(allocation.start_id)) != allocation.vm_uuid):
                return False
            directory = proc / str(pid)
            binary = self._binary(allocation.qemu_binary or self.qemu_binary)
            if (directory.stat().st_uid != os.geteuid() or not (directory / "exe").samefile(binary)
                    or allocation.qemu_sha256 is not None and binary_digest(binary) != allocation.qemu_sha256):
                return False
            with (directory / "cmdline").open("rb") as stream:
                command = stream.read(131073)
            if len(command) > 131072 or not command.endswith(b"\x00"):
                return False
            args = command.split(b"\x00")
            for flag, value in ((b"-uuid", allocation.vm_uuid), (b"-name", "reef-" + allocation.member_id)):
                if args.count(flag) != 1 or args[args.index(flag) + 1] != os.fsencode(value):
                    return False
            return process_identity(pid) == expected
        except (OSError, ValueError, TypeError):
            return False

    @staticmethod
    def _exited(pidfd, deadline):
        watcher = select.poll()
        watcher.register(pidfd, select.POLLIN)
        events = watcher.poll(max(0, int(1000 * (deadline - time.monotonic()))))
        return any(flags & select.POLLIN for _, flags in events)

    def _contain_original(self, allocation, authorize, deadline):
        """Never signal a numeric PID. An expired wait cannot establish process exit."""
        if not self._pidfd_supported(allocation.pid) or time.monotonic() >= deadline:
            return False
        try:
            pidfd = os.pidfd_open(allocation.pid)
        except (OSError, ValueError, OverflowError):
            return False
        try:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if time.monotonic() >= deadline or not self.matches_process(allocation):
                    return False
                if authorize() is not True:
                    raise PermissionError("Current habitat stop authority unavailable")
                now = time.monotonic()
                if now >= deadline:
                    return False
                try:
                    signal.pidfd_send_signal(pidfd, sig)
                    if self._exited(pidfd, (deadline + now) / 2 if sig == signal.SIGTERM else deadline):
                        return True
                except OSError:
                    return False
            return False
        finally:
            os.close(pidfd)

    def _wait_running(self, allocation, duration):
        deadline = time.monotonic() + duration
        last = {"state": "unknown"}
        observed = False
        while True:
            if observed and time.monotonic() >= deadline:
                return last
            last = self._observe_until(allocation, deadline)
            observed = True
            if last["state"] in {"running", "stopped"} or last.get("io_error"):
                return last
            if time.monotonic() >= deadline:
                return last
            time.sleep(.02)

    def resume(self, allocation, *, authorize):
        with self._qmp(allocation) as qmp:
            status = qmp.command("query-status")
            if status.get("status") != "io-error":
                if status.get("running") is True and status.get("status") == "running":
                    return {"state": "running", **qmp.identity}
                raise ValueError("habitat_not_io_error")
            if authorize() is not True:
                raise PermissionError("Current habitat resume authority unavailable")
            qmp.command("cont")
        result = self._wait_running(allocation, self.timeout)
        if result["state"] == "running" or result.get("io_error"):
            return result
        return {"state": result["state"], "reason": "original_resume_unconfirmed"}

    def stop(self, allocation, *, authorize, force=False):
        if type(force) is not bool:
            raise ValueError("Invalid force stop flag")
        if not allocation.io_error:
            try:
                self._send_qmp_stop(allocation, "system_powerdown", authorize=authorize)
            except PermissionError:
                raise
            except (OSError, ValueError):
                if not force:
                    return {"state": "unknown", "reason": "original_stop_unconfirmed"}
            else:
                result = self._wait_stopped(allocation, self.graceful_stop_seconds)
                if result["state"] == "stopped":
                    return result
                if not force:
                    return {"state": result["state"], "reason": "graceful_stop_timed_out"}
        elif not force:
            return {"state": "unknown", "reason": "graceful_stop_timed_out"}
        # Reserve part of the existing force wait for identity-bound containment.
        started = time.monotonic()
        deadline = started + self.timeout
        qmp_deadline = started + self.timeout / 2
        try:
            self._send_qmp_stop(allocation, "quit", authorize=authorize, timeout=self.timeout / 2)
        except PermissionError:
            raise
        except (OSError, ValueError):
            pass
        result = self._wait_stopped(allocation, max(0, qmp_deadline - time.monotonic()))
        if result["state"] == "stopped":
            return result
        if self._contain_original(allocation, authorize, deadline):
            return {"state": "stopped"}
        return {"state": "unknown", "reason": "original_stop_unconfirmed"}
