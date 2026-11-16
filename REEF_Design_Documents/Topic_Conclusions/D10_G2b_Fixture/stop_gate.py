"""Serve one authenticated request for a single G2-b stop grant on outer Reef."""

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import uuid


SOCKET = "/run/reef-g2b-stop.sock"
AUTHORITY = Path("/etc/reef-g2b/stop-authority.json")
SCRATCH = Path("/var/lib/reef-g2b/runs")
LEAF = Path("/sys/fs/cgroup/system.slice/reef-g2b-resources.service/habitat/workload")
OBSERVER = "0::/" + (LEAF.parent / "observer").relative_to("/sys/fs/cgroup").as_posix()
PIN = "sWook8aJxP2iW87Vfggloo3HyqX7DwBDMueAbOnAuVc"
LAUNCHER, GROUP, OPERATOR = 999, 983, 1000


class Refused(Exception):
    """A bounded reason code that can be returned on the socket."""


def require(condition, status):
    if not condition:
        raise Refused(status)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "invalid-json")
    return result


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def protected(path, directory):
    for p in (path, *path.parents):
        st = p.lstat()
        kind = stat.S_ISDIR if directory or p != path else stat.S_ISREG
        require(kind(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
                "untrusted-configuration")


def read_record(path):
    protected(path, directory=False)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fp:
        st = os.fstat(fp.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
                "untrusted-configuration")
        data = fp.read(65537)
    require(len(data) <= 65536, "oversized-record")
    return json.loads(data, object_pairs_hook=unique)


def load_policy():
    require(socket.gethostname() == "reef-core-01", "wrong-host")
    pub = Path("/etc/ssh/ssh_host_ed25519_key.pub").read_bytes().split()
    pin = base64.b64encode(hashlib.sha256(base64.b64decode(pub[1], validate=True)).digest())
    require(pub[0] == b"ssh-ed25519" and pin.rstrip(b"=") == PIN.encode(), "wrong-host")
    cfg = read_record(AUTHORITY)
    grant = cfg["grant_uuid"]
    require(str(uuid.UUID(grant, version=4)) == grant, "invalid-grant")
    state = SCRATCH.parent / ("stop-grant-" + grant)
    expected = {"protocol":"reef-g2b-single-run-v1", "hostname":"reef-core-01", "socket":SOCKET,
                "launcher_user":"reef-g2b", "launcher_uid":LAUNCHER, "launcher_gid":GROUP,
                "operator_uid":OPERATOR, "cgroup":str(LEAF), "scratch_parent":str(SCRATCH),
                "state_dir":str(state)}
    require(all(cfg.get(k) == v for k, v in expected.items()), "invalid-grant")
    protected(state, directory=True)
    st = state.stat()
    require(st.st_gid == 0 and stat.S_IMODE(st.st_mode) == 0o700, "untrusted-configuration")
    return cfg, state


def optional_record(path):
    try:
        return read_record(path)
    except FileNotFoundError:
        return None


def publish(directory, directory_fd, name, record):
    # Atomic no-replace publication. A failed or abandoned claim cannot re-arm this grant.
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded(record))
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp, directory / name)
    finally:
        os.unlink(tmp)
    os.fsync(directory_fd)


def driver(pid):
    p = Path("/proc") / str(pid)
    ids = dict(line.split(":", 1) for line in (p / "status").read_text().splitlines())["Uid"]
    require(list(map(int, ids.split())) == [LAUNCHER] * 4 and
            (p / "cgroup").read_text().splitlines() == [OBSERVER], "wrong-driver")
    fields = (p / "stat").read_bytes().rsplit(b")", 1)[1].split()
    return {"driver_pid":pid, "driver_start_ticks":int(fields[19]),
            "boot_id":Path("/proc/sys/kernel/random/boot_id").read_text().strip()}


def check_private_run(run):
    # Open each untrusted component beneath the fixed scratch descriptor without following links.
    protected(SCRATCH.parent, directory=True)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(SCRATCH, flags)
    identity = {}
    try:
        for component, name in ((None, "scratch"), (run, "run"), ("work", "work")):
            if component is not None:
                child = os.open(component, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            st = os.fstat(fd)
            require((st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) ==
                    (LAUNCHER, GROUP, 0o700), "unsafe-run")
            if component is not None:
                identity[name + "_device"] = st.st_dev
                identity[name + "_inode"] = st.st_ino
    finally:
        os.close(fd)
    return identity


def launch_worker(verb, cfg, claim, target):
    path = Path(__file__).absolute()
    protected(path, directory=False)
    protected(path.with_name("stop_target.py"), directory=False)
    fields = {"verb":verb, "cfg":cfg, "claim":claim, "target":target}
    process = subprocess.run(["/usr/bin/python3", "-I", "-B", str(path), "worker"],
                             input=encoded(fields), capture_output=True, timeout=12,
                             user=LAUNCHER, group=GROUP, extra_groups=[], umask=0o077,
                             cwd="/", env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"})
    require(process.returncode == 0 and len(process.stdout) <= 8192, "target-rejected")
    return json.loads(process.stdout, object_pairs_hook=unique)


def worker():
    require(os.getresuid() == (LAUNCHER,) * 3 and os.getresgid() == (GROUP,) * 3 and
            not os.getgroups(), "wrong-worker")
    data = sys.stdin.buffer.read(65537)
    require(len(data) <= 65536, "oversized-record")
    request = json.loads(data, object_pairs_hook=unique)
    sys.path.insert(0, str(Path(__file__).absolute().parent))
    import stop_target
    operation = {"capture":stop_target.capture, "stop":stop_target.stop}[request["verb"]]
    value = operation(request["cfg"], request["claim"], request["target"])
    sys.stdout.buffer.write(encoded(value))


def dispatch(cfg, state, fd, verb, arg, pid, uid, peer_watch):
    claim = optional_record(state / "claim.json")
    target = optional_record(state / "target.json")
    if claim is not None:
        require(claim["grant_uuid"] == cfg["grant_uuid"], "invalid-state")
    require(target is None or claim is not None, "invalid-state")
    if target is not None:
        require(all(target[key] == claim[key] for key in
                    ("run_device", "run_inode", "work_device", "work_inode")), "invalid-state")
    if verb == "STATUS":
        # These states report durable registration. Only STOP checks live process identity.
        status = "registered" if target is not None else ("claimed" if claim is not None else "unclaimed")
        return {"ok":True,"status":status}
    if verb == "STOP":
        require(target is not None, "unarmed")
        launch_worker("stop", cfg, claim, target)
        return {"ok":True,"status":"stopped"}

    require(uid == LAUNCHER and not peer_watch.poll(0), "wrong-driver")
    ident = driver(pid)
    if verb == "CLAIM":
        requested = dict(ident, run=arg, grant_uuid=cfg["grant_uuid"], **check_private_run(arg))
        require(claim is None or claim == requested, "conflict")
        require(not peer_watch.poll(0), "wrong-driver")
        if claim is None:
            publish(state, fd, "claim.json", requested)
        return {"ok":True,"status":"claimed","grant_uuid":cfg["grant_uuid"]}

    require(claim is not None and all(claim[k] == v for k,v in ident.items()), "wrong-driver")
    directories = check_private_run(claim["run"])
    require(all(claim[key] == val for key, val in directories.items()), "conflict")
    if target is not None:
        require(target["process"]["pid"] == int(arg), "conflict")
    candidate = launch_worker("capture", cfg, claim, int(arg))
    require(all(candidate[key] == val for key, val in directories.items()), "conflict")
    require(not peer_watch.poll(0) and driver(pid) == ident, "wrong-driver")
    if target is None:
        publish(state, fd, "target.json", candidate)
    else:
        require(candidate == target, "conflict")
    return {"ok":True,"status":"registered"}


def request(conn):
    require(os.geteuid() == 0 and conn.getsockname() == SOCKET, "wrong-endpoint")
    size = struct.calcsize("3i")
    pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))
    require(pid > 1 and uid in (LAUNCHER, OPERATOR), "unauthorized")
    deadline = time.monotonic() + 3
    raw = bytearray()
    while len(raw) <= 96:
        remaining = deadline - time.monotonic()
        require(remaining > 0, "invalid-request")
        conn.settimeout(remaining)
        part = conn.recv(97 - len(raw))
        if not part:
            break
        raw.extend(part)
    match = re.fullmatch(
        rb"(STATUS|STOP|CLAIM (g2b-[a-z0-9_]{8}) "
        rb"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
        rb"|REGISTER ([1-9][0-9]{0,9}))\n", raw)
    require(match is not None, "invalid-request")
    verb = match[1].split()[0].decode("ascii")
    arg = (match[2] or match[4] or b"").decode("ascii")
    require(uid == (OPERATOR if verb in ("STATUS","STOP") else LAUNCHER), "unauthorized")
    cfg, state = load_policy()
    if verb == "CLAIM":
        require(match[3].decode("ascii") == cfg["grant_uuid"], "grant-mismatch")
    # SO_PEERPIDFD pins the actual socket creator on Reef's kernel, including across PID reuse.
    peer_fd = conn.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERPIDFD", 77))
    try:
        poll = select.poll()
        poll.register(peer_fd, select.POLLIN)
        require(not poll.poll(0), "peer-exited")
        fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return dispatch(cfg, state, fd, verb, arg, pid, uid, poll)
        finally:
            os.close(fd)
    finally:
        os.close(peer_fd)


def main():
    if sys.argv[1:] == ["worker"]:
        worker()
        return
    require(not sys.argv[1:], "invalid-request")
    with socket.socket(fileno=os.dup(0)) as conn:
        try:
            response = request(conn)
        except Refused as exc:
            response = {"ok":False,"status":str(exc)}
        except (OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
            response = {"ok":False,"status":"unavailable"}
        conn.settimeout(3)
        conn.sendall(encoded(response))


if __name__ == "__main__":
    main()
