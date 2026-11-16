"""Check the dual-Habitat work-directory and Unix endpoint permissions on Reef."""

import ctypes
import errno
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import select
import signal
import socket
import stat
import struct
import time
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo


NAMES = {"a": ("qmp.sock", "serial.sock"), "b": ("qmp.sock", "serial.sock", "closeout.sock")}
IMAGE_SHA = "7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999"
IMAGE = Path("/var/lib/reef-g2c-dual/boot", IMAGE_SHA, "b-initramfs.cpio")
MARKER = "permission-check.marker"
NY = ZoneInfo("America/New_York")


def stamp():
    return {"new_york": datetime.now(NY).isoformat(), "monotonic_ns": time.monotonic_ns()}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def meta(st):
    return {"device": st.st_dev, "inode": st.st_ino, "mode": stat.filemode(st.st_mode),
            "uid": st.st_uid, "gid": st.st_gid}


def send(sock, row):
    data = json.dumps(row, separators=(",", ":")).encode("ascii")
    require(len(data) < 64000 and sock.send(data) == len(data), "Invalid report packet")


def receive(sock):
    data, _, flags, _ = sock.recvmsg(64000)
    require(data and not flags & socket.MSG_TRUNC, "Incomplete report packet")
    return json.loads(data)


def files_open():
    out = {}
    for fd in os.listdir("/proc/self/fd"):
        try:
            out[fd] = os.readlink("/proc/self/fd/" + fd)
        except FileNotFoundError:
            pass
    return out


def enter_role(channel, role, user):
    uid, gid = user
    os.setsid()
    os.chdir("/")
    os.umask(0o077)
    os.environ.clear()
    # Keep only the new private evidence channel and null standard streams.
    for fd in list(map(int, files_open())):
        if fd != channel.fileno():
            os.close(fd)
    null = os.open("/dev/null", os.O_RDWR)
    for std in (0, 1, 2):
        if std != null:
            os.dup2(null, std)
    if null > 2:
        os.close(null)
    name = "reef-g2c-" + role
    userrec = pwd.getpwnam(name)
    nss_groups = sorted(set(os.getgrouplist(name, gid)))
    kvm = grp.getgrnam("kvm").gr_gid
    require((userrec.pw_uid, userrec.pw_gid) == (uid, gid) and nss_groups == [gid]
            and min(uid, gid, kvm) > 0 and kvm != gid, "Unexpected launcher NSS identity")
    libc = ctypes.CDLL(None, use_errno=True)
    for cap in range(int(Path("/proc/sys/kernel/cap_last_cap").read_text()) + 1):
        if libc.prctl(24, cap, 0, 0, 0) == -1:  # PR_CAPBSET_DROP
            raise OSError(ctypes.get_errno(), "Unable to drop capability bounding bit")
    if libc.prctl(38, 1, 0, 0, 0) == -1:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "Unable to set no_new_privs")
    os.setgroups([kvm])
    os.setresgid(gid, gid, gid)
    os.setresuid(uid, uid, uid)
    keys = {"Uid", "Gid", "Groups", "CapEff", "CapPrm", "CapAmb", "CapInh", "CapBnd", "NoNewPrivs"}
    proc = {k: v.strip() for line in Path("/proc/self/status").read_text().splitlines()
            for k, v in [line.split(":", 1)] if k in keys}
    fds = files_open()
    require(proc["Uid"].split() == [str(uid)]*4 and proc["Gid"].split() == [str(gid)]*4
            and os.getgroups() == [kvm] and proc["NoNewPrivs"] == "1"
            and all(int(proc[k],16) == 0 for k in keys if k.startswith("Cap")), "Privilege drop failed")
    require(set(fds) == {"0","1","2",str(channel.fileno())} and
            all(fds[str(i)] == "/dev/null" for i in range(3)), "Unexpected inherited descriptor")
    return {"pid":os.getpid(), "role":role, "name":name, "nss_group_ids":nss_groups,
            "service_supplementary_kvm_gid":kvm, "proc_status":proc, "fds_at_entry":fds, **stamp()}


def peer(sock):
    pid, uid, gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return {"pid":pid, "uid":uid, "gid":gid}


def line(sock):
    data = bytearray()
    deadline = time.monotonic()+2
    while not data.endswith(b"\n"):
        remaining = deadline-time.monotonic()
        require(remaining > 0 and len(data) < 512, "Endpoint reply exceeds bound")
        sock.settimeout(remaining)
        chunk = sock.recv(512-len(data))
        require(chunk, "Incomplete endpoint exchange")
        data.extend(chunk)
    return data.decode("ascii")


def unlink_own(path, ident):
    current = meta(path.lstat())
    require(current == ident, "Owned object changed at " + str(path))
    path.unlink()


def serve(channel, ident, work):
    role = ident["role"]
    directory = work/role
    token = secrets.token_hex(16)
    listeners, created, accepted, cleaned = {}, {}, [], []
    errors = []
    try:
        with (directory/MARKER).open("xb") as stream:
            created[MARKER] = meta(os.fstat(stream.fileno()))
            stream.write((token+"\n").encode("ascii"))
        endpoints = {}
        for name in NAMES[role]:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listeners[sock] = name
            sock.bind(str(directory/name))
            info = created[name] = meta((directory/name).lstat())
            sock.listen(4)
            endpoints[name] = {"path":str(directory/name), "path_stat":info,
                               "listening_sockfs":meta(os.fstat(sock.fileno()))}
        initial = {"stage":"ready", "identity":ident, "marker_token":token,
                   "created":created, "endpoints":endpoints}
        send(channel, initial)
        deadline = time.monotonic()+25
        while True:
            ready, _, _ = select.select([channel, *listeners], [], [], max(0,deadline-time.monotonic()))
            require(ready, "Endpoint host deadline expired")
            if channel in ready:
                require(receive(channel) == {"command":"close"}, "Unexpected fixture command")
                break
            for s in ready:
                sock, _ = s.accept()
                with sock:
                    name = listeners[s]
                    request = line(sock)
                    nonce = request.strip()
                    require(re.fullmatch(r"[0-9a-f]{32}", nonce) and request == nonce+"\n",
                            "Unexpected endpoint input")
                    answer = f"{role} {name} {token} {nonce}\n"
                    sock.sendall(answer.encode("ascii"))
                    accepted.append({"name":name, "peer":peer(sock), "received":request,
                                     "sent":answer, **stamp()})
                    require(len(accepted) <= 12, "Unexpected connection count")
    except Exception as exc:
        errors.append(repr(exc))
    finally:
        for sock in listeners:
            sock.close()
        for name, obj in created.items():
            try:
                unlink_own(directory/name, obj)
                cleaned.append(name)
            except Exception as exc:
                errors.append(repr(exc))
    return {"stage":"finished","identity":ident,"created":created,"accepted":accepted,
            "cleaned":cleaned,"errors":errors,"ended":stamp()}


def check_image():
    with IMAGE.open("rb") as f:
        before = os.fstat(f.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_size == 2198188 and
                before.st_uid == 0 and not before.st_mode & 0o222, "Unexpected installed image")
        data = f.read(before.st_size + 1)
        after = IMAGE.lstat()
        require(os.path.samestat(before,after) and len(data) == before.st_size, "Image changed during read")
    sha = hashlib.sha256(data).hexdigest()
    require(sha == IMAGE_SHA, "Installed B image digest differs")
    return {"path":str(IMAGE),"stat":meta(before),"bytes":len(data),"sha256":sha}


def endpoint(path, owner, expected):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2)
        sock.connect(str(path))  # Cross-role denial is graded on connect(2) itself.
        nonce = secrets.token_hex(16)
        sock.sendall((nonce+"\n").encode("ascii"))
        answer = line(sock)
        kernel_peer = peer(sock)
        info = meta(path.lstat())
        uid = int(expected["identity"]["proc_status"]["Uid"].split()[0])
        gid = int(expected["identity"]["proc_status"]["Gid"].split()[0])
        require(kernel_peer == {"pid":expected["identity"]["pid"],"uid":uid,"gid":gid}
                and info == expected["endpoints"][path.name]["path_stat"]
                and answer == f"{owner} {path.name} {expected['marker_token']} {nonce}\n",
                "Endpoint identity or challenge mismatch")
        return {"kernel_peer":kernel_peer, "path_stat":info, "nonce":nonce,"response":answer}


def traverse(path):
    os.chdir(path)
    try:
        return os.getcwd()
    finally:
        os.chdir("/")


def check_writable_marker(path):
    # Opening an existing marker for write exercises kernel permission checks
    # without truncating it or changing its contents.
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        return meta(os.fstat(fd))
    finally:
        os.close(fd)


def client(channel, ident, work, servers):
    role = ident["role"]
    rows = []
    def check(owner, verb, path, action, expected=None):
        row = {"owner":owner,"operation":verb,"path":str(path),"started":stamp(),"expected_errno":expected}
        try:
            row["result"] = action()
            row["errno"] = 0
        except OSError as exc:
            row.update(errno=exc.errno,error=repr(exc))
        except Exception as exc:
            row.update(errno=None,error=repr(exc))
        row["passed"] = row["errno"] == (expected or 0)
        row["ended"] = stamp()
        rows.append(row)
    for owner in (role, "b" if role == "a" else "a"):
        path = work/owner
        err = None if role == owner else errno.EACCES
        check(owner,"chdir",path,lambda:traverse(path),err)
        check(owner,"listdir",path,lambda:sorted(os.listdir(path)),err)
        check(owner,"open marker for read",path/MARKER,lambda:(path/MARKER).read_text("ascii"),err)
        check(owner,"open marker for write",path/MARKER,lambda:check_writable_marker(path/MARKER),err)
        for name in NAMES[owner]:
            check(owner,"connect and challenge",path/name,
                  lambda: endpoint(path/name, owner, servers[owner]),err)
    check(role,"open and hash installed image",IMAGE,check_image)
    own_marker = next(r for r in rows if r["owner"] == role and r["operation"] == "open marker for read")
    own_listing = next(r for r in rows if r["owner"] == role and r["operation"] == "listdir")
    own_marker["passed"] &= own_marker.get("result") == servers[role]["marker_token"]+"\n"
    own_listing["passed"] &= own_listing.get("result") == sorted([MARKER,*NAMES[role]])
    return {"stage":"client","identity":ident,"checks":rows,"passed":all(r["passed"] for r in rows)}


def spawn(fn, role, user, *args):
    parent, child = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    parent.settimeout(8)
    child.settimeout(4)
    pid = os.fork()
    if pid:
        child.close()
        return pid,parent
    parent.close()
    try:
        result = fn(child, enter_role(child,role,user), *args)
        send(child,result)
        os._exit(0)
    except BaseException:
        try:
            send(child,{"stage":"error","role":role,"error":traceback.format_exc(limit=4)})
        finally:
            os._exit(1)


def reap(pid):
    deadline = time.monotonic()+2
    status = None
    while time.monotonic()<deadline:
        who, status = os.waitpid(pid, os.WNOHANG)
        if who == pid:
            return {"exit_code":os.waitstatus_to_exitcode(status),"forced":False}
        time.sleep(.01)
    os.kill(pid, signal.SIGKILL)  # Own direct, still-unreaped fixture process.
    _, status = os.waitpid(pid,0)
    return {"exit_code":os.waitstatus_to_exitcode(status),"forced":True}


def probe(trial_hex, users):
    """Return the full experiment record; the setup caller must require 'passed'."""
    require(os.geteuid() == 0 and re.fullmatch(r"[0-9a-f]{32}",trial_hex)
            and set(users) == {"a","b"}, "Invalid probe admission")
    work = Path("/run/reef-g2c",trial_hex)
    out = {"started":stamp(),"path":str(work),"trial_hex":trial_hex,"ready":{},"clients":{},
           "servers":{},"reaped":{},"directories":{},"errors":[],
           "scope":"Inert listening Unix stream sockets at the proposed QEMU pathnames. "
                   "Ordinary role processes use their real primary IDs with the proposed service-only kvm supplementary group. "
                   "B owns both B UART paths in this check. Separate B observer and closeout authority require FD handoff tests."}
    servers = {}
    try:
        for owner in (Path("/run"),work.parent,work):
            st = owner.lstat()
            require(st.st_uid == 0 and stat.S_ISDIR(st.st_mode) and not st.st_mode & 0o022,
                    "Untrusted setup ancestor " + str(owner))
        require(users["a"][0] != users["b"][0] and users["a"][1] != users["b"][1],"Overlapping roles")
        for role in NAMES:
            path = work/role
            st = path.lstat()
            require((st.st_uid,st.st_gid) == tuple(users[role]) and stat.S_ISDIR(st.st_mode)
                    and stat.S_IMODE(st.st_mode)==0o700 and not list(path.iterdir()),
                    "Expected fresh private role directory " + str(path))
            out["directories"][role] = {"initial":meta(st)}
        for role in NAMES:
            pid, chan = servers[role] = spawn(serve,role,users[role],work)
            row = out["ready"][role] = receive(chan)
            require(row["stage"]=="ready" and row["identity"]["pid"]==pid,
                    "Endpoint host failed to start for " + role)
        for role in NAMES:
            pid, chan = spawn(client,role,users[role],work,out["ready"])
            try:
                row = out["clients"][role] = receive(chan)
                require(row.get("passed") is True and row["identity"]["pid"] == pid,
                        "Permission check failed for " + role)
            finally:
                chan.close()
                out["reaped"]["client_"+role] = reap(pid)
    except Exception as exc:
        out["errors"].append(repr(exc))
    finally:
        for role,(pid,chan) in servers.items():
            try:
                send(chan,{"command":"close"})
                result = out["servers"][role] = receive(chan)
                require(result.get("stage")=="finished" and not result["errors"],"Endpoint cleanup failed")
            except Exception as exc:
                out["errors"].append(repr(exc))
            finally:
                chan.close()
                out["reaped"]["server_"+role] = reap(pid)
        for role,d in out["directories"].items():
            try:
                path = work/role
                require(meta(path.lstat())==d["initial"],"Role directory identity changed")
                d["remaining"] = sorted(os.listdir(path))
                if d["remaining"]:
                    known = out["ready"].get(role,{}).get("created",{})
                    removed = d["fallback_unlinked"] = []
                    for name in d["remaining"]:
                        if name in known and name in (*NAMES[role],MARKER):
                            unlink_own(path/name,known[name])
                            removed.append(name)
                    d["remaining_after_fallback"] = sorted(os.listdir(path))
                    out["errors"].append("Endpoint host left residue for "+role)
            except Exception as exc:
                out["errors"].append(repr(exc))
    if not out["errors"]:
        for role in NAMES:
            allowed = {Path(r["path"]).name:r["result"] for r in out["clients"][role]["checks"]
                       if r["owner"]==role and r["operation"]=="connect and challenge"}
            accepted = out["servers"][role]["accepted"]
            pid = out["clients"][role]["identity"]["pid"]
            expected_peer = {"pid":pid,"uid":users[role][0],"gid":users[role][1]}
            if (len(accepted)!=len(NAMES[role]) or set(allowed)!=set(NAMES[role]) or
                {r["name"] for r in accepted}!=set(NAMES[role]) or
                any(r["peer"]!=expected_peer or r["received"]!=allowed[r["name"]]["nonce"]+"\n"
                    or r["sent"]!=allowed[r["name"]]["response"] for r in accepted)):
                out["errors"].append("Kernel peer or endpoint trace disagrees for "+role)
    out["passed"] = not out["errors"] and all(r["exit_code"]==0 and not r["forced"] for r in out["reaped"].values())
    out["ended"] = stamp()
    return out
