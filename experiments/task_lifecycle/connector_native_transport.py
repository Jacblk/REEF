"""Reopen only the two sockets of an already authenticated, running Habitat."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
import socket
import stat
import struct
import sys
import time

from experiments.task_lifecycle.task_live import require
from experiments.task_lifecycle.task_recovery import process_start


def _remaining(deadline_ns):
    remaining = (deadline_ns - time.time_ns()) / 10**9
    require(remaining > 0, "Original connector visit deadline expired")
    return remaining


def _peer(stack, path, inode, expected, deadline_ns):
    info = path.lstat()
    require(stat.S_ISSOCK(info.st_mode) and info.st_ino == inode and info.st_uid == expected[1],
            "Original Habitat socket identity changed")
    sock = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    sock.settimeout(min(5, _remaining(deadline_ns)))
    sock.connect(str(path))
    observed = list(struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)))
    require(observed == expected and os.path.samestat(path.lstat(), info),
            "Connected Habitat socket does not match its original peer")
    return sock, observed


def _query(stream, sock, command, deadline_ns):
    sock.settimeout(min(5, _remaining(deadline_ns)))
    stream.write(json.dumps({"execute": command, "id": command}).encode("ascii") + b"\n")
    while True:
        sock.settimeout(min(5, _remaining(deadline_ns)))
        line = stream.readline(65536)
        require(line.endswith(b"\n"), "Missing bounded QMP reply")
        record = json.loads(line)
        if "event" in record:
            continue
        require(record.get("id") == command and "return" in record, "QMP reply identity differs")
        return record["return"]


class AttachedSerial:
    def __init__(self, stack, serial, raw, log, deadline_ns, unit):
        self.stack, self.serial, self.raw, self.log = stack, serial, raw, log
        self.deadline_ns, self.unit, self.buffer = deadline_ns, unit, b""

    def send(self, line):
        require(type(line) is str and 0 < len(line) <= 1024 and "\n" not in line and "\r" not in line,
                "Invalid bounded serial frame")
        self.serial.settimeout(min(5, _remaining(self.deadline_ns)))
        self.serial.sendall(line.encode("ascii") + b"\n")
        self.log("to_guest", unit=self.unit, line=line)

    def line(self, prefix, timeout):
        until = time.monotonic() + min(timeout, _remaining(self.deadline_ns))
        while True:
            if b"\n" in self.buffer:
                data, self.buffer = self.buffer.split(b"\n", 1)
                if not data.startswith(b"G4 "):
                    continue
                row = data.rstrip(b"\r").decode("ascii")
                require(len(row) <= 1024 and row.startswith(prefix), "Unexpected resumed guest frame")
                self.log("from_guest", unit=self.unit, line=row)
                return row
            left = min(until - time.monotonic(), _remaining(self.deadline_ns))
            require(left > 0 and select.select([self.serial], [], [], left)[0], "Guest serial deadline")
            data = self.serial.recv(8192)
            require(data and self.raw.tell() + len(data) <= 512 * 1024, "Guest serial closed or exceeded budget")
            self.raw.write(data)
            self.buffer += data

    def close(self):
        self.stack.close()


def open_native_transport(transport, binding, deadline_ns, generation):
    require(sys.platform.startswith("linux") and generation in (1, 2), "Invalid native connector generation")
    from experiments.legacy.g4_cognition.run_stage import Events, cycle

    unit = binding["unit"]
    require(unit == "reef-task-" + binding["run_id"] + "-bootstrap-b.service"
            and transport["unit"] == unit and transport["invocation"] == binding["invocation"],
            "Original Habitat unit or invocation differs")
    original = transport["guest_pid"]
    expected = [original, transport["uid"], transport["gid"]]
    work = Path("/run") / ("reef-task-" + binding["run_id"]) / "b1"
    serial_path, qmp_path = work / "serial.sock", work / "control.sock"
    require(Path(transport["serial_path"]) == serial_path and Path(transport["qmp_path"]) == qmp_path
            and work.resolve(strict=True) == work, "Habitat socket locator changed")
    cgroup = cycle.CGROUP / unit
    state = cycle.properties(unit)
    require(state["InvocationID"] == binding["invocation"] and state["MainPID"] == str(original)
            and state["ActiveState"] == "active" and state["ControlGroup"] == "/system.slice/" + unit
            and (cgroup / "cgroup.procs").read_text().split() == [str(original)]
            and all((cgroup / key).read_text().strip() == value for key, value in cycle.LIMITS.items()),
            "Original Habitat unit or cgroup changed")
    require(Path("/proc/sys/kernel/random/boot_id").read_text().strip() == binding["reef_boot"]
            and process_start(original) == transport["process_start"] and transport["process_start"]
            and os.path.samefile(Path("/proc") / str(original) / "exe", cycle.QEMU),
            "Original Habitat process or outer boot changed")
    proof = Path(transport["capture_root"])
    folder = proof / "boot-1"
    log = Events(folder)
    with ExitStack() as stack:
        pidfd = os.pidfd_open(original)
        stack.callback(os.close, pidfd)
        qmp, qmp_peer = _peer(stack, qmp_path, transport["qmp_inode"], expected, deadline_ns)
        stream = stack.enter_context(qmp.makefile("rwb", buffering=0))
        require("QMP" in json.loads(stream.readline(65536)), "Missing QMP greeting")
        _query(stream, qmp, "qmp_capabilities", deadline_ns)
        uuid = _query(stream, qmp, "query-uuid", deadline_ns)["UUID"]
        name = _query(stream, qmp, "query-name", deadline_ns)["name"]
        status = _query(stream, qmp, "query-status", deadline_ns)
        kvm = _query(stream, qmp, "query-kvm", deadline_ns)
        block = _query(stream, qmp, "query-block", deadline_ns)
        require(uuid == transport["instance"] and name == unit[:-8] and status.get("running") is True
                and status.get("status") == "running" and kvm == {"present": True, "enabled": True}
                and block == [], "Running QEMU identity or devices differ")
        serial, serial_peer = _peer(stack, serial_path, transport["serial_inode"], expected, deadline_ns)
        require(not select.select([pidfd], [], [], 0)[0] and process_start(original) == transport["process_start"],
                "Original QEMU process exited during attachment")
        row = {"generation": generation, "pid": os.getpid(), "process_start": process_start(os.getpid()),
               "guest_pid": original, "guest_process_start": process_start(original), "unit": unit,
               "invocation": state["InvocationID"], "guest_boot": binding["guest_boot"],
               "reef_boot": binding["reef_boot"], "qmp_uuid": uuid, "qmp_name": name,
               "qmp_status": status, "qmp_kvm": kvm, "qmp_block": block, "serial_peer": serial_peer,
               "qmp_peer": qmp_peer, "serial_inode": serial_path.stat().st_ino,
               "qmp_inode": qmp_path.stat().st_ino, "observed_ns": time.time_ns()}
        with (proof / "connector-loss" / "native-attachments.jsonl").open("ab", buffering=0) as output:
            output.write(json.dumps(row, sort_keys=True).encode("ascii") + b"\n")
            os.fsync(output.fileno())
        raw = stack.enter_context((folder / "guest-serial.raw").open("ab", buffering=0))
        return AttachedSerial(stack.pop_all(), serial, raw, log, deadline_ns, unit)
