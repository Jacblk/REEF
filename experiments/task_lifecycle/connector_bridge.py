"""Portable byte transport and original shell exit witness for connector trials."""

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from experiments.task_lifecycle.task_protocol import guest_init
from experiments.task_lifecycle.task_recovery import process_alive, process_start


class LocalBridge:
    """The shell writes its own output. This pump only copies input bytes."""

    def __init__(self, root, binding):
        self.root = Path(root).resolve(strict=True)
        self.stopped = threading.Event()
        self.error = None
        busybox = os.environ.get("REEF_INDEX_BUSYBOX")
        shell = busybox or shutil.which("bash") or shutil.which("sh")
        if shell is None:
            raise RuntimeError("A local shell is required")
        directory = self.root / "guest"
        directory.mkdir(mode=0o700)
        (directory / "guest.sh").write_bytes(guest_init())
        self.input = self.root / "connector-input.raw"
        self.output = self.root / "guest-serial.raw"
        self.input.touch(mode=0o600, exist_ok=False)
        setup = '. ./guest.sh; bb() { command "$@"; }; boot=$1; release=fixture; session'
        argv = [shell]
        if busybox:
            setup = '. ./guest.sh; bb() { "$REEF_INDEX_BUSYBOX" "$@"; }; boot=$1; release=fixture; session'
            argv.append("sh")
        with self.output.open("xb", buffering=0) as output, (directory / "stderr.raw").open("xb") as errors:
            self.process = subprocess.Popen([*argv, "-c", setup, "fixture", binding["guest_boot"]],
                cwd=directory, stdin=subprocess.PIPE, stdout=output, stderr=errors, bufsize=0)
        self.start = process_start(self.process.pid)
        if self.start is None:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            raise ValueError("Original shell identity is unavailable")
        self.pump = threading.Thread(target=self._copy_bytes, daemon=True)
        self.pump.start()

    def _copy_bytes(self):
        try:
            with self.input.open("rb", buffering=0) as source:
                while not self.stopped.is_set():
                    data = source.read(8192)
                    if data:
                        self.process.stdin.write(data)
                    elif self.process.poll() is not None:
                        break
                    else:
                        self.stopped.wait(.003)
        except (BrokenPipeError, OSError) as error:
            self.error = error

    def wait_release(self, timeout=10):
        code = self.process.wait(timeout=timeout)
        absent = not process_alive(self.process.pid, self.start)
        if self.error is not None or code != 0 or not absent:
            raise ValueError("Original shell normal exit was not established")
        return {"pid": self.process.pid, "process_start": self.start,
                "returncode": code, "process_absent": absent}

    def close(self):
        self.stopped.set()
        self.pump.join(2)
        self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.pump.join(2)


def start_local_bridge(root, binding):
    bridge = LocalBridge(root, binding)
    pipe = bridge.input.stat()
    serial = bridge.output.stat()
    return bridge, {"kind": "local", "guest_pid": bridge.process.pid, "process_start": bridge.start,
                    "input_path": str(bridge.input), "output_path": str(bridge.output),
                    "input_identity": [pipe.st_dev, pipe.st_ino], "output_identity": [serial.st_dev, serial.st_ino]}


class LocalStream:
    def __init__(self, transport, deadline_ns, offset):
        if not process_alive(transport["guest_pid"], transport["process_start"]):
            raise ValueError("Original shell identity differs")
        self.deadline_ns = deadline_ns
        self.output = Path(transport["output_path"]).open("rb", buffering=0)
        try:
            self.input = Path(transport["input_path"]).open("r+b", buffering=0)
            try:
                for label, stream in (("input", self.input), ("output", self.output)):
                    info = os.fstat(stream.fileno())
                    if [info.st_dev, info.st_ino] != transport[label + "_identity"]:
                        raise ValueError("Original local transport identity differs")
                self.input.seek(0, os.SEEK_END)
                self.output.seek(offset)
            except BaseException:
                self.input.close()
                raise
        except BaseException:
            self.output.close()
            raise

    @property
    def offset(self):
        return self.output.tell()

    def send(self, line):
        self.input.write((line + "\n").encode("ascii"))

    def line(self, prefix, timeout):
        end = min(time.time_ns() + int(timeout * 1e9), self.deadline_ns)
        data = bytearray()
        while time.time_ns() < end:
            block = self.output.readline(1026 - len(data))
            data.extend(block)
            if len(data) > 1025:
                raise ValueError("Oversized guest line")
            if data.endswith(b"\n"):
                line = data.rstrip(b"\r\n").decode("ascii")
                if not line.startswith(prefix):
                    raise ValueError("Unexpected guest frame")
                return line
            if not block:
                time.sleep(.003)
        raise TimeoutError("Original guest response deadline exceeded")

    def close(self):
        self.input.close()
        self.output.close()
