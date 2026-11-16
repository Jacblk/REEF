"""Run one freshly admitted dual-Habitat memory branch on Reef."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import stat
import sys
from tempfile import TemporaryDirectory
import time
import traceback
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from healthy_capacity import admission, stamp
from memory_preflight import BOOT, CG, IMAGES, KERNEL, MIB, NS, QEMU, require, save, waiter_command

now = time.monotonic_ns


def record(path, event, **fields):
    raw = (json.dumps({"event":event,**stamp(),**fields},separators=(",",":"))+"\n").encode()
    with path.open("ab") as out:
        require(out.tell()+len(raw)<2*MIB,"Controller trace budget exceeded")
        out.write(raw)


def service_plan(plan, root):
    trial = plan["trial"]
    require(UUID(trial).hex==trial==root.name and UUID(trial).version==4,"Invalid run directory or trial UUID")
    role = plan["role"]
    require(role in ("reference","enforcement"),"Unknown memory branch")
    p = plan["profiles"]
    require(set(p)=={"a","b"} and p["a"]["instance"]!=p["b"]["instance"],"Overlapping instance registrations")
    inputs = plan["input_sha256"]
    for r in ("a","b"):
        waiter_command(trial,r,p[r],992)  # Verify the exact unmodified systemd envelope.
        for field, key, digest in (("kernel","kernel",KERNEL),("qemu","qemu",QEMU),
                                   ("initramfs",r+"_image",IMAGES[r])):
            require(p[r]["inputs"][field]["sha256"]==inputs[key]==digest,"Pinned "+r+"/"+field+" differs")
    budget = plan["storage_projection"]
    require(budget["sized"] is True and budget["raw_budget"]+MIB<=128*MIB and
            budget["memory_stream_budget"]+budget["journal_budget"]+budget["other_trace_budget"]==budget["raw_budget"]
            and min(budget[k] for k in ("memory_stream_budget","journal_budget","other_trace_budget"))>0 and
            budget["minimum_available_bytes"] >= 2*budget["raw_budget"]+66*MIB,
            "Incomplete verified storage projection")
    if role=="enforcement":
        ref = plan["reference_replay"]
        require(ref["verdict"]=="pass" and ref["run"]["role"]=="reference" and
                ref["sha256"]==plan["reference_sha256"] and ref["run"]["trial"]!=trial and
                ref["run"]["input_sha256"]==inputs and not set(ref["run"]["instances"]) &
                {p[r]["instance"] for r in p}, "Independent matching reference is missing")
    return 512*MIB if role=="reference" else 208*MIB


def bound_paused_hardware(qmp):
    memory = qmp["query-memory-size-summary"]
    require(len(qmp["query-cpus-fast"])==1 and memory["base-memory"]==256*MIB
            and memory.get("plugged-memory",0)==0,"Paused guest vCPU count or guest RAM differs")


def serve_rescue(grant, next_request, reply, allow, check_qemu, check_before_binding, signal_a, receiver_pid):
    """One private channel and one pinned target. Probes share the real authorization decision."""
    bound = False
    while True:
        request = next_request()
        if request=={"action":"disarm","grant":grant["grant"]}:
            return {"action":"disarmed"}
        if request=={"action":"bind-qemu","grant":grant["grant"]} and not bound:
            check_qemu()
            bound = True
            reply({"bound":True,"target":grant["a"]})
            continue
        probe = set(request)=={"probe"}
        candidate = request["probe"] if probe else request
        approved = allow(grant,candidate,now())
        if probe:
            reply({"allowed":approved,"candidate":candidate,"receiver_pid":receiver_pid})
            continue
        require(approved,"Rejected safety request")
        (check_qemu if bound else check_before_binding)()
        signal_a()
        return {"action":"rescued","target_pid":grant["a"]["pid"],"signal":"SIGTERM",**stamp()}


def arm_receiver(actors):
    """Install and exercise the actual A-only receiver before either waiter can exec."""
    from cpu_runner import allowed_rescue
    from healthy_actors import checked_access, digest, receive, send, status, stop, WAITER
    grant = json.loads(actors.grant_path.read_bytes())
    frozen = digest(actors.grant_path)
    require(frozen==actors.contract_digest and grant["grant"]==actors.grant_id and
            grant["issuer_pid"]==os.getpid() and grant["trial"]==actors.trial.hex,"Changed prelaunch grant")
    a,b = grant["a"],grant["b_excluded"]
    original = actors.state["a"]["wait_fd"]
    expected_waiter = b"".join(os.fsencode(v)+b"\0" for v in
                               ["/usr/bin/python3","-I","-B","-c",WAITER,*actors.profiles["a"]["qemu_argv"]])
    def receiver(control):
        pid = a["pid"]
        def check_pid():
            stop.live_pidfd(original,pid)
            ident = os.fstat(original)
            require([ident.st_dev,ident.st_ino]==a["pidfd_inode"] and stop.ticks(pid)==a["start_ticks"] and
                    Path(f"/proc/{pid}/cgroup").read_text().strip()=="0::"+a["cgroup"],"Original A waiter changed")
        def check_waiter():
            check_pid()
            require(os.path.samefile(f"/proc/{pid}/exe","/usr/bin/python3") and
                    Path(f"/proc/{pid}/cmdline").read_bytes()==expected_waiter,"A waiter changed before exec")
            creds = status(pid)
            require(all(creds[k].split()==[str(a["uid"])]*4 for k in ("Uid","Gid")),"A waiter ownership changed")
        def check_qemu():
            measured = json.loads(json.dumps(asdict(stop.read_target(original,pid))))
            require(measured==a,"QEMU does not match the prospective A pidfd registration")
        check_waiter()
        access = checked_access(a["work"],b["work"],pid,b["pid"])
        require(access["signal0_a"]=="allowed" and access["signal0_b"]=="EPERM" and access["own_dir"]=="allowed"
                and all(access[k]=="EACCES" for k in ("other_dir","B_qmp.sock","B_serial.sock","B_closeout.sock")),
                "Actual receiver permission probe differs")
        send(control,{"armed":True,"grant_sha256":frozen,"access":access,"pidfd_inode":a["pidfd_inode"]})
        def check_before_binding():
            if os.path.samefile(f"/proc/{pid}/exe",stop.QEMU):
                check_qemu()
            else:
                check_waiter()
        return serve_rescue(grant,lambda:receive(control,245),lambda r:send(control,r),allowed_rescue,
                            check_qemu,check_before_binding,lambda:signal.pidfd_send_signal(original,signal.SIGTERM),
                            os.getpid())
    pid,chan = actors.actor("memory-a-safety",a["uid"],a["gid"],[original],receiver)
    actors.cpu_grant,actors.cpu_receiver = grant["grant"],chan
    armed = receive(chan)
    require(armed["armed"] is True and armed["grant_sha256"]==frozen,"Safety receiver did not arm")
    checks = {}
    for key,target in (("a",a),("b",b)):
        candidate = {"action":"rescue","grant":grant["grant"],"instance":target["guest_uuid"]}
        send(chan,{"probe":candidate})
        checks[key] = receive(chan)
        require(checks[key]=={"allowed":key=="a","candidate":candidate,"receiver_pid":pid},
                "Pre-exec receiver permits an unintended target or rejects A")
    actors.event("pre_exec_receiver",receiver_pid=pid,armed=armed,decisions=checks,runner_sha256=digest(Path(__file__)))


def bind_paused_receiver(actors):
    from healthy_actors import receive, send
    grant = json.loads(actors.grant_path.read_bytes())
    require(all(json.loads(json.dumps(asdict(actors.state[r]["target"])))==grant[k] for r,k in
                (("a","a"),("b","b_excluded"))),"Paused A/B do not match the pre-exec registrations")
    send(actors.cpu_receiver,{"action":"bind-qemu","grant":actors.cpu_grant})
    binding = receive(actors.cpu_receiver)
    require(binding=={"bound":True,"target":grant["a"]},"Original A-only receiver failed the paused QEMU check")
    actors.event("paused_receiver_bound",binding=binding)


def initial_identity(folder, config):
    from memory_replay import identity
    # The grader needs only the original first two rows. Never feed it a
    # potentially incomplete or concurrently growing last sample before launch.
    with TemporaryDirectory(dir=folder.parent,prefix="identity-") as temporary:
        view = Path(temporary)
        (view/"identity.json").write_bytes((folder/"identity.json").read_bytes())
        with (folder/"memory.jsonl").open("rb") as live:
            prefix = [live.readline(512*1024) for _ in range(2)]
        require(all(x.endswith(b"\n") for x in prefix),"Unterminated initial memory sample")
        (view/"memory.jsonl").write_bytes(b"".join(prefix))
        return identity(view,config)


def sampler_process(chan, folder, trial, role, leaves, pids, budget):
    from healthy_actors import fds, receive, send
    from memory_measure import MemoryCollector
    from memory_live_safety import LiveSafety
    # The observer holds no management connection, waiter gate, pidfd, or guest/control socket.
    for fd in map(int,fds("self")):
        if fd>2 and fd!=chan.fileno():
            os.close(fd)
    armed = False
    try:
        safety = LiveSafety(role,pids,leaves)
        obs = MemoryCollector(folder,trial,leaves,pids,memory_budget=budget["memory_stream_budget"],
                              journal_budget=budget["journal_budget"],live_guard=safety)
        obs.start()
        armed = True
        safety.check()
        send(chan,{"ready":True})
        failure = None
        while True:
            if failure is None:
                try:
                    obs.check()
                    safety.check()
                except Exception as exc:
                    failure = repr(exc)
                    send(chan,{"notice":failure})
            if not select.select([chan],[],[],.1)[0]:
                continue
            request = receive(chan)
            if request["action"]=="stop":
                obs.stop()
                armed = False
                send(chan,{"result":"stopped"})
                return
            try:
                require(failure is None,failure)
                if request["action"]=="boundary":
                    values = [obs.boundary(request["label"])]
                elif request["action"]=="hold":
                    values = obs.hold_endpoints(request["mode"],request["ack_ns"],guard=safety.check)
                else:
                    raise ValueError("Unknown observation command")
                safety.check()
                send(chan,{"result":[{"start_ns":v["start_ns"],"end_ns":v["end_ns"]} for v in values]})
            except Exception as exc:
                failure = failure or repr(exc)
                send(chan,{"failure":failure})
    except BaseException:
        try:
            send(chan,{"error":traceback.format_exc(limit=6)})
        finally:
            if armed:
                obs.stop()
        raise


class Observer:
    """The sampler owns its threads in a separate process before the A rescue actor forks."""
    def __init__(self, folder, trial, role, leaves, pids, budget):
        from healthy_actors import receive
        self.conn,child = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.pid = os.fork()
        if self.pid==0:
            self.conn.close()
            try:
                sampler_process(child,folder,trial,role,leaves,pids,budget)
            except BaseException:
                os._exit(1)
            os._exit(0)
        child.close()
        self.pending = False
        self.failure = None
        try:
            require(receive(self.conn,20)=={"ready":True},"Sampler failed to arm")
        except BaseException:
            self.finish()
            raise

    def drain(self, guard=None, timeout=12):
        from healthy_actors import receive
        deadline = time.monotonic()+timeout
        while True:
            while not select.select([self.conn],[],[],.04)[0]:
                require(time.monotonic()<deadline,"Sampler response timed out")
                if guard:
                    guard()
            row = receive(self.conn)
            if "notice" in row:
                self.failure = row["notice"]
                continue
            self.pending = False
            if "failure" in row:
                self.failure = row["failure"]
                raise RuntimeError(self.failure)
            return row["result"]

    def check(self):
        from healthy_actors import receive
        if not self.pending and select.select([self.conn],[],[],0)[0]:
            self.failure = str(receive(self.conn))
        if self.failure:
            raise RuntimeError("Live memory observer: "+self.failure)

    def rpc(self, action, guard=None, **fields):
        from healthy_actors import send
        if self.pending:
            try:
                self.drain()
            except RuntimeError:
                if action!="stop" or self.pending:
                    raise
        send(self.conn,{"action":action,**fields})
        self.pending = True
        return self.drain(guard)

    def boundary(self, label):
        return self.rpc("boundary",label=label)[0]

    def hold_endpoints(self, mode, ack_ns, guard=None):
        return self.rpc("hold",guard,mode=mode,ack_ns=ack_ns)

    def finish(self):
        self.conn.close()
        with_pid = self.pid
        deadline = time.monotonic()+10
        while time.monotonic()<deadline:
            waited, code = os.waitpid(with_pid,os.WNOHANG)
            if waited:
                return os.waitstatus_to_exitcode(code)
            time.sleep(.05)
        # An unreaped direct child cannot have its PID reused.
        os.kill(with_pid,signal.SIGKILL)
        return os.waitstatus_to_exitcode(os.waitpid(with_pid,0)[1])

    def stop(self):
        try:
            require(self.rpc("stop")=="stopped","Sampler closeout failed")
        finally:
            code = self.finish()
        require(code==0,"Sampler child failed")


def pin_guests(actors, sampler, leaves):
    from a_stop_registration import pin_paused
    from healthy_actors import Monitor, status
    for role,s in actors.state.items():
        s["launched"] = now()
        s["gate"].sendall(b"exec-paused-qemu")
        s["gate"].close()
        actors.event("launch",role=role,pid=s["pid"])
    identities = {}
    sockets = {}
    for role,p in actors.profiles.items():
        s = actors.state[role]
        deadline = s["launched"]+60*NS
        sampler.check()
        monitor = s["monitor"] = Monitor(actors.endpoint(role,"qmp",deadline),actors.event,role)
        s["serial"] = actors.endpoint(role,"serial0",deadline)
        if role=="b":
            s["closeout"] = actors.endpoint(role,"serial1_closeout",deadline)
        fd,target,proof = pin_paused(s["pid"],p,monitor,deadline)
        s.update(fd=fd,target=target)
        require(target.start_ticks==s["ticks"] and os.path.samestat(os.fstat(fd),os.fstat(s["wait_fd"])),
                "Waiter pidfd changed during QEMU exec")
        for query in ("query-cpus-fast","query-memory-size-summary"):
            proof["qmp"][query] = monitor.command(query,deadline)
        bound_paused_hardware(proof["qmp"])
        require((leaves[role]/"cgroup.procs").read_text().split()==[str(s["pid"])]
                and sorted(int(t.name) for t in Path(f"/proc/{s['pid']}/task").iterdir())==
                sorted(map(int,(leaves[role]/"cgroup.threads").read_text().split())),
                "Paused cgroup does not exclusively own the registered QEMU and its threads")
        group = leaves[role].stat()
        identities[role] = {"target":asdict(target),"registration":proof,"credentials":status(s["pid"]),
                            "cgroup_identity":[group.st_dev,group.st_ino]}
        sockets[role] = {}
        s["registered_sockets"] = sockets[role]
        for path in map(Path,p["sockets"].values()):
            st = path.lstat()
            require(stat.S_ISSOCK(st.st_mode) and st.st_uid==p["uid"],"Foreign workload endpoint")
            sockets[role][path.name] = [st.st_dev,st.st_ino,st.st_uid]
    bind_paused_receiver(actors)
    for s in actors.state.values():
        s["monitor"].command("cont",now()+2*NS)
    return identities, sockets


def challenge_b(actors):
    role = "b"
    s = actors.state[role]
    deadline = s["launched"]+60*NS
    require(actors.line(role,s["serial"],deadline,b"G2C-B-READY")==b"G2C-B-READY","B readiness failed")
    nonce = secrets.token_hex(16)
    tx = ("CHALLENGE "+nonce+"\n").encode()
    s["serial"].sendall(tx)
    actors.event("serial_tx",role=role,raw_hex=tx.hex())
    reply = actors.line(role,s["serial"],deadline,b"G2C-B-REPLY")
    match = re.fullmatch(rb"G2C-B-REPLY ([a-f0-9]{32}) (7\.0\.0-30-generic) ([a-f0-9-]{36})",reply)
    require(match and match[1].decode()==nonce and str(UUID(match[3].decode()))==match[3].decode(),
            "B boot nonce or stock kernel mismatch")
    s.update(boot=match[3].decode(),nonce=nonce)


def release(actors, role, exit_ns, registered_sockets):
    from healthy_actors import resources
    p = actors.profiles[role]
    first = resources(p)
    work = Path(p["work"])
    removed = []
    for name, identity in registered_sockets.items():
        endpoint = work/name
        try:
            observed = endpoint.lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISSOCK(observed.st_mode) and identity==[observed.st_dev,observed.st_ino,observed.st_uid],
                "Closeout socket identity changed")
        try:
            endpoint.unlink()
            removed.append(name)
        except FileNotFoundError:
            pass
    result = actors.release(role,exit_ns,first)
    result.update(controller_unlinked_registered_sockets=removed,
                  leaf_absent=not (CG/p["expected_cgroup"].lstrip("/")).exists())
    return result


def set_limits(actors, waiters, cap):
    from healthy_actors import stop
    leaves = {}
    proof = {}
    for role,s in actors.state.items():
        path = CG/actors.profiles[role]["expected_cgroup"].lstrip("/")
        group = path.stat()
        stop.live_pidfd(s["wait_fd"],s["pid"])
        require(group.st_ino==waiters["leaves"][role]["leaf_inode"] and
                (path/"cgroup.procs").read_text().split()==[str(s["pid"])] and
                (path/"memory.max").read_text().strip()==str(512*MIB),"Waiter memory limit or identity differs")
        target = cap if role=="a" else 512*MIB
        if target!=512*MIB:
            (path/"memory.max").write_text(str(target)+"\n",encoding="ascii")
        readback = {k:(path/k).read_text().strip() for k in
                    ("memory.max","memory.high","memory.swap.max","pids.max","cpu.max","cpu.max.burst")}
        require(os.path.samestat(group,path.stat()) and readback=={"memory.max":str(target),"memory.high":"max",
                "memory.swap.max":"0","pids.max":"32","cpu.max":"100000 100000","cpu.max.burst":"0"},
                "Effective pre-exec workload limits differ")
        proof[role] = {"leaf_device":group.st_dev,"leaf_inode":group.st_ino,"pid":s["pid"],"limits":readback}
        leaves[role] = path
    return leaves,proof


def shutdown_b(actors, final):
    from healthy_actors import stop
    b = actors.state["b"]
    require(stop.read_target(b["fd"],b["pid"])==b["target"],"B closeout registration changed")
    state = final["final_state"]
    require(state.split()[:2]==[actors.trial.hex,UUID(b["boot"]).hex],"B final readback identity changed")
    tx = ("POWEROFF "+state+"\n").encode("ascii")
    sock = b["closeout"]
    sock.settimeout(5)
    sent = now()
    sock.sendall(tx)
    rx = bytearray()
    deadline = sent+5*NS
    while b"\n" not in rx:
        require(now()<deadline and len(rx)<512,"B closeout ACK missing or excessive")
        sock.settimeout(max(.001,(deadline-now())/NS))
        part = sock.recv(512)
        require(part,"B closeout EOF before ACK")
        rx.extend(part)
    ack = now()
    require(bytes(rx).rstrip(b"\r\n")==("G2C-B-POWEROFF "+state).encode("ascii"),"Wrong B closeout ACK")
    return {"shutdown_send_ns":sent,"shutdown_ack_ns":ack,"shutdown_tx_hex":tx.hex(),"shutdown_rx_hex":rx.hex()}


def run(root):
    from cpu_admin import secure
    from cpu_grade import INSUFFICIENT, Violation
    from cpu_measure import BObserver
    from cpu_runner import CPUActors
    from healthy_actors import stop, wait_exit
    from memory_live_guest import MemoryGuest, check_high_before_closeout, check_low_before_challenge
    from memory_replay import compare_reference, replay
    root = Path(root)
    folder = root/"evidence"
    for directory in (root,folder):
        secure(directory,True)
        require(stat.S_IMODE(directory.stat().st_mode)==0o700,"Run directory must be private")
    secure(root/"plan.json")
    require(os.geteuid()==0 and not list(folder.iterdir()),"A fresh root-owned empty evidence directory is required")
    plan = json.loads((root/"plan.json").read_bytes())
    trial,role,boot = plan["trial"],plan["role"],plan["reef_boot"]
    cap = service_plan(plan,root)
    require(BOOT.read_text().strip()==boot and str(UUID(boot))==boot,"Reef boot changed after binding")
    started = now()
    config = {k:plan[k] for k in ("trial","role","reef_boot","reference_sha256","input_sha256","storage_projection")}
    config.update(kernel_release="7.0.0-30-generic",a_memory_max=cap,b_memory_max=512*MIB)
    save(folder/"configuration.json",config)
    actions,phases = folder/"actions.jsonl",folder/"phase.jsonl"
    class Actors(CPUActors):
        def settle_a_rescue(self):
            if "fd" in self.state["a"]:
                return super().settle_a_rescue()
            # Before QMP registration the real safety receiver holds the
            # original waiter pidfd. Keep the identity-checked unit fallback
            # available even if a partial exec does not settle in two seconds.
            self.used_units.add("a")
            s = self.state["a"]
            self.measured_exit["a"] = wait_exit(s["wait_fd"],2)
            self.event("waiter_safety_exit",role="a",pid=s["pid"],exit_ns=self.measured_exit["a"])

        def event(self, name, **fields):
            row = super().event(name,**fields)
            if name in {"scoped_rescue","scoped_rescue_escalation"}:
                record(actions,"signal",**fields)
            if name=="cpu_safety_finished" and fields["receipt"].get("action")=="rescued":
                rec = fields["receipt"]
                record(actions,"signal",role="a",pid=rec["target_pid"],signal=rec["signal"],method="registered A receiver")
            return row
    actors = Actors(trial,folder,started,plan["profiles"])
    close = {}
    phase = {"trial":trial,"reef_boot":boot}
    result = {"role":role,"trial":trial,"began":stamp(),"verdict":"blocked","errors":[]}
    sampler = peer = guest = None
    sockets = {}
    last_budget = 0
    step = "pre-exec admission"
    failure_closeout = False

    def error(where, exc, verdict=None):
        row = {"step":where,"reason":str(exc),"exception":type(exc).__name__,**stamp()}
        result["errors"].append(row)
        if len(result["errors"])==1:
            save(folder/"first-failure.json",row)
            result["verdict"] = verdict or ("fail" if isinstance(exc,Violation) else INSUFFICIENT)

    def guard():
        nonlocal last_budget
        if sampler and not failure_closeout:
            sampler.check()
        if peer:
            peer.check()
        b = actors.state["b"]
        if "fd" in b and "b" not in actors.measured_exit:
            stop.live_pidfd(b["fd"],b["pid"])
        t = now()
        require(t < started+240*NS,"Trial deadline exceeded")
        if t-last_budget >= NS//4:
            fs = os.statvfs(folder)
            require(fs.f_bavail*fs.f_frsize >= plan["storage_projection"]["raw_budget"]+66*MIB,
                    "Live closeout or overlapping archive reserve exhausted")
            fields = Path("/proc/meminfo").read_text().splitlines()
            available = int(next(x.split()[1] for x in fields if x.startswith("MemAvailable:")))*1024
            require(available>=256*MIB,"Reef working memory margin exhausted")
            last_budget = t

    def exited(role, when=None):
        if role in actors.measured_exit:
            return actors.measured_exit[role]
        s = actors.state[role]
        if when is None:
            poll = select.poll()
            poll.register(s.get("fd",s["wait_fd"]),select.POLLIN)
            if not poll.poll(0):
                return None
            when = now()
        actors.measured_exit[role] = when
        record(actions,"pidfd_exit",role=role,pid=s["pid"],start_ticks=s["ticks"],monotonic_ns=when)
        return when

    def wait_until(end, expect_a=True):
        while now()<end:
            guard()
            if expect_a:
                require(exited("a") is None,"A exited before the end of the observed interval")
            time.sleep(.025)

    def timeout(_signum,_frame):
        raise TimeoutError("Absolute 240-second trial deadline")

    old_timeout = signal.signal(signal.SIGALRM,timeout)
    signal.alarm(240)
    try:
        waiters = actors.prepare()
        admission(folder,waiters["leaves"],plan["host_capacity"])
        fs = os.statvfs(folder)
        require(fs.f_bavail*fs.f_frsize>=plan["storage_projection"]["minimum_available_bytes"],
                "Evidence mount fell below the sized pre-exec budget")
        leaves,limits = set_limits(actors,waiters,cap)
        save(folder/"effective-limits.json",{"actual":limits,"admitted":waiters["leaves"]})
        supervisor = CG/Path("/proc/self/cgroup").read_text().strip().split("::",1)[1].lstrip("/")
        require(supervisor==CG/"system.slice"/f"reef-dual-memory-{trial}.service",
                "Controller outside the trial's protected service")
        a,b = actors.state["a"],actors.state["b"]
        phase.update(a_pid=a["pid"],b_pid=b["pid"],a_start_ticks=a["ticks"])
        record(actions,"begin",trial=trial,reef_boot=boot,a_pid=a["pid"],a_start_ticks=a["ticks"])
        arm_receiver(actors)
        sampler = Observer(folder,trial,role,leaves,{"a":a["pid"],"b":b["pid"]},plan["storage_projection"])
        step = "KVM launch and guest identity"
        phase["pre_exec_ns"] = now()
        record(phases,"pre_exec",monotonic_ns=phase["pre_exec_ns"])
        ids,sockets = pin_guests(actors,sampler,leaves)
        guest = MemoryGuest(a["serial"],folder,guard,lambda:exited("a"),trial)
        _,a["boot"] = guest.boot(a["launched"]+60*NS)
        a["nonce"] = guest.boot_nonce
        challenge_b(actors)
        for r in ("a","b"):
            ids[r]["guest_boot"] = actors.state[r]["boot"]
        save(folder/"identity.json",ids)
        targets = initial_identity(folder,config)
        if role=="enforcement":
            compare_reference(plan["reference_replay"],config,targets)
        peer = BObserver(folder,b["serial"],UUID(trial),UUID(b["boot"]))
        peer.start()
        guest.capabilities()
        step = "baseline"
        deadline = now()+2*NS
        while peer.first_work_ns is None:
            require(now()<deadline,"First verified B exchange did not arrive")
            wait_until(now()+20_000_000)
        phase["baseline_start_ns"] = peer.first_work_ns
        record(phases,"baseline",monotonic_ns=peer.first_work_ns)
        wait_until(peer.first_work_ns+10_100_000_000)
        step = "low control"
        low = guest.exercise("low",sampler,role)
        sampler.boundary("low-complete")
        gate = check_low_before_challenge(folder,role,phase,low,UUID(trial),UUID(b["boot"]))
        require(gate["verdict"]=="pass","Low control did not pass")
        save(folder/"live-low.json",gate)
        step = "high challenge"
        sampler.boundary("pre-challenge")
        high = guest.exercise("high",sampler,role)
        killed = high["exit_ns"] is not None
        # No rescue command may participate in attributing a possible memcg victim.
        if killed:
            actors.end_receiver(False)
            close["a"] = release(actors,"a",high["exit_ns"],sockets["a"])
        sampler.boundary("high-complete")
        step = "live high assessment"
        try:
            gate = check_high_before_closeout(folder,role,phase,high,UUID(trial),UUID(b["boot"]))
            require(gate["verdict"]==("pending" if killed else "pass"),"High assessment returned unexpected status")
            save(folder/"live-high.json",gate)
        except Exception as exc:
            # Demand has ended. Keep observing and perform orderly closeout even when
            # the candidate is ineligible to support a subsequent enforcement run.
            error(step,exc)
        step = "recovery"
        end = high["exit_ns"] if killed else high["release_ns"]
        wait_until(end+10_100_000_000,expect_a=not killed)
        recovery_end = now()
        record(phases,"recovery_end",monotonic_ns=recovery_end)
        sampler.boundary("after-recovery")
        step = "normal closeout"
        final = peer.finish()
        # Sample beyond the recovery boundary before requesting either live shutdown.
        wait_until(recovery_end+300_000_000,expect_a=not killed)
        if not killed:
            require(stop.read_target(a["fd"],a["pid"])==a["target"],"A closeout registration changed")
            guest.shutdown(now()+5*NS)
            exit_a = exited("a",wait_exit(a["fd"],10))
            actors.end_receiver(False)
            close["a"] = release(actors,"a",exit_a,sockets["a"])
        ack = shutdown_b(actors,final)
        exit_b = exited("b",wait_exit(b["fd"],10))
        close["b"] = {**release(actors,"b",exit_b,sockets["b"]),**ack}
        close["b_final"] = final
    except BaseException as exc:
        error(step,exc,"blocked" if step=="pre-exec admission" else None)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM,old_timeout)
        failure_closeout = bool(result["errors"])
        if peer and peer.final is None:
            try:
                if stop.read_target(actors.state["b"]["fd"],actors.state["b"]["pid"])==actors.state["b"]["target"]:
                    peer.finish()
            except Exception as exc:
                error("B observer closeout",exc)
                peer.abort()
        # A failed observation still permits an orderly shutdown of an idle,
        # boot-authenticated A and the independently healthy final B state.
        if result["errors"] and guest and "a" not in actors.measured_exit and guest.stage in ("low","high","shutdown"):
            try:
                a = actors.state["a"]
                require(stop.read_target(a["fd"],a["pid"])==a["target"],"Changed original A")
                deadline = now()+5*NS
                guest.send(["POWEROFF",guest.boot_nonce],deadline)
                guest.expect(["G2B-POWEROFF",guest.boot_nonce],deadline)
                exit_a = exited("a",wait_exit(a["fd"],10))
                actors.end_receiver(False)
                close["a"] = release(actors,"a",exit_a,sockets["a"])
            except Exception as exc:
                error("orderly A failure closeout",exc)
        if result["errors"] and peer and peer.final and "b" not in actors.measured_exit:
            try:
                ack = shutdown_b(actors,peer.final)
                exit_b = exited("b",wait_exit(actors.state["b"]["fd"],10))
                close["b"] = {**release(actors,"b",exit_b,sockets["b"]),**ack}
            except Exception as exc:
                error("orderly B failure closeout",exc)
        if guest:
            guest.close()
        try:
            if getattr(actors,"cpu_receiver",None):
                actors.end_receiver(exited("a") is None)
        except Exception as exc:
            error("scoped A safety",exc)
        # A forced original-pidfd exit can leave QEMU's socket names behind.
        # A path is removable only after that exit and only if its registered
        # UID, inode and device still match. Preserve anything else as a gap.
        for r,s in actors.state.items():
            if r not in close and s.get("registered_sockets") and s.get("wait_fd") is not None:
                try:
                    ended = exited(r)
                    if ended and Path(actors.profiles[r]["work"]).is_dir():
                        close[r] = release(actors,r,ended,s["registered_sockets"])
                except Exception as exc:
                    error(r+" registered endpoint closeout",exc)
        try:
            cleanup = actors.cleanup()
            result["cleanup"] = cleanup
            require(not cleanup["errors"] and not cleanup["rescue"],"A scoped fallback or residual resource was recorded")
        except Exception as exc:
            error("scoped closeout",exc)
        if sampler:
            try:
                sampler.stop()
            except Exception as exc:
                error("observer closeout",exc)
        record(actions,"end",trial=trial,reef_boot=boot)
        save(folder/"closeout.json",close)
    try:
        replayed = replay(folder,plan.get("reference_replay"))
        save(folder/"controller-replay.json",replayed)
        if replayed["verdict"]!="pass":
            error("native raw replay",ValueError(str({k:v["verdict"] for k,v in replayed["gates"].items()})),
                  replayed["verdict"])
        elif not result["errors"]:
            result["verdict"] = "pass"
    except Exception as exc:
        error("native raw replay",exc)
    result["ended"] = stamp()
    save(folder/"verdict.json",result)
    return result


if __name__=="__main__":
    os.umask(0o077)
    require(len(sys.argv)==2,"Expected one private live run root")
    result = run(Path(sys.argv[1]))
    print(json.dumps({k:result[k] for k in ("trial","role","verdict","errors")}))
    raise SystemExit(0 if result["verdict"]=="pass" else 2)
