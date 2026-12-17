"""First-use provisioning and on-demand startup of one owner-private local Reef."""

from contextlib import contextmanager
import errno
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import time
from uuid import uuid4
import zlib

from reef._foundation import safe_directory, trusted_ancestors
from reef.habitats import QemuManager
from .local_image import install_image
from .ownership import ExecutionOwnership
from .profile_store import ProfileStore
from .runtime import Core
from .service import CoreServiceClient


_BUNDLE = Path(__file__).resolve().parents[3] / "guest"
_DISK_MB = 20480
_SYSTEM_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
_START_SECONDS = 20


class LocalReefError(Exception):
    """A non-private first-run failure that can be shown by the desktop."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@contextmanager
def _setup_lock(folder):
    """Serialize first use across displays, including the service readiness wait."""
    import fcntl

    if folder.resolve() != folder:
        raise LocalReefError("unsafe_location")
    missing = []
    current = folder
    while not os.path.lexists(current):
        missing.append(current)
        current = current.parent
    safe_directory(current)
    trusted_ancestors(current)
    for directory in reversed(missing):
        directory.mkdir(mode=0o700, exist_ok=True)
        safe_directory(directory)
    trusted_ancestors(folder)
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise LocalReefError("unsafe_location")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LocalReefError("setup_busy") from None
        yield
    finally:
        os.close(descriptor)


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _private_directory(path):
    info = safe_directory(path).stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError("Local state must be owner-private")


def _runtime(workspace):
    """Keep Python imports and member workers available after AppImage unmount."""
    package = Path(__file__).resolve().parents[2]
    sources = {}
    revision = hashlib.sha256()
    for source in sorted(package.rglob("*.py")):
        if not source.is_file() or source.resolve() != source:
            raise ValueError("Redirected package source")
        name = source.relative_to(package.parent)
        content = source.read_bytes()
        sources[name] = content
        revision.update(os.fsencode(name) + b"\0" + hashlib.sha256(content).digest())
    target = workspace / ("runtime-" + revision.hexdigest())
    if not os.path.lexists(target):
        with TemporaryDirectory(dir=workspace) as tmp:
            staged = Path(tmp) / "runtime"
            staged.mkdir(mode=0o700)
            for name, data in sources.items():
                path = staged / name
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                    stream.write(data)
            staged.rename(target)
            _sync(workspace)
    else:
        _private_directory(target)
        for path in target.rglob("*"):
            if path.is_symlink():
                raise ValueError("Redirected runtime file")
            if path.is_dir():
                continue
            if not stat.S_ISREG(path.stat().st_mode) or path.read_bytes() != sources.pop(path.relative_to(target), None):
                raise ValueError("Unexpected runtime file")
        if sources:
            raise ValueError("Incomplete runtime")
    return target


def _use_private_home(standard, private):
    """Route new installs away from group-writable default XDG parents only."""
    group_writable = False
    try:
        for folder in (standard.parent, standard):
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o002:
                return False
            group_writable = group_writable or bool(info.st_mode & 0o020)
        # Any existing Reef directory, even a broken link, stays subject
        # to the normal checks. Never mask it with a second installation.
        (standard / "reef").lstat()
    except FileNotFoundError:
        return group_writable or os.path.lexists(private / "local")
    except OSError:
        return False
    return False


def _desktop_bundle():
    """Development builds stage the same two files under desktop/build."""
    checkout = _BUNDLE.parent / "desktop"
    if not os.path.lexists(_BUNDLE) and (checkout / "package.json").is_file():
        return checkout / "build" / "guest"
    return _BUNDLE


class LocalReef:
    """Operate only on the fixed desktop profile. Operator roots stay separate."""

    def __init__(self, *, location="auto"):
        if location not in ("auto", "default", "home"):
            raise ValueError("Unknown desktop location")
        home = Path.home()
        standard = home / ".local" / "share"
        private = home / ".reef-desktop"
        base = Path(os.environ.get("XDG_DATA_HOME", ""))
        if not base.is_absolute():
            base = standard
        self.uses_private_home = location == "home" or (
            location == "auto" and sys.platform == "linux" and base == standard
            and _use_private_home(standard, private))
        self.root = (private if self.uses_private_home else base / "reef") / "local" / "core"
        self._child = None
        self.catalog_available = False

    def connect(self, *, create=False, progress=None, include_snapshot=True):
        """Confirm readiness first. A slow optional inventory never implies a failed startup."""
        report = progress or (lambda stage: None)
        report("checking")
        if (sys.platform != "linux" or os.getuid() == 0 or os.geteuid() != os.getuid()
                or os.uname().machine != "x86_64"):
            raise LocalReefError("unsupported_host")
        workspace = self.root.parent
        if not create and not os.path.lexists(workspace):
            raise LocalReefError("missing_profile")
        failure = "unsafe_location"
        try:
            with _setup_lock(workspace.parent):
                if self.uses_private_home:
                    _private_directory(workspace.parent)
                first_use = not os.path.lexists(workspace)
                if first_use:
                    if not create:
                        raise LocalReefError("missing_profile")
                    failure = "preparation_failed"
                    self._prepare(report)
                failure = "profile_unavailable"
                _private_directory(workspace)
                profile = ProfileStore(self.root).read()
                if (profile.get("principal") != "uid:" + str(os.getuid())
                        or profile.get("enabled") is not True or profile.get("local_desktop") != 1):
                    raise LocalReefError(failure)
                # Missing host ports prevent VM operations only. Never replace
                # an existing profile's missing reservation directory on reopen.
                self.catalog_available = QemuManager.desktop_catalog_available(initialize=first_use)
                report("connecting")
                ready = self._connect(report)
                if include_snapshot and "members" not in ready["result"]:
                    client = CoreServiceClient(self.root)
                    try:
                        reply = client.request("snapshot")
                        if (reply["status"] == "known" and reply["result"]["service"]["instance_id"]
                                == ready["result"]["service"]["instance_id"]):
                            return reply
                    except (OSError, TypeError, KeyError):
                        pass
                return ready
        except OSError as error:
            if error.errno in {errno.ENOSPC, errno.EDQUOT}:
                failure = "storage_full"
            raise LocalReefError(failure) from None
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                failure = "storage_full"
            raise LocalReefError(failure) from None
        except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError):
            raise LocalReefError(failure) from None

    def _prepare(self, report):
        # Core's keys live beside its root. Publish the template, keys and
        # private stores together, only after provisioning and measurement.
        report("preparing")
        workspace = self.root.parent
        with TemporaryDirectory(dir=workspace.parent, prefix=".reef-install-") as tmp:
            staged = Path(tmp) / "local"
            staged.mkdir(mode=0o700)
            image = staged / "debian.raw"
            try:
                expected = install_image(_desktop_bundle(), image, _DISK_MB)
            except (ValueError, tarfile.TarError, zlib.error, EOFError, OSError) as error:
                if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
                    raise
                raise LocalReefError("image_invalid") from None
            report("verifying")
            Core.provision(staged / "core", image=image, disk_mb=_DISK_MB)
            core = Core(staged / "core")
            if core.profile["image_sha256"] != expected:
                raise LocalReefError("image_invalid")
            report("configuring")
            if core.measure_resources(uuid4().hex)["status"] != "known":
                raise LocalReefError("capacity_unavailable")
            core._stage_desktop_paths(self.root)
            _sync(staged)
            if os.path.lexists(workspace):
                raise LocalReefError("profile_unavailable")
            staged.rename(workspace)
            _sync(workspace.parent)

    def _start(self):
        # The installed package directory is the only import root we add.
        # In particular a file in the user's working directory cannot shadow Reef.
        environment = {key: os.environ[key] for key in ("HOME", "LANG", "TZ") if key in os.environ}
        environment["PATH"] = _SYSTEM_PATH
        try:
            self._child = subprocess.Popen(
                [sys.executable, "-E", "-s", "-B", "-m", "reef.core", "--root", str(self.root), "serve"],
                cwd=_runtime(self.root.parent), env=environment, umask=0o077,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, start_new_session=True)
        except (OSError, ValueError) as error:
            if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}:
                raise
            raise LocalReefError("service_start_failed") from None

    def _connect(self, report):
        deadline = time.monotonic() + _START_SECONDS
        started = False
        while True:
            client = CoreServiceClient(self.root, timeout_seconds=max(.1, deadline - time.monotonic()))
            try:
                reply = client.request("snapshot", health_only=True)
                if reply.get("reason") == "invalid_service_request":
                    # Older owners include the whole inventory. Let the one
                    # request use the remaining startup budget.
                    client = CoreServiceClient(self.root, timeout_seconds=max(.1, deadline - time.monotonic()))
                    reply = client.request("snapshot")
            except FileNotFoundError:
                reply = None
            if reply and reply["status"] == "known":
                result = reply.get("result")
                service = result.get("service") if type(result) is dict else None
                if (type(service) is dict and service.get("state") == "ready"
                        and type(service.get("pid")) is int and service["pid"] > 0
                        and service.get("instance_id")):
                    return reply
            elif reply is None or reply.get("reason") == "service_unavailable":
                if started and self._child.poll() is not None:
                    raise LocalReefError("service_start_failed")
                if not started and (self._child is None or self._child.poll() is not None):
                    # A live owner may still be opening its listener. Only the
                    # service, holding execution ownership, can retire a stale socket.
                    try:
                        with ExecutionOwnership(self.root).hold(owner=True):
                            pass
                    except PermissionError:
                        pass
                    else:
                        report("starting")
                        self._start()
                        started = True
            if time.monotonic() >= deadline:
                raise LocalReefError("service_timeout")
            time.sleep(.1)
