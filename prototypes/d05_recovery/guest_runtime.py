"""Drive two distinct pinned Linux boot images by local QMP, serial and original pidfd."""
import contextlib
import ctypes
import grp
import json
import os
from pathlib import Path
import pwd
import re
import resource
import select
import signal
import socket
import struct
import subprocess
import tempfile
import time
import uuid

from guest_images import QEMU, digest, require

class Guest:
    def __init__(self, role, kernel, path, out, observer, log):
        self.role, self.kernel, self.image, self.out = role, kernel, path, out
        self.observer, self.log = observer, log
        self.instance = str(uuid.uuid4())
        self.buffer = b""
        self.total = 0
        self.boot = self.proc = None
        self.handles = contextlib.ExitStack()

    def start(self):
        account = pwd.getpwnam("reef-g2c-a")
        kvm = grp.getgrnam("kvm")
        require((account.pw_uid, account.pw_gid, kvm.gr_gid) == (982, 982, 992), "Launcher identity differs")
        base = Path(self.handles.enter_context(tempfile.TemporaryDirectory(prefix="d05-", dir="/run")))
        os.chown(base, account.pw_uid, account.pw_gid)
        qmp = base / "control.sock"
        kernel = self.handles.enter_context(self.kernel.open("rb"))
        initrd = self.handles.enter_context(self.image.open("rb"))
        argv = [str(QEMU), "-name", "d05-" + self.instance, "-uuid", self.instance, "-S",
                "-machine", "pc,accel=kvm", "-cpu", "host", "-smp", "1", "-m", "256",
                "-nodefaults", "-no-user-config", "-nic", "none", "-display", "none", "-parallel", "none",
                "-monitor", "none", "-serial", "stdio", "-qmp", f"unix:{qmp},server=on,wait=off",
                "-no-reboot", "-kernel", f"/proc/self/fd/{kernel.fileno()}",
                "-initrd", f"/proc/self/fd/{initrd.fileno()}", "-append",
                "console=ttyS0,115200 quiet loglevel=3 rdinit=/init panic=0"]
        stderr = self.handles.enter_context((self.out / f"{self.role}-qemu.stderr").open("xb"))
        self.serial = self.handles.enter_context((self.out / f"{self.role}-serial.raw").open("xb"))
        parent = os.getpid()
        libc = ctypes.CDLL(None)
        def guard():
            if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
                os._exit(126)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
            resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
        self.proc = subprocess.Popen(argv, pass_fds=(kernel.fileno(), initrd.fileno()), user=account.pw_uid,
                                     group=account.pw_gid, extra_groups=[kvm.gr_gid], cwd=base,
                                     env={"LC_ALL": "C"}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=stderr, preexec_fn=guard)
        self.handles.callback(self.shutdown)
        self.pidfd = os.pidfd_open(self.proc.pid)
        self.handles.callback(os.close, self.pidfd)
        self.observer.expect(self.proc.pid, self.role)
        self.observer.drain()
        sock = self.handles.enter_context(socket.socket(socket.AF_UNIX))
        sock.settimeout(6)
        deadline = time.monotonic() + 10
        while not qmp.exists():
            require(time.monotonic() < deadline and self.proc.poll() is None, "QMP unavailable")
            time.sleep(0.02)
        sock.connect(str(qmp))
        peer = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(peer[0:2] == (self.proc.pid, account.pw_uid), "Unbound QMP peer")
        self.qmp = self.handles.enter_context(sock.makefile("rwb", buffering=0))
        require("QMP" in json.loads(self.qmp.readline(65536)), "Missing QMP hello")
        self.query("qmp_capabilities")
        require(self.query("query-uuid")["UUID"] == self.instance, "QMP UUID mismatch")
        kvm_info = self.query("query-kvm")
        disks = self.query("query-block")
        require(kvm_info == {"enabled": True, "present": True} and not disks, "KVM or storage differs")
        procpath = Path("/proc") / str(self.proc.pid)
        fds = {}
        for descriptor in (procpath / "fd").iterdir():
            try:
                fds[descriptor.name] = os.readlink(descriptor)
            except FileNotFoundError:
                continue
        require("/dev/kvm" in fds.values(), "No KVM descriptor")
        self.log("guest_registered", role=self.role, instance=self.instance, pid=peer[0],
                 uid=peer[1], start_ticks=(procpath / "stat").read_text().rsplit(")", 1)[1].split()[19],
                 argv=argv, uid_status=(procpath / "status").read_text(), fds=fds, kvm=kvm_info,
                 block_devices=disks, pci=self.query("query-pci"), char_devices=self.query("query-chardev"),
                 kernel_sha256=digest(self.kernel), initrd_sha256=digest(self.image))
        self.query("cont")
        ready = self.until(rb"^D05 READY " + self.role.encode() + rb" ([0-9a-f-]{36}) ([A-Za-z0-9._+-]+)$", 60)
        self.boot = ready.group(1).decode()
        self.release = ready.group(2).decode()
        nonce = uuid.uuid4().hex
        self.send("CHALLENGE " + nonce)
        self.until(f"^D05 CHALLENGE {self.role} {nonce} {self.boot}$".encode())
        self.log("guest_boot_challenge", role=self.role, instance=self.instance, guest_boot_id=self.boot,
                 kernel_release=self.release, challenge=nonce)
        return self

    def query(self, command):
        self.qmp.write(json.dumps({"execute": command, "id": command}).encode() + b"\n")
        while True:
            data = json.loads(self.qmp.readline(262144))
            if data.get("id") == command:
                return data["return"]

    def send(self, text):
        self.log("serial_sent", role=self.role, request=text)
        self.proc.stdin.write(text.encode("ascii") + b"\n")
        self.proc.stdin.flush()

    def until(self, pattern, timeout=8):
        end = time.monotonic() + timeout
        while True:
            if b"\n" in self.buffer:
                line, self.buffer = self.buffer.split(b"\n", 1)
                match = re.search(pattern, line.strip(b"\r"))
                if match:
                    return match
                continue
            remain = end - time.monotonic()
            require(remain > 0 and select.select([self.proc.stdout], [], [], remain)[0], "Serial deadline")
            chunk = os.read(self.proc.stdout.fileno(), 8192)
            require(chunk and self.total + len(chunk) <= 512 * 1024, "Serial closed or exceeded budget")
            self.total += len(chunk)
            self.serial.write(chunk)
            self.serial.flush()
            self.buffer += chunk

    def fault(self):
        nonce = uuid.uuid4().hex
        self.send("PANIC " + nonce)
        self.until(f"^D05 FAULT K2 {nonce}$".encode())
        self.until(rb"Kernel panic - not syncing:.*(sysrq triggered crash|Fatal exception)", 15)
        self.log("serial_kernel_panic", role=self.role, instance=self.instance, injection=nonce)

    def stop(self):
        require(self.proc.poll() is None, "Target exited before scoped stop")
        signal.pidfd_send_signal(self.pidfd, signal.SIGTERM)
        self.log("bound_pidfd_signaled", instance=self.instance, pid=self.proc.pid)
        self.wait_exit()

    def wait_exit(self):
        require(select.select([self.pidfd], [], [], 15)[0], "Original instance exit missing")
        info = os.waitid(os.P_PIDFD, self.pidfd, os.WEXITED | os.WNOWAIT)
        require(info.si_pid == self.proc.pid, "Wrong exit witness")
        self.exit_evidence = dict(instance=self.instance, pid=info.si_pid,
                                  code=info.si_code, status=info.si_status)
        self.log("kernel_exit_witness", **self.exit_evidence)
        self.proc.wait(timeout=2)

    def shutdown(self):
        if self.proc.poll() is None:
            self.proc.kill()  # A direct unreaped child of this runner only.
            self.proc.wait(timeout=5)
        self.proc.stdin.close()
        self.proc.stdout.close()

    def close(self):
        self.handles.close()
