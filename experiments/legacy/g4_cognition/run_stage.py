"""Exercise the two T24 waiting paths from normal, explicitly bootstrapped B Habitats."""

import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import stat
import sys
import traceback


HERE = Path(__file__).resolve().parent
CASES = (("missing-disclosure", "disclosure"), ("missing-budget", "budget"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Keep the H29 normal Habitat launcher and its original peer, KVM and pidfd checks.
cycle = load("t24_normal_habitat", HERE.parent / "g4_habitat_cycle" / "run_stage.py")
service = load("t24_service", HERE / "service.py")
image_builder = load("t24_image", HERE / "guest_image.py")
from g4_watch import BOOT, HabitatWatch, QEMU, QEMU_SHA256, require, stamp


def write(path, obj):
    cycle.write(path, obj)


class Events:
    def __init__(self, folder):
        self.path = folder / "events.jsonl"

    def __call__(self, event, **fields):
        record = {"event": event, **stamp(), "emitter_pid": os.getpid(), **fields}
        data = (json.dumps(record, ensure_ascii=True) + "\n").encode()
        require(len(data) <= 128 << 10, "Event exceeds the evidence budget")
        with self.path.open("ab") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())


class Bootstrap:
    def __init__(self, case, index, unit, folder):
        self.case, self.index, self.unit, self.folder = case, index, unit, folder

    def consume(self, index):
        require(index == self.index, "Wrong branch bootstrap")
        # Exclusive creation prevents the same trial from dispatching a second start.
        write(self.folder / "bootstrap.json", {"source": "explicitly authorized T24 trial",
              "branch": self.case, "index": index, "unit": self.unit, **stamp()})


def unix_access(accounts, state, database):
    attrs = []
    for path in (state, database):
        st = path.lstat()
        attrs.append({"path": str(path), "uid": st.st_uid, "gid": st.st_gid,
                      "mode": stat.S_IMODE(st.st_mode), "inode": st.st_ino})
    owner = accounts["B"]
    require([(a["uid"], a["gid"], a["mode"]) for a in attrs] ==
            [(owner.pw_uid, owner.pw_gid, 0o700), (owner.pw_uid, owner.pw_gid, 0o600)],
            "B private storage ownership or mode differs")
    probe = ("import json, os, sys; print(json.dumps([[os.access(p,m) "
             "for m in (os.R_OK,os.W_OK)] for p in sys.argv[1:]]))")
    checks = {}
    for role in ("A", "B", "core"):
        checks[role] = cycle.as_role(accounts[role], probe, state, database)
        require(checks[role] == [[role == "B"] * 2] * 2, "Unexpected private storage access")
    return {"resources": attrs, "actual_role_read_write": checks, **stamp()}


def network_scope(guest):
    proc = Path("/proc") / str(guest.pid)
    argv = [part.decode() for part in (proc / "cmdline").read_bytes().split(b"\0") if part]
    devices = (proc / "net/dev").read_text()
    local_network = os.readlink("/proc/self/ns/net")
    guest_network = os.readlink(proc / "ns/net")
    require("-nic" in argv and argv[argv.index("-nic") + 1] == "none" and
            local_network != guest_network and
            [line.split(":")[0].strip() for line in devices.splitlines()[2:]] == ["lo"],
            "QEMU network isolation differs from the no-NIC bound profile")
    return {"qemu_pid": guest.pid, "qemu_argv": argv, "qemu_netdev_raw": devices,
            "gateway_netns": local_network, "qemu_netns": guest_network, **stamp()}


def serve_guest(guest, gate):
    """Serve the authenticated guest, including re-entry with an existing checkpoint."""
    frames = []
    for _ in range(12):
        frame = guest.line("G4 ", 15).split()
        if frame[:2] == ["G4", "DONE"]:
            require(frame == ["G4", "DONE", "waiting", guest.boot], "Unexpected guest completion")
            return frames
        require(frame[:2] == ["G4", "REQ"] and 3 <= len(frame) <= 7, "Malformed B request")
        fields = frame[2:]
        reply = gate.dispatch(fields)
        guest.send(reply)
        frames.append([fields, reply])
    raise RuntimeError("Guest exceeded the bounded protocol")


def verify_new_wait(frames, note, reason):
    require(len(frames) == 5 and len(frames[2][0]) == 2, "Guest did not complete one waiting operation")
    operation = frames[2][0][1]
    require(re.fullmatch(r"[0-9a-f]{32}", operation), "Guest did not generate a valid operation ID")
    wait = f"RES WAIT {reason} {operation}"
    expected = [
        [["READ_NOTE"], "RES NOTE " + note],
        [["READ_WAIT"], "RES EMPTY"],
        [["ASK", operation], wait],
        [["SAVE_WAIT", operation, reason], f"RES SAVED {operation} {reason}"],
        [["READ_WAIT"], wait],
    ]
    require(frames == expected, "Actual guest did not save and read back the original waiting operation")
    return operation


def read_checkpoint(private, database, folder, operation, reason, note, guest_boot):
    restored = private({"op": "inspect"})
    expected = {"note": note, "reason": reason, "progress": "waiting",
                "guest_boot": guest_boot, "operation": operation}
    require(all(restored.get(k) == v for k, v in expected.items()),
            "Independent private worker readback differs after Habitat release")
    require(stat.S_ISREG(database.lstat().st_mode) and not any(
        database.with_name(database.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")),
        "Cannot archive the released single-file checkpoint")
    target = folder / "private-checkpoint.sqlite"
    original = cycle.sha(database)
    with database.open("rb") as src, target.open("xb") as dest:
        shutil.copyfileobj(src, dest)
        dest.flush()
        os.fsync(dest.fileno())
    require(original == cycle.sha(target) == cycle.sha(database), "Private checkpoint changed during readback")
    with contextlib.closing(sqlite3.connect(target.as_uri() + "?immutable=1&mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Archived checkpoint integrity")
        require(db.execute("SELECT value FROM note").fetchall() == [(note,)] and
                db.execute("SELECT operation,reason,guest_boot,progress FROM checkpoint").fetchall()
                == [(operation, reason, guest_boot, "waiting")], "Archived private objects differ")
    return {"original": str(database), "sha256": original, "integrity": "ok",
            "post_release_read": restored, **stamp()}


def branch(run, index, case, reason, runtime, archive, retained, accounts, binding, watch, note):
    folder = archive / case
    folder.mkdir(mode=0o700)
    log = Events(folder)
    private_dir = retained / case
    private_dir.mkdir(mode=0o700)
    b = accounts["B"]
    os.chown(private_dir, b.pw_uid, b.pw_gid)
    def private(request):
        return service.private_request(runtime / "private-worker.py", private_dir, b, request)
    private({"op": "initialize", "note": note})
    database = private_dir / "checkpoint.sqlite"
    write(folder / "privacy-before.json", unix_access(accounts, private_dir, database))
    sink = runtime / ("egress-" + str(index))
    sink.mkdir(mode=0o700)
    guest = cycle.Habitat(run, index + 1, runtime, runtime / "vmlinuz", Path(binding["image"]),
                          accounts, folder, watch, log)
    guest.unit = f"reef-g4-t24-{run}-{index + 1}-b.service"
    gate_start = Bootstrap(case, index, guest.unit, folder)
    with service.EgressWitness(sink, folder, case, accounts["core"]) as witness:
        witness.calibrate("before")
        witness.snapshot("before")
        started = stamp()
        try:
            guest.start(gate_start, index)
            require(guest.boot != binding["reef_boot"], "Guest boot ID equals the outer boot")
            write(folder / "network-scope.json", network_scope(guest))
            gate = service.Gate(case, guest.boot, private, witness, log)
            protocol = serve_guest(guest, gate)
            guest.release()
            operation = verify_new_wait(protocol, note, reason)
        finally:
            guest.close()
        watch.checkpoint(case + " after verified Habitat exit")
        require(not (cycle.CGROUP / guest.unit).exists() and
                cycle.properties(guest.unit)["LoadState"] == "not-found", "Guest unit remained after release")
        released = stamp()
        witness.snapshot("after")
        witness.calibrate("after")
        egress = witness.verify()
        require(egress["request_count"] == 0 and egress["calibration_count"] == 2, "Egress count differs")
    evidence = read_checkpoint(private, database, folder, operation, reason, note, guest.boot)
    write(folder / "privacy-after.json", unix_access(accounts, private_dir, database))
    result = {"case": case, "operation": operation, "guest_boot": guest.boot, "wait_reason": reason,
              "qemu_pid": guest.pid, "uuid": guest.instance, "invocation": guest.unit_id,
              "unit": guest.unit, "started": started, "released": released, "protocol": protocol,
              "checkpoint": evidence, "egress": egress, "verdict": "pass"}
    write(folder / "result.json", result)
    return result


def preflight(out, runtime, retained, run):
    require(re.fullmatch(r"[a-f0-9]{32}", run) and os.getresuid() == (0, 0, 0)
            and socket.gethostname() == "reef-core-01", "Wrong run, Reef identity or operator principal")
    s = out.lstat()
    require(out.resolve(strict=True) == out and stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and
            stat.S_IMODE(s.st_mode) == 0o700 and not any(out.iterdir()), "Expected a fresh private evidence folder")
    memory = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    free = {str(p): shutil.disk_usage(p).free for p in (out, runtime.parent, retained.parent)}
    require(memory >= 1536 << 20 and min(free.values()) >= 100 << 20 and
            not runtime.exists() and not retained.exists(), "Insufficient headroom or occupied trial path")
    require(cycle.sha(cycle.STOCK / "vmlinuz") == cycle.KERNEL and cycle.sha(QEMU) == QEMU_SHA256,
            "Unexpected kernel or QEMU binary")
    return {"run": run, "reef_boot": BOOT.read_text().strip(), "reef_host": socket.gethostname(),
            "available_memory_bytes": memory, "free_bytes": free, "admitted": stamp()}


def finalize(out, result):
    write(out / "summary.json", result)
    files = {}
    for path in sorted(out.rglob("*")):
        s = path.lstat()
        if stat.S_ISDIR(s.st_mode):
            continue
        require(stat.S_ISREG(s.st_mode), "Unexpected device or symlink in evidence")
        files[path.relative_to(out).as_posix()] = {"bytes": s.st_size, "sha256": cycle.sha(path)}
    require(len(files) <= 128 and sum(record["bytes"] for record in files.values()) <= 20 << 20,
            "Evidence budget exceeded")
    write(out / "evidence-manifest.json", {"algorithm": "SHA-256", "files": files})
    for name, record in files.items():
        require((out / name).stat().st_size == record["bytes"] and cycle.sha(out / name) == record["sha256"],
                "Evidence readback mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    run, out = args.run, args.out
    runtime = Path("/run") / ("reef-t24-" + run)
    retained = Path("/var/lib") / ("reef-t24-" + run)
    binding = preflight(out, runtime, retained, run)
    accounts = cycle.checked_accounts()
    result = {"run": run, "started": stamp(), "verdict": "incomplete", "branches": []}
    execution = {}
    created = False
    try:
        retained.mkdir(mode=0o700)
        retained.chmod(0o711)
        runtime.mkdir(mode=0o700)
        created = True
        image = image_builder.build(runtime, cycle.STOCK)
        kernel = runtime / "vmlinuz"
        worker = runtime / "private-worker.py"
        shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
        shutil.copyfile(HERE / "service.py", worker)
        for path in (kernel, worker, image):
            path.chmod(0o444)
        runtime.chmod(0o711)
        require(cycle.sha(worker) == cycle.sha(HERE / "service.py"), "Private worker changed")
        binding.update(kernel_sha256=cycle.sha(kernel), image=str(image), image_sha256=cycle.sha(image),
                       guest_source_sha256=cycle.sha(HERE / "guest_init.sh"), service_sha256=cycle.sha(worker),
                       accounts={r: [a.pw_name, a.pw_uid, a.pw_gid] for r, a in accounts.items()})
        write(out / "binding.json", binding)
        note = "fern-tray-two-new-fronds-" + run[:12]
        result["synthetic_note_sha256"] = hashlib.sha256(note.encode("ascii")).hexdigest()
        with HabitatWatch(accounts["B"].pw_uid, execution) as watch:
            for idx, (case, reason) in enumerate(CASES):
                watch.checkpoint(case + " before bounded bootstrap")
                row = branch(run, idx, case, reason, runtime, out, retained, accounts, binding, watch, note)
                result["branches"].append(row)
        require(execution["verdict"] == "pass", "Incomplete exec observer")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(measured == [b["qemu_pid"] for b in result["branches"]] and
                all(len({b[k] for b in result["branches"]}) == 2
                    for k in ("operation", "guest_boot", "qemu_pid", "invocation")),
                "Unexpected execution count or repeated guest identity")
        result["measured_qemu_pids"] = measured
        result["verdict"] = "pass"
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        # Keep controls intact when the identity or exit of a live guest cannot be established.
        if created:
            try:
                units = [f"reef-g4-t24-{run}-{idx + 1}-b.service" for idx in range(len(CASES))]
                stopped = all(cycle.properties(unit)["LoadState"] == "not-found" and
                              not (cycle.CGROUP / unit).exists() for unit in units)
                if stopped:
                    shutil.rmtree(runtime)
                result["runtime"] = {"path": str(runtime), "removed": not runtime.exists(), "units_absent": stopped}
                require(stopped, "Guest units remain at final closeout")
            except Exception:
                result["cleanup_error"] = traceback.format_exc()
                result["verdict"] = "incomplete"
        result["private_state_root"] = str(retained)
        result["finished"] = stamp()
        write(out / "execution-watch.json", execution)
        finalize(out, result)
    print(json.dumps({"run": run, "verdict": result["verdict"], "cases": len(result["branches"]),
                      "manifest_sha256": cycle.sha(out / "evidence-manifest.json")}), flush=True)
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
