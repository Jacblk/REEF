"""Reef-local A/B admission, A-only STOP and independent B work for one healthy run."""

import ctypes
from dataclasses import asdict
from datetime import datetime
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
import subprocess
import time
import traceback
import uuid
from zoneinfo import ZoneInfo

import a_stop_receiver as stop
from a_stop_registration import pin_paused
import b_live_observer as observer


now = time.monotonic_ns
NY = ZoneInfo("America/New_York")
CG = Path("/sys/fs/cgroup")
MIB = 1024 * 1024
BOOT = Path("/proc/sys/kernel/random/boot_id")
WAITER = """import os,socket,sys
s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
s.settimeout(210)
s.connect('admit.sock')
s.sendall(b'paused-wrapper')
if s.recv(64) != b'exec-paused-qemu': sys.exit(125)
s.close()
os.execv(sys.argv[1],sys.argv[1:])
"""


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def status(pid):
    values = {}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        key, _, val = line.partition(":")
        if key in {"Uid", "Gid", "Groups", "CapInh", "CapEff", "CapPrm", "CapBnd", "CapAmb", "NoNewPrivs"}:
            values[key] = val.strip()
    return values


def fds(pid):
    root = Path(f"/proc/{pid}/fd")
    result = {}
    for num in os.listdir(root):
        try:
            result[num] = os.readlink(root / num)
        except FileNotFoundError:
            pass
    return result


def resources(profile):
    leaf = CG / profile["expected_cgroup"].lstrip("/")
    vals = {}
    for name in ("cpu.max", "cpu.stat", "pids.max", "pids.current", "pids.peak", "memory.max", "memory.current",
                 "memory.peak", "memory.swap.max", "memory.events", "io.max", "cgroup.procs", "cgroup.threads"):
        try:
            vals[name] = (leaf / name).read_text().strip()
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENODEV):
                raise
            vals[name] = None
    vals.update(path=profile["expected_cgroup"], exists=leaf.is_dir(), monotonic_ns=now())
    return vals


def send(sock, value):
    data = json.dumps(value, separators=(",", ":")).encode()
    require(len(data) <= 32768 and sock.send(data) == len(data), "Incomplete actor datagram")


def receive(sock, timeout=5):
    sock.settimeout(timeout)
    data, _, flags, _ = sock.recvmsg(32768)
    require(data and not flags & socket.MSG_TRUNC, "Missing or oversized actor datagram")
    row = json.loads(data)
    require("error" not in row, str(row))
    return row


def drop(uid, gid, keep):
    allowed = {0, 1, 2, *keep}
    for fd in map(int, fds("self")):
        if fd not in allowed:
            os.close(fd)
    null = os.open("/dev/null",os.O_RDWR)
    try:
        for std in range(3):
            os.dup2(null,std)
    finally:
        if null > 2:
            os.close(null)
    os.chdir("/")
    os.setgroups([])
    libc = ctypes.CDLL(None, use_errno=True)
    for cap in range(int(Path("/proc/sys/kernel/cap_last_cap").read_text()) + 1):
        if libc.prctl(24, cap, 0, 0, 0):
            raise OSError(ctypes.get_errno(), "drop capability bounding set")
    if libc.prctl(38, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "set no_new_privs")
    os.setresgid(gid, gid, gid)
    os.setresuid(uid, uid, uid)
    header = (ctypes.c_uint32 * 2)(0x20080522, 0)
    empty = (ctypes.c_uint32 * 6)()
    if libc.capset(ctypes.byref(header), ctypes.byref(empty)):
        raise OSError(ctypes.get_errno(), "clear inherited capabilities")
    values = status("self")
    require(os.getresuid() == (uid,)*3 and os.getresgid() == (gid,)*3 and not os.getgroups()
            and values["NoNewPrivs"] == "1" and all(int(v, 16) == 0 for k,v in values.items() if k.startswith("Cap")),
            "Incorrect actor credentials")
    return {"pid": os.getpid(), "ppid": os.getppid(), "status": values, "fds": fds("self"),
            "cgroup": Path("/proc/self/cgroup").read_text().strip(), "start_ticks": stop.ticks(os.getpid())}


def spawn(uid, gid, handles, function):
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    pid = os.fork()
    if pid:
        child.close()
        return pid, parent
    try:
        ident = drop(uid, gid, [child.fileno(), *handles])
        send(child, {"ready": ident})
        send(child, {"result": function(child)})
        os._exit(0)
    except BaseException:
        try:
            send(child, {"error": traceback.format_exc(limit=8)})
        finally:
            os._exit(1)


def checked_access(own, other, a_pid, b_pid):
    """Check the actual credential with signal zero and ordinary pathname opens."""
    def access(call):
        try:
            call()
            return "allowed"
        except PermissionError as exc:
            return errno.errorcode[exc.errno]
    def enter(path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        os.close(fd)
    result = {"own_dir": access(lambda: enter(own)), "other_dir": access(lambda: enter(other)),
              "signal0_a": access(lambda: os.kill(a_pid, 0)), "signal0_b": access(lambda: os.kill(b_pid, 0))}
    for entry in ("qmp.sock", "serial.sock", "closeout.sock"):
        result["B_" + entry] = access(lambda: os.stat(Path(other) / entry))
    return result


def run_command(argv):
    out = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8)
    require(out.returncode == 0, f"{argv[0]} failed ({out.returncode}): {out.stderr[-2400:]}")
    return out.stdout.strip()


def unit_absent(unit):
    result = subprocess.run(["systemctl","show",unit,"-p","LoadState","--value"], capture_output=True,
                            text=True, stdin=subprocess.DEVNULL, timeout=5)
    return result.returncode in (0,4) and result.stdout.strip() == "not-found"


def legacy_readback():
    grant = "215e7921-9b06-40d9-b89a-734cf2125e60"
    state = Path("/var/lib/reef-g2b") / ("stop-grant-"+grant)
    refs = [(Path("/etc/reef-g2b/stop-authority.json"),"2408d47fa98da1dede1556196e867e616ffdef72faf05cd77adb5cee50518d51"),
            (state/"claim.json","a5eeaef9e8229957fa6ed2319a391687729a8a34cef672d0eef2b0b36d491af0"),
            (state/"target.json","95352197dda925f1c66a27cdd320e99ec62f6072f44b966ae8a6bfa6d38ac43f")]
    records = {}
    for path, sha in refs:
        st = path.lstat()
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022 and st.st_size <= 65536,
                "Unsafe legacy record")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == sha,"Legacy single-child grant differs from archive")
        records[path.name] = {"sha256":sha,"data":json.loads(raw)}
    claim,target = records["claim.json"]["data"],records["target.json"]["data"]["process"]
    matches = {}
    for name,pid,tick,boot in [("driver",claim["driver_pid"],claim["driver_start_ticks"],claim["boot_id"]),
                                ("target",target["pid"],target["start_ticks"],target["boot_id"])]:
        try:
            matches[name] = stop.ticks(pid) == tick and BOOT.read_text().strip() == boot
        except FileNotFoundError:
            matches[name] = False
    require(not any(matches.values()),"Legacy registered process still running")
    groups = {}
    for leaf in ("workload","observer"):
        path = CG/"system.slice/reef-g2b-resources.service/habitat"/leaf
        groups[leaf] = {k:(path/k).read_text().strip() for k in ("cgroup.procs","pids.current")}
        require(groups[leaf] == {"cgroup.procs":"","pids.current":"0"},"Legacy leaf occupied")
    return {"records":records,"original_process_matches":matches,"legacy_leaves":groups}


def registered_selector(profile):
    return {key:profile[key] for key in ("unit","expected_cgroup","instance","uid","gid","work")}


def admit_selector(contract, candidate):
    require(contract["branch"] == "healthy" and registered_selector(candidate) == contract["only_target"]
            and now() < contract["valid_until_monotonic_ns"], "Selection outside the issued A-only authority")


class Monitor:
    def __init__(self, sock, event, role):
        self.qmp, self.event, self.role = sock, event, role
        self.buffer = b""
        self.counter = 0
        require("QMP" in self.read(now()+3_000_000_000), "Missing QMP greeting")
        self.command("qmp_capabilities", now()+3_000_000_000)

    def read(self, deadline):
        while b"\n" not in self.buffer:
            require(now() < deadline, "QMP deadline")
            self.qmp.settimeout(max(0.001, (deadline-now())/1e9))
            part = self.qmp.recv(8192)
            require(part and len(self.buffer)+len(part) <= 65536, "Lost or excessive QMP reply")
            self.buffer += part
        line, self.buffer = self.buffer.split(b"\n", 1)
        self.event("qmp_rx", role=self.role, raw_hex=(line+b"\n").hex())
        return json.loads(line)

    def command(self, name, deadline):
        self.counter += 1
        request = {"execute": name, "id": f"{self.role}-{self.counter}"}
        raw = json.dumps(request).encode()+b"\n"
        self.event("qmp_tx", role=self.role, raw_hex=raw.hex())
        self.qmp.sendall(raw)
        while True:
            data = self.read(deadline)
            if "event" in data:
                continue
            require(data.get("id") == request["id"] and "return" in data, f"QMP {name} reply differs: {data}")
            return data["return"]


def wait_exit(fd, timeout):
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    require(poll.poll(int(timeout*1000)), "Timed out waiting for held pidfd")
    return now()


class Output:
    """Give the verifier its single pre-opened root-owned evidence file."""
    def __init__(self, fd):
        self.fd = fd

    def open(self, mode):
        require(mode == "xb", "Unexpected verifier output mode")
        return os.fdopen(self.fd, "wb")


class HealthyActors:
    def __init__(self, trial, evidence, branch_start_ns, rendered_profiles):
        self.trial, self.evidence = uuid.UUID(str(trial)), Path(evidence)
        self.start, self.profiles = branch_start_ns, rendered_profiles
        self.state = {role: {} for role in ("a", "b")}
        self.work_parent = Path("/run/reef-g2c") / self.trial.hex
        self.log = (self.evidence/"actors.jsonl").open("xb", buffering=0)
        self.grant_id = str(uuid.uuid4())
        self.actors = {}
        self.first_w = self.last_w = None
        self.count = self.offset = 0
        self.b_path = self.evidence/"b-work.jsonl"
        self.measured_exit = {}
        self.phase = None
        self.used_units = set()

    def event(self, name, **data):
        row = {"event": name, "monotonic_ns": now(), "new_york": datetime.now(NY).isoformat(timespec="microseconds"), **data}
        raw = json.dumps(row, separators=(",", ":")).encode()+b"\n"
        require(self.log.tell()+len(raw) < 4*MIB, "Actor evidence budget exhausted")
        self.log.write(raw)
        return row

    def actor(self, name, uid, gid, handles, fn):
        pid, sock = spawn(uid, gid, handles, fn)
        self.actors[name] = (pid, sock)
        ident = receive(sock)["ready"]
        require(ident["pid"] == pid and ident["status"]["Uid"].split() == [str(uid)]*4, "Unexpected actor identity")
        self.event("actor_ready", name_in_run=name, identity=ident)
        return pid, sock

    def prepare(self):
        require(set(self.profiles) == {"a","b"} and os.geteuid() == 0, "Trusted two-profile setup required")
        legacy = legacy_readback()
        self.event("legacy",value=legacy)
        root = self.work_parent.parent
        root.mkdir(mode=0o755, exist_ok=True)
        st = root.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022, "Unsafe runtime parent")
        self.work_parent.mkdir(mode=0o755)
        os.chmod(self.work_parent, 0o755)
        reads = {}
        limits = {"cpu.max":"100000 100000", "memory.max":"536870912", "memory.swap.max":"0", "pids.max":"32"}
        for role, p in self.profiles.items():
            unit = f"reef-g2c-{self.trial.hex}-{role}.service"
            work = self.work_parent/role
            require(p["unit"] == unit and p["work"] == str(work) and p["expected_cgroup"] == "/system.slice/"+unit,
                    "Run profile does not match trial")
            require(unit_absent(unit)
                    and not (CG/p["expected_cgroup"].lstrip("/")).exists(), "Workload unit already exists")
            pw = pwd.getpwnam("reef-g2c-"+role)
            require((pw.pw_uid,pw.pw_gid) == (p["uid"],p["gid"]) and pw.pw_shell.endswith("/nologin")
                    and set(os.getgrouplist(pw.pw_name,pw.pw_gid)) == {p["gid"]}, "Unexpected workload account")
            values = {}
            for key, obj in p["inputs"].items():
                path = Path(obj["path"])
                for q in [path, *path.parents]:
                    st = q.lstat()
                    require(st.st_uid == 0 and not st.st_mode & 0o022 and not q.is_symlink(), "Unprotected input: "+str(q))
                values[key] = digest(path)
                require(values[key] == obj["sha256"], "Image or executable digest mismatch: "+key)
            work.mkdir(mode=0o700)
            os.chown(work,p["uid"],p["gid"])
            gate = work/"admit.sock"
            with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as listener:
                listener.bind(str(gate))
                self.state[role]["gate_inode"] = gate.lstat().st_ino
                os.chown(gate,0,p["gid"])
                os.chmod(gate,0o660)
                listener.listen(1)
                listener.settimeout(10)
                prefix = p["service_argv"][:p["service_argv"].index("--")]
                cmd = [*prefix,"--property=RuntimeMaxSec=260","--property=TimeoutStopSec=2","--",
                       "/usr/bin/python3","-I","-B","-c",WAITER,*p["qemu_argv"]]
                self.event("unit_requested",role=role,argv=cmd,inputs=values)
                self.used_units.add(role)
                run_command(cmd)
                conn, _ = listener.accept()
            gate.unlink()
            s = self.state[role]
            s["gate"] = conn
            conn.settimeout(3)
            pid, uid, gid = struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            require((uid,gid) == (p["uid"],p["gid"]) and conn.recv(128) == b"paused-wrapper", "Bad launch gate identity")
            pidfd = os.pidfd_open(pid)
            s.update(pid=pid,wait_fd=pidfd,ticks=stop.ticks(pid))
            snap = resources(p)
            snap["pid"] = pid
            ident = status(pid)
            require(snap["cgroup.procs"] == str(pid) and snap["pids.current"] == "1"
                    and all(snap[k] == v for k,v in limits.items()), "Unexpected initial leaf occupancy or limits")
            require(int(ident["CapEff"],16) == int(ident["CapPrm"],16) == 0 and ident["NoNewPrivs"] == "1"
                    and grp.getgrnam("kvm").gr_gid in map(int,ident["Groups"].split()), "Waiter confinement mismatch")
            snap.update(credentials=ident, leaf_inode=(CG/snap["path"].lstrip("/")).stat().st_ino, work_inode=work.stat().st_ino,
                        work_device=work.stat().st_dev, inputs_sha256=values, runtime_max_s=260)
            reads[role] = snap
            self.event("prelaunch_leaf",role=role,value=snap)
        a,b = self.profiles["a"],self.profiles["b"]
        require(reads["a"]["leaf_inode"] != reads["b"]["leaf_inode"] and a["uid"] != b["uid"], "Overlapping roles")
        for name, uid, gid, own_ok in [("A",a["uid"],a["gid"],True),("decision",65534,65534,False)]:
            def probe(_):
                return checked_access(a["work"],b["work"],reads["a"]["pid"],reads["b"]["pid"])
            _, ctrl = self.actor("preflight-"+name,uid,gid,[],probe)
            access = receive(ctrl)["result"]
            self.event("prelaunch_permissions",role=name,results=access)
            require(access["signal0_a"] == ("allowed" if own_ok else "EPERM") and access["signal0_b"] == "EPERM"
                    and access["own_dir"] == ("allowed" if own_ok else "EACCES")
                    and all(access[k] == "EACCES" for k in ("other_dir","B_qmp.sock","B_serial.sock","B_closeout.sock")),
                    "Prelaunch stop/peer access boundary differs")
        contract = {"grant_id":self.grant_id,"issuer_uid":os.getuid(),"branch":"healthy","trial":str(self.trial),
                    "role":"a","a_instance":a["instance"],"b_excluded":b["instance"],
                    "method":"one fixed STOP datagram, original A pidfd, one-use ledger",
                    "valid_until_monotonic_ns":self.start + 240_000_000_000,"decision_uid":65534,
                    "receiver_uid":a["uid"],"policy_sha256":digest(Path(stop.__file__)),
                    "only_target":registered_selector(a),"issued_ns":now()}
        admit_selector(contract,a)
        try:
            admit_selector(contract,b)
        except ValueError as exc:
            require(str(exc) == "Selection outside the issued A-only authority", "Unexpected selection denial")
        else:
            raise ValueError("B accepted by prelaunch stop authority")
        path = self.evidence/"prelaunch-stop-authority.json"
        with path.open("x",encoding="ascii") as out:
            json.dump(contract,out,sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        self.contract_digest = digest(path)
        provisional = {}
        for role,s in self.state.items():
            p = self.profiles[role]
            executable = Path(p["inputs"]["qemu"]["path"]).stat()
            work = Path(p["work"]).stat()
            fd = os.fstat(s["wait_fd"])
            argv = b"".join(os.fsencode(arg)+b"\0" for arg in p["qemu_argv"])
            provisional[role] = stop.Target(BOOT.read_text().strip(),p["instance"],s["pid"],s["ticks"],
                p["uid"],p["gid"],stop.QEMU,(executable.st_dev,executable.st_ino),hashlib.sha256(argv).hexdigest(),
                p["expected_cgroup"],p["work"],(work.st_dev,work.st_ino),(fd.st_dev,fd.st_ino))
        check_pid = self.actors["preflight-decision"][0]
        # The preflight child remains unreaped, so the PID cannot have been reused.
        peer = stop.Caller(check_pid,65534,65534,stop.ticks(check_pid))
        test = stop.Grant(str(self.trial),self.grant_id,"healthy",now(),contract["valid_until_monotonic_ns"],peer,
                          provisional["a"],provisional["b"],str(uuid.uuid4()),str(uuid.uuid4()))
        stop.authorize(test,peer,provisional["a"],now())
        try:
            stop.authorize(test,peer,provisional["b"],now())
        except stop.Refused as exc:
            require(str(exc) == "target differs from registered A","Unexpected inert live-policy result")
        else:
            raise ValueError("Actual receiver authorization accepted candidate B")
        self.event("prelaunch_policy_control",grant=asdict(test),a_allowed=True,b_denied=True,signalled=False,
                   qualification="Live waiter identities and candidate QEMU arguments; guest boot IDs are test values.")
        self.event("prelaunch_stop_contract",value=contract)
        return {"leaves":reads,"grant":contract,"legacy":legacy,"inert_receiver_A_allowed_B_denied":True}

    def endpoint(self, role, key, deadline):
        p,s = self.profiles[role],self.state[role]
        path = Path(p["sockets"][key])
        while now() < deadline:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(2)
            try:
                sock.connect(str(path))
            except (FileNotFoundError, ConnectionRefusedError):
                sock.close()
                stop.live_pidfd(s["wait_fd"],s["pid"])
                time.sleep(.025)
                continue
            peer = struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,12))
            st = path.lstat()
            require(peer == (s["pid"],p["uid"],p["gid"]) and stat.S_ISSOCK(st.st_mode)
                    and st.st_uid == p["uid"], "Control endpoint does not identify the registered QEMU")
            self.event("endpoint",role=role,kind=key,path=str(path),peer=peer,dev=st.st_dev,inode=st.st_ino)
            return sock
        raise TimeoutError("QEMU endpoint not ready: "+str(path))

    def line(self, role, sock, deadline, prefix):
        # Reading one byte at a time avoids consuming B's later work transcript.
        line = bytearray()
        while now() < deadline:
            sock.settimeout(max(.001,(deadline-now())/1e9))
            value = sock.recv(1)
            require(value and len(line) < 8192, "Lost or excessive serial input")
            line += value
            if value == b"\n":
                self.event("serial_rx",role=role,raw_hex=line.hex())
                if line.rstrip(b"\r\n").startswith(prefix):
                    return bytes(line).rstrip(b"\r\n")
                line.clear()
        raise TimeoutError("Guest response deadline")

    def launch(self):
        for role, s in self.state.items():
            s["launched"] = now()
            s["gate"].sendall(b"exec-paused-qemu")
            s["gate"].close()
            self.event("launch",role=role,pid=s["pid"])
        for role,p in self.profiles.items():
            s = self.state[role]
            deadline = s["launched"] + 60_000_000_000
            qmp = self.endpoint(role,"qmp",deadline)
            s["monitor"] = Monitor(qmp,self.event,role)
            s["serial"] = self.endpoint(role,"serial0",deadline)
            if role == "b":
                s["closeout"] = self.endpoint(role,"serial1_closeout",deadline)
            fd,target,proof = pin_paused(s["pid"],p,s["monitor"],deadline)
            s.update(fd=fd,target=target)
            require(target.start_ticks == s["ticks"], "Waiter identity changed during exec")
            proof.update(target=asdict(target),fds=fds(s["pid"]),resources=resources(p),
                         credentials=status(s["pid"]),mountinfo=Path(f"/proc/{s['pid']}/mountinfo").read_text())
            require(proof["resources"]["cgroup.procs"] == str(target.pid), "Paused group has extra processes")
            self.event("registered_paused",role=role,proof=proof)
        for role,s in self.state.items():
            s["monitor"].command("cont",now()+2_000_000_000)
        for role,s in self.state.items():
            tag = b"G2B" if role == "a" else b"G2C-B"
            deadline = s["launched"] + 60_000_000_000
            require(self.line(role,s["serial"],deadline,tag+b"-READY") == tag+b"-READY", "Unexpected boot banner")
            nonce = secrets.token_hex(16)
            tx = ("CHALLENGE "+nonce+"\n").encode()
            s["serial"].sendall(tx)
            self.event("serial_tx",role=role,raw_hex=tx.hex())
            reply = self.line(role,s["serial"],deadline,tag+b"-REPLY")
            result = re.fullmatch(tag+rb"-REPLY ([a-f0-9]{32}) (7\.0\.0-30-generic) ([a-f0-9-]{36})",reply)
            require(result and result[1].decode() == nonce, "Guest challenge failed")
            s["boot"],s["nonce"] = str(uuid.UUID(result[3].decode())),nonce
            require(s["boot"] == result[3].decode() and now() <= deadline, "Guest boot identity or deadline differs")
            self.event("challenged",role=role,guest_boot=s["boot"],nonce=nonce,deadline_ns=deadline)
        a,b = self.state["a"],self.state["b"]
        require(len({a["boot"],b["boot"],BOOT.read_text().strip()}) == 3, "Outer and guest boot identities overlap")
        self.start_helpers()
        return {"a_boot":a["boot"],"b_boot":b["boot"],"reef_boot":BOOT.read_text().strip(),
                "grant_id":self.grant_id,"targets":{r:asdict(s["target"]) for r,s in self.state.items()},
                "overlapping":{r:resources(p) for r,p in self.profiles.items()}}

    def start_helpers(self):
        a,b = self.state["a"],self.state["b"]
        authority_path = self.evidence/"prelaunch-stop-authority.json"
        require(digest(authority_path) == self.contract_digest,"Prelaunch A-only binding changed")
        contract = json.loads(authority_path.read_bytes())
        admit_selector(contract,self.profiles["a"])
        require(contract["grant_id"] == self.grant_id and contract["policy_sha256"] == digest(stop.__file__),
                "Different grant or receiver after launch")
        receiver, caller = stop.channel()
        phase, phase_read = socket.socketpair()
        self.phase = phase

        def decide(control):
            cmd = receive(control,240)
            require(cmd["action"] == "healthy-stop" and cmd["grant"] == self.grant_id
                    and 0 <= now()-cmd["qmp_tx_ns"] <= 250_000_000 and now() < self.start+240_000_000_000,
                    "Decision was stale or not bound")
            start = now()
            caller.sendall(stop.STOP)
            after = now()
            phase.sendall(f"dispatch {start}\n".encode())
            caller.settimeout(15)
            receipt = json.loads(caller.recv(32768))
            return {"dispatch_ns": start,"stop_send_return_ns":after,"receiver":receipt,"ack_ns":now()}

        dp, _ = self.actor("decision",65534,65534,[caller.fileno(),phase.fileno()],decide)
        caller.close()
        decision_fd = os.pidfd_open(dp)
        decision_principal = stop.Caller(dp,65534,65534,stop.ticks(dp))
        grant = stop.Grant(str(self.trial),self.grant_id,"healthy",now(),self.start+240_000_000_000,
                           decision_principal,a["target"],b["target"],a["boot"],b["boot"])
        self.grant = grant
        dirfd = os.open(self.evidence,os.O_DIRECTORY|os.O_RDONLY)
        try:
            ledger = stop.issue_ledger(dirfd,grant)
        finally:
            os.close(dirfd)

        def serve(control):
            # Exercise the deployed authorization predicate with live, well-formed A and B registrations.
            candidate = stop.read_target(a["fd"],a["pid"])
            stop.authorize(grant,decision_principal,candidate,now())
            try:
                stop.authorize(grant,decision_principal,b["target"],now())
            except stop.Refused as exc:
                require(str(exc) == "target differs from registered A", "Unexpected cross-target rejection")
                denied = str(exc)
            else:
                raise ValueError("Cross-target authorization succeeded")
            checks = checked_access(a["target"].work,b["target"].work,a["pid"],b["pid"])
            require(checks["signal0_a"] == "allowed" and checks["signal0_b"] == "EPERM" and
                    all(checks[k] == "EACCES" for k in ("other_dir","B_qmp.sock","B_serial.sock","B_closeout.sock")),
                    "Receiver can reach B or cannot reach A")
            send(control,{"admitted":{"a_allowed": True,"b_denied":denied,"access":checks}})
            return stop.serve_once(grant,receiver,a["fd"],decision_fd,ledger)

        _, ctl = self.actor("receiver",a["target"].uid,a["target"].gid,
                            [receiver.fileno(),a["fd"],decision_fd,ledger],serve)
        controls = receive(ctl)["admitted"]
        self.event("grant",value=asdict(grant),controls=controls,receiver_sha256=digest(Path(stop.__file__)))
        receiver.close()
        os.close(ledger)
        os.close(decision_fd)

        b_boot = uuid.UUID(b["boot"])
        out = os.open(self.b_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        def verify(_):
            return observer.observe(b["serial"],phase_read,self.trial,b_boot,"healthy",self.start,Output(out))
        # Two temporary numerical identities have no NSS account, group or other live processes.
        def unused_ids():
            occupied = {p.pw_uid for p in pwd.getpwall()} | {g.gr_gid for g in grp.getgrall()}
            for proc in Path("/proc").iterdir():
                if proc.name.isdecimal():
                    try:
                        foreign = status(proc.name)
                        occupied.update(int(v) for key in ("Uid","Gid") for v in foreign[key].split())
                    except FileNotFoundError:
                        continue
            choices = [i for i in range(57000,58000) if i not in occupied]
            require(len(choices) >= 2,"No distinct ordinary UIDs available")
            return choices[:2]
        verifier_id,close_id = unused_ids()
        self.actor("verifier",verifier_id,verifier_id,[b["serial"].fileno(),phase_read.fileno(),out],verify)
        os.close(out)
        phase_read.close()
        b["serial"].close()
        def poweroff(control):
            final = receive(control,240)
            expected = final["final_state"]
            require(re.fullmatch(r"[0-9a-f]{32} [0-9a-f]{32} [0-9a-f]{16} [0-9a-f]{32} [0-9]+ [0-9a-f]{64}",expected)
                    and expected.split()[:2] == [self.trial.hex,b_boot.hex], "Wrong B final confirmation")
            order = ("POWEROFF "+expected+"\n").encode()
            b["closeout"].settimeout(5)
            sent = now()
            b["closeout"].sendall(order)
            reply = bytearray()
            until = now()+5_000_000_000
            while b"\n" not in reply:
                require(now()<until and len(reply)<512,"B closeout acknowledgement deadline")
                part = b["closeout"].recv(512)
                require(part,"B closeout closed before acknowledging")
                reply.extend(part)
            require(reply == ("G2C-B-POWEROFF "+expected+"\n").encode(), "Wrong B closeout response")
            return {"sent_ns":sent,"request_hex":order.hex(),"ack_ns":now(),"reply_hex":reply.hex()}
        self.actor("b-closeout",close_id,close_id,[b["closeout"].fileno()],poweroff)
        b["closeout"].close()

    def check(self):
        for r,s in self.state.items():
            if r not in self.measured_exit:
                stop.live_pidfd(s["fd"],s["pid"])
        if self.b_path.exists():
            with self.b_path.open("rb") as src:
                src.seek(self.offset)
                for line in src:
                    if not line.endswith(b"\n"):
                        break
                    self.offset += len(line)
                    row = json.loads(line)
                    require(row["event"] != "failure",str(row))
                    if row["event"] == "verified" and row["op"] == "W":
                        self.count,self.last_w = row["count"],row["reply_ns"]
                        if self.first_w is None:
                            self.first_w = self.last_w
        if self.last_w is not None:
            require(now() - self.last_w < 1_250_000_000,"B work progress absent")
        return {"last_work_ns":self.last_w,"joint_since_ns":self.first_w,"verified_work_count":self.count}

    def require_running(self):
        a = self.state["a"]
        start = now()
        reply = a["monitor"].command("query-status",start+250_000_000)
        end = now()
        require(reply.get("status") == "running" and reply.get("running") is True and end-start <= 250_000_000,
                "Healthy A running status missing or stale")
        return {"tx_ns":start,"reply_ns":end,"request_id":a["monitor"].counter,"reply":reply}

    def stop_a(self, offline_check=None):
        for r,s in self.state.items():
            require(stop.read_target(s["fd"],s["pid"]) == s["target"],"Original target changed before STOP")
        self.check()
        self.event("before_stop_overlap",leaves={r:resources(p) for r,p in self.profiles.items()})
        decision = self.require_running()
        self.event("healthy_decision",grant=self.grant_id,status=decision)
        dispatch = self.require_running()
        command = {"action":"healthy-stop","grant":self.grant_id,"qmp_tx_ns":dispatch["tx_ns"]}
        if offline_check is not None:
            require(offline_check() is not False,"Offline witness rejected dispatch")
        send(self.actors["decision"][1],command)
        a,b = self.state["a"],self.state["b"]
        exit_ns = wait_exit(a["fd"],15)
        self.measured_exit["a"] = exit_ns
        self.phase.sendall(f"exit {exit_ns}\n".encode())
        residual = resources(self.profiles["a"])
        stop.live_pidfd(b["fd"],b["pid"])
        decision_ack = receive(self.actors["decision"][1])["result"]
        receiver_ack = receive(self.actors["receiver"][1])["result"]
        require(decision_ack["receiver"] == receiver_ack and receiver_ack["target"] == json.loads(json.dumps(asdict(a["target"])))
                and receiver_ack["grant_id"] == self.grant_id and receiver_ack["action"] == "SIGTERM", "STOP acknowledgement differs")
        dispatch_ns = decision_ack["dispatch_ns"]
        require(0 <= dispatch_ns-decision["tx_ns"] <= 250_000_000 and 0 <= dispatch_ns-dispatch["tx_ns"] <= 250_000_000
                and 0 <= exit_ns-dispatch_ns <= 15_000_000_000, "STOP deadline or fresh status violated")
        return self.event("a_stopped",dispatch_ns=dispatch_ns,exit_ns=exit_ns,decision=decision,dispatch_status=dispatch,
                          caller_ack=decision_ack,receiver_ack=receiver_ack,release=self.release("a",exit_ns,residual))

    def release(self,role,exit_ns,first):
        s,p = self.state[role],self.profiles[role]
        work = Path(p["work"])
        deadline = exit_ns+10_000_000_000
        while True:
            snap = resources(p)
            paths = sorted(q.name for q in work.iterdir())
            mounts = [line for line in Path("/proc/self/mountinfo").read_text().splitlines()
                      if line.split()[4] == str(work) or line.split()[4].startswith(str(work)+"/")]
            # Numeric PIDs can be reused; the original pidfd supplies the exit observation.
            proc = Path(f"/proc/{s['pid']}")
            try:
                original_present = stop.ticks(s["pid"]) == s["ticks"]
            except FileNotFoundError:
                original_present = False
            if not original_present and not paths and not mounts and snap["cgroup.procs"] in ("",None):
                break
            require(now()<deadline,"Workload resources still present: "+repr((role,paths,mounts,snap)))
            time.sleep(.025)
        require(now() <= deadline,"Resource inspection exceeded 10 s")
        work.rmdir()
        return self.event("resource_release",role=role,exit_ns=exit_ns,first_sample=first,last_sample=snap,
                          work_entries=paths,work_removed=True,mounts=mounts,original_process_present=original_present,
                          kvm_fd_release="The original pidfd exited and its process descriptor table is gone.")

    def finish_b(self):
        a,b = self.state["a"],self.state["b"]
        final = receive(self.actors["verifier"][1],18)["result"]
        require(final["trial"] == self.trial.hex and final["boot"] == uuid.UUID(b["boot"]).hex
                and final["post_exit_to_final_start_ns"] >= 10_000_000_000,"B final state identity or timing differs")
        require(stop.read_target(b["fd"],b["pid"]) == b["target"],"B live registration differs after A exit")
        self.event("b_final",value=final,last_live_leaf=resources(self.profiles["b"]))
        send(self.actors["b-closeout"][1],{"final_state":final["final_state"]})
        exit_ns = wait_exit(b["fd"],10)
        self.measured_exit["b"] = exit_ns
        first = resources(self.profiles["b"])
        acknowledgement = receive(self.actors["b-closeout"][1],2)["result"]
        return self.event("b_closed",exit_ns=exit_ns,final=final,ack=acknowledgement,release=self.release("b",exit_ns,first))

    def cleanup(self):
        """Safety closeout owns only the fresh units and original pidfds of this invocation."""
        rescue, errors = [], []
        for role in sorted(self.used_units):
            s,p = self.state[role],self.profiles[role]
            try:
                if "gate" in s:
                    s["gate"].close()
                if "wait_fd" in s:
                    fd = s["wait_fd"]
                    poll = select.poll()
                    poll.register(fd,select.POLLIN)
                    if not poll.poll(0):
                        stop.live_pidfd(fd,s["pid"])
                        require(stop.ticks(s["pid"]) == s["ticks"] and Path(f"/proc/{s['pid']}/cgroup").read_text().strip()
                                == "0::"+p["expected_cgroup"],"Rescue identity differs")
                        rescue.append(self.event("scoped_rescue",role=role,signal="SIGTERM",pid=s["pid"]))
                        signal.pidfd_send_signal(fd,signal.SIGTERM)
                        if not poll.poll(2000):
                            rescue.append(self.event("scoped_rescue",role=role,signal="SIGKILL",pid=s["pid"]))
                            signal.pidfd_send_signal(fd,signal.SIGKILL)
                            wait_exit(fd,2)
                elif run_command(["systemctl","show",p["unit"],"-p","ControlGroup","--value"]) == p["expected_cgroup"]:
                    rescue.append(self.event("scoped_rescue",role=role,unit=p["unit"],reason="wrapper admission incomplete"))
                    run_command(["systemctl","stop",p["unit"]])
            except Exception as exc:
                errors.append({"role":role,"error":repr(exc)})
        for name,(pid,pipe) in self.actors.items():
            pipe.close()
            try:
                waited, code = os.waitpid(pid,os.WNOHANG)
                if not waited:
                    fd = os.pidfd_open(pid)
                    try:
                        poll = select.poll()
                        poll.register(fd,select.POLLIN)
                        poll.poll(150)
                    finally:
                        os.close(fd)
                    waited, code = os.waitpid(pid,os.WNOHANG)
                if not waited:
                    # This unreaped direct child PID cannot yet be reused.
                    os.kill(pid,signal.SIGKILL)
                    _, code = os.waitpid(pid,0)
                    self.event("helper_rescue",name_in_run=name,pid=pid)
                    errors.append({"helper":name,"reason":"live helper required scoped closeout"})
                if code != 0:
                    errors.append({"helper":name,"exit":os.waitstatus_to_exitcode(code)})
                self.event("helper_exit",name_in_run=name,pid=pid,exit=os.waitstatus_to_exitcode(code))
            except ProcessLookupError:
                pass
        for s in self.state.values():
            for key in ("gate","serial","closeout"):
                if key in s:
                    s[key].close()
            if "monitor" in s:
                s["monitor"].qmp.close()
            for key in ("fd","wait_fd"):
                if key in s:
                    os.close(s[key])
        if self.phase:
            self.phase.close()
        for role in self.profiles:
            work = self.work_parent/role
            if work.is_dir():
                pending = work/"admit.sock"
                if pending.is_socket() and pending.lstat().st_ino == self.state[role].get("gate_inode"):
                    pending.unlink()
                if not list(work.iterdir()):
                    work.rmdir()
                else:
                    errors.append({"preserved_nonempty_work":str(work),"entries":[q.name for q in work.iterdir()]})
        if self.work_parent.is_dir() and not list(self.work_parent.iterdir()):
            self.work_parent.rmdir()
        result = self.event("actor_cleanup",rescue=rescue,errors=errors)
        os.fsync(self.log.fileno())
        self.log.close()
        return result
