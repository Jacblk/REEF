"""Run a bounded B-owned one-shot opportunity on the same boot of outer Reef."""

import argparse
import base64
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
import traceback

HERE = Path(__file__).resolve().parent
TOPICS = HERE.parents[1] / "REEF_Design_Documents" / "Topic_Conclusions"
DUAL = TOPICS / "D10_G2c_Dual_Habitat"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


# H29 verifies the exact QEMU, credentials, cgroup, KVM FDs/QMP, serial peer,
# pidfd, guest challenge and normal exit. Its invitation-specific activity is unused.
cycle = module("original_cycle_runner", HERE.parent / "g4_habitat_cycle" / "run_stage.py")
windows = module("private_windows", HERE / "service.py")
sys.path.insert(0, str(DUAL))
sys.path.insert(0, str(HERE))
from guest_image import build
from rehearsal_witness import bind_setup, proc, ssh_processes, tcp_table
from rehearsal_service import publish, encoded, principal
from g4_watch import BOOT, QEMU, QEMU_SHA256, require, stamp
import g4_trial

PYTHON = "/usr/bin/python3"
SECOND = 1_000_000_000


def save(path, obj):
    publish(path, encoded(obj))


def read(path):
    return json.loads(path.read_bytes())


def check_scope(run):
    require(re.fullmatch("[0-9a-f]{32}", run) and os.getresuid() == (0, 0, 0)
            and socket.gethostname() == "reef-core-01", "Run, principal or Reef hostname differs")


class Scope:
    def __init__(self, run):
        self.run = run
        self.root = Path("/var/lib") / ("reef-g4w-" + run)
        self.out = self.root / "evidence"
        self.runtime = Path("/run") / ("g4w-" + run)
        self.ledger = self.root / "ledger"
        self.private = self.root / "private-b"
        self.planfile = self.out / "binding.json"

    def unit(self, role):
        return "reef-g4w-" + self.run + "-" + role + ".service"

    def log(self, event, **fields):
        row = encoded({"event": event, **stamp(), "emitter_pid": os.getpid(), **fields})
        require(len(row) <= 128 << 10, "Oversized local event")
        fd = os.open(self.out / ("local-" + str(os.getpid()) + ".jsonl"),
                     os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            require(os.write(fd, row) == len(row), "Short local event write")
            os.fsync(fd)
        finally:
            os.close(fd)

    def store(self):
        return windows.WindowStore(self.ledger, self.run, BOOT.read_text().strip(), self.log)

    def read_plan(self):
        data = read(self.planfile)
        require(data["run_id"] == self.run and data["reef_boot"] == BOOT.read_text().strip(),
                "Run or Reef boot changed")
        return data

    def error(self, role):
        detail = {"role": role, **stamp(), "traceback": traceback.format_exc()}
        save(self.out / (role + "-failure-" + str(os.getpid()) + ".json"), detail)
        self.log("local_failure", detail=detail)


def preflight(scope, connection):
    ssh = bind_setup(connection)
    accounts = cycle.checked_accounts()
    pref = g4_trial.preference()
    mem = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    free = {p: shutil.disk_usage(p).free for p in ("/var/lib", "/run")}
    require(mem >= 1536 << 20 and min(free.values()) >= 100 << 20, "Insufficient Reef headroom")
    require(pref["metadata"] == {"epoch": 4, "writing": 1, "revision": 4},
            "Original B rest preference changed")
    require(not scope.root.exists() and not scope.runtime.exists() and
            cycle.sha(cycle.STOCK / "vmlinuz") == cycle.KERNEL and cycle.sha(QEMU) == QEMU_SHA256,
            "Trial directories occupied or executable/kernel mismatch")
    for path in (Path(__file__).resolve(), HERE, HERE / "service.py", HERE / "guest_init.sh"):
        st = path.stat()
        require(st.st_uid == 0 and not st.st_mode & 0o022, "Sources require trusted ownership")
    return {"run_id": scope.run, "reef_boot": BOOT.read_text().strip(), "binding": ssh,
            "available_memory_bytes": mem, "available_space_bytes": free, "setting": pref,
            "accounts": {k: [v.pw_name, v.pw_uid, v.pw_gid] for k, v in accounts.items()},
            "driver": proc(os.getpid()), "stamp": stamp()}


def system_service(scope, role):
    unit = scope.unit(role)
    require(cycle.properties(unit)["LoadState"] == "not-found", "Service name occupied")
    cycle.invoke(["systemd-run", "--quiet", "--collect", "--no-ask-password", "--service-type=exec",
                  "--unit=" + unit, "--property=UMask=0077", "--property=NoNewPrivileges=yes",
                  "--property=Restart=no", "--property=RuntimeMaxSec=240s",
                  "--property=StandardInput=null", "--property=StandardOutput=null",
                  "--property=StandardError=journal", "--", PYTHON, "-I", "-B",
                  str(Path(__file__).resolve()), role, "--run", scope.run])
    row = cycle.properties(unit)
    require(row["ActiveState"] == "active" and int(row["MainPID"]) > 1 and row["Transient"] == "yes",
            "Detached service failed to start")
    return row


def detached(scope, role):
    info = principal()
    require(info["ppid"] == 1 and info["tty_nr"] == 0 and not info["ssh_environment_present"]
            and info["invocation_id"] and info["cgroup"] == ["0::/system.slice/" + scope.unit(role)]
            and info["fds"]["0"] == info["fds"]["1"] == "/dev/null"
            and info["status"]["NoNewPrivs"] == "1", "Not an independent, noninteractive local service")
    scope.log("detached_service_identity", role=role, identity=info)
    return info


def inspect_failures(scope):
    files = sorted(scope.out.glob("*-failure-*.json"))
    require(not files, "Local failure recorded in " + ", ".join(f.name for f in files))


def wait_for(scope, path, seconds, *, check=None):
    end = time.monotonic() + seconds
    while not path.exists():
        inspect_failures(scope)
        if check:
            check()
        require(time.monotonic() < end, "Timed out awaiting " + path.name)
        time.sleep(.07)
    return read(path)


def inbox(scope):
    binding = scope.read_plan()["inbox"]
    actor = g4_trial.Run(scope.run, {})
    actor.operation, actor.contact = binding["operation"], binding["contact"]
    endpoint, receiver = Path(binding["socket"]), binding["receiver"]
    require(g4_trial.unit_properties(actor.unit)["InvocationID"] == receiver["InvocationID"],
            "Original ordinary receiver identity changed")
    return actor, endpoint, receiver


def request_inbox(scope, role, *command):
    actor, ep, receiver = inbox(scope)
    result = actor.actor(role, ep, receiver, *command)
    scope.log("ordinary_inbox_call", role=role, command=command, observation=result)
    return result["reply"]


class Admission:
    """Consume only a separately committed claim or the explicit one-time bootstrap."""
    def __init__(self, scope, phase, unit):
        self.scope, self.phase, self.unit = scope, phase, unit

    def consume(self, index):
        store = self.scope.store()
        if self.phase == "armed":
            require(index == 0 and not store.snapshot(), "Initial bootstrap was already used")
            save(self.scope.out / "bootstrap-once.json", {"unit": self.unit, **stamp()})
        else:
            rows = store.snapshot()
            require(index == 1 and len(rows) == 1 and rows[0]["unit"] == self.unit and
                    rows[0]["state"] == "claimed" and rows[0]["claim_ns"] <= time.monotonic_ns()
                    < rows[0]["expires_ns"], "No current original launch claim")
            origin = self.scope.read_plan()["binding"]
            active = [r for r in tcp_table() if r["local"][1] == origin["server"][1]
                      and r["state"] not in {"06", "07", "0A"}]
            listener = origin["listener"]
            live = [(r["pid"], r["start_ticks"]) for r in ssh_processes()]
            driver = self.scope.read_plan()["driver"]
            try:
                current = proc(driver["pid"])
            except (FileNotFoundError, ProcessLookupError):
                current = None
            require(not active and live == [(listener["pid"], listener["start_ticks"])]
                    and (current is None or current["start_ticks"] != driver["start_ticks"]),
                    "Trial transport/driver must be absent at launch")
            self.scope.log("no_management_at_due_launch", ssh_tcp=active, ssh_processes=live,
                           original_driver=driver, current_driver_pid=current)



class Registration:
    """Independent fanotify observer verifies these registered PIDs against its own event queue."""
    def __init__(self, scope):
        self.scope = scope

    def drain(self, label, pid):
        self.scope.log("expected_qemu_exec", label=label, qemu_pid=pid)


def habitat(scope, unit, phase):
    plan = scope.read_plan()
    out = scope.out / phase
    out.mkdir(mode=0o700)
    idx = int(phase == "resting")
    guest = cycle.Habitat(scope.run, idx + 1, scope.runtime, scope.runtime / "vmlinuz",
                          Path(plan["image"]), cycle.checked_accounts(), out, Registration(scope), scope.log)
    guest.unit = unit
    store = scope.store()
    transcripts = []
    try:
        require(cycle.sha(guest.image) == plan["image_sha256"], "Guest image changed since preflight")
        guest.start(Admission(scope, phase, unit), idx)
        require(guest.boot != plan["reef_boot"], "Guest reused outer Reef boot ID")
        registered = stamp()
        def private(request):
            return windows.private_request(scope.private, request, guest.b, scope.runtime / "private-worker.py")
        def inbox_count():
            items = request_inbox(scope, "B", "inbox")["items"]
            return len(items)

        for _ in range(20):
            frame = guest.line("G4 ", 12).split()
            if frame[:2] == ["G4", "DONE"]:
                require(len(frame) == 4 and frame[2] in ("armed", "scheduled", "resting") and frame[3] == guest.boot,
                        "Unknown completion or wrong guest boot")
                selected = frame[2]
                break
            require(frame[:2] == ["G4", "REQ"], "Unexpected guest frame")
            fields = frame[2:]
            response = store.dispatch(fields, guest.boot, inbox_count, private)
            guest.send(response)
            transcripts.append([fields, response])
        else:
            raise RuntimeError("Guest exceeded its bounded activity budget")
        guest.release()
        result = {"unit": unit, "pid": guest.pid, "instance_uuid": guest.instance, "guest_boot": guest.boot,
                  "invocation": guest.unit_id, "phase": selected, "registered": registered, "protocol": transcripts, "released": stamp()}
    finally:
        guest.close()
    save(out / "result.json", result)
    return result


def privacy(scope):
    accounts = cycle.checked_accounts()
    resources = [scope.private, scope.private / "plan.sqlite", scope.ledger / "windows.sqlite"]
    observed = []
    for path in resources:
        st = path.lstat()
        observed.append({"path": str(path), "uid": st.st_uid, "gid": st.st_gid,
                         "mode": stat.S_IMODE(st.st_mode), "inode": st.st_ino})
    b = accounts["B"]
    require([(s["uid"], s["mode"]) for s in observed] == [(b.pw_uid, 0o700), (b.pw_uid, 0o600), (0, 0o600)],
            "Private plan or scoped window ledger access mode differs")
    probe = ("import os,sys,json; print(json.dumps([[os.access(p,m) for m in (os.R_OK,os.W_OK)] "
             "for p in sys.argv[1:]]))")
    permissions = {}
    for role in ("A", "B", "core"):
        permissions[role] = cycle.as_role(accounts[role], probe, *resources)
        require(permissions[role] == [[role == "B"] * 2, [role == "B"] * 2, [False, False]],
                "Unexpected access to private B plan or trusted ledger")
    return {"resources": observed, "actual_principal_read_write": permissions}


def arm(scope, connection):
    plan = preflight(scope, connection)
    scope.root.mkdir(mode=0o700)
    scope.out.mkdir(mode=0o700)
    actor = None
    observer_running = False
    try:
        scope.ledger.mkdir(mode=0o700)
        scope.private.mkdir(mode=0o700)
        b = cycle.checked_accounts()["B"]
        os.chown(scope.private, b.pw_uid, b.pw_gid)
        scope.root.chmod(0o711)
        scope.runtime.mkdir(mode=0o700)
        image = build(scope.runtime, cycle.STOCK)
        kernel = scope.runtime / "vmlinuz"
        shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
        worker = scope.runtime / "private-worker.py"
        shutil.copyfile(HERE / "service.py", worker)
        for path in (kernel, worker, image):
            path.chmod(0o444)
        scope.runtime.chmod(0o711)
        windows.WindowStore.create(scope.ledger, scope.run, plan["reef_boot"])
        require(windows.private_request(scope.private, {"op": "read"}, b, worker) is None,
                "Private store is not empty")
        save(scope.out / "privacy-admission.json", privacy(scope))
        actor = g4_trial.Run(scope.run, {})
        actor.install_sources()
        ep, db = actor.paths("window")
        receiver = actor.start(actor.unit, ep, db)
        require(actor.actor("B", ep, receiver, "publish", actor.contact)["reply"] == {"status": "published"}
                and actor.actor("A", ep, receiver, "inbox")["reply"] == {"status": "denied"}
                and actor.actor("B", ep, receiver, "inbox")["reply"] == {"items": []},
                "Trial inbox authorization or initial state differs")
        plan.update(image=str(image), image_sha256=cycle.sha(image), kernel_sha256=cycle.sha(kernel),
                    private_program_sha256=cycle.sha(worker), inbox={"operation": actor.operation,
                    "contact": actor.contact, "receiver": receiver, "socket": str(ep), "database": str(db)})
        save(scope.planfile, plan)
        save(scope.out / "receiver-setup.json", actor.report)
        system_service(scope, "observe")
        observer_running = True
        wait_for(scope, scope.out / "observer-armed.json", 15)
        result = habitat(scope, scope.unit("initial-b"), "armed")
        rows = scope.store().snapshot()
        require(result["phase"] == "armed" and len(rows) == 1 and rows[0]["issued_guest"] == result["guest_boot"]
                and rows[0]["state"] == "pending" and rows[0]["due_ns"] > time.monotonic_ns() + 20*SECOND,
                "Initial guest did not leave one usable authorisation")
        save(scope.out / "scheduler-launch.json", system_service(scope, "schedule"))
        wait_for(scope, scope.out / "scheduler-ready.json", 8)
        inspect_failures(scope)
        scope.log("driver_returning", **{"driver_pid": os.getpid(), "due_ns": rows[0]["due_ns"]})
        print("ARMED " + scope.run, flush=True)
    except BaseException:
        scope.error("arm")
        if not observer_running:
            if actor:
                for unit in list(actor.started_units):
                    actor.stop(unit)
            sys.modules["window_stage"] = sys.modules[__name__]
            from observation import evidence_zip
            save(scope.out / "summary.json", {"run_id": scope.run, "verdict": "incomplete",
                 "reason": "Setup failed before detached observation", "ended": stamp()})
            archive = evidence_zip(scope)
            save(scope.root / "seal.json", {"run_id": scope.run, "archive_sha256": cycle.sha(archive),
                 "bytes": archive.stat().st_size, "verdict": "incomplete", "sealed_at": stamp()})
        raise


def scheduler(scope):
    process = detached(scope, "schedule")
    marker = scope.out / "scheduler-ready.json"
    if not marker.exists():
        save(marker, process)
    else:
        original = read(marker)
        require(original["invocation_id"] != process["invocation_id"] and original["pid"] != process["pid"],
                "Expected an actual new scheduler process")
        save(scope.out / "scheduler-restarted.json", process)
    store = scope.store()
    observed = set()
    while True:
        for row in store.snapshot():
            op = row["operation"]
            if op in observed or time.monotonic_ns() < row["due_ns"]:
                continue
            observed.add(op)
            claim = store.replay(op)
            scope.log("due_notification", original=row, claim=claim, scheduler=process["invocation_id"])
            if not claim:
                save(scope.out / ("suppressed-" + process["invocation_id"] + "-" + op + ".json"),
                     {"operation": op, "state": row["state"], "claim": claim, "scheduler": process, **stamp()})
                continue
            require(store.replay(op) is None, "In-flight claim could be taken again")
            scope.log("duplicate_inflight_notification_suppressed", operation=op)
            result = habitat(scope, claim["unit"], "resting")
            finished = store.finish(op, result["unit"], result["invocation"], result["guest_boot"])
            save(scope.out / "consumption-finished.json", finished)
        time.sleep(.07)


def fetch(scope):
    seal = read(scope.root / "seal.json")
    archive = scope.root / "evidence.zip"
    require(seal["run_id"] == scope.run and seal["archive_sha256"] == cycle.sha(archive)
            and seal["bytes"] == archive.stat().st_size <= 20 << 20, "Sealed archive differs")
    print(json.dumps({**seal, "seal": seal, "archive_b64": base64.b64encode(archive.read_bytes()).decode("ascii")},
                     separators=(",", ":")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preflight", "arm", "schedule", "observe", "fetch"])
    parser.add_argument("--run", required=True)
    parser.add_argument("--ssh-connection")
    args = parser.parse_args()
    os.umask(0o077)
    check_scope(args.run)
    scope = Scope(args.run)
    if args.command == "preflight":
        print(json.dumps(preflight(scope, args.ssh_connection)), flush=True)
    elif args.command == "arm":
        arm(scope, args.ssh_connection)
    elif args.command == "schedule":
        try:
            scheduler(scope)
        except BaseException:
            scope.error("schedule")
            raise
    elif args.command == "observe":
        # Import this running module under its stable name for the observer.
        sys.modules["window_stage"] = sys.modules[__name__]
        from observation import observe
        observe(scope)
    else:
        fetch(scope)


if __name__ == "__main__":
    main()
