"""Build a credential-free member initramfs and proxy its bound guest tools."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess
import sys
import sysconfig
import threading
import time
from uuid import uuid4

from reef.capabilities import Context
from reef.capabilities.contracts import CommandSpec, Field, Outcome, json_copy


MAX_FRAME = 32768
_INIT = b"""#!/bin/busybox sh
export PATH=/usr/bin:/bin
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev
/bin/busybox mkdir -p /state /tmp /run
/bin/busybox mount -t tmpfs -o mode=1777 tmpfs /tmp
attempt=0
while [ ! -b /dev/vda ] && [ "$attempt" -lt 100 ]; do
  /bin/busybox sleep 0.1
  attempt=$((attempt + 1))
done
/bin/busybox mount -t ext4 -o rw,nosuid,nodev /dev/vda /state || exec /bin/busybox poweroff -f
/bin/busybox chmod 600 /dev/ttyS0 /dev/ttyS1 /dev/vda
exec /usr/bin/python3 -I -B /opt/reef/guest_runtime.py
"""


def _entry(number, name, mode, contents=b"", *, device=(0, 0)):
    encoded = name.encode("utf-8") + b"\0"
    fields = (number, mode, 0, 0, 1, 0, len(contents), 0, 0, *device, len(encoded), 0)
    header = b"070701" + "".join("%08x" % value for value in fields).encode("ascii") + encoded
    return header + bytes(-len(header) % 4) + contents + bytes(-len(contents) % 4)


def build_guest_image(output, *, principal, scope, busybox="/usr/bin/busybox", python_executable=None):
    """Build on the Linux core host using its installed, trusted Python runtime.

    No package installation or model access occurs. Only Python's standard
    library, required shared libraries, BusyBox and Reef capability code enter
    the initramfs. The separately provisioned private ext4 disk holds state.
    """
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Member images must be built on the Linux core host")
    Context(principal, scope, str(uuid4()))
    output = Path(output).absolute()
    if output.exists() or output.parent.resolve(strict=True) != output.parent:
        raise ValueError("Image output must be a new file in a canonical directory")
    python = Path(python_executable or sys.executable).resolve(strict=True)
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    binary = Path(busybox).resolve(strict=True)
    files, links, directories = {}, {}, {"dev", "proc", "sys", "state", "tmp", "run"}

    def add(name, data, mode=0o644):
        path = Path(name.lstrip("/"))
        if ".." in path.parts:
            raise ValueError("Invalid guest image path")
        files[path.as_posix()] = (data, stat.S_IFREG | mode)
        directories.update(parent.as_posix() for parent in path.parents if str(parent) != ".")

    add("usr/bin/python3", python.read_bytes(), 0o755)
    add("bin/busybox", binary.read_bytes(), 0o755)
    for name in ("sh", "ls", "cat", "head", "tail", "wc", "sort", "mkdir", "rm", "cp", "mv", "sleep",
                 "printf", "sha256sum", "id", "pwd", "env", "touch", "uname", "find", "grep", "sed"):
        links["bin/" + name] = "busybox"
    shared = [python, binary]
    for path in sorted(stdlib.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        add(path.as_posix(), path.read_bytes(), 0o755 if path.suffix == ".so" else 0o644)
        if path.suffix == ".so":
            shared.append(path)
    for executable in shared:
        result = subprocess.run(["ldd", str(executable)], capture_output=True, text=True, timeout=10,
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        if result.returncode and "not a dynamic executable" not in result.stdout + result.stderr:
            raise ValueError("Cannot determine trusted runtime dependencies")
        for match in re.finditer(r"(?:=>\s+)?(/[^\s()]+)", result.stdout):
            dependency = Path(match.group(1))
            add(dependency.as_posix(), dependency.read_bytes(), 0o755)
    source = Path(__file__).resolve().parents[2]
    for relative in ("__init__.py", "capabilities/__init__.py", "capabilities/contracts.py",
                     "capabilities/_impl/__init__.py", "capabilities/_impl/session.py",
                     "capabilities/_impl/workspace.py"):
        add("opt/reef-source/reef/" + relative, (source / relative).read_bytes())
    add("opt/reef/guest_runtime.py", Path(__file__).with_name("guest_runtime.py").read_bytes())
    add("etc/reef/member.json", json.dumps({"principal": principal, "scope": scope}).encode(), 0o400)
    add("init", _INIT, 0o755)
    contents = []
    number = 1
    for directory in sorted(directories, key=lambda value: (value.count("/"), value)):
        contents.append(_entry(number, directory, stat.S_IFDIR | 0o755))
        number += 1
    for name, device in (("dev/console", (5, 1)), ("dev/ttyS0", (4, 64)), ("dev/ttyS1", (4, 65))):
        contents.append(_entry(number, name, stat.S_IFCHR | 0o600, device=device))
        number += 1
    for name, target in sorted(links.items()):
        contents.append(_entry(number, name, stat.S_IFLNK | 0o777, target.encode()))
        number += 1
    for name, (data, mode) in sorted(files.items()):
        contents.append(_entry(number, name, mode, data))
        number += 1
    contents.append(_entry(0, "TRAILER!!!", 0))
    raw = b"".join(contents)
    if len(raw) > 128 * 1024 * 1024:
        raise ValueError("Guest runtime image exceeds profile budget")
    with output.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    output.chmod(0o400)
    return output


def _decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate transport key")
            result[key] = value
        return result
    return json_copy(json.loads(raw, object_pairs_hook=unique), MAX_FRAME)


class GuestChannel:
    """One correlated serial exchange, never an implicit side-effect retry."""

    def __init__(self, control_path, *, principal, scope, verify, peer_pid=None, timeout_seconds=75):
        if (not callable(verify) or type(peer_pid) is not int or peer_pid <= 0
                or type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds <= 120):
            raise ValueError("Pinned Habitat verification and finite timeout are required")
        self.path = Path(control_path).absolute()
        self.principal, self.scope = principal, scope
        self.verify, self.peer_pid, self.timeout_seconds = verify, peer_pid, timeout_seconds
        self._thread_lock = threading.Lock()

    @contextmanager
    def _exclusive(self):
        with self._thread_lock:
            import fcntl
            lock_path = self.path.with_name("guest-channel.lock")
            if lock_path.is_symlink():
                raise ValueError("Redirected guest transport lock")
            descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield
            finally:
                os.close(descriptor)

    def request(self, method, *, context=None, **arguments):
        identity = uuid4().hex
        request = {"request_id": identity, "method": method, **arguments}
        if context is not None:
            request["context"] = {"principal": context.principal, "scope": context.scope,
                                  "guest_boot": context.guest_boot}
        raw = json.dumps(json_copy(request, MAX_FRAME), ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        if len(raw) > MAX_FRAME + 1:
            raise ValueError("Guest request exceeds transport budget")
        with self._exclusive():
            if self.verify() is not True:
                raise ValueError("Original Habitat is not verified")
            info = self.path.lstat()
            if self.path.resolve(strict=True) != self.path or not stat.S_ISSOCK(info.st_mode):
                raise ValueError("Guest transport socket unavailable")
            deadline = time.monotonic() + self.timeout_seconds
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout_seconds)
                connection.connect(str(self.path))
                if not os.path.samestat(info, self.path.lstat()):
                    raise ValueError("Guest socket changed during connection")
                if self.peer_pid is not None:
                    peer = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if peer[0] != self.peer_pid or peer[1] != os.getuid():
                        raise ValueError("Guest socket peer differs from pinned QEMU")
                connection.sendall(raw)
                buffer = b""
                discarded = 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Guest response unconfirmed")
                    connection.settimeout(remaining)
                    chunk = connection.recv(4096)
                    if not chunk:
                        raise OSError("Guest control connection closed")
                    buffer += chunk
                    if len(buffer) > MAX_FRAME * 2:
                        raise ValueError("Guest response exceeds frame budget")
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if len(line) > MAX_FRAME:
                            raise ValueError("Guest response exceeds frame budget")
                        response = _decode(line)
                        if response.get("request_id") != identity:
                            discarded += 1
                            if discarded > 16:
                                raise ValueError("Guest response correlation unavailable")
                            continue
                        bound = response.get("context")
                        if (type(bound) is not dict or bound.get("principal") != self.principal
                                or bound.get("scope") != self.scope
                                or context is not None and bound.get("guest_boot") != context.guest_boot):
                            raise ValueError("Guest identity or boot differs")
                        Context(**bound)
                        return response

    def hello(self):
        result = self.request("hello")
        value = result["result"]
        if (value.get("protocol") != "reef-guest-tools-v1" or value.get("service_uid") != 0
                or value.get("member_uid") != 1000 or value.get("workspace") != "/state/workspace"):
            raise ValueError("Guest execution boundary differs")
        return Context(**result["context"])


class GuestWorkspaceAdapter:
    """Normal capability facade; every operation runs in the member's QEMU."""

    name, version = "workspace", 1
    commands = {
        "list": CommandSpec("List a directory inside this member's QEMU workspace.",
            {"path": Field(str, required=False, max_length=256)}),
        "read": CommandSpec("Read a UTF-8 file inside this member's QEMU workspace.",
            {"path": Field(str, max_length=256)}),
        "write": CommandSpec("Create or replace a UTF-8 file inside this member's QEMU workspace.",
            {"path": Field(str, max_length=256), "content": Field(str, max_length=8192)}, mutating=True,
            effects=("member_guest_filesystem_write",)),
        "run": CommandSpec("Execute an argument vector as the unprivileged member inside its QEMU. "
            "The workspace is /state/workspace; Python is /usr/bin/python3. Network is disabled.",
            {"command": Field(list, max_length=64), "timeout_seconds": Field(int, minimum=1, maximum=60)},
            mutating=True, effects=("member_guest_process_execution",)),
    }

    def __init__(self, context, channel):
        if context.principal != channel.principal or context.scope != channel.scope:
            raise ValueError("Guest channel belongs to a different member")
        self.context, self.channel = context, channel
        self._terminal = {}

    def _request(self, method, **arguments):
        try:
            reply = self.channel.request(method, context=self.context, **arguments)
            value = reply["result"]
            if (type(value) is not dict or set(value) != {"status", "reason", "operation", "result"}
                    or value["status"] not in {"known", "unknown", "rejected"}):
                raise ValueError("Invalid guest result")
            reference = value["operation"]
            operation_id = (arguments["operation"]["operation_id"] if method == "lookup"
                            else arguments["command"].get("operation_id"))
            expected = ({"principal": self.context.principal, "scope": self.context.scope,
                         "capability": self.name, "version": self.version, "operation_id": operation_id}
                        if operation_id is not None else None)
            if reference != expected:
                raise ValueError("Guest response differs from original operation")
            if reference is not None:
                if reply.get("operation_complete") is True and value["status"] == "known":
                    self._terminal[reference["operation_id"]] = json_copy(value["result"])
            return Outcome(value["status"], value["result"], value["reason"])
        except Exception:
            return Outcome("unknown", reason="guest_operation_unconfirmed")

    def execute(self, action, arguments, operation_id):
        command = {"version": self.version, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return self._request("execute", command=command)

    def lookup(self, operation_id):
        reference = {"principal": self.context.principal, "scope": self.context.scope,
                     "capability": self.name, "version": self.version, "operation_id": operation_id}
        return self._request("lookup", operation=reference)

    def operation_complete(self, operation_id, outcome):
        return operation_id in self._terminal and self._terminal[operation_id] == outcome["result"]
