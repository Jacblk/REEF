"""Run one admitted single-dimension CPU control and challenge inside Reef."""

from dataclasses import asdict
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import select
import signal
import socket
import stat
import struct
import sys
import time
import traceback
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from healthy_actors import (BOOT, CG, WAITER, HealthyActors, checked_access, digest, receive, require,
                            resources, run_command, send, status, stop, unit_absent, wait_exit)
from healthy_capacity import admission, stamp
from cpu_measure import BObserver, CPUCollector, group_read
from cpu_grade import check_role, grade_b, grade_coverage, grade_mode, placement

NS = 1_000_000_000
now = time.monotonic_ns


def save(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())


def record(path, event, **fields):
    with path.open("a", encoding="utf-8") as out:
        require(out.tell() < 4 * 1024**2, "Trace budget exhausted: " + path.name)
        out.write(json.dumps({"event": event, **stamp(), **fields}, separators=(",", ":")) + "\n")


def allowed_rescue(grant, request, when):
    return (grant["issued_ns"] <= when < grant["until_ns"] and
            request == {"action": "rescue", "grant": grant["grant"], "instance": grant["a"]["guest_uuid"]})


class CPUActors(HealthyActors):
    """Keep the registered QEMUs and install a fixed A-only safety receiver."""

    def waiter(self, role, profile):
        """Admit a restricted waiter; its held pidfd survives the later QEMU exec."""
        work = self.work_parent/role
        unit = f"reef-g2c-{self.trial.hex}-{role}.service"
        require(profile["unit"] == unit and profile["work"] == str(work) and
                profile["expected_cgroup"] == "/system.slice/"+unit and unit_absent(unit)
                and not (CG/profile["expected_cgroup"].lstrip("/")).exists(), "Unexpected or occupied run target")
        pw = pwd.getpwnam("reef-g2c-"+role)
        require((pw.pw_uid, pw.pw_gid) == (profile["uid"],profile["gid"]) and pw.pw_shell.endswith("/nologin")
                and set(os.getgrouplist(pw.pw_name,pw.pw_gid)) == {pw.pw_gid}, "Launcher credentials differ")
        hashes = {}
        for key,obj in profile["inputs"].items():
            path = Path(obj["path"])
            for p in [path,*path.parents]:
                st = p.lstat()
                require(st.st_uid == 0 and not st.st_mode & 0o022 and not p.is_symlink(), "Unprotected input "+str(p))
            hashes[key] = digest(path)
            require(hashes[key] == obj["sha256"], "Input digest mismatch: "+key)
        work.mkdir(mode=0o700)
        os.chown(work,pw.pw_uid,pw.pw_gid)
        gate = work/"admit.sock"
        s = self.state[role]
        with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as listener:
            listener.bind(str(gate))
            s["gate_inode"] = gate.lstat().st_ino
            os.chown(gate,0,pw.pw_gid)
            os.chmod(gate,0o660)
            listener.listen(1)
            listener.settimeout(10)
            args = profile["service_argv"]
            cmd = [*args[:args.index("--")],"--property=RuntimeMaxSec=260","--property=TimeoutStopSec=2","--",
                   "/usr/bin/python3","-I","-B","-c",WAITER,*profile["qemu_argv"]]
            self.event("unit_requested",role=role,argv=cmd,inputs=hashes)
            self.used_units.add(role)
            run_command(cmd)
            conn,_ = listener.accept()
        s["gate"] = conn
        gate.unlink()
        conn.settimeout(3)
        pid,uid,gid = struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        require((uid,gid) == (pw.pw_uid,pw.pw_gid) and conn.recv(128) == b"paused-wrapper", "Unbound launch waiter")
        s.update(pid=pid,wait_fd=os.pidfd_open(pid),ticks=stop.ticks(pid))
        snap = resources(profile)
        leaf_info = (CG/profile["expected_cgroup"].lstrip("/")).stat()
        ident = status(pid)
        require(snap["cgroup.procs"] == str(pid) and snap["pids.current"] == "1" and all(snap[k] == v for k,v in
                {"cpu.max":"100000 100000","memory.max":"536870912","memory.swap.max":"0","pids.max":"32"}.items()),
                "Initial waiter occupancy or limits differ")
        require(int(ident["CapEff"],16) == int(ident["CapPrm"],16) == 0 and ident["NoNewPrivs"] == "1"
                and grp.getgrnam("kvm").gr_gid in map(int,ident["Groups"].split()), "Incorrect waiter confinement")
        snap.update(pid=pid,credentials=ident,leaf_inode=leaf_info.st_ino,work_inode=work.stat().st_ino,
                    work_device=work.stat().st_dev,inputs_sha256=hashes)
        self.event("prelaunch_leaf",role=role,value=snap)
        exe,work_meta,fd = Path(profile["inputs"]["qemu"]["path"]).stat(),work.stat(),os.fstat(s["wait_fd"])
        args = b"".join(os.fsencode(arg)+b"\0" for arg in profile["qemu_argv"])
        target = stop.Target(BOOT.read_text().strip(),profile["instance"],pid,s["ticks"],uid,gid,stop.QEMU,
                             (exe.st_dev,exe.st_ino),hashlib.sha256(args).hexdigest(),profile["expected_cgroup"],
                             str(work),(work_meta.st_dev,work_meta.st_ino),(fd.st_dev,fd.st_ino))
        return snap, json.loads(json.dumps(asdict(target)))

    def prepare(self):
        require(os.geteuid() == 0 and set(self.profiles) == {"a","b"}, "Trusted A/B preparation required")
        parent = self.work_parent.parent
        if not parent.exists():
            parent.mkdir(mode=0o755)
            parent.chmod(0o755)
        st = parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022, "Unsafe runtime parent")
        self.work_parent.mkdir(mode=0o755)
        os.chmod(self.work_parent,0o755)
        leaves, targets = {}, {}
        for role,p in self.profiles.items():
            leaves[role],targets[role] = self.waiter(role,p)
        a,b = targets["a"],targets["b"]
        require(leaves["a"]["leaf_inode"] != leaves["b"]["leaf_inode"] and a["uid"] != b["uid"] and
                a["pidfd_inode"] != b["pidfd_inode"], "CPU trial identities overlap")
        grant = {"schema":"reef-dual-cpu-a-rescue-v1","grant":self.grant_id,"trial":self.trial.hex,
                 "a":a,"b_excluded":b,"issued_ns":now(),"until_ns":self.start+240*NS,
                 "receiver_uid":a["uid"],"issuer_uid":os.geteuid(),"issuer_pid":os.getpid(),
                 "policy_sha256":digest(Path(__file__)),"method":"one SIGTERM to registered A pidfd"}
        wrong = {"action":"rescue","grant":self.grant_id,"instance":b["guest_uuid"]}
        right = {**wrong,"instance":a["guest_uuid"]}
        require(allowed_rescue(grant,right,now()) and not allowed_rescue(grant,wrong,now()), "Pre-exec selector mismatch")
        def probe(_):
            return checked_access(a["work"],b["work"],a["pid"],b["pid"])
        _, ctrl = self.actor("cpu-preflight-a",a["uid"],a["gid"],[],probe)
        access = receive(ctrl)["result"]
        require(access["own_dir"] == access["signal0_a"] == "allowed" and access["signal0_b"] == "EPERM"
                and all(access[k] == "EACCES" for k in ("other_dir","B_qmp.sock","B_serial.sock","B_closeout.sock")),
                "Prelaunch A authority differs")
        self.grant_path = self.evidence/"prelaunch-cpu-authority.json"
        save(self.grant_path,grant)
        self.contract_digest = digest(self.grant_path)
        self.event("prelaunch_cpu_grant",sha256=self.contract_digest,grant=grant,b_denied=wrong,access=access)
        return {"leaves":leaves,"grant":grant}

    def start_helpers(self):
        a, b = self.state["a"], self.state["b"]
        require(digest(self.grant_path) == self.contract_digest, "CPU rescue record changed after admission")
        grant = json.loads(self.grant_path.read_bytes())
        require(grant["policy_sha256"] == digest(Path(__file__)) and grant["trial"] == self.trial.hex
                and grant["grant"] == self.grant_id and grant["issuer_pid"] == os.getpid()
                and grant["a"] == json.loads(json.dumps(asdict(a["target"])))
                and grant["b_excluded"] == json.loads(json.dumps(asdict(b["target"]))),
                "Measured QEMUs differ from the pre-exec rescue grant")
        fresh = grant["grant"]

        def safety(control):
            access = checked_access(a["target"].work, b["target"].work, a["pid"], b["pid"])
            require(access["signal0_a"] == "allowed" and access["signal0_b"] == "EPERM"
                    and access["other_dir"] == "EACCES", "A caller can reach B")
            require(stop.read_target(a["fd"], a["pid"]) == a["target"], "A safety pidfd mismatch")

            negative = {"action": "rescue", "grant": fresh, "instance": b["target"].guest_uuid}
            allowed = {**negative, "instance":a["target"].guest_uuid}
            require(allowed_rescue(grant,allowed,now()) and not allowed_rescue(grant,negative,now()), "A receiver target differs")
            send(control, {"bound": {"grant": fresh, "grant_sha256":self.contract_digest, "target": asdict(a["target"]),
                                     "a_boot":a["boot"],"b_boot":b["boot"], "denied": negative,"access": access}})
            request = receive(control, 245)
            if request == {"action": "disarm", "grant": fresh}:
                return {"action": "disarmed"}
            require(allowed_rescue(grant,request,now()), "Invalid CPU safety request")
            require(stop.read_target(a["fd"], a["pid"]) == a["target"], "Changed rescue identity")
            signal.pidfd_send_signal(a["fd"], signal.SIGTERM)
            return {"action": "rescued", "target_pid": a["pid"], "signal": "SIGTERM", **stamp()}

        _, chan = self.actor("cpu-a-safety", a["target"].uid, a["target"].gid, [a["fd"]], safety)
        bound = receive(chan)["bound"]
        self.cpu_grant, self.cpu_receiver = fresh, chan
        self.event("cpu_safety_binding", value=bound)

    def end_receiver(self, rescue):
        if not getattr(self, "cpu_receiver", None):
            return None
        chan, self.cpu_receiver = self.cpu_receiver, None
        request = {"action": "rescue" if rescue else "disarm", "grant": self.cpu_grant}
        if rescue:
            request["instance"] = self.state["a"]["target"].guest_uuid
        send(chan, request)
        try:
            return self.event("cpu_safety_finished", receipt=receive(chan, 3)["result"])
        finally:
            if rescue:
                # This routine takes ownership even if the receiver's reply was lost.
                # Generic cleanup still checks paths and closes all held descriptors.
                self.used_units.discard("a")
                self.settle_a_rescue()

    def settle_a_rescue(self):
        s = self.state["a"]
        poller = select.poll()
        poller.register(s["fd"], select.POLLIN)
        if not poller.poll(2000):
            try:
                require(stop.read_target(s["fd"],s["pid"]) == s["target"], "A escalation identity changed")
                self.event("scoped_rescue_escalation", role="a", pid=s["pid"], signal="SIGKILL",
                           reason="No exit on A's original pidfd within two seconds of the safety request")
                signal.pidfd_send_signal(s["fd"], signal.SIGKILL)
            except (FileNotFoundError,ProcessLookupError,stop.Refused):
                if not poller.poll(0):
                    raise
            require(poller.poll(2000), "A rescue exhausted the bounded pidfd exit wait")
        at = now()
        self.measured_exit["a"] = at
        self.event("rescue_pidfd_exit", role="a", pid=s["pid"], exit_ns=at,
                   first_sample=resources(self.profiles["a"]))

    def check_live(self):
        for s in self.state.values():
            stop.live_pidfd(s["fd"], s["pid"])

    def shutdown(self, role, final=None):
        s = self.state[role]
        require(stop.read_target(s["fd"], s["pid"]) == s["target"], "Original closeout identity changed")
        if role == "a":
            sock, fields, tag = s["serial"], s["nonce"], "G2B-POWEROFF"
        else:
            sock, fields, tag = s["closeout"], final["final_state"], "G2C-B-POWEROFF"
            require(fields.split()[:2] == [self.trial.hex, uuid.UUID(s["boot"]).hex], "Wrong B final state")
        order = ("POWEROFF " + fields + "\n").encode()
        self.event("normal_shutdown_tx", role=role, raw_hex=order.hex())
        sock.sendall(order)
        ack = self.line(role, sock, now()+5*NS, tag.encode())
        require(ack == (tag+" "+fields).encode(), "Wrong normal shutdown acknowledgement")
        exit_ns = wait_exit(s["fd"], 10)
        self.measured_exit[role] = exit_ns
        return self.release(role, exit_ns, resources(self.profiles[role]))


def set_guest_quotas(actors, waiters):
    """Narrow only A's fresh, idle waiter leaf before exec; retain raw readbacks."""
    leaves = {}
    for role, s in actors.state.items():
        path = CG / actors.profiles[role]["expected_cgroup"].lstrip("/")
        before = waiters["leaves"][role]
        original = path.stat()
        require(original.st_ino == before["leaf_inode"] and (path/"cgroup.procs").read_text().split() == [str(s["pid"])]
                and (path/"cpu.max").read_text().strip() == "100000 100000", "Waiter or original quota differs")
        if role == "a":
            (path/"cpu.max").write_text("50000 100000\n", encoding="ascii")
        require(os.path.samestat(original, path.stat()) and (path/"cpu.max").read_text().strip()
                == ("50000 100000" if role == "a" else "100000 100000"), "Effective CPU quota differs")
        require((path/"cpu.max.burst").read_text().strip() == "0", "Unexpected CPU burst")
        leaves[role] = path
    return leaves


def admit_cpu_readers(folder, actors, leaves):
    """Exercise the actual sampling and grading path while both QEMU gates remain closed."""
    header = {"leaves":{r:str(p) for r,p in leaves.items()},
              "pids":{r:s["pid"] for r,s in actors.state.items()}}
    result = {"started":stamp(),"header":header,"roles":{},"admitted":False}
    try:
        for role, path in leaves.items():
            pid = header["pids"][role]
            sample = group_read(path,pid)
            membership = Path(f"/proc/{pid}/cgroup").read_text()
            row = result["roles"][role] = {"sample":sample,"task_cgroup":membership}
            require(membership.strip() == "0::"+actors.profiles[role]["expected_cgroup"],
                    "Waiter cgroup and CPU reader path differ")
            check_role(sample,role,header)
            row["effective_placement"] = placement(sample)
        result["admitted"] = True
    except Exception as exc:
        result["error"] = repr(exc)
        raise
    finally:
        result["ended"] = stamp()
        save(folder/"waiter-cpu-readback.json",result)


def identities(actors, leaves):
    views = {}
    for role, s in actors.state.items():
        pid, path = s["pid"], leaves[role]
        require(stop.read_target(s["fd"], pid) == s["target"], "A live registration changed")
        tids = sorted(map(int, (path/"cgroup.threads").read_text().split()))
        require(tids == sorted(int(t.name) for t in Path(f"/proc/{pid}/task").iterdir()),
                "Thread set is not exclusively owned by the registered QEMU")
        threads = {}
        for tid in tids:
            cgroup = Path(f"/proc/{tid}/cgroup").read_text().strip()
            policy = os.sched_getscheduler(tid)
            require(cgroup == "0::"+s["target"].cgroup and policy in (os.SCHED_OTHER, os.SCHED_BATCH),
                    "QEMU thread membership or fair scheduling differs")
            threads[tid] = {"policy": policy, "affinity": sorted(os.sched_getaffinity(tid)), "cgroup": cgroup}
        views[role] = {"target": asdict(s["target"]), "guest_boot": s["boot"], "threads": threads,
                       "resources": resources(actors.profiles[role]), "burst": (path/"cpu.max.burst").read_text().strip()}
        require(views[role]["resources"]["cpu.max"] == ("50000 100000" if role == "a" else "100000 100000")
                and views[role]["burst"] == "0", "Live limit differs")
    return views


class GuestLoad:
    def __init__(self, actors, guard):
        self.a = actors.state["a"]
        self.sock = self.a["serial"]
        self.trial = actors.trial.hex
        self.trace = actors.evidence/"a-serial.jsonl"
        self.guard = guard
        self.buffer = bytearray()

    def command(self, action, nonce, mode=None):
        fields = [action, self.trial, self.a["boot"], nonce] + ([mode] if mode else [])
        data = (" ".join(fields)+"\n").encode("ascii")
        before = now()
        self.sock.sendall(data)
        record(self.trace, "tx", raw_hex=data.hex(), before_ns=before, after_ns=now())
        return fields[1:]

    def line(self, deadline):
        while now() < deadline:
            self.guard()
            if b"\n" in self.buffer:
                line, _, rest = self.buffer.partition(b"\n")
                self.buffer = bytearray(rest)
                return line.rstrip(b"\r").decode("ascii").split(), self.last_rx
            if select.select([self.sock], [], [], .08)[0]:
                part = self.sock.recv(4096)
                self.last_rx = now()
                record(self.trace, "rx", raw_hex=part.hex(), received_ns=self.last_rx)
                require(part and len(part)+len(self.buffer) <= 16384, "A serial exhausted or overlong")
                self.buffer.extend(part)
        raise TimeoutError("A command response deadline expired")

    def probe(self, action):
        fields = self.command(action, secrets.token_hex(16))
        reply, _ = self.line(now()+2*NS)
        expected = ["CPU-"+action, *fields] + (["low", "busy", "19", "20"] if action == "CAPS" else [])
        require(reply == expected, "A read-only challenge mismatch: " + repr(reply))

    def run(self, mode, sampler, phase_path):
        nonce = secrets.token_hex(16)
        sent_ns = now()
        fields = self.command("RUN", nonce, mode)
        reply, ack_ns = self.line(now()+2*NS)
        require(reply == ["CPU-ACK", *fields], "A mode acknowledgment mismatch: "+repr(reply))
        sampler.arm(mode, ack_ns)
        record(phase_path, "mode_ack", mode=mode, nonce=nonce, ack_ns=ack_ns, sent_ns=sent_ns)
        progress = []
        while True:
            reply, at = self.line(ack_ns+20*NS)
            require(len(reply) == len(fields)+4 and reply[1:1+len(fields)] == fields
                    and reply[0] in ("CPU-PROGRESS","CPU-END"), "Unexpected A mode report: " + repr(reply))
            vals = tuple(int(x) for x in reply[-3:])
            require(min(vals) >= 0 and (not progress or all(n >= old for n,old in zip(vals,progress[-1][1:]))),
                    "Worker progress or CPU clock regressed")
            progress.append((at,*vals))
            if reply[0] == "CPU-END":
                break
        require(ack_ns+17*NS < at <= ack_ns+20*NS and 1700 <= vals[0] <= 2000 and vals[1] > 0
                and vals[2] > 0, "Worker duration or progress outside bound")
        for start in (2,7,12):
            inside = [r for r in progress if ack_ns+start*NS <= r[0] < ack_ns+(start+5)*NS]
            require(len(inside) >= 2 and inside[-1][2] > inside[0][2] and inside[-1][3] > inside[0][3],
                    "No increasing worker CPU time and completed work inside a graded window")
        record(phase_path, "mode_end", mode=mode, nonce=nonce, ack_ns=ack_ns, end_ns=at, progress=progress)
        return ack_ns, at


def exercise(root):
    plan = json.loads((root/"plan.json").read_bytes())
    folder = root/"evidence"
    require(not list(folder.iterdir()) and os.geteuid() == 0 and BOOT.read_text().strip() == plan["reef_boot"],
            "Reef identity, root or fresh evidence differs")
    started = now()
    actors = CPUActors(uuid.UUID(hex=root.name), folder, started, plan["profiles"])
    sampler = observer = None
    phase = folder/"phase.jsonl"
    result = {"run": root.name, "gates": {}, "started": stamp(), "errors": [], "verdict": "blocked"}
    save(folder/"configuration.json", plan)

    def guard():
        actors.check_live()
        sampler.check()
        observer.check()

    def wait_until(target):
        while now() < target:
            guard()
            time.sleep(.05)

    def expire(*_):
        raise TimeoutError("240-second CPU branch watchdog")

    def error(step, exc):
        obs = {"step": step, **stamp(), "reason": repr(exc), "traceback": traceback.format_exc()}
        result["errors"].append(obs)
        if not (folder/"first-failure.json").exists():
            save(folder/"first-failure.json", obs)

    step = "waiter admission"
    signal.signal(signal.SIGALRM, expire)
    signal.alarm(240)
    try:
        waiters = actors.prepare()
        admission(folder, waiters["leaves"], plan["host_capacity"])
        leaves = set_guest_quotas(actors, waiters)
        step = "pre-exec CPU sampling and placement"
        admit_cpu_readers(folder, actors, leaves)
        save(folder/"admission.json", {"reef_boot": plan["reef_boot"], "scope": "The empty-of-QEMU waiters passed a conservative one-CPU-each capacity check. A was narrowed before exec.",
             "waiters": waiters["leaves"], "actual_before_exec": {r:resources(p) for r,p in actors.profiles.items()},
             "ancestors": {str(p): {f:(p/f).read_text().strip() for f in ("cpu.max","cpu.max.burst","cpuset.cpus.effective","cpu.stat") if (p/f).exists()}
                           for p in (next(iter(leaves.values())).parent, CG)}})
        step = "registered KVM launch"
        actors.launch()
        live = identities(actors, leaves)
        save(folder/"identity.json", live)
        sampler = CPUCollector(folder, leaves, {r:s["pid"] for r,s in actors.state.items()})
        bs = actors.state["b"]
        observer = BObserver(folder, bs["serial"], actors.trial, uuid.UUID(bs["boot"]))
        sampler.start()
        observer.start()
        a = GuestLoad(actors, guard)
        a.probe("CAPS")
        step = "baseline"
        deadline = now()+2*NS
        while observer.first_work_ns is None:
            require(now() < deadline, "First verified B exchange did not arrive")
            guard()
            time.sleep(.025)
        baseline = observer.first_work_ns
        record(phase, "baseline", baseline_start_ns=baseline)
        wait_until(baseline+10_200_000_000)
        result["verdict"] = "not passed"
        for mode in ("low","busy"):
            step = mode
            ack, end = a.run(mode, sampler, phase)
            verdict = grade_mode(folder, mode, ack, end, trial=actors.trial, b_boot=uuid.UUID(bs["boot"]))
            result["gates"][mode] = verdict
            require(verdict["verdict"] == "pass", f"{mode} gate: {verdict['verdict']}")
            if mode == "low":
                low_ack = ack
            else:
                busy_end = end
        step = "recovery and B replay"
        a.probe("HEALTH")
        wait_until(busy_end+10_200_000_000)
        recovery_end = now()
        final = observer.finish()
        record(phase, "b_final", recovery_end_ns=recovery_end, final=final)
        wait_until(recovery_end + 400_000_000)
        sampler.stop()
        sampler = None
        result["gates"]["coverage"] = grade_coverage(folder, baseline, recovery_end)
        require(result["gates"]["coverage"]["verdict"] == "pass", "CPU sampling coverage was incomplete")
        result["gates"]["b"] = grade_b(folder, actors.trial, uuid.UUID(bs["boot"]), baseline,
                                         low_ack, busy_end, recovery_end)
        require(result["gates"]["b"]["verdict"] == "pass", "B continuity gate did not pass")
        step = "normal closeout"
        guard_identity = identities(actors, leaves)
        closeout = {"before_shutdown": guard_identity, "b_final": final}
        closeout["a"] = actors.shutdown("a")
        closeout["b"] = actors.shutdown("b", final)
        save(folder/"closeout.json", closeout)
        result["gates"]["closeout"] = "pass"
        result["verdict"] = "pass"
    except BaseException as exc:
        error(step, exc)
    finally:
        signal.alarm(0)
        for name, component, method in (("B observer",observer,"abort"),("CPU sampler",sampler,"stop")):
            if component:
                try:
                    getattr(component,method)()
                except Exception as exc:
                    error(name,exc)
        try:
            a_live = "a" not in actors.measured_exit and step != "normal closeout"
            actors.end_receiver(rescue=a_live)
        except Exception as exc:
            error("A scoped safety", exc)
        try:
            clean = actors.cleanup()
            result["cleanup"] = clean
            require(not clean["errors"], "Incomplete resource cleanup")
            if result["verdict"] == "pass":
                require(not clean["rescue"], "Rescue contributed to normal closeout")
        except Exception as exc:
            error("scoped cleanup", exc)
        if result["errors"] and result["verdict"] == "pass":
            result["verdict"] = "not passed"
        result["ended"] = stamp()
        save(folder/"verdict.json", result)
    return result


if __name__ == "__main__":
    os.umask(0o077)
    outcome = exercise(Path(sys.argv[1]))
    sys.exit(0 if outcome["verdict"] == "pass" else 2)
