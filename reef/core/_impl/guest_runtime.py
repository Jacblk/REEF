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
import select
import socket
import subprocess
import sys
import time
from uuid import uuid4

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
    group = COMMAND_GROUP.with_name(f"command-{os.getpid()}")
    try:
        group.mkdir()
    except OSError as exc:
        raise ContainmentLost("The service requires a fresh command group") from exc

    def enter():
        # Run after fork and before exec in this single-threaded dispatcher.
        (group / "cgroup.procs").write_text("0")

    try:
        yield enter
    finally:
        try:
            (group / "cgroup.kill").write_text("1")
            for _ in range(100):
                events = (group / "cgroup.events").read_text().splitlines()
                if "populated 0" in events:
                    group.rmdir()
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


RECEIPT_BYTES = 24576


def _preview(stream, size, budget):
    stream.seek(0)
    if size <= budget:
        data = stream.read(size)
        try:
            return data.decode("utf-8"), False
        except UnicodeError:
            return data.decode("utf-8", "replace"), True
    edge = budget // 2
    start = stream.read(edge).decode("utf-8", "ignore")
    stream.seek(size - edge)
    end = stream.read(edge).decode("utf-8", "ignore")
    return start + "\n[...]\n" + end, True


def _receipt(streams, paths, cwd, code, timed_out):
    if type(code) is not int or type(timed_out) is not bool:
        raise ValueError("Invalid process result")
    sizes = {name: os.fstat(stream.fileno()).st_size for name, stream in streams.items()}
    budget = RECEIPT_BYTES
    while budget:
        result = {"exit_code": code, "timed_out": timed_out, "output_truncated": False}
        for name, stream in streams.items():
            result[name], shortened = _preview(stream, sizes[name], budget)
            result[name + "_bytes"] = sizes[name]
            result["output_truncated"] |= shortened
        if result["output_truncated"]:
            result.update({name + "_path": path.relative_to(cwd).as_posix() for name, path in paths.items()})
        if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) <= RECEIPT_BYTES:
            return result
        budget //= 2
    raise ValueError("Terminal metadata does not fit the guest receipt")


def _remove_captured_logs(job, paths, streams):
    # Never remove a replacement the member installed during execution.
    for name, path in paths.items():
        try:
            if os.path.samestat(path.lstat(), os.fstat(streams[name].fileno())):
                path.unlink()
        except OSError:
            pass
    try:
        job.rmdir()
    except OSError:
        pass


@contextmanager
def _capture(cwd, operation_id, launch):
    """Keep guest logs until complete text has a durable original receipt."""
    job = cwd / (".reef-run-" + operation_id)
    job.mkdir(mode=0o700)
    paths = {name: job / name for name in ("stdout", "stderr")}

    def private_log(path):
        return open(path, "x+b", opener=lambda name, flags: os.open(name, flags, 0o600))

    with private_log(paths["stdout"]) as output, private_log(paths["stderr"]) as errors:
        streams = {"stdout": output, "stderr": errors}
        code, timed_out = launch(output, errors)
        for stream in streams.values():
            stream.flush()
        result = _receipt(streams, paths, cwd, code, timed_out)
        yield result
        if not result["output_truncated"]:
            _remove_captured_logs(job, paths, streams)


def _wait(process, timeout_seconds):
    """Only a member-supplied interval can expire a command."""
    if timeout_seconds is None:
        process.wait()
        return False
    # Do not pass arbitrarily large integers to the platform's timed wait.
    deadline = time.monotonic_ns() + timeout_seconds * 1_000_000_000
    while True:
        remaining = deadline - time.monotonic_ns()
        if remaining <= 0:
            return process.poll() is None
        try:
            process.wait(timeout=min(remaining, 3_600_000_000_000) / 1_000_000_000)
            return False
        except subprocess.TimeoutExpired:
            continue


@contextmanager
def process_runner(command, *, cwd, timeout_seconds, operation_id=None):
    """Run as guest root, with a fresh environment and no host descriptors."""
    def launch(output, errors):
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
                    errors.write(b"Command was not found or could not be executed.\n")
                    return (127 if exc.errno == errno.ENOENT else 126), False
                raise
            try:
                timed_out = _wait(process, timeout_seconds)
            finally:
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired as exc:
                    raise ContainmentLost("Guest process did not terminate") from exc
        return process.returncode, timed_out

    with _capture(cwd, operation_id or uuid4().hex, launch) as result:
        sync_state(cwd)
        yield result


class GuestService:
    """A fixed member binding with the existing Session validation contract."""

    def __init__(self, context, workspace, journal_root, *, runner=process_runner):
        self.context = context
        self.workspace = Path(workspace)
        self.runner = runner
        self.adapter = WorkspaceAdapter(context, workspace, journal_root=journal_root, member_runner=self.run)
        self.session = Session(context, [self.adapter], authorize=lambda ctx, capability, action, *args:
            ctx == self.context and capability == "workspace" and action in
            {"list", "read", "write", "run", "lookup"})

    def run(self, command, *, cwd, timeout_seconds, operation_id):
        if self.runner is process_runner:
            return process_runner(command, cwd=cwd, timeout_seconds=timeout_seconds, operation_id=operation_id)

        def launch(output, errors):
            result = self.runner(command, cwd=cwd, timeout_seconds=timeout_seconds)
            output.write(result["stdout"].encode("utf-8"))
            errors.write(result["stderr"].encode("utf-8"))
            return result["exit_code"], result.get("timed_out", False)

        return _capture(cwd, operation_id, launch)

    @staticmethod
    def correlation(request):
        request_id = request.get("request_id") if type(request) is dict else None
        if (type(request_id) is not str or len(request_id) != 32
                or any(char not in "0123456789abcdef" for char in request_id)):
            raise ValueError("Invalid transport correlation")
        return request_id

    def handle(self, request):
        request_id = self.correlation(request)
        binding = {"principal": self.context.principal, "scope": self.context.scope,
                   "guest_boot": self.context.guest_boot}
        method = request.get("method")
        if method == "hello" and set(request) == {"request_id", "method"}:
            return {"request_id": request_id, "context": binding, "result": {
                "protocol": "reef-guest-tools-v2", "member_commands": 1, "directory_pages": 1, "service_uid": os.getuid(),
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


def serial_reply(service, raw):
    """Return one serial frame. A lost reply stays unknown and never retries."""
    request_id = operation = None
    binding = {"principal": service.context.principal, "scope": service.context.scope,
               "guest_boot": service.context.guest_boot}
    try:
        request = decode(raw)
        request_id = service.correlation(request)
        command = request.get("command") if type(request) is dict else None
        lookup = request.get("operation") if type(request) is dict else None
        source = command if type(command) is dict else lookup if type(lookup) is dict else None
        if type(source) is dict and type(source.get("operation_id")) is str:
            operation = {"principal": service.context.principal, "scope": service.context.scope,
                         "capability": "workspace", "version": 1, "operation_id": source["operation_id"]}
        result = service.handle(request)
        return json.dumps(json_copy(result, MAX_FRAME), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8") + b"\n"
    except Exception:
        if request_id is None:
            return None
        # The original operation may already have committed. Reply unknown so
        # the host can look up that ID instead of waiting for a silent timeout.
        result = {"request_id": request_id, "context": binding, "operation_complete": False,
                  "result": response("unknown", "guest_operation_unconfirmed", operation)}
        return json.dumps(json_copy(result, MAX_FRAME), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8") + b"\n"


class GuestDispatcher:
    """Only the parent speaks serial. Workers settle the original guest journal."""

    def __init__(self, service, *, foreground_seconds=5):
        self.service = service
        self.context = service.context
        self.foreground_seconds = foreground_seconds
        self.workers = {}

    def correlation(self, request):
        return self.service.correlation(request)

    def reap(self, *, wait=False):
        for pid in list(self.workers):
            child, status = os.waitpid(pid, 0 if wait else os.WNOHANG)
            if child:
                del self.workers[pid]
                if status:
                    raise ContainmentLost("Guest command worker failed")

    def _worker(self, request, receiver, sender):
        code = 1
        try:
            receiver.close()
            reply = self.service.handle(request)
            encoded = json.dumps(json_copy(reply, MAX_FRAME), ensure_ascii=False,
                                 separators=(",", ":")).encode()
            try:
                sender.sendall(encoded)
            except OSError:
                # The short foreground wait ended. The journal is authoritative.
                pass
            code = 0
        finally:
            os._exit(code)

    def _start(self, request):
        # This parent has one thread and no open database transaction.
        # Only the worker may dispatch the original mutation.
        receiver, sender = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with receiver, sender:
            pid = os.fork()
            if pid == 0:
                self._worker(request, receiver, sender)
            sender.close()
            self.workers[pid] = request["command"]["operation_id"]
            receiver.settimeout(self.foreground_seconds)
            try:
                raw = receiver.recv(MAX_FRAME)
            except TimeoutError:
                return None
            return decode(raw) if raw else None

    def handle(self, request):
        self.reap()
        self.service.correlation(request)
        command = request.get("command")
        if (type(command) is dict and command.get("action") == "run" and request.get("method") == "execute"
                and type(command.get("operation_id")) is str):
            reply = self._start(request)
            if reply is not None:
                return reply
            self.reap()
            request = {"request_id": request["request_id"], "method": "lookup",
                "context": request.get("context"), "operation": {
                    "principal": self.service.context.principal, "scope": self.service.context.scope,
                    "capability": "workspace", "version": 1, "operation_id": command["operation_id"]}}
        reply = self.service.handle(request)
        result = reply["result"]
        if (request.get("method") == "lookup" and result.get("status") == "unknown"
                and result.get("reason") in {"original_outcome_unconfirmed", "original_operation_missing"}
                and result.get("operation") == request.get("operation")
                and request["operation"]["operation_id"] in self.workers.values()):
            result["reason"] = "guest_command_pending"
        return reply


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
    service = GuestDispatcher(GuestService(context, workspace, journal))
    with open("/dev/ttyS1", "r+b", buffering=0) as control:
        os.chmod("/dev/ttyS1", 0o600)
        tty.setraw(control.fileno())
        attrs = termios.tcgetattr(control)
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(control, termios.TCSANOW, attrs)
        while True:
            if service.workers:
                service.reap()
                if not select.select([control], [], [], .25)[0]:
                    continue
            raw = control.readline(MAX_FRAME + 2)
            if not raw:
                time.sleep(.05)
                continue
            if not raw.endswith(b"\n") or len(raw) > MAX_FRAME + 1:
                # Discard this frame, never join its tail to another request.
                while raw and not raw.endswith(b"\n"):
                    raw = control.readline(MAX_FRAME + 2)
                continue
            encoded = serial_reply(service, raw)
            if encoded is None:
                continue
            try:
                remaining = memoryview(encoded)
                while remaining:
                    written = control.write(remaining)
                    if not written:
                        raise OSError("No progress writing to the serial channel")
                    remaining = remaining[written:]
            except Exception:
                # The journal remains authoritative if the serial write fails.
                continue


if __name__ == "__main__":
    main()
