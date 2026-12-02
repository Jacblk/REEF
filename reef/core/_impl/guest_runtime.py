"""Trusted guest dispatcher; packaged into a member's immutable initramfs.

Only this root-owned process opens the serial control port and operation journal.
Member programs run as UID/GID 1000 and receive no core credentials or host mount.
"""

import ctypes
import errno
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, "/opt/reef-source")

from reef.capabilities import Context, Session, WorkspaceAdapter
from reef.capabilities.contracts import json_copy, response


MAX_FRAME = 32768
MEMBER_UID = 1000
MEMBER_GID = 1000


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
    """Exit PID 1 instead of serving root file tools beside an uncontained task."""


def _member_processes():
    found = []
    for item in Path("/proc").iterdir():
        if not item.name.isdecimal():
            continue
        try:
            # A process can make its proc directory root-owned by becoming
            # nondumpable. The kernel's actual UID fields remain authoritative.
            identities = next(line for line in (item / "status").read_text().splitlines()
                              if line.startswith("Uid:")).split()[1:]
            if str(MEMBER_UID) in identities:
                found.append(int(item.name))
        except FileNotFoundError as exc:
            # A disappearing parent may have forked a child after this proc
            # snapshot. An incomplete scan cannot prove that no task remains.
            raise ContainmentLost("Guest process set changed during containment check") from exc
        except Exception as exc:
            raise ContainmentLost("Cannot establish guest process containment") from exc
    return found


def _reap():
    while True:
        try:
            if os.waitpid(-1, os.WNOHANG)[0] == 0:
                return
        except ChildProcessError:
            return


def stop_member_processes():
    """Confirm no member process survives, or terminate the trusted dispatcher."""
    for _ in range(100):
        try:
            _reap()
            found = _member_processes()
        except Exception as exc:
            raise ContainmentLost("Cannot inspect member process containment") from exc
        if not found:
            return
        for pid in found:
            try:
                os.kill(pid, signal.SIGSTOP)
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as exc:
                raise ContainmentLost("Cannot terminate member process") from exc
        time.sleep(.01)
    raise ContainmentLost("Guest process cleanup could not be confirmed")


def sync_state():
    """Persist member filesystem effects before confirming a terminal result."""
    descriptor = os.open("/state", os.O_RDONLY | os.O_DIRECTORY)
    try:
        library = ctypes.CDLL(None, use_errno=True)
        if library.syncfs(descriptor) != 0:
            raise OSError(ctypes.get_errno(), "Guest state synchronization failed")
    finally:
        os.close(descriptor)


def process_runner(command, *, cwd, timeout_seconds):
    """Execute only inside this VM, below the root-owned control boundary."""
    def restrict():
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CPU, (timeout_seconds + 1, timeout_seconds + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        if ctypes.CDLL(None).prctl(38, 1, 0, 0, 0) != 0:
            raise OSError("Cannot prohibit privilege elevation")

    with tempfile.TemporaryFile(dir="/state/private") as output, tempfile.TemporaryFile(dir="/state/private") as errors:
        try:
            process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=output,
                stderr=errors, env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), "LANG": "C.UTF-8",
                                   "TMPDIR": "/tmp", "PYTHONDONTWRITEBYTECODE": "1"},
                user=MEMBER_UID, group=MEMBER_GID, extra_groups=[], umask=0o077,
                close_fds=True, start_new_session=True, preexec_fn=restrict)
        except OSError as exc:
            # Popen's child error pipe identifies a definite exec failure. A
            # chdir/configuration error names cwd instead; preserve uncertainty.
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
            stop_member_processes()
        sync_state()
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
                "protocol": "reef-guest-tools-v1", "service_uid": os.getuid(),
                "member_uid": MEMBER_UID, "workspace": str(self.workspace)}}
        if request.get("context") != binding:
            result = response("rejected", "guest_binding_mismatch")
        elif method == "execute" and set(request) == {"request_id", "method", "context", "command"}:
            result = self.session.execute("workspace", request["command"])
            if (result["status"] == "known" and request["command"].get("action") == "write"
                    and os.name == "posix" and os.getuid() == 0):
                # The root broker writes files, but their content belongs to the
                # member. No member process is left running between commands.
                path = self.workspace / request["command"]["arguments"]["path"]
                for item in (path, *path.parents):
                    if item == self.workspace:
                        break
                    os.chown(item, MEMBER_UID, MEMBER_GID, follow_symlinks=False)
                sync_state()
        elif method == "lookup" and set(request) == {"request_id", "method", "context", "operation"}:
            result = self.session.lookup(request["operation"])
        else:
            result = response("rejected", "invalid_guest_request")
        complete = bool(result.get("operation") and self.session.operation_complete(result["operation"], result))
        return {"request_id": request_id, "context": binding, "result": result, "operation_complete": complete}


def main():
    import tty
    if os.getuid() != 0 or os.getpid() != 1:
        raise RuntimeError("Guest dispatcher must own the isolated VM init process")
    configured = decode(Path("/etc/reef/member.json").read_bytes())
    if set(configured) != {"principal", "scope"}:
        raise ValueError("Invalid immutable member binding")
    context = Context(configured["principal"], configured["scope"],
                      Path("/proc/sys/kernel/random/boot_id").read_text().strip())
    journal, workspace = Path("/state/private"), Path("/state/workspace")
    journal.mkdir(mode=0o700, exist_ok=True)
    workspace.mkdir(mode=0o700, exist_ok=True)
    os.chmod(journal, 0o700)
    os.chown(journal, 0, 0)
    os.chown(workspace, MEMBER_UID, MEMBER_GID)
    os.chmod(workspace, 0o700)
    service = GuestService(context, workspace, journal)
    with open("/dev/ttyS1", "r+b", buffering=0) as control:
        os.chmod("/dev/ttyS1", 0o600)
        tty.setraw(control.fileno())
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
                control.write(encoded)
            except Exception:
                # No raw traceback or uncertain replacement is sent over serial.
                continue
            # PID 1 adopts and reaps terminated descendants after every command.
            _reap()


if __name__ == "__main__":
    main()
