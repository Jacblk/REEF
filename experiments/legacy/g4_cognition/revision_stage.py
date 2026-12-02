"""Let B revise its plan and return on the single opportunity it registered."""

import argparse
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import select
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("previous_review_stage", HERE / "review_stage.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
base, cycle, require, stamp = previous.base, previous.cycle, previous.require, previous.stamp
revision = base.load("revision_store", HERE / "revision_store.py")
windows = base.load("scoped_windows", HERE.parent / "g4_private_window" / "service.py")
from rehearsal_service import Events, encoded, principal, publish
from rehearsal_witness import proc
relay = base.load("revision_witness", HERE / "revision_witness.py")


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    publish(path, encoded(obj))


def paths(run):
    return Path("/run") / ("reef-t24-revision-" + run), Path("/var/lib") / ("reef-t24-revision-" + run)


def command(mode, run, out):
    return [sys.executable, "-I", "-B", str(Path(__file__).resolve()), mode, "--run", run, "--out", str(out)]


def unit(run):
    return "reef-t24-revision-" + run + "-scheduler.service"


def arm(run, out, connection, relay_port):
    runtime, retained = paths(run)
    admission = base.preflight(out, runtime, retained, run)
    admission.update(ssh=relay.bind_setup(connection, relay_port), driver=proc(os.getpid()))
    write(out / "admission.json", admission)
    name = unit(run)
    require(cycle.properties(name)["LoadState"] == "not-found", "Scheduler unit name occupied")
    cycle.invoke(["systemd-run", "--quiet", "--no-ask-password", "--collect", "--service-type=exec",
                  "--unit=" + name, "--property=UMask=0077", "--property=NoNewPrivileges=yes",
                  "--property=Restart=no", "--property=RuntimeMaxSec=300s",
                  "--property=StandardInput=null", "--property=StandardOutput=null",
                  "--property=StandardError=null", "--", *command("schedule", run, out)])
    deadline = time.monotonic() + 95
    while not (out / "disconnect-ready.json").exists():
        require(not (out / "summary.json").exists() and cycle.properties(name)["ActiveState"] == "active"
                and time.monotonic() < deadline, "Scheduler did not arm; inspect local evidence")
        time.sleep(.1)
    print("ARMED " + run, flush=True)


def observe_ssh(admission, out):
    folder = out / "ssh"
    events = Events(folder)
    witness = None
    try:
        driver = admission["driver"]
        fd = os.pidfd_open(driver["pid"])
        try:
            require(proc(driver["pid"])["start_ticks"] == driver["start_ticks"], "Driver PID reused")
            witness = relay.Witness(admission["ssh"], events.emit)
            write(folder / "armed.json", {"driver": driver, **stamp()})
            offline = False
            while not (folder / "stop.json").exists():
                sample = witness.sample()
                exited = bool(select.select([fd], [], [], 0)[0])
                if not offline and exited and sample["closed"] and sample["continuous_ns"] >= 5_000_000_000:
                    write(folder / "offline.json", {"original_driver": driver, "driver_pidfd_exited": True,
                                                  "ssh": sample, **stamp()})
                    offline = True
                time.sleep(.075)
            final = witness.finish()
            require(offline, "Unconfirmed driver exit or disconnect")
            write(folder / "final.json", final)
        finally:
            os.close(fd)
    except Exception:
        write(folder / "failure.json", {"error": traceback.format_exc(), **stamp()})
        raise
    finally:
        if witness:
            witness.close()
        events.close()


def freeze(runtime):
    digests = {}
    for name, source in (("private-worker.py", HERE / "revision_store.py"),
                         ("review_store.py", HERE / "review_store.py"), ("vmlinuz", cycle.STOCK / "vmlinuz")):
        target = runtime / name
        shutil.copyfile(source, target)
        target.chmod(0o444)
        digests[name] = cycle.sha(target)
        require(digests[name] == cycle.sha(source), "Runtime copy differs")
    require(digests["vmlinuz"] == cycle.KERNEL, "Kernel binding changed")
    guest = HERE / "revision_guest.sh"
    image, manifest = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), guest.read_bytes())
    require(manifest["base_sha256"] == base.image_builder.STOCK_SHA256, "Unbound stock image")
    packed = runtime / "revision.cpio"
    with packed.open("xb") as stream:
        stream.write(image)
    packed.chmod(0o444)
    require(cycle.sha(packed) == manifest["image_sha256"], "Written guest image differs")
    runtime.chmod(0o711)
    return {"files": digests, "init_sha256": cycle.sha(guest), "image": manifest}


def require_absent(name):
    require(cycle.properties(name)["LoadState"] == "not-found" and not (cycle.CGROUP / name).exists(),
            "Habitat unit or cgroup still present")


def protect_ledger(accounts, folder, database):
    require(folder.stat().st_uid == database.stat().st_uid == 0 and folder.stat().st_mode & 0o777 == 0o700
            and database.stat().st_mode & 0o777 == 0o600, "Scheduler ledger ownership differs")
    code = "import json,os,sys;print(json.dumps([os.access(sys.argv[1],m) for m in (os.R_OK,os.W_OK)]))"
    access = {k: cycle.as_role(accounts[k], code, database) for k in ("A", "B", "core")}
    require(all(checks == [False, False] for checks in access.values()), "Unexpected direct ledger access")
    return access


class Due:
    def __init__(self, store, claim, guest, out, assert_offline):
        self.store, self.claim, self.guest = store, claim, guest
        self.out, self.assert_offline = out, assert_offline

    def consume(self, index):
        self.assert_offline()
        claim = self.claim
        require(index == 2 and self.store.snapshot() == [claim] and self.guest.unit == claim["unit"]
                and claim["state"] == "claimed" and claim["due_ns"] <= claim["claim_ns"]
                <= time.monotonic_ns() < claim["expires_ns"], "Due grant or its live window changed")
        write(self.out / "consumed.json", {"claim": claim, "instance": self.guest.instance, **stamp()})


def boot(run, index, name, runtime, out, accounts, binding, store, private, watch, db, claim=None, offline=None):
    folder = out / ("boot-" + str(index))
    folder.mkdir(mode=0o700)
    guest = cycle.Habitat(run, index, runtime, runtime / "vmlinuz", runtime / "revision.cpio", accounts,
                          folder, watch, base.Events(folder))
    guest.unit = name
    grant = (previous.Opportunity(run, index, guest, binding, folder) if claim is None else
             Due(store, claim, guest, folder, offline))
    try:
        guest.start(grant, index)
        authenticated = stamp()
        require(guest.boot != binding["reef_boot"], "Guest reused Reef boot")
        write(folder / "network-scope.json", base.network_scope(guest))
        if claim is None:
            saved = revision.exchange(guest, private, store)
        else:
            require(authenticated["monotonic_ns"] < claim["expires_ns"], "Due guest missed its window")
            saved = revision.exchange_due(guest, private, store, claim)
        guest.release()
    finally:
        guest.close()
    require_absent(name)
    watch.checkpoint("after verified guest exit " + str(index))
    require(private({"op": "inspect"}) == saved, "Post-release private readback differs")
    result = {"index": index, "unit": name, "instance": guest.instance, "invocation": guest.unit_id,
              "boot": guest.boot, "qemu_pid": guest.pid, "authenticated": authenticated, "saved": saved,
              "private_sha256": previous.snapshot(db, folder), "released": stamp()}
    write(folder / "post-release.json", result)
    return result


def run_scheduler(run, out):
    runtime, retained = paths(run)
    binding = read(out / "admission.json")
    result = {"run": run, "started": stamp(), "verdict": "incomplete", "boots": []}
    execution = {}
    observer = None
    names = []
    try:
        identity = principal()
        require(binding["run"] == run and binding["reef_boot"] == base.BOOT.read_text().strip()
                and identity["ppid"] == 1 and identity["tty_nr"] == 0 and not identity["ssh_environment_present"]
                and identity["invocation_id"] and identity["cgroup"] == ["0::/system.slice/" + unit(run)]
                and all(identity["fds"][str(i)] == "/dev/null" for i in (0, 1, 2)),
                "Scheduler must run independently of the admitting SSH driver")
        write(out / "scheduler-identity.json", identity)
        ssh = out / "ssh"
        ssh.mkdir(mode=0o700)
        observer = subprocess.Popen(command("observe", run, out), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 12
        while not (ssh / "armed.json").exists():
            require(observer.poll() is None and time.monotonic() < deadline, "SSH witness did not arm")
            time.sleep(.05)
        accounts = cycle.checked_accounts()
        b = accounts["B"]
        retained.mkdir(mode=0o700)
        runtime.mkdir(mode=0o700)
        private_dir, ledger = retained / "private-b", retained / "ledger"
        for folder in (private_dir, ledger):
            folder.mkdir(mode=0o700)
        os.chown(private_dir, b.pw_uid, b.pw_gid)
        retained.chmod(0o711)
        write(out / "frozen-image.json", freeze(runtime))
        def private(request):
            return base.service.private_request(runtime / "private-worker.py", private_dir, b, request)
        original = private({"op": "sources"})
        write(out / "sources-before.json", original)
        private({"op": "initialize"})
        initial = private({"op": "inspect"})
        require(initial == {"revision": None, "receipt": None, "review": None, "todo_count": 0},
                "New private trial state already populated")
        store = windows.WindowStore.create(ledger, run, binding["reef_boot"], base.Events(out))
        db = private_dir / "checkpoint.sqlite"
        write(out / "privacy-before.json", {"private": base.unix_access(accounts, private_dir, db),
                                            "ledger": protect_ledger(accounts, ledger, store.path)})
        before = previous.ledger_hashes()
        write(out / "provider-before.json", before)
        outlet = previous.Outlet(out)
        outlet.calibrate("opening-control")
        cut = outlet.cut("scored-start")
        def offline():
            require(observer.poll() is None and (ssh / "offline.json").is_file()
                    and not (ssh / "failure.json").exists(), "Disconnected witness unavailable")
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            names.append("reef-t24-revision-" + run + "-initial-b.service")
            one = boot(run, 1, names[0], runtime, out, accounts, binding, store, private, watch, db)
            result["boots"].append(one)
            [pending] = store.snapshot()
            rev, receipt = one["saved"]["revision"], one["saved"]["receipt"]
            require(pending["issued_guest"] == one["boot"] == rev["guest_boot"]
                    and pending["state"] == receipt["state"] == "pending" and one["saved"]["review"] is None
                    and one["saved"]["todo_count"] == 0
                    and pending["operation"] == receipt["window_operation"] == rev["window_operation"]
                    and rev["revision_sha256"] == receipt["revision_sha256"]
                    and pending["due_ns"] > time.monotonic_ns() + 10_000_000_000,
                    "B did not leave one usable, privately receipted window")
            require(outlet.cut("released-1") == cut, "Unexpected bootstrap gateway IP activity")
            require(observer.poll() is None and not (ssh / "offline.json").exists(), "Premature SSH disconnect")
            write(out / "disconnect-ready.json", {"run": run, "pending": pending, **stamp()})
            while time.monotonic_ns() < pending["due_ns"]:
                require(observer.poll() is None, "SSH witness exited while waiting for B's chosen time")
                time.sleep(.06)
            offline()
            require(read(ssh / "offline.json")["monotonic_ns"] < pending["due_ns"], "Management remained until due")
            watch.checkpoint("driver exited and management SSH disconnected")
            op = pending["operation"]
            claim = store.replay(op)
            require(claim is not None and store.replay(op) is None, "Failed unique durable due claim")
            write(out / "due-claim.json", {"original": pending, "claim": claim, "duplicate_claim": None, **stamp()})
            names.append(claim["unit"])
            two = boot(run, 2, names[1], runtime, out, accounts, binding, store, private, watch, db, claim, offline)
            result["boots"].append(two)
            offline()
            completed = store.finish(op, two["unit"], two["invocation"], two["boot"])
            require(store.replay(op) is None and store.snapshot() == [completed] and completed["state"] == "completed"
                    and completed["completed_guest"] == two["boot"], "Completed grant could launch again")
            write(out / "completion-replay.json", {"row": completed, "replay_claim": None, **stamp()})
            require(all(one[k] != two[k] for k in ("unit", "boot", "instance", "invocation", "qemu_pid"))
                    and two["saved"]["revision"] == rev and two["saved"]["receipt"] == receipt,
                    "Due boot failed to retain the first private checkpoint")
            reviewed = two["saved"]["review"]
            require(reviewed["operation"] == original["operation"] and reviewed["revision_sha256"] == rev["revision_sha256"]
                    and reviewed["candidate_sha256"] == original["candidate_sha256"]
                    and reviewed["guest_boot"] == two["boot"] and reviewed["disposition"] in ("adopt", "defer", "reject")
                    and two["saved"]["todo_count"] == int(reviewed["disposition"] == "adopt"), "Due review differs")
            require(outlet.cut("released-2") == cut, "Unexpected due gateway IP activity")
            watch.checkpoint("after completed-window replay")
        require(outlet.cut("scored-end") == cut, "Measured gateway IP counters changed")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [one["qemu_pid"], two["qemu_pid"]],
                "Unexpected or missing observed QEMU execution")
        after = previous.ledger_hashes()
        final_sources = private({"op": "sources"})
        write(out / "sources-after.json", final_sources)
        write(out / "provider-after.json", after)
        write(out / "privacy-after.json", {"private": base.unix_access(accounts, private_dir, db),
                                           "ledger": protect_ledger(accounts, ledger, store.path)})
        require(before == after and final_sources == original, "A historical input or provider ledger changed")
        target = out / "windows.sqlite"
        require(not any(store.path.with_name(store.path.name + ext).exists() for ext in ("-journal", "-wal", "-shm")),
                "Window ledger has a sidecar")
        digest = cycle.sha(store.path)
        shutil.copyfile(store.path, target)
        require(digest == cycle.sha(target) == cycle.sha(store.path), "Window ledger changed during capture")
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            require([dict(r) for r in conn.execute("SELECT * FROM windows")] == [completed]
                    and conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Window snapshot differs")
        result.update(verdict="pass", measured_qemu_pids=measured, new_scoped_model_requests=0,
                      window=completed, ledger_sha256=digest)
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        if observer is not None:
            write(out / "ssh" / "stop.json", stamp())
            if observer.wait(timeout=10) or not (out / "ssh" / "final.json").is_file():
                result.update(verdict="incomplete", disconnect_witness="incomplete")
        if runtime.exists() and all(cycle.properties(u)["LoadState"] == "not-found"
                                              and not (cycle.CGROUP / u).exists() for u in names):
            shutil.rmtree(runtime)
        result.update(finished=stamp(), runtime_removed=not runtime.exists())
        write(out / "execution-watch.json", execution)
        base.finalize(out, result)
        write(out.parent / ("revision-seal-" + run + ".json"), {"run": run, "verdict": result["verdict"],
              "manifest_sha256": cycle.sha(out / "evidence-manifest.json"), **stamp()})
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("arm", "schedule", "observe"))
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--ssh-connection")
    parser.add_argument("--relay-port", type=int)
    args = parser.parse_args()
    os.umask(0o077)
    if args.mode == "arm":
        arm(args.run, args.out, args.ssh_connection, args.relay_port)
    elif args.mode == "observe":
        observe_ssh(read(args.out / "admission.json"), args.out)
    else:
        raise SystemExit(run_scheduler(args.run, args.out))
