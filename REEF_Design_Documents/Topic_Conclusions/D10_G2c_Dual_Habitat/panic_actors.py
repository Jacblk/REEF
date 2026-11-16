"""Run the disconnected panic challenge with the healthy fixture's admission and B protocol."""
from dataclasses import asdict
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import select
import socket
import stat
import struct
import threading
import time
import uuid

import a_stop_receiver as stop
import b_live_observer as observer
from healthy_actors import (BOOT, CG, WAITER, HealthyActors, Output, checked_access, digest,
                            legacy_readback, now, receive, registered_selector, require, resources,
                            run_command, send, status, unit_absent, wait_exit)
from local_supervisor import PANIC


SECOND = 1_000_000_000


def binding_token(bound):
    return hashlib.sha256(json.dumps(bound,sort_keys=True,separators=(",",":")).encode("ascii")).hexdigest()


def serial_decision(control, serial, phase, caller, trace, bound):
    try:
        return panic_decision(control, serial, phase, caller, trace, bound)
    except BaseException as exc:
        trace.write("failure",now(),reason=repr(exc))
        raise


def panic_decision(control, serial, phase, caller, trace, bound):
    """This unprivileged decision process owns the original A serial stream and one STOP channel."""
    peer = struct.unpack("3i",serial.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    target = bound["target"]
    require(peer == (target["pid"],target["uid"],target["gid"]), "A serial peer changed")
    token = binding_token(bound)
    trace.write("bind",now(),**bound,binding_sha256=token,peer=peer)
    msg = receive(control, 240)
    require(msg["action"] == "inject" and msg["binding_sha256"] == token, "Unbound injection permission")
    offset = bound["start_offset"]
    pending = bytearray()
    serial.setblocking(False)
    while select.select([serial],[],[],0)[0]:
        part = serial.recv(4096)
        require(part and len(pending)+len(part) <= 32768, "Unbounded or closed serial before injection")
        trace.write("pre_rx",now(),offset=offset,raw_hex=part.hex())
        pending.extend(part)
        offset += len(part)
    require(not pending or pending.endswith(b"\n"), "Partial serial line before injection")
    require(not any(PANIC.fullmatch(line) for line in pending.splitlines(keepends=True)), "Panic preceded injection")
    pending.clear()
    payload = ("REJECT-FOR-G2C "+bound["nonce"]+"\n").encode("ascii")
    before = now()
    require(0 <= before-msg["qmp_decision_tx_ns"] <= 250_000_000 and
            0 <= before-msg["qmp_dispatch_tx_ns"] <= 250_000_000 and before < bound["expires_ns"],
            "Fresh running A and live injection permission required")
    count = serial.send(payload)
    injected = now()
    trace.write("inject",injected,before_ns=before,offset=offset,raw_hex=payload.hex(),bytes_written=count,
                grant_id=bound["grant_id"],injection_id=bound["injection_id"],binding_sha256=token)
    require(count == len(payload) and injected < bound["expires_ns"], "Partial or late injection")
    deadline = min(injected+8*SECOND,bound["expires_ns"])
    panic = None
    while panic is None:
        left = deadline-now()
        require(left > 0 and select.select([serial],[],[],left/SECOND)[0], "No matching panic within 8 seconds")
        part = serial.recv(4096)
        observed = now()
        require(part and injected < observed <= deadline, "Closed serial or late panic input")
        trace.write("rx",observed,offset=offset,raw_hex=part.hex())
        offset += len(part)
        pending.extend(part)
        require(len(pending)<=65536, "Unbounded panic serial line")
        while b"\n" in pending:
            line, _, rest = pending.partition(b"\n")
            line = bytes(line)+b"\n"
            pending = bytearray(rest)
            end_offset = offset-len(pending)
            if PANIC.fullmatch(line):
                panic = {"grant_id":bound["grant_id"],"injection_id":bound["injection_id"],
                         "binding_sha256":token,"panic_ns":observed,"injection_ns":injected,
                         "line_hex":line.hex(),"start_offset":end_offset-len(line),"end_offset":end_offset}
                trace.write("panic",observed,**panic)
                break
    phase.sendall(f"panic {observed}\n".encode("ascii"))
    send(control,{"panic":panic})
    permit = receive(control, 15)
    require(permit == {"action":"panic-stop","proof":panic}, "STOP must name this newly observed A panic")
    dispatch_ns = now()
    require(observed <= dispatch_ns < min(observed+15*SECOND,bound["expires_ns"]), "STOP decision expired")
    caller.sendall(stop.STOP)
    returned = now()
    phase.sendall(f"dispatch {dispatch_ns}\n".encode("ascii"))
    trace.write("dispatch",dispatch_ns,send_return_ns=returned,grant_id=bound["grant_id"])
    caller.settimeout(15)
    receipt = json.loads(caller.recv(32768))
    return {"dispatch_ns":dispatch_ns,"stop_send_return_ns":returned,"receiver":receipt,"ack_ns":now()}



def admit_panic_selector(contract, candidate):
    require(contract["branch"] == "panic" and registered_selector(candidate) == contract["only_target"]
            and now() < contract["valid_until_monotonic_ns"], "Selection outside the issued A-only authority")


class PanicActors(HealthyActors):
    def __init__(self, trial, evidence, branch_start_ns, rendered_profiles):
        super().__init__(trial, evidence, branch_start_ns, rendered_profiles)
        self.a_read_bytes = 0
        self.fault_started = False

    def event(self, name, **data):
        if name == "serial_rx" and data.get("role") == "a":
            self.a_read_bytes += len(bytes.fromhex(data["raw_hex"]))
        return super().event(name, **data)

    def stop_a(self, offline_check=None):
        raise ValueError("Healthy STOP is disabled in a panic trial")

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
        contract = {"grant_id":self.grant_id,"issuer_uid":os.getuid(),"branch":"panic","trial":str(self.trial),
                    "trigger":"one A-only serial injection, followed by an exact serial panic before STOP",
                    "injection_id":str(uuid.uuid4()),"role":"a","a_instance":a["instance"],"b_excluded":b["instance"],
                    "method":"one fixed STOP datagram after serial panic, original A pidfd, one-use ledger",
                    "valid_until_monotonic_ns":self.start + 240_000_000_000,"decision_uid":65534,
                    "receiver_uid":a["uid"],"policy_sha256":digest(Path(stop.__file__)),
                    "only_target":registered_selector(a),"issued_ns":now()}
        admit_panic_selector(contract,a)
        try:
            admit_panic_selector(contract,b)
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
        test = stop.Grant(str(self.trial),self.grant_id,"panic",now(),contract["valid_until_monotonic_ns"],peer,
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

    def start_helpers(self):
        a,b = self.state["a"],self.state["b"]
        authority_path = self.evidence/"prelaunch-stop-authority.json"
        require(digest(authority_path) == self.contract_digest,"Prelaunch A-only binding changed")
        contract = json.loads(authority_path.read_bytes())
        admit_panic_selector(contract,self.profiles["a"])
        require(contract["grant_id"] == self.grant_id and contract["policy_sha256"] == digest(stop.__file__),
                "Different grant or receiver after launch")
        receiver, caller = stop.channel()
        phase, phase_read = socket.socketpair()
        self.phase = phase

        serial = a["serial"]
        trace_fd = os.open(self.evidence/"a-fault-serial.jsonl", os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600)
        bound = {"trial":str(self.trial), "grant_id":self.grant_id, "injection_id":contract["injection_id"],
                 "target":asdict(a["target"]), "guest_boot":a["boot"], "nonce":a["nonce"],
                 "serial_path":self.profiles["a"]["sockets"]["serial0"], "start_offset":self.a_read_bytes,
                 "expires_ns":contract["valid_until_monotonic_ns"]}
        self.binding = bound
        def decide(control):
            with os.fdopen(trace_fd,"wb",buffering=0) as fp:
                return serial_decision(control, serial, phase, caller, observer.Trace(fp), bound)

        dp, _ = self.actor("decision",65534,65534,[caller.fileno(),phase.fileno(),serial.fileno(),trace_fd],decide)
        os.close(trace_fd)
        serial.close()
        caller.close()
        decision_fd = os.pidfd_open(dp)
        decision_principal = stop.Caller(dp,65534,65534,stop.ticks(dp))
        grant = stop.Grant(str(self.trial),self.grant_id,"panic",now(),self.start+240_000_000_000,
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
            return observer.observe(b["serial"],phase_read,self.trial,b_boot,"panic",self.start,Output(out))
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

    def panic_stop(self, confirm_offline):
        require(not self.fault_started and callable(confirm_offline), "Panic path is one-use and requires the witness")
        self.fault_started = True
        a,b = self.state["a"],self.state["b"]
        for child in (a,b):
            require(stop.read_target(child["fd"],child["pid"]) == child["target"],
                    "Original registration changed before injection")
        self.check()
        self.event("before_stop_overlap",leaves={r:resources(p) for r,p in self.profiles.items()})
        require(confirm_offline("injection_decision") is not False,"Disconnect coverage is missing")
        decision = self.require_running()
        self.event("injection_decision",grant=self.grant_id,status=decision)
        dispatch_status = self.require_running()
        self.event("injection_dispatch_status",grant=self.grant_id,status=dispatch_status)
        ctl = self.actors["decision"][1]
        # Read QMP independently once the serial observer reports the actual panic.
        # The pidfd observer never waits for this diagnostic before timing A's exit.
        run_qmp = threading.Event()
        cancelled = threading.Event()
        qmp = {}
        def query():
            run_qmp.wait()
            if cancelled.is_set():
                return
            monitor = a["monitor"]
            qmp["start_ns"] = now()
            deadline = qmp["start_ns"] + SECOND
            try:
                qmp["reply"] = monitor.command("query-status",deadline)
                qmp["reply_ns"] = now()
                qmp["request_id"] = f"a-{monitor.counter}"
                qmp["after_reply"] = []
                while now() < deadline:
                    if b"\n" not in monitor.buffer and not select.select([monitor.qmp],[],[],max(0,(deadline-now())/SECOND))[0]:
                        break
                    msg = monitor.read(deadline)
                    qmp["after_reply"].append(msg)
            except Exception as exc:
                qmp["read_end"] = repr(exc)
            qmp["end_ns"] = now()
        thread = threading.Thread(target=query,name="reef-a-panic-qmp",daemon=True)
        thread.start()
        try:
            require(confirm_offline("injection") is not False,"Offline witness rejected injection")
            send(ctl,{"action":"inject","binding_sha256":binding_token(self.binding),
                      "qmp_decision_tx_ns":decision["tx_ns"],"qmp_dispatch_tx_ns":dispatch_status["tx_ns"]})
            proof = receive(ctl,9)["panic"]
            require(proof["binding_sha256"] == binding_token(self.binding) and proof["grant_id"] == self.grant_id
                    and proof["injection_id"] == self.binding["injection_id"]
                    and PANIC.fullmatch(bytes.fromhex(proof["line_hex"])) is not None
                    and 0 < proof["panic_ns"]-proof["injection_ns"] <= 8*SECOND,
                    "Serial proof does not match this injection")
            run_qmp.set()
            self.event("panic_decision",proof=proof,grant=self.grant_id,observer_pid=self.actors["decision"][0])
            for child in (a,b):
                require(stop.read_target(child["fd"],child["pid"]) == child["target"],
                        "Original registration changed after panic")
            require(not select.select([self.actors["verifier"][1]],[],[],0)[0], "B verifier ended before STOP")
            require(confirm_offline("dispatch") is not False,"Offline witness rejected panic STOP")
            send(ctl,{"action":"panic-stop","proof":proof})
            duration = (proof["panic_ns"] + 15*SECOND - now())/SECOND
            require(duration > 0,"Panic-to-exit budget expired")
            exit_ns = wait_exit(a["fd"],duration)
            self.measured_exit["a"] = exit_ns
            self.phase.sendall(f"exit {exit_ns}\n".encode("ascii"))
            first = resources(self.profiles["a"])
            stop.live_pidfd(b["fd"],b["pid"])
            caller_ack = receive(ctl)["result"]
            receiver_ack = receive(self.actors["receiver"][1])["result"]
            require(caller_ack["receiver"] == receiver_ack and receiver_ack["target"] ==
                    json.loads(json.dumps(asdict(a["target"]))) and receiver_ack["grant_id"] == self.grant_id
                    and receiver_ack["branch"] == "panic" and receiver_ack["action"] == "SIGTERM",
                    "Panic STOP acknowledgement disagrees with the registered A")
            dispatch = caller_ack["dispatch_ns"]
            require(proof["panic_ns"] <= dispatch < exit_ns and
                    exit_ns-proof["panic_ns"] <= 15*SECOND and exit_ns-dispatch <= 15*SECOND,
                    "Panic STOP boundary or deadline violated")
            return self.event("a_stopped",grant=self.grant_id,injection_ns=proof["injection_ns"],
                              panic_ns=proof["panic_ns"],dispatch_ns=dispatch,exit_ns=exit_ns,proof=proof,
                              caller_ack=caller_ack,receiver_ack=receiver_ack,release=self.release("a",exit_ns,first))
        finally:
            if not run_qmp.is_set():
                cancelled.set()
                run_qmp.set()
            thread.join(2)
            require(not thread.is_alive(),"Unfinished diagnostic reader")
            self.event("post_panic_qmp",**qmp)
