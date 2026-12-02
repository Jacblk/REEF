"""Run one finite, Reef-local disconnected SSH rehearsal in a transient service."""
import ctypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import signal
import socket
import stat
import struct
import sys
import threading
import time
import traceback
import zipfile
from zoneinfo import ZoneInfo


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rehearsal_witness import Witness
from rehearsal_notice import send_notice


NY = ZoneInfo("America/New_York")
DWELL_NS = 5_000_000_000
WATCH_S = 45
MAX_LOG = 8 * 1024 * 1024


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def stamp():
    mono, wall = time.monotonic_ns(), time.time_ns()
    local = datetime.fromtimestamp(wall // 1_000_000_000, NY).replace(microsecond=wall % 1_000_000_000 // 1000)
    return {"monotonic_ns": mono, "wall_ns": wall, "new_york": local.isoformat()}


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def durable_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, data):
    tmp = path.with_name("." + path.name + ".writing")
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(), 0o400)
        os.fsync(f.fileno())
    os.link(tmp, path)
    tmp.unlink()
    durable_dir(path.parent)


class Events:
    def __init__(self, directory):
        self.dir = directory
        self.lock = threading.Lock()
        self.size = 0
        self.stream = (directory / "events.jsonl").open("xb")

    def emit(self, name, record):
        with self.lock:
            row = encoded({"event": name, "recorded": stamp(), "record": record})
            check(self.size + len(row) <= MAX_LOG, "Total event budget exceeded")
            self.stream.write(row)
            self.stream.flush()
            self.size += len(row)

    def rotate(self):
        with self.lock:
            os.fsync(self.stream.fileno())
            self.stream.close()
            self.stream = (self.dir / "tail.jsonl").open("xb")

    def close(self):
        with self.lock:
            self.stream.flush()
            os.fsync(self.stream.fileno())
            self.stream.close()


def descriptors():
    # listdir closes its directory stream before any readlink. A lazy directory
    # iterator can report its own /proc/<pid>/fd descriptor as an inherited FD.
    fds = {}
    for name in os.listdir("/proc/self/fd"):
        try:
            fds[name] = os.readlink("/proc/self/fd/" + name)
        except FileNotFoundError:
            pass
    return fds


def clean_descriptors(keep):
    before = descriptors()
    closed, errors = {}, {}
    for name, target in before.items():
        if int(name) not in keep:
            try:
                os.close(int(name))
                closed[name] = target
            except OSError as exc:
                errors[name] = repr(exc)
    return {"before":before, "closed":closed, "errors":errors, "after":descriptors(), **stamp()}


def principal():
    fds = descriptors()
    fields = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        k, _, v = line.partition(":")
        if k in {"Uid","Gid","Groups","CapInh","CapPrm","CapEff","CapBnd","CapAmb","NoNewPrivs"}:
            fields[k] = v.strip()
    proc_fields = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()
    return {"pid": os.getpid(), "ppid": os.getppid(), "start_ticks": int(proc_fields[19]),
            "tty_nr": int(proc_fields[4]), "session_id": os.getsid(0), "process_group": os.getpgrp(),
            "cgroup": Path("/proc/self/cgroup").read_text().splitlines(),
            "status": fields, "fds": fds, "ssh_environment_present": sorted(k for k in os.environ if k.startswith("SSH_")),
            "invocation_id": os.environ.get("INVOCATION_ID"), **stamp()}


def pair():
    sockets = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    for s in sockets:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        s.settimeout(WATCH_S + 12)
    return sockets


def send(s, obj):
    raw = encoded(obj)
    before = stamp()
    check(len(raw) <= 32768 and s.send(raw) == len(raw), "Incomplete local datagram send")
    return {"before": before, "after": stamp(), "ascii": raw.decode("ascii")}


def recv(s, pid, uid, *, actor_errors=False):
    raw, anc, flags, _ = s.recvmsg(32769, socket.CMSG_SPACE(struct.calcsize("3i")))
    when = stamp()
    check(raw and len(raw) <= 32768 and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC), "Incomplete local datagram")
    ids = [struct.unpack("3i", data) for level, kind, data in anc
           if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS]
    check(len(ids) == 1 and ids[0][0] == pid, f"Unexpected peer credentials {ids}; expected PID {pid}")
    obj = json.loads(raw)
    expected = (pid, uid, pwd.getpwuid(uid).pw_gid)
    check(ids[0] == expected or (actor_errors and obj.get("type") == "error"),
          f"Unexpected peer credentials {ids[0]}; expected {expected}; payload {raw!r}")
    return obj, {"received": when, "ascii": raw.decode("ascii"), "scm_pid_uid_gid": ids[0]}


def child_credentials(keep):
    allowed = {0,1,2,*keep}
    cleanup = clean_descriptors(allowed)
    check(not cleanup["errors"] and set(map(int,cleanup["after"])) == allowed,
          f"Actor descriptor cleanup failed: {cleanup}")
    os.chdir("/")
    nobody = pwd.getpwnam("nobody")
    initial = principal()["status"]
    check(int(initial["CapEff"], 16) & 0x1c0 == 0x1c0,
          f"Changing and clearing actor credentials requires effective SETGID/SETUID/SETPCAP: {initial}")
    os.setgroups([])
    libc = ctypes.CDLL(None, use_errno=True)
    for cap in range(int(Path("/proc/sys/kernel/cap_last_cap").read_text()) + 1):
        if libc.prctl(24, cap, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "capability bounding-set drop")
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "no_new_privs")
    os.setresgid(nobody.pw_gid, nobody.pw_gid, nobody.pw_gid)
    os.setresuid(nobody.pw_uid, nobody.pw_uid, nobody.pw_uid)
    # UID transitions need not clear the inherited capability set. Linux v3
    # capset accepts two records, each with effective/permitted/inheritable.
    header = (ctypes.c_uint32 * 2)(0x20080522, 0)
    caps = (ctypes.c_uint32 * 6)()
    if libc.capset(ctypes.byref(header), ctypes.byref(caps)) != 0:
        raise OSError(ctypes.get_errno(), "clear all actor capability sets")
    ident = principal()
    ident["descriptor_cleanup"] = cleanup
    check(all(int(ident["status"][k],16) == 0 for k in ("CapInh","CapPrm","CapEff","CapBnd","CapAmb"))
          and ident["status"]["NoNewPrivs"] == "1" and not os.getgroups() and nobody.pw_uid != 0,
          f"Ordinary actor credentials differ: {ident['status']}")
    check(set(map(int, ident["fds"])) == allowed, f"Unexpected actor descriptors: {ident['fds']}")
    return ident


def actor(role, control, work, parent_pid, run_id, probe_only):
    ident = child_credentials({control.fileno(),work.fileno()})
    send(control, {"type":"ready", "role":role, "identity":ident})
    params, release_receipt = recv(control, parent_pid, 0)
    if probe_only:
        check(params == {"kind":"preflight_close", "run_id":run_id}, "Unrecognized preflight command")
        send(control, {"type":"preflight_closed", "role":role, "pid":os.getpid(),
                       "application_requests":0, "release":release_receipt})
        return
    check(params["kind"] == ("arm" if role == "echo" else "release") and params["run_id"] == run_id,
          "Unexpected fixture instruction")
    uid = os.getuid()
    if role == "controller":
        check(params["witness"]["continuous_ns"] >= DWELL_NS and params["witness"]["closed"] is True,
              "Offline gate was not met")
        nonce = secrets.token_hex(32)
        request = {"kind":"echo", "run_id":run_id, "nonce":nonce}
        request_record = send(work, request)
        reply, reply_record = recv(work, params["peer_pid"], uid)
        check(reply == {"kind":"response", "run_id":run_id, "nonce":nonce}, "Echo reply mismatch")
    else:
        request, request_record = recv(work, params["peer_pid"], uid)
        check(set(request) == {"kind","run_id","nonce"} and request["kind"] == "echo"
              and request["run_id"] == run_id and re.fullmatch("[0-9a-f]{64}",request["nonce"]), "Malformed echo")
        nonce = request["nonce"]
        reply_record = send(work, {"kind":"response", "run_id":run_id, "nonce":nonce})
    send(control, {"type":"complete", "role":role, "pid":os.getpid(), "request":request_record,
                   "reply":reply_record, "nonce":nonce, "release":release_receipt, "ended":stamp()})


def spawn(role, work, run_id, probe_only=False):
    parent, child = pair()
    ppid = os.getpid()
    pid = os.fork()  # All actors are created before starting the witness thread.
    if pid:
        child.close()
        return pid, parent
    try:
        actor(role, child, work, ppid, run_id, probe_only)
        os._exit(0)
    except BaseException as exc:
        try:
            error = {"type":"error", "role":role, "pid":os.getpid(), "reason":repr(exc),
                     "traceback":traceback.format_exc(limit=8), "resuid":os.getresuid(), "resgid":os.getresgid()}
            try:
                error["identity_at_error"] = principal()
            except Exception as err:
                error["identity_read_error"] = repr(err)
            send(child, error)
        finally:
            os._exit(1)


def actor_message(role, handle, emit):
    pid, control = handle
    row, receipt = recv(control, pid, pwd.getpwnam("nobody").pw_uid, actor_errors=True)
    if row.get("type") == "error":
        emit("actor_error", {"role":role, "row":row, "receipt":receipt})
        raise ValueError(f"{role} PID {pid} reported {row.get('reason')} with credentials {receipt['scm_pid_uid_gid']}")
    check(row.get("role") == role, f"Unexpected role for actor {pid}: {row.get('role')}")
    return row, receipt


def actor_ready(role, handle, parent, emit):
    row, receipt = actor_message(role, handle, emit)
    nobody = pwd.getpwnam("nobody")
    check(row.get("type") == "ready", f"Unexpected actor readiness message {row}")
    ident = row["identity"]
    status = ident["status"]
    check(ident["pid"] == handle[0] and ident["ppid"] == parent["pid"]
          and ident["cgroup"] == parent["cgroup"] and not ident["ssh_environment_present"]
          and ident["tty_nr"] == 0 and status["Uid"].split() == [str(nobody.pw_uid)]*4
          and status["Gid"].split() == [str(nobody.pw_gid)]*4 and not status["Groups"]
          and status["NoNewPrivs"] == "1"
          and all(int(status[k],16) == 0 for k in ("CapInh","CapPrm","CapEff","CapBnd","CapAmb")),
          f"Actor readiness identity mismatch: {row}")
    emit("local_actor", {"role":role, "identity":ident, "receiver":receipt["scm_pid_uid_gid"]})
    return ident, receipt


class Watch:
    def __init__(self, binding, events):
        self.binding = binding
        self.events = events
        self.sample = {}
        self.error = None
        self.ready = threading.Event()
        self.end = threading.Event()
        self.thread = threading.Thread(target=self._observe, name="reef-ssh-observer", daemon=True)
        self.thread.start()

    def _observe(self):
        witness = None
        try:
            witness = Witness(self.binding, self.events.emit)
            while True:
                self.sample = witness.sample()
                self.ready.set()
                if self.end.wait(0.08):
                    break
            self.sample = witness.finish()
        except BaseException as exc:
            self.error = repr(exc)
            self.events.emit("witness_failure", {"reason":self.error, "traceback":traceback.format_exc()})
        finally:
            self.ready.set()
            if witness is not None:
                witness.close()

    def current(self):
        check(self.error is None, f"Witness stopped: {self.error}")
        return self.sample.copy()

    def finish(self):
        self.end.set()
        self.thread.join(6)
        check(not self.thread.is_alive(), "Witness closeout timed out")
        return self.current()


def pack(directory, paths):
    manifest = {}
    archive = directory / "evidence.zip"
    tmp = directory / ".evidence.zip.writing"
    for path in paths:
        data = path.read_bytes()
        manifest[path.name] = {"bytes":len(data),"sha256":digest(data)}
    manifest_path = directory / "payload-manifest.json"
    publish(manifest_path, encoded({"algorithm":"SHA-256","files":manifest}))
    # ZIP metadata uses New York. Record wall and monotonic timing separately.
    now = datetime.now(NY).timetuple()[:6]
    with zipfile.ZipFile(tmp, "x", compression=zipfile.ZIP_STORED) as z:
        for path in [*paths, manifest_path]:
            data = path.read_bytes()
            if path != manifest_path:
                check(manifest[path.name] == {"bytes":len(data),"sha256":digest(data)}, "Payload changed")
            z.writestr(zipfile.ZipInfo(path.name,now), data)
    with tmp.open("rb") as f:
        os.fchmod(f.fileno(), 0o400)
        os.fsync(f.fileno())
    os.link(tmp, archive)
    tmp.unlink()
    durable_dir(directory)
    data = archive.read_bytes()
    return {"archive_sha256":digest(data), "archive_bytes":len(data),
            "archive_durable":stamp(), "payload_count":len(manifest)}


def reap(pid):
    end = time.monotonic() + 1
    while True:
        who, status = os.waitpid(pid, os.WNOHANG)
        if who:
            return {"status":os.waitstatus_to_exitcode(status), "forced":False}
        if time.monotonic() >= end:
            os.kill(pid,signal.SIGKILL)  # Direct unreaped test actor only.
            return {"status":os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),"forced":True}
        time.sleep(.01)


def actor_check(root):
    cleanup = clean_descriptors({0,1,2})
    os.umask(0o077)
    plan = json.loads((root / "plan.json").read_bytes())
    run_id = plan["run_id"]
    unit = plan["preflight_unit"]
    directory = root / "pre-admission"
    for path in (root, directory):
        st = path.lstat()
        check(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700,
              f"Invalid private preflight directory {path}")
    check(not (directory / "actor-check.json").exists(), "Previously used preflight directory")
    report = {"run_id":run_id,"unit":unit,"service_identity":principal(),"descriptor_cleanup":cleanup,
              "application_requests":0,"actors":{},"ready_receipts":{},"close_receipts":{},
              "reaped":{},"errors":[],"diagnostics":[],"started":stamp()}
    ident = report["service_identity"]
    def emit(event, row):
        if event == "actor_error":
            report["diagnostics"].append(row)
    actors, ends = {}, []
    try:
        check(run_id == root.name and re.fullmatch("[a-f0-9]{32}",run_id)
              and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == plan["reef_boot"]
              and os.getuid() == 0 and ident["ppid"] == 1 and ident["tty_nr"] == 0
              and not ident["ssh_environment_present"] and ident["invocation_id"]
              and any(c.endswith("/"+unit) for c in ident["cgroup"]), "Preflight service identity mismatch")
        check(not cleanup["errors"] and ident["fds"] == {str(i):"/dev/null" for i in range(3)},
              f"Unexpected preflight descriptors: {ident['fds']}")
        ends = pair()
        for i, role in enumerate(("echo","controller")):
            actors[role] = spawn(role,ends[i],run_id,probe_only=True)
        for s in ends:
            s.close()
        for role, handle in actors.items():
            try:
                handle[1].settimeout(3)
                report["actors"][role], report["ready_receipts"][role] = actor_ready(role,handle,ident,emit)
                cmd = {"kind":"preflight_close","run_id":run_id}
                tx = send(handle[1],cmd)
                row, receipt = actor_message(role,handle,emit)
                check(row["type"] == "preflight_closed" and row["pid"] == handle[0]
                      and row["application_requests"] == 0 and row["release"]["ascii"] == tx["ascii"],
                      f"Preflight close failed: {row}")
                report["close_receipts"][role] = {"sent":tx,"received":receipt}
            except Exception as exc:
                report["errors"].append({"role":role,"reason":repr(exc),"traceback":traceback.format_exc()})
    except Exception as exc:
        report["errors"].append({"reason":repr(exc),"traceback":traceback.format_exc()})
    finally:
        for s in ends:
            s.close()
        for role,(pid,control) in actors.items():
            control.close()
            report["reaped"][role] = reap(pid)
    report["passed"] = (not report["errors"] and set(report["close_receipts"]) == {"echo","controller"}
                        and all(x == {"status":0,"forced":False} for x in report["reaped"].values()))
    report["completed"] = stamp()
    publish(directory/"actor-check.json",encoded(report))
    deadline = time.monotonic() + 3
    while not (directory/"observed.json").exists() and time.monotonic() < deadline:
        time.sleep(.025)
    return 0 if report["passed"] else 2


def run(root):
    descriptor_cleanup = clean_descriptors({0,1,2})
    os.umask(0o077)
    plan_file = root / "plan.json"
    plan_data = plan_file.read_bytes()
    plan = json.loads(plan_data)
    run_id, boot = plan["run_id"], plan["reef_boot"]
    directory = root / "evidence"
    check(re.fullmatch("[a-f0-9]{32}",run_id) and root.name == run_id and
          Path("/proc/sys/kernel/random/boot_id").read_text().strip() == boot, "Run/boot mismatch")
    for path in [root, directory]:
        st = path.lstat()
        check(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700,
              "Unexpected evidence owner or protection")
    check(not list(directory.iterdir()), "Run evidence directory already used")
    events = Events(directory)
    errors = []
    actors = {}
    handles = []
    watch = None
    gate = None
    final_sample = None
    facts = {}
    role_records = {}
    config = {"run_id":run_id, "boot_id":boot, "unit":plan["unit"], "binding":plan["binding"],
              "source_sha256":plan["source_sha256"],"plan_sha256":digest(plan_data),"min_offline_ns":DWELL_NS,
              "watch_timeout_s":WATCH_S,"manager_runtime_bound_s":plan["runtime_bound_s"],
              "clock":"CLOCK_MONOTONIC and CLOCK_REALTIME on outer Reef"}
    publish(directory / "configuration.json",encoded(config))
    try:
        events.emit("service_descriptor_cleanup",descriptor_cleanup)
        ident = principal()
        events.emit("service",ident)
        check(not descriptor_cleanup["errors"] and
              set(descriptor_cleanup["after"]) == {"0","1","2"},
              f"Service entry descriptor cleanup failed: {descriptor_cleanup}")
        check(os.getuid() == 0 and ident["ppid"] == 1 and ident["tty_nr"] == 0
              and not ident["ssh_environment_present"] and ident["invocation_id"]
              and any(c.endswith("/"+plan["unit"]) for c in ident["cgroup"])
              and all(ident["fds"].get(str(i)) == "/dev/null" for i in (0,1,2)), "Detached service identity failed")
        log_fd = events.stream.fileno()
        check(set(map(int,ident["fds"])) == {0,1,2,log_fd} and
              os.path.samestat(os.fstat(log_fd),(directory/"events.jsonl").stat()),
              f"Unexpected service descriptor set or evidence inode: {ident['fds']}")
        events.emit("passive_route_test", send_notice(run_id,plan["notice"],"probe","0"*64,plan["client_ip"]))
        work = pair()
        handles.extend(work)
        for i, role in enumerate(("echo","controller")):
            actors[role] = spawn(role,work[i],run_id)
        for s in handles:
            s.close()
        for role,(pid, control) in actors.items():
            control.settimeout(3)
            facts[role], _ = actor_ready(role,(pid,control),ident,events.emit)
        send(actors["echo"][1], {"kind":"arm","run_id":run_id,"peer_pid":actors["controller"][0]})
        watch = Watch(plan["binding"],events)
        check(watch.ready.wait(8), "Witness startup timed out")
        initial = watch.current()
        check(bool(initial) and not initial["closed"], "Setup connection missing before arming")
        ready_at = stamp()
        ready = {"run_id":run_id,"boot_id":boot,"unit":plan["unit"],"service_pid":os.getpid(),
                 "ready_monotonic_ns":ready_at["monotonic_ns"], **ready_at,"watch_timeout_s":WATCH_S,
                 "runtime_bound_s":plan["runtime_bound_s"],"actor_pids":{k:t[0] for k,t in actors.items()}}
        publish(directory / "ready.json",encoded(ready))
        deadline = ready_at["monotonic_ns"] + WATCH_S*1_000_000_000
        while time.monotonic_ns() < deadline:
            view = watch.current()
            if view["closed"] and view["continuous_ns"] >= DWELL_NS:
                gate = {key:view[key] for key in ("closed","closed_ns","continuous_ns","sample_ns","journal_cursor")}
                break
            time.sleep(.02)
        check(gate is not None,"SSH closure and five-second dwell not proven before deadline")
        events.emit("one_shot_local_release", {"witness":gate,"controller_pid":actors["controller"][0]})
        send(actors["controller"][1],{"kind":"release","run_id":run_id,"peer_pid":actors["echo"][0],"witness":gate})
        for role,(pid,control) in actors.items():
            record, receipt = actor_message(role,(pid,control),events.emit)
            check(record["type"] == "complete" and record["pid"] == pid and record["role"] == role,
                  "Local actor did not finish the test")
            role_records[role] = record
            events.emit("local_exchange",{"record":record, "verified_sender":receipt["scm_pid_uid_gid"]})
        controller, echo = role_records["controller"], role_records["echo"]
        check(controller["request"]["ascii"] == echo["request"]["ascii"] and
              controller["reply"]["ascii"] == echo["reply"]["ascii"] and controller["nonce"] == echo["nonce"]
              and controller["request"]["before"]["monotonic_ns"] >= gate["closed_ns"] + DWELL_NS,
              "Request/response or timing disagreement")
        watch.current()
    except BaseException as exc:
        errors.append({"phase":"exercise","reason":repr(exc),"traceback":traceback.format_exc()})
        events.emit("first_failure",errors[-1])
    finally:
        for s in handles:
            s.close()
        for role,(pid,control) in actors.items():
            control.close()
            status = reap(pid)
            events.emit("actor_exit",{"role":role,"pid":pid,**status})
            if status["status"] != 0 or status["forced"]:
                errors.append({"phase":"actor_exit","role":role,**status})

    results = {"run_id":run_id,"boot_id":boot,"gate":gate,"actor_identities":facts,"exchange":role_records,
               "exercise_status":"failed" if errors else "completed","errors":list(errors),
               "archive_cut":stamp(),"coverage":"Final witness status is recorded in coverage.json after seal."}
    publish(directory / "exercise.json", encoded(results))
    events.emit("archive_cut",{"run_id":run_id})
    events.rotate()
    names = ["configuration.json","events.jsonl","exercise.json"]
    if (directory / "ready.json").exists():
        names.append("ready.json")
    archive = pack(directory,[directory / n for n in names])
    publish(directory / "evidence.sha256",(archive["archive_sha256"]+"  evidence.zip\n").encode("ascii"))
    seal = {"run_id":run_id,"boot_id":boot,**archive,"before_seal_publish":stamp()}
    seal_data = encoded(seal)
    publish(directory / "seal.json",seal_data)
    sealed_at = stamp()
    events.emit("local_seal_durable", {"seal_sha256":digest(seal_data),"completed":sealed_at})
    if watch is not None:
        try:
            final_sample = watch.finish()
            check(final_sample["closed"] and final_sample["sample_ns"] >= sealed_at["monotonic_ns"]
                  and final_sample["continuous_ns"] >= DWELL_NS,"Coverage did not reach the durable local seal")
        except BaseException as exc:
            errors.append({"phase":"seal_coverage","reason":repr(exc),"traceback":traceback.format_exc()})
    else:
        errors.append({"phase":"seal_coverage","reason":"No witness was established"})
    events.close()
    coverage = {"run_id":run_id,"boot_id":boot,"archive_sha256":archive["archive_sha256"],
                "seal_sha256":digest(seal_data),"tail_sha256":digest((directory/"tail.jsonl").read_bytes()),
                "local_seal_complete":sealed_at,"coverage_ended":stamp(),"last_witness":final_sample,
                "outcome":"pass" if not errors else "failed","errors":errors}
    publish(directory / "coverage.json",encoded(coverage))
    # The first outbound instruction to the retriever occurs after fsync of all local evidence.
    send_notice(run_id,plan["notice"],"sealed",archive["archive_sha256"],plan["client_ip"])
    return 0 if not errors else 2


if __name__ == "__main__":
    check(len(sys.argv) == 2 or (len(sys.argv) == 3 and sys.argv[2] == "--check-actors"),
          "Unexpected service arguments")
    root = Path(sys.argv[1]).resolve(strict=True)
    sys.exit(actor_check(root) if len(sys.argv) == 3 else run(root))
