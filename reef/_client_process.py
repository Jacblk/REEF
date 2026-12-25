"""A bounded, non-interactive process group in a private Core client profile."""

from contextlib import contextmanager, suppress
from contextvars import ContextVar
import os
import selectors
import shutil
import signal
import subprocess
import time

from reef._foundation import safe_directory, trusted_ancestors


_observer = ContextVar("client_group_observer", default=None)


class ClientLineTooLarge(ValueError):
    """The next line cannot fit in the caller's remaining byte budget."""


@contextmanager
def observe_client_groups(record):
    """Bind process evidence to just this synchronous model inference."""
    token = _observer.set(record)
    try:
        yield
    finally:
        _observer.reset(token)


def group_exited(group):
    """Zero means no client. A launch without a recorded group is inconclusive."""
    if type(group) is not int or group < 0:
        return False
    if group == 0:
        return True
    if not hasattr(os, "killpg") or group > 2**31 - 1:
        return False
    try:
        os.killpg(group, 0)  # Existence check only, never signal a recovered PID.
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def start_client(*args, **kwargs):
    """Journal the launch gap before a client can consume any input, including a prompt file."""
    record = _observer.get()
    if record is None:
        return subprocess.Popen(*args, start_new_session=True, **kwargs)
    record(None)
    try:
        process = subprocess.Popen(*args, start_new_session=True, **kwargs)
    except OSError:
        record(0)
        raise
    try:
        record(process.pid)
    except BaseException:
        with suppress(OSError):
            close_client(process, immediate=True)
        raise
    return process


def exit_code(process):
    """Observe without releasing the group leader's PID until group cleanup."""
    if process.returncode is not None or not hasattr(os, "WNOWAIT"):
        return process.poll()
    try:
        status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return process.poll()
    if status is None:
        return None
    return status.si_status if status.si_code == os.CLD_EXITED else -status.si_status


def signal_client(process, *, force):
    """Only the owning launcher may signal its private, unreaped group."""
    if process.returncode is not None:
        return
    with suppress(ProcessLookupError):
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
        elif force:
            process.kill()
        else:
            process.terminate()


def wait_exit(process, seconds):
    until = time.monotonic() + seconds
    while exit_code(process) is None:
        remaining = until - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(.02, remaining))
    return True


def close_client(process, *, immediate=False):
    """Bound EOF, termination and reaping separately from the expired request."""
    try:
        if process.stdin is not None:
            with suppress(OSError):
                process.stdin.close()
        if not immediate and not wait_exit(process, .5 if process.stdin is not None else 0):
            signal_client(process, force=False)
            wait_exit(process, 1)
        # A successful launcher can leave a worker running in this group.
        signal_client(process, force=True)
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            raise TimeoutError("Client shutdown unconfirmed") from None
    finally:
        close_error = None
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError) as error:
                    close_error = close_error or error
    # Keep a shutdown failure primary even if a stream also failed.
    if close_error is not None:
        raise close_error


def trusted_client(path):
    """The optional bin directory is also searched by npm's env node shebang."""
    try:
        if not path.is_absolute() or os.pathsep in str(path.parent) or path.parent.stat().st_mode & 0o022:
            return False
        trusted_ancestors(safe_directory(path.parent))
        node = path.parent / "node"
        for program in (path, node) if node.exists() or node.is_symlink() else (path,):
            target = program.resolve(strict=True)
            trusted_ancestors(target.parent)
            info = target.stat()
            if (not target.is_file() or not os.access(target, os.X_OK)
                    or info.st_uid not in {0, os.geteuid()} or info.st_mode & 0o022):
                return False
        return True
    except (OSError, ValueError, RuntimeError):
        return False


class ClientProcess:
    """Own all I/O and deadlines for one isolated client action."""

    def __init__(self, executable, home, deadline, interrupted):
        self.executable, self.home = executable, home
        self.deadline, self.interrupted = deadline, interrupted
        self.response_clock = None
        self.work = home / "work"
        self.storage = home / self.folder
        self.process = None
        self.buffer = bytearray()
        self.clear_history()

    def clear_history(self):
        # These homes belong exclusively to REEF. Clear transcripts after
        # shutdown and again on reopen in case Core previously stopped abruptly.
        safe_directory(self.storage)
        for path in (self.work, self.storage / "sessions", self.storage / "logs"):
            if path.exists():
                shutil.rmtree(safe_directory(path))
        self.work.mkdir(mode=0o700)

    def remaining(self):
        if self.interrupted():
            raise InterruptedError()
        if self.response_clock is not None:
            return self.response_clock.remaining()
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError()
        return left

    def progress(self):
        if self.response_clock is not None:
            self.response_clock.progress()

    def launch(self, *args, login=False, duplex=False):
        if self.process is not None:
            raise RuntimeError("Client already running")
        if not trusted_client(self.executable):
            raise PermissionError("Coding client unavailable")
        self.remaining()
        self.buffer.clear()
        # No inherited tokens, proxies, browser session, service sockets, startup
        # scripts, plugin paths or API endpoint overrides. A local npm install
        # may place Node beside the CLI entry point.
        env = {"HOME": str(self.home), "PATH": str(self.executable.parent) + os.pathsep + os.defpath,
               "LANG": "C.UTF-8", "BROWSER": "/bin/false", "NO_COLOR": "1",
               "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_CACHE_HOME": str(self.home / ".cache"),
               "XDG_DATA_HOME": str(self.home / ".local/share"), **self.environment()}
        self.process = start_client([self.executable, *args], cwd=self.work, env=env,
            stdin=subprocess.PIPE if duplex else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if login else subprocess.PIPE,
            stderr=subprocess.PIPE if login else subprocess.DEVNULL, close_fds=True,
            bufsize=0, umask=0o077)
        self.stream = self.process.stderr if login else self.process.stdout

    def line(self, limit=65536):
        with selectors.DefaultSelector() as events:
            events.register(self.stream, selectors.EVENT_READ)
            while b"\n" not in self.buffer:
                if len(self.buffer) >= limit:
                    raise ClientLineTooLarge("Client response exceeds limit")
                if events.select(min(.1, self.remaining())):
                    part = self.stream.read(min(65536, limit - len(self.buffer)))
                    if not part:
                        raise ConnectionError("Client closed its pipe")
                    self.buffer.extend(part)
        if self.interrupted():
            raise InterruptedError()
        stop = self.buffer.index(b"\n") + 1
        if stop > limit:
            raise ClientLineTooLarge("Client response exceeds limit")
        value = bytes(self.buffer[:stop])
        del self.buffer[:stop]
        return value

    def complete(self, limit):
        """Drain bounded output to EOF and require a successful process exit."""
        with selectors.DefaultSelector() as events:
            events.register(self.stream, selectors.EVENT_READ)
            while len(self.buffer) <= limit:
                if events.select(min(.1, self.remaining())):
                    part = self.stream.read(min(65536, limit + 1 - len(self.buffer)))
                    if not part:
                        while (code := exit_code(self.process)) is None:
                            time.sleep(min(.02, self.remaining()))
                        if code:
                            raise OSError("Client failed")
                        return bytes(self.buffer)
                    self.buffer.extend(part)
                    self.progress()
        raise ValueError("Client response exceeds limit")

    def close(self):
        proc, self.process = self.process, None
        if proc is None:
            return
        try:
            close_client(proc)
        finally:
            self.clear_history()
