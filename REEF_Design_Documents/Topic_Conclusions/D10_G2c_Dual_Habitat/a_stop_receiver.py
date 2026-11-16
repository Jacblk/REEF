"""One-shot, Reef-local A stop receiver for the dual-Habitat fixture.

Trusted setup pins both paused QEMUs, corroborates both kernel boot challenges
after continuation, then issues one grant. The receiver gets its own copy of
the original A pidfd, the decision process's pidfd, a private socketpair end
and the issuer's open ledger. The issuer's directory is outside both workloads.
The supervisor independently holds B and observes both exits.
"""

from dataclasses import asdict, dataclass
import array
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import stat
import struct
import time
import uuid


QEMU = "/usr/bin/qemu-system-x86_64"
STOP = b"STOP\n"


class Refused(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


@dataclass(frozen=True)
class Caller:
    pid: int
    uid: int
    gid: int
    start_ticks: int


@dataclass(frozen=True)
class Target:
    reef_boot: str
    guest_uuid: str
    pid: int
    start_ticks: int
    uid: int
    gid: int
    exe: str
    exe_inode: tuple
    argv_sha256: str
    cgroup: str
    work: str
    work_inode: tuple
    pidfd_inode: tuple


@dataclass(frozen=True)
class Grant:
    trial: str
    grant_id: str
    branch: str
    from_ns: int
    until_ns: int
    decision: Caller
    a: Target
    b: Target
    a_boot: str
    b_boot: str


def check_grant(grant):
    require(isinstance(grant, Grant), "missing grant")
    a, b, caller = grant.a, grant.b, grant.decision
    for value in (grant.trial, grant.grant_id, a.reef_boot, grant.a_boot, grant.b_boot,
                  a.guest_uuid, b.guest_uuid):
        require(str(uuid.UUID(value)) == value, "noncanonical UUID")
    require(grant.branch in ("healthy", "panic") and
            0 <= grant.from_ns < grant.until_ns <= grant.from_ns + 240_000_000_000, "grant interval or branch")
    require(a.reef_boot == b.reef_boot and len({a.reef_boot, grant.a_boot, grant.b_boot}) == 3
            and a.guest_uuid != b.guest_uuid, "overlapping guest identities")
    require(min(a.uid, b.uid, caller.uid, a.gid, b.gid, caller.gid) > 0 and
            len({a.uid, b.uid, caller.uid}) == 3 and len({a.pid, b.pid, caller.pid}) == 3
            and min(a.pid, b.pid, caller.pid) > 1 and min(a.start_ticks, b.start_ticks, caller.start_ticks) > 0,
            "overlapping or privileged principals")
    trial_hex = uuid.UUID(grant.trial).hex
    for role, target in (("a", a), ("b", b)):
        require(target.exe == QEMU and target.work == f"/run/reef-g2c/{trial_hex}/{role}"
                and target.cgroup == f"/system.slice/reef-g2c-{trial_hex}-{role}.service",
                "target differs from run profile")
    require(a.work_inode != b.work_inode and a.pidfd_inode != b.pidfd_inode, "shared target identity")


def authorize(grant, peer, candidate, now_ns):
    """Both the production dispatch and the inert B exclusion control use this gate."""
    check_grant(grant)
    require(grant.decision == peer, "decision principal differs")
    require(grant.from_ns <= now_ns < grant.until_ns, "grant outside interval")
    require(candidate == grant.a, "target differs from registered A")


def ledger_header(grant):
    encoded = json.dumps(asdict(grant), sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest().encode("ascii") + b"\n"


def issue_ledger(parent_fd, grant):
    """Trusted issuer only. A fresh, protected, durable run directory is required."""
    check_grant(grant)
    meta = os.fstat(parent_fd)
    require(os.geteuid() == 0 and stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
            and not meta.st_mode & 0o077, "issuer directory is not root-private")
    fd = os.open(f"{grant.trial}.{grant.grant_id}.stop",
                 os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                 0o600, dir_fd=parent_fd)
    try:
        data = ledger_header(grant)
        require(os.write(fd, data) == len(data), "incomplete issuance")
        os.fsync(fd)
        os.fsync(parent_fd)
        return fd
    except BaseException:
        os.close(fd)
        raise


def spend(fd, grant):
    # A partial append also invalidates the header-only state on every later read.
    header = ledger_header(grant)
    os.lseek(fd, 0, os.SEEK_SET)
    require(os.read(fd, len(header) + 1) == header, "ledger differs or already spent")
    mark = b"SPENT\n"
    require(os.write(fd, mark) == len(mark), "incomplete consumption")
    os.fsync(fd)


def dispatch(grant, peer, read_a, now, ledger_fd, send_term):
    """Spend before the syscall. A crash or error after spend requires separate rescue."""
    authorize(grant, peer, read_a(), now())
    spend(ledger_fd, grant)
    actual = read_a()
    dispatch_ns = now()
    authorize(grant, peer, actual, dispatch_ns)
    send_term()
    return {"action": "SIGTERM", "trial": grant.trial, "grant_id": grant.grant_id,
            "branch": grant.branch, "target": asdict(actual), "caller": asdict(peer),
            "dispatch_monotonic_ns": dispatch_ns, "syscall_return_monotonic_ns": now()}


def live_pidfd(fd, pid):
    fields = Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    require([line.split()[1:] for line in fields if line.startswith("Pid:")] == [[str(pid)]]
            and not poll.poll(0), "held pidfd differs or target exited")


def ticks(pid):
    return int(Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[19])


def read_target(pidfd, pid):
    """Use the original held descriptor. Never reopen the target by numeric PID."""
    live_pidfd(pidfd, pid)
    proc = Path(f"/proc/{pid}")
    status = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines())
    uids, gids = status["Uid"].split(), status["Gid"].split()
    require(len(uids) == len(gids) == 4 and len(set(uids)) == len(set(gids)) == 1, "mixed target credentials")
    exe = (proc / "exe").stat()
    require(os.readlink(proc / "exe") == QEMU and os.path.samestat(exe, os.stat(QEMU))
            and exe.st_uid == 0 and not exe.st_mode & 0o6022, "unexpected QEMU executable")
    work = (proc / "cwd").stat()
    require((work.st_uid, work.st_gid, stat.S_IMODE(work.st_mode)) ==
            (int(uids[0]), int(gids[0]), 0o700), "unexpected work ownership or mode")
    with (proc / "cmdline").open("rb") as source:
        argv = source.read(65537)
    require(0 < len(argv) <= 65536 and argv.endswith(b"\0"), "unexpected argv length")
    parts = argv[:-1].split(b"\0")
    require(parts.count(b"-uuid") == 1, "missing or repeated guest UUID")
    index = parts.index(b"-uuid") + 1
    require(index < len(parts), "missing guest UUID value")
    groups = (proc / "cgroup").read_text().splitlines()
    require(len(groups) == 1 and groups[0].startswith("0::/"), "expected a unified workload cgroup")
    info = os.fstat(pidfd)
    result = Target(Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                    parts[index].decode("ascii"), pid, ticks(pid), int(uids[0]), int(gids[0]),
                    QEMU, (exe.st_dev, exe.st_ino), hashlib.sha256(argv).hexdigest(), groups[0][3:],
                    os.readlink(proc / "cwd"), (work.st_dev, work.st_ino), (info.st_dev, info.st_ino))
    live_pidfd(pidfd, pid)
    return result


def channel():
    """Create at setup; pass one endpoint exclusively to each bound process."""
    receiver, decision = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    receiver.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    return receiver, decision


def sender(channel_socket, decision_pidfd, expected_pid):
    size = struct.calcsize("3i")
    data, aux, flags, _ = channel_socket.recvmsg(len(STOP) + 1, socket.CMSG_SPACE(size),
                                                socket.MSG_CMSG_CLOEXEC)
    # Close any delivered rights even on a rejected/truncated packet.
    for level, kind, value in aux:
        if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
            fds = array.array("i")
            fds.frombytes(value[:len(value) // fds.itemsize * fds.itemsize])
            for fd in fds:
                os.close(fd)
    require(data == STOP and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) and len(aux) == 1,
            "invalid STOP frame or ancillary data")
    level, kind, value = aux[0]
    require((level, kind, len(value)) == (socket.SOL_SOCKET, socket.SCM_CREDENTIALS, size),
            "missing kernel sender credentials")
    pid, uid, gid = struct.unpack("3i", value)
    require(pid == expected_pid, "wrong decision PID")
    live_pidfd(decision_pidfd, pid)
    peer = Caller(pid, uid, gid, ticks(pid))
    live_pidfd(decision_pidfd, pid)
    return peer


def serve_once(grant, sock, a_pidfd, decision_pidfd, ledger_fd):
    """Linux receiver entry. The caller closes all four private FDs on return/error."""
    import fcntl

    check_grant(grant)
    require(sock.family == socket.AF_UNIX and sock.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)
            == socket.SOCK_SEQPACKET and sock.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1,
            "unexpected stop socket")
    require(os.getresuid() == (grant.a.uid,) * 3 and os.getresgid() == (grant.a.gid,) * 3,
            "receiver must run as dedicated A principal")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    require(all(int(status[key], 16) == 0 for key in ("CapEff", "CapPrm", "CapAmb", "CapInh"))
            and int(status["NoNewPrivs"]) == 1, "receiver has excess privilege")
    meta = os.fstat(ledger_fd)
    require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 and meta.st_uid == 0
            and stat.S_IMODE(meta.st_mode) == 0o600, "untrusted grant ledger")
    remaining = grant.until_ns - time.monotonic_ns()
    require(remaining > 0, "expired before receive")
    sock.settimeout(remaining / 1e9)
    peer = sender(sock, decision_pidfd, grant.decision.pid)
    # A POSIX process lock serializes consumption even across inherited duplicate FDs.
    fcntl.lockf(ledger_fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 0, 0, os.SEEK_SET)
    try:
        result = dispatch(grant, peer, lambda: read_target(a_pidfd, grant.a.pid),
                          time.monotonic_ns, ledger_fd,
                          lambda: signal.pidfd_send_signal(a_pidfd, signal.SIGTERM))
    finally:
        fcntl.lockf(ledger_fd, fcntl.LOCK_UN, 0, 0, os.SEEK_SET)
    sock.sendall((json.dumps(result) + "\n").encode("ascii"))
    return result
