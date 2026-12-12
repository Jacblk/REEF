"""Serial tool service installed in the member-controlled Debian guest.

The service, its journal and all guest files are accessible to guest root.
Core owns host authorization, model credentials and operation references.
"""

from contextlib import contextmanager
import ctypes
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, "/opt/reef-source")

from reef.capabilities import Context, Session, WorkspaceAdapter
from reef.capabilities.contracts import json_copy, response


MAX_FRAME = 32768
MEMBER_FILE = Path("/sys/firmware/qemu_fw_cfg/by_name/opt/reef/member/raw")
BOOT_FILE = Path("/proc/sys/kernel/random/boot_id")
COMMAND_GROUP = Path("/sys/fs/cgroup/system.slice/reef-guest.service/command")


def decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate protocol key")
            result[key] = value
        return result
    return json_copy(json.loads(raw, object_pairs_hook=unique), MAX_FRAME)


class ContainmentLost(BaseException):
    """Stop serving requests when the command group cannot be confirmed empty."""


@contextmanager
def command_group():
    """Track one serial invocation in a child of the delegated service cgroup.

    A UID sweep would also kill init and unrelated root services. A process
    group would miss descendants that call setsid(). Members can deliberately
    launch independent services through systemd, or change this service itself.
    """
    try:
        COMMAND_GROUP.mkdir()
    except OSError as exc:
        raise ContainmentLost("The service requires a fresh command group") from exc

    def enter():
        # Run after fork and before exec in this single-threaded dispatcher.
        (COMMAND_GROUP / "cgroup.procs").write_text("0")

    try:
        yield enter
    finally:
        try:
            (COMMAND_GROUP / "cgroup.kill").write_text("1")
            for _ in range(100):
                events = (COMMAND_GROUP / "cgroup.events").read_text().splitlines()
                if "populated 0" in events:
                    COMMAND_GROUP.rmdir()
                    break
                time.sleep(.01)
            else:
                raise ContainmentLost("Guest command group still populated")
        except OSError as exc:
            raise ContainmentLost("Cannot establish guest command cleanup") from exc


def sync_state(path):
    """Persist member filesystem effects before confirming a terminal result."""
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        library = ctypes.CDLL(None, use_errno=True)
        if library.syncfs(descriptor) != 0:
            raise OSError(ctypes.get_errno(), "Guest state synchronization failed")
    finally:
        os.close(descriptor)


def process_runner(command, *, cwd, timeout_seconds):
    """Run as guest root, with a fresh environment and no host descriptors."""
    with (tempfile.TemporaryFile(dir="/state/private") as output,
          tempfile.TemporaryFile(dir="/state/private") as errors):
        with command_group() as enter:
            try:
                process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=output,
                    stderr=errors, env={"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                                       "HOME": "/root", "LANG": "C.UTF-8", "TMPDIR": "/tmp"},
                    user=0, group=0, extra_groups=[], umask=0o022,
                    close_fds=True, start_new_session=True, preexec_fn=enter)
            except OSError as exc:
                # A chdir/configuration error names cwd instead of the executable.
                if exc.filename == command[0] and exc.errno in {errno.ENOENT, errno.EACCES, errno.ENOEXEC}:
                    return {"exit_code": 127 if exc.errno == errno.ENOENT else 126,
                            "stdout": "", "stderr": "Command was not found or could not be executed.\n"}
                raise
            timed_out = False
            try:
                process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise ContainmentLost("Guest process did not terminate") from exc
        sync_state(cwd)
        output.seek(0)
        errors.seek(0)
        stdout = output.read(8193).decode("utf-8", errors="replace")
        stderr = errors.read(8193).decode("utf-8", errors="replace")
        if timed_out:
            stderr = "Process deadline exceeded.\n" + stderr
        return {"exit_code": process.returncode, "stdout": stdout, "stderr": stderr}


class GuestService:
    """A fixed member binding with the existing Session validation contract."""

    def __init__(self, context, workspace, journal_root, *, runner=process_runner):
        self.context = context
        self.workspace = Path(workspace)
        self.adapter = WorkspaceAdapter(context, workspace, journal_root=journal_root, runner=runner)
        self.session = Session(context, [self.adapter], authorize=lambda ctx, capability, action, *args:
            ctx == self.context and capability == "workspace" and action in
            {"list", "read", "write", "run", "lookup"})

    def handle(self, request):
        request_id = request.get("request_id") if type(request) is dict else None
        if (type(request_id) is not str or len(request_id) != 32
                or any(char not in "0123456789abcdef" for char in request_id)):
            raise ValueError("Invalid transport correlation")
        binding = {"principal": self.context.principal, "scope": self.context.scope,
                   "guest_boot": self.context.guest_boot}
        method = request.get("method")
        if method == "hello" and set(request) == {"request_id", "method"}:
            return {"request_id": request_id, "context": binding, "result": {
                "protocol": "reef-guest-tools-v2", "service_uid": os.getuid(),
                "member_uid": 0, "workspace": str(self.workspace)}}
        if request.get("context") != binding:
            result = response("rejected", "guest_binding_mismatch")
        elif method == "execute" and set(request) == {"request_id", "method", "context", "command"}:
            result = self.session.execute("workspace", request["command"])
            if (result["status"] == "known" and request["command"].get("action") == "write"
                    and os.name == "posix" and os.getuid() == 0):
                sync_state(self.workspace)
        elif method == "lookup" and set(request) == {"request_id", "method", "context", "operation"}:
            result = self.session.lookup(request["operation"])
        else:
            result = response("rejected", "invalid_guest_request")
        complete = bool(result.get("operation") and self.session.operation_complete(result["operation"], result))
        return {"request_id": request_id, "context": binding, "result": result, "operation_complete": complete}


def guest_context():
    if os.getuid() != 0:
        raise RuntimeError("The Debian guest service requires guest root")
    configured = decode(MEMBER_FILE.read_bytes())
    if type(configured) is not dict or set(configured) != {"principal", "scope"}:
        raise ValueError("Invalid QEMU member binding")
    return Context(configured["principal"], configured["scope"], BOOT_FILE.read_text().strip())


def main():
    import termios
    import tty
    context = guest_context()
    journal, workspace = Path("/state/private"), Path("/state/workspace")
    journal.mkdir(mode=0o700, parents=True, exist_ok=True)
    workspace.mkdir(mode=0o700, exist_ok=True)
    service = GuestService(context, workspace, journal)
    with open("/dev/ttyS1", "r+b", buffering=0) as control:
        os.chmod("/dev/ttyS1", 0o600)
        tty.setraw(control.fileno())
        attrs = termios.tcgetattr(control)
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(control, termios.TCSANOW, attrs)
        while True:
            raw = control.readline(MAX_FRAME + 2)
            if not raw:
                time.sleep(.05)
                continue
            if not raw.endswith(b"\n") or len(raw) > MAX_FRAME + 1:
                # Discard this frame, never join its tail to another request.
                while raw and not raw.endswith(b"\n"):
                    raw = control.readline(MAX_FRAME + 2)
                continue
            try:
                result = service.handle(decode(raw))
                encoded = json.dumps(json_copy(result, MAX_FRAME), ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8") + b"\n"
                remaining = memoryview(encoded)
                while remaining:
                    written = control.write(remaining)
                    if not written:
                        raise OSError("No progress writing to the serial channel")
                    remaining = remaining[written:]
            except Exception:
                # No raw traceback or uncertain replacement is sent over serial.
                continue


if __name__ == "__main__":
    main()
