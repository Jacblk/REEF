"""Exercise pre-exec bindings with two inert waiters and a Reef-local observer."""
from contextlib import closing
import errno
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import sys
import time
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from healthy_capacity import admission, group_path, stamp

MIB = 1024**2
NS = 10**9
CG = Path("/sys/fs/cgroup")
RUNTIME = Path("/run/reef-g2c")
BOOT = Path("/proc/sys/kernel/random/boot_id")
QEMU = "fa552a45c337a88fe71e1e1af9ebace875f30e88685a6986d9406c92efaf44cb"
KERNEL = "0ad39b13e289e1a5cf806d14541ac8f221eefe849017f5915e0846917ed67785"
IMAGES = {"a": "00eedc5c02f2aa66a8297f385b9ad1d36af91486e0e27126f3d23d6a7cb88b15",
          "b": "7bbaf9d22568d39974b3782a5781981e8d63aecd143987d8efd9dec97ff9e999"}

# The preflight service has no boot executable, image argument or exec instruction.
# Workload credentials can ask for an identity reply. Closing requires a root peer.
WAITER = """import os,socket,struct
with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as server:
    server.bind("preflight.sock")
    os.chmod("preflight.sock",0o600)
    server.listen(4)
    server.settimeout(75)
    while True:
        peer,_=server.accept()
        with peer:
            peer.settimeout(2)
            _,uid,_=struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            request=peer.recv(32)
            if request==b"identify": peer.sendall(b"waiter")
            elif uid==0 and request==b"close":
                peer.sendall(b"closing")
                break
os.unlink("preflight.sock")
"""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def save(path, value):
    with path.open("x", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())


def waiter_command(trial, role, profile, kvm_gid):
    """Build service settings from the fixed role and trial. Never execute profile argv."""
    require(role in IMAGES and UUID(trial).hex == trial and UUID(trial).version == 4, "Invalid run identity")
    uid = 982 if role == "a" else 981
    name = f"reef-g2c-{trial}-{role}.service"
    work = f"/run/reef-g2c/{trial}/{role}"
    require(profile["unit"] == name and profile["expected_cgroup"] == "/system.slice/"+name and
            profile["work"] == work and profile["uid"] == profile["gid"] == uid and kvm_gid == 992,
            "Unexpected workload profile")
    props = ["Type=exec",f"User={uid}",f"Group={uid}",f"SupplementaryGroups={kvm_gid}","UMask=0077",
             f"WorkingDirectory={work}","ProtectSystem=strict",f"ReadWritePaths={work}","ProtectHome=yes",
             "PrivateNetwork=yes","RestrictAddressFamilies=AF_UNIX","NoNewPrivileges=yes",
             "CapabilityBoundingSet=","AmbientCapabilities=","ProtectControlGroups=yes",
             "ProtectKernelTunables=yes","ProtectKernelModules=yes","DevicePolicy=closed",
             "DeviceAllow=/dev/kvm rw","Delegate=no","CPUQuota=100%","CPUQuotaPeriodSec=100ms",
             "MemoryMax=536870912","MemorySwapMax=0","TasksMax=32","StandardInput=null",
             "StandardOutput=null","StandardError=journal","LimitCORE=0","Restart=no","KillMode=control-group"]
    prefix = ["/usr/bin/systemd-run","--system","--slice=system.slice","--unit="+name,
              *["--property="+p for p in props]]
    require(profile["service_argv"] == [*prefix,"--",*profile["qemu_argv"]],
            "Profile no longer matches the waiter confinement")
    return [*prefix,"--collect","--property=RuntimeMaxSec=80","--property=TimeoutStopSec=2","--",
            "/usr/bin/python3","-I","-B","-c",WAITER]


def exchange(work, request, pid, uid):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.settimeout(2)
        sock.connect(str(work/"preflight.sock"))
        peer = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        require(peer == (pid, uid, uid), "Private endpoint peer mismatch")
        sock.sendall(request)
        return sock.recv(32)


def verify_waiter(state):
    from healthy_actors import fds, status, stop
    pid, p = state["pid"], state["profile"]
    leaf, work = state["leaf"], state["work"]
    stop.live_pidfd(state["fd"], pid)
    require(stop.ticks(pid) == state["ticks"] and group_path(pid) == leaf and leaf.stat().st_ino == state["inode"],
            "Original waiter PID, start time or cgroup changed")
    require((leaf/"cgroup.procs").read_text().split() == [str(pid)] and
            (leaf/"cgroup.threads").read_text().split() == [str(pid)] and not any(q.is_dir() for q in leaf.iterdir()),
            "Waiter is not alone in its domain")
    raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    exact = b"\0".join(os.fsencode(v) for v in state["argv"])+b"\0"
    require(raw == exact and os.path.samefile(f"/proc/{pid}/exe","/usr/bin/python3"), "Waiter executable changed")
    observed = status(pid)
    require(all(observed[k].split() == [str(p["uid"])]*4 for k in ("Uid","Gid")) and
            int(observed["CapEff"],16) == int(observed["CapPrm"],16) == 0 and observed["NoNewPrivs"] == "1",
            "Waiter credentials or capabilities differ")
    handles = fds(pid)
    require(all("kvm" not in v.lower() for v in handles.values()), "Unexpected KVM descriptor")
    require(not any((work/k).exists() for k in ("qmp.sock","serial.sock","closeout.sock")), "Unexpected VM endpoint")
    require(work.lstat().st_ino == state["work_inode"] and work.stat().st_uid == p["uid"] and
            stat.S_IMODE(work.stat().st_mode) == 0o700, "Work directory changed")
    return {"pid":pid,"start_ticks":state["ticks"],"credentials":observed,"cmdline_sha256":hashlib.sha256(raw).hexdigest(),
            "fds":handles,"leaf_identity":[leaf.stat().st_dev,state["inode"]],"work_inode":state["work_inode"],
            "path":p["expected_cgroup"],"readback":{k:(leaf/k).read_text().strip() for k in
                ("memory.max","memory.high","memory.swap.max","pids.max","cpu.max","cpu.max.burst",
                 "memory.current","memory.peak","memory.events.local","cgroup.type")}}


def start_waiter(state, trial):
    import grp
    import pwd
    from cpu_admin import secure
    from healthy_actors import digest, run_command, stop, unit_absent
    p, role = state["profile"], state["role"]
    account = pwd.getpwnam("reef-g2c-"+role)
    args = waiter_command(trial, role, p, grp.getgrnam("kvm").gr_gid)
    require((account.pw_uid,account.pw_gid) == (p["uid"],p["gid"]) and account.pw_shell.endswith("/nologin")
            and set(os.getgrouplist(account.pw_name, account.pw_gid)) == {account.pw_gid}, "Unexpected launch account")
    for key, expected in {"qemu":QEMU,"kernel":KERNEL,"initramfs":IMAGES[role]}.items():
        item = p["inputs"][key]
        source = Path(item["path"])
        secure(source)
        require(item["sha256"] == expected == digest(source), "Frozen input mismatch for "+role+"/"+key)
    require(unit_absent(p["unit"]) and not state["leaf"].exists(), "Preflight unit already exists")
    state["work"].mkdir(mode=0o700)
    state["work_inode"] = state["work"].stat().st_ino
    os.chown(state["work"],p["uid"],p["gid"])
    state["argv"] = args[args.index("--")+1:]
    state["unit_requested"] = True
    run_command(args)
    deadline = time.monotonic()+5
    while time.monotonic()<deadline:
        text = run_command(["systemctl","show",p["unit"],"-p","MainPID","--value"])
        if text.isdecimal() and int(text)>1 and (state["work"]/"preflight.sock").is_socket():
            break
        time.sleep(.05)
    else:
        raise TimeoutError("Inert waiter did not register")
    pid = state["pid"] = int(text)
    state["fd"] = os.pidfd_open(pid)
    state["ticks"] = stop.ticks(pid)
    state["inode"] = state["leaf"].stat().st_ino
    require(exchange(state["work"], b"identify", pid, p["uid"]) == b"waiter", "Missing waiter identity response")
    return verify_waiter(state)


def check_authority(states, trial, boot):
    from cpu_runner import allowed_rescue
    from healthy_actors import receive, spawn
    targets = {}
    for r, s in states.items():
        p = s["profile"]
        targets[r] = {"guest_uuid":p["instance"],"reef_boot":boot,"pid":s["pid"],"start_ticks":s["ticks"],
                      "uid":p["uid"],"gid":p["gid"],"cgroup":p["expected_cgroup"],"leaf_inode":s["inode"],
                      "pidfd_inode":os.fstat(s["fd"]).st_ino,"work_inode":s["work_inode"],
                      "prospective_argv_sha256":hashlib.sha256(b"\0".join(os.fsencode(v) for v in p["qemu_argv"])+b"\0").hexdigest()}
    require(all(targets["a"][k] != targets["b"][k] for k in
                ("guest_uuid","uid","pid","leaf_inode","pidfd_inode","work_inode")), "Aliased waiter registrations")
    now = time.monotonic_ns()
    grant = {"grant":str(uuid4()),"trial":trial,"a":targets["a"],"b_excluded":targets["b"],
             "issued_ns":now,"until_ns":now+60*NS,"policy_sha256":hashlib.sha256((HERE/"cpu_runner.py").read_bytes()).hexdigest()}
    out = {}
    for role, other in (("a","b"),("b","a")):
        own, peer = states[role],states[other]

        def probe(_):
            own_ok = exchange(own["work"],b"identify",own["pid"],own["profile"]["uid"])
            try:
                exchange(peer["work"],b"identify",peer["pid"],peer["profile"]["uid"])
            except PermissionError as error:
                require(error.errno == errno.EACCES, "Unexpected endpoint denial")
            else:
                raise ValueError("Peer endpoint was accessible")
            signal.pidfd_send_signal(own["fd"],0)
            try:
                os.kill(peer["pid"],0)
            except PermissionError as error:
                require(error.errno == errno.EPERM, "Unexpected signal denial")
            else:
                raise ValueError("Peer process was signalable")
            require(own_ok == b"waiter", "Own endpoint probe failed")
            result = {"own_endpoint":"waiter","peer_endpoint":"EACCES","own_pidfd_signal_zero":"allowed",
                      "peer_signal_zero":"EPERM"}
            if role == "a":
                result["selector_results"] = {
                    key:allowed_rescue(grant,{"action":"rescue","grant":grant["grant"],"instance":v["guest_uuid"]},
                                       time.monotonic_ns()) for key,v in targets.items()}
            return result

        pid, chan = spawn(own["profile"]["uid"],own["profile"]["gid"],[own["fd"]],probe)
        try:
            with closing(chan):
                cred = receive(chan)["ready"]
                out[role] = {**receive(chan)["result"],"probe_identity":cred}
        finally:
            _, code = os.waitpid(pid,0)
        require(code == 0, "Restricted access probe failed")
    results = out["a"]["selector_results"]
    require(results == {"a":True,"b":False}, "A-only selection failed")
    return {"grant":grant,"selector_results":results,"access":out,"destructive_signals_sent":0,
            "qualification":"Registration and access on inert waiters. A future guest run needs a fresh grant and live QEMU identity."}


def limit_readback(states, expected_a):
    observations = {r:verify_waiter(s) for r,s in states.items()}
    for role, record in observations.items():
        required = {"memory.max":str(expected_a if role=="a" else 512*MIB),"memory.high":"max",
                    "memory.swap.max":"0","pids.max":"32","cpu.max":"100000 100000",
                    "cpu.max.burst":"0","cgroup.type":"domain"}
        require(all(record["readback"][k] == v for k,v in required.items()), "Unexpected "+role+" effective limits")
    return observations


def project_storage(samples, available):
    sizes = [len(line)+1 for line in samples.splitlines()
             if json.loads(line).get("event") == "sample"]
    require(sizes, "Missing memory samples for stream sizing")
    # Project 240 s at 4 Hz, 192 event/phase reads, and 50% more bytes per row.
    memory_budget = (max(sizes) * 3 * (960+192) + 1) // 2
    raw = memory_budget + 4*MIB + 16*MIB
    needed = raw + (raw+MIB) + 64*MIB + MIB
    return {"largest_sample_bytes":max(sizes),"sample_count":len(sizes),"memory_stream_budget":memory_budget,
            "journal_budget":4*MIB,"other_trace_budget":16*MIB,"raw_budget":raw,"archive_budget":raw+MIB,
            "closeout":64*MIB,"metadata":MIB,"minimum_available_bytes":needed,"available_bytes":available,
            "sized":raw+MIB <= 128*MIB and needed <= available,
            "qualification":"Projection from idle waiters. Stop recording load before the frozen per-stream caps."}


def observer_readback(memory, journal, trial, boot):
    samples = [json.loads(line) for line in memory.splitlines()]
    log = [json.loads(line) for line in journal.splitlines()]
    for trace in (samples,log):
        require(trace[0]["event"]=="begin" and trace[-1]["event"]=="end" and
                all(UUID(v["boot"])==UUID(boot) and UUID(v["trial"]).hex==trial for v in (trace[0],trace[-1])),
                "Observer trace is incomplete or from a different run")
    require(log[0]["cursor"] and log[0]["kernel_cursor"] and log[-1]["end_cursor"] and
            log[-1]["count"]==len(log)-2,"Journal interval or cursor evidence is missing")
    first = samples[1]
    require(first["reason"]=="pre_exec" and first["notification"]["raw"] is not None,
            "No pre-exec A-local event FD read")
    boundaries = {r["label"]:r for r in samples if r.get("reason")=="boundary"}
    require(all(label in boundaries for label in ("reference-waiters","candidate-waiters","before-waiter-close")),
            "Missing phase counter read")
    stop = boundaries["before-waiter-close"]["end_ns"]
    periodic = [r for r in samples if r.get("reason")=="periodic" and r["start_ns"]<stop]
    require(len(periodic)>=2,"No periodic observer evidence")
    gap = max([periodic[0]["end_ns"]-first["start_ns"],stop-periodic[-1]["start_ns"],
               *[right["end_ns"]-left["start_ns"] for left,right in zip(periodic,periodic[1:])]])
    require(gap<=500_000_000,"Periodic counter coverage exceeded 500 ms")
    for label, target in (("reference-waiters",512*MIB),("candidate-waiters",208*MIB)):
        both = boundaries[label]["groups"]
        require(int(both["a"]["raw"]["memory.max"])==target and int(both["b"]["raw"]["memory.max"])==512*MIB,
                "Independent sampler cap mismatch")
    return {"periodic_samples_before_close":len(periodic),"maximum_bracket_gap_ns":gap,
            "journal_entries":log[-1]["count"],"local_event_samples":sum(r.get("reason")=="local_event" for r in samples),
            "positive_limit_notification":"not exercised"}


def close_waiter(s):
    from healthy_actors import run_command, unit_absent, wait_exit
    p, work = s["profile"],s["work"]
    report = {"role":s["role"],"cleanup":"not requested"}
    if s.get("unit_requested"):
        try:
            if "fd" in s:
                verify_waiter(s)
                require(exchange(work,b"close",s["pid"],p["uid"]) == b"closing","Waiter close rejected")
                report.update(pid=s["pid"],start_ticks=s["ticks"],exit_ns=wait_exit(s["fd"],3),cleanup="private close")
        finally:
            if "exit_ns" in report:
                deadline = time.monotonic()+2
                while not unit_absent(p["unit"]) and time.monotonic()<deadline:
                    time.sleep(.05)
            if not unit_absent(p["unit"]):
                # The unit was absent before requesting the unique trial service. Check
                # its actual ExecStart and ownership before a partial-start fallback.
                cg = run_command(["systemctl","show",p["unit"],"-p","ControlGroup","--value"])
                cmd = run_command(["systemctl","show",p["unit"],"-p","ExecStart","--value"])
                if not unit_absent(p["unit"]):
                    require(cg in ("",p["expected_cgroup"]) and "/usr/bin/python3" in cmd and "preflight.sock" in cmd,
                            "Cannot identify partial-start waiter for cleanup")
                    run_command(["systemctl","stop",p["unit"]])
                    report["unit_settled"] = True
            if "fd" in s:
                os.close(s.pop("fd"))
        deadline = time.monotonic()+3
        while (s["leaf"].exists() or not unit_absent(p["unit"])) and time.monotonic()<deadline:
            time.sleep(.05)
        require(not s["leaf"].exists() and unit_absent(p["unit"]), "Inert workload unit still present")
    if "work_inode" in s:
        require(work.exists() and work.lstat().st_ino == s["work_inode"], "Work path changed before cleanup")
        leftover = work/"preflight.sock"
        if leftover.is_socket() and leftover.lstat().st_uid == p["uid"]:
            leftover.unlink()
        work.rmdir()
    return {**report,"leaf_absent":not s["leaf"].exists(),"work_absent":not work.exists()}


def run(root):
    from cpu_admin import secure
    from memory_measure import MemoryCollector
    root = Path(root)
    secure(root,True)
    secure(root/"plan.json")
    evidence = root/"evidence"
    secure(evidence,True)
    require(os.geteuid()==0 and stat.S_IMODE(root.stat().st_mode)==0o700 and
            stat.S_IMODE(evidence.stat().st_mode)==0o700 and not list(evidence.iterdir()),
            "Fresh root-private preflight evidence required")
    plan = json.loads((root/"plan.json").read_bytes())
    trial = plan["trial"]
    require(root.name == trial == UUID(trial).hex and UUID(trial).version==4 and
            plan["reef_boot"] == BOOT.read_text().strip() and set(plan["profiles"])=={"a","b"},
            "Trial or Reef boot mismatch")
    parent = RUNTIME/trial
    secure(RUNTIME, True)
    report = {"trial":trial,"reef_boot":plan["reef_boot"],"started":stamp(),"status":"blocked","errors":[],
              "scope":"Two inert waiters, no guest launch and no resource pressure."}
    states = {}
    sampler = None
    own_parent = False
    try:
        parent.mkdir(mode=0o755)
        own_parent = True
        parent.chmod(0o755)
        originals = report["waiters"] = {}
        for role in ("a","b"):
            p = plan["profiles"][role]
            s = states[role] = {"profile":p,"role":role,"leaf":CG/"system.slice"/f"reef-g2c-{trial}-{role}.service",
                                "work":parent/role}
            originals[role] = start_waiter(s,trial)
        admission(evidence, originals, plan["host_capacity"])
        report["authority"] = check_authority(states,trial,plan["reef_boot"])
        report["reference_limits"] = limit_readback(states,512*MIB)
        sampler = MemoryCollector(evidence,trial,{k:v["leaf"] for k,v in states.items()},
                                  {k:v["pid"] for k,v in states.items()}, memory_budget=4*MIB,journal_budget=2*MIB)
        sampler.start()
        report["observer_armed"] = stamp()
        time.sleep(2)
        sampler.boundary("reference-waiters")
        a = states["a"]
        verify_waiter(a)
        with (a["leaf"]/"memory.max").open("w",encoding="ascii") as out:
            out.write(str(208*MIB)+"\n")
        report["candidate_limits"] = limit_readback(states,208*MIB)
        sampler.boundary("candidate-waiters")
        time.sleep(2)
        sampler.boundary("before-waiter-close")
        report["status"] = "pass"
    except Exception as exc:
        report["errors"].append(repr(exc))
    finally:
        for role,s in states.items():
            try:
                report.setdefault("closeout",{})[role] = close_waiter(s)
            except Exception as exc:
                report["errors"].append(role+" closeout: "+repr(exc))
        if own_parent:
            try:
                parent.rmdir()
            except OSError as exc:
                report["errors"].append("trial work root: "+repr(exc))
        if "observer_armed" in report:
            try:
                sampler.stop()
                fs = os.statvfs(evidence)
                raw = (evidence/"memory.jsonl").read_bytes()
                report["observer_readback"] = observer_readback(raw,(evidence/"kernel-events.jsonl").read_bytes(),
                                                                trial,plan["reef_boot"])
                budget = report["storage_projection"] = project_storage(raw,fs.f_bavail*fs.f_frsize)
                require(budget["sized"],"Projected storage exceeds the replay or filesystem envelope")
            except Exception as exc:
                report["errors"].append("observer closeout: "+repr(exc))
        if report["errors"]:
            report["status"] = "blocked"
        report["verdict"] = report["status"]
        report["ended"] = stamp()
        save(evidence/"preflight.json",report)
    return report


if __name__ == "__main__":
    os.umask(0o077)
    require(len(sys.argv)==2,"Expected one private run root")
    result = run(Path(sys.argv[1]))
    print(json.dumps({"trial":result["trial"],"status":result["status"],"errors":result["errors"]}))
    raise SystemExit(0 if result["status"]=="pass" else 2)
