"""Let B publish a private plan and return once at its own chosen opportunity."""

import argparse
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("h36_stage", HERE / "index_stage.py")
h36 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h36)
base, cycle, require, stamp = h36.base, h36.cycle, h36.require, h36.stamp
h32 = base.load("self_scheduled_stage", HERE / "revision_stage.py")
store = base.load("followup_store", HERE / "followup_store.py")
protocol = base.load("followup_protocol", HERE / "followup_protocol.py")
read, write = h32.read, h32.write
B, ENTRY = h36.B, h36.ENTRY
MODULES = (*h36.MODULES, "followup_store.py")
H36_ENTRY = "023487be6e4df69679d8741660988fe44f9b3abcfa2cc8e240b587933bf319af"
H36_EDITION = "da94debdab3c21bb804123d579040384b7eb9f77b31567df7baba0fed31ed11d"
REST_SECONDS = 20


def entry_files(upgrade=False):
    h36.h35.store.root_directory(ENTRY)
    present = {p.name for p in ENTRY.iterdir()}
    require(set(h36.MODULES) <= present <= set(MODULES), "Unexpected stable entry files")
    result = {}
    for name in ("followup_store.py", *h36.MODULES):
        path = ENTRY / name
        new_digest = cycle.sha(HERE / name)
        if name in present:
            info = path.lstat()
            require(info.st_uid == 0 and info.st_nlink == 1 and info.st_mode == stat.S_IFREG | 0o444,
                    "Unexpected installed entry ownership or mode")
            old = cycle.sha(path)
            if old == new_digest:
                result[name] = old
                continue
            require(upgrade and name == "persistent_store.py" and old == H36_ENTRY, "Unexpected prior entry")
        else:
            require(upgrade and name == "followup_store.py", "Missing required entry")
        with tempfile.TemporaryDirectory(prefix=".followup-", dir=ENTRY.parent) as temp:
            new = Path(temp) / name
            with new.open("xb") as stream:
                stream.write((HERE / name).read_bytes())
                stream.flush()
                os.fchmod(stream.fileno(), 0o444)
                os.fsync(stream.fileno())
            os.replace(new, path)
            h36.h35.store.sync_directory(ENTRY)
        result[name] = cycle.sha(path)
        require(result[name] == new_digest, "Installed worker readback failed")
    return result


def guest_controls(b):
    image = base.load("followup_stock", base.image_builder.HELPERS / "cpu_guest_image.py")
    source = (cycle.STOCK / "initramfs.cpio").read_bytes()
    require(image.sha(source) == base.image_builder.STOCK_SHA256, "Unbound guest-control image")
    bb = image.members(source)["bin/busybox"][1]
    require(image.sha(bb) == image.BUSYBOX_SHA256, "Unbound stock BusyBox")
    with tempfile.TemporaryDirectory(prefix="reef-followup-control-", dir="/var/tmp") as temp:
        folder = Path(temp)
        for name in ("followup_guest.sh", "followup_protocol.py", "test_followup_guest.py", "index_protocol.py",
                     "index_pages.txt", "approved_checkpoint.py", "test_approved_habitat.py"):
            shutil.copyfile(HERE / name, folder / name)
            (folder / name).chmod(0o444)
        busybox = folder / "busybox"
        busybox.write_bytes(bb)
        busybox.chmod(0o555)
        os.chown(folder, 0, b.pw_gid)
        folder.chmod(0o750)
        tested = subprocess.run(["/usr/bin/python3", "-I", "-B", str(folder / "test_followup_guest.py"), "-v"],
                   cwd=folder, user=b.pw_uid, group=b.pw_gid, extra_groups=[], timeout=50, capture_output=True,
                   env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "REEF_INDEX_BUSYBOX": str(busybox)})
        require(tested.returncode == 0, "Stock guest controls failed: " + tested.stderr.decode()[-3200:])
    return {"uid": b.pw_uid, "busybox_sha256": image.sha(bb), "init_sha256": cycle.sha(HERE / "followup_guest.sh"),
            "stderr": tested.stderr.decode(), **stamp()}


def install():
    b = cycle.checked_accounts()["B"]
    head = h36.h35.store.read_head(B, b.pw_uid, b.pw_gid)
    require(head["generation"] == 2 and head["sha256"] == H36_EDITION, "Expected the completed H36 generation")
    control = guest_controls(b)
    modules = entry_files(upgrade=True)
    store.enable(B, b.pw_uid, b.pw_gid, H36_EDITION)
    require(h36.h35.store.read_head(B, b.pw_uid, b.pw_gid) == head, "Installation changed the current generation")
    return {"retained_head": head, "modules": modules, "stock_guest_controls": control, **stamp()}


def paths(run):
    return Path("/run") / ("reef-g4-followup-" + run), Path("/var/lib") / ("reef-g4-followup-" + run)


def command(mode, run, out):
    return [sys.executable, "-I", "-B", str(Path(__file__).resolve()), mode, "--run", run, "--out", str(out)]


def unit(run):
    return "reef-g4-followup-" + run + "-scheduler.service"


def arm(run, out, connection, port):
    binding = base.preflight(out, *paths(run), run)
    binding.update(ssh=h32.relay.bind_setup(connection, port), driver=h32.proc(os.getpid()))
    write(out / "admission.json", binding)
    name = unit(run)
    h32.require_absent(name)
    cycle.invoke(["systemd-run", "--quiet", "--no-ask-password", "--collect", "--service-type=exec",
                  "--unit=" + name, "--property=UMask=0077", "--property=NoNewPrivileges=yes",
                  "--property=Restart=no", "--property=RuntimeMaxSec=300s", "--property=StandardInput=null",
                  "--property=StandardOutput=null", "--property=StandardError=null", "--", *command("schedule", run, out)])
    deadline = time.monotonic() + 95
    while not (out / "disconnect-ready.json").exists():
        require(not (out / "summary.json").exists() and cycle.properties(name)["ActiveState"] == "active"
                and time.monotonic() < deadline, "Detached worker did not arm; inspect sealed evidence")
        time.sleep(.1)
    print("ARMED " + run, flush=True)


def freeze(runtime):
    kernel = runtime / "vmlinuz"
    shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
    kernel.chmod(0o444)
    require(cycle.sha(kernel) == cycle.KERNEL, "Frozen kernel differs")
    script = HERE / "followup_guest.sh"
    target = runtime / "followup.cpio"
    image, report = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), script.read_bytes())
    target.write_bytes(image)
    target.chmod(0o444)
    require(report["base_sha256"] == base.image_builder.STOCK_SHA256 and cycle.sha(target) == report["image_sha256"]
            and cycle.sha(script) == report["init_sha256"], "Frozen guest differs")
    runtime.chmod(0o711)
    return {"files": {"vmlinuz": cycle.KERNEL, **entry_files()}, "image": report,
            "protocol_sha256": cycle.sha(HERE / "followup_protocol.py"), "sealed_source_sha256": h36.SOURCE_DIGEST}


def capture(folder, b):
    head = h36.h35.store.read_head(B, b.pw_uid, b.pw_gid)
    raw = h36.store.history_bytes(B, b.pw_uid, b.pw_gid, h36.h35.H34_DIGEST)
    (folder / "private-checkpoint.sqlite").write_bytes(raw)
    stats = {"legacy": h36.observation(h36.DB, h36.h35.H34_DIGEST)}
    def copy(label, src, name):
        data = h36.store.sealed_bytes(src, b.pw_gid)
        (folder / name).write_bytes(data)
        stats[label] = h36.observation(src)
        require(stats[label]["sha256"] == cycle.sha(folder / name), "Sealed capture differs")
        return json.loads(data)
    require(copy("head", B / "head.json", "registry-head.json") == head, "Head changed while capturing")
    original = h36.store.edition_path(B, H36_EDITION)
    copy("index", original, "index-edition.json")
    require(stats["index"]["sha256"] == H36_EDITION, "Index edition differs")
    extra = B / "followup" / "editions"
    names = []
    for edition in sorted(extra.iterdir()):
        record = json.loads(h36.store.sealed_bytes(edition, b.pw_gid))
        generation = record["receipt"]["generation"]
        require(generation in (3, 4) and edition.name == cycle.sha(edition) + ".json", "Unexpected follow-up edition")
        label = {3: "plan", 4: "note"}[generation]
        require(label not in stats, "Multiple editions at the same generation")
        copy(label, edition, label + "-edition.json")
        names.append(edition.name)
    require(len(names) == head["generation"] - 2 and stats[{2: "index", 3: "plan", 4: "note"}[head["generation"]]]["sha256"]
            == head["sha256"], "Captured head does not identify current edition")
    stats["edition_files"] = names
    write(folder / "storage.json", stats)
    return stats


def private_access(accounts, ledger, database):
    result = h36.privacy(accounts)
    extra = B / "followup"
    paths = [extra, extra / "base-head.json", extra / "editions", *sorted((extra / "editions").iterdir())]
    probe = """import os,json,sys
def read(p):
    try:
        if os.path.isdir(p): os.listdir(p)
        else:
            with open(p,'rb') as f: f.read(1)
        return True
    except PermissionError: return False
print(json.dumps([[read(p),os.access(p,os.W_OK)] for p in sys.argv[1:]]))"""
    roles = {k: cycle.as_role(accounts[k], probe, *paths) for k in ("A", "B", "core")}
    require(all(rows == [[k == "B", False]] * len(paths) for k, rows in roles.items()), "Follow-up privacy differs")
    return {**result, "followup_resources": [str(p.relative_to(B)) for p in paths], "followup_read_write": roles,
            "ledger": h32.protect_ledger(accounts, ledger, database)}


def ledger_copy(store, out, expected):
    path = store.path
    require(not any(path.with_name(path.name + ext).exists() for ext in ("-wal", "-shm", "-journal")), "Ledger has sidecars")
    target = out / "windows.sqlite"
    shutil.copyfile(path, target)
    require(cycle.sha(target) == cycle.sha(path), "Ledger capture differs")
    with closing(sqlite3.connect(target.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        require([dict(row) for row in db.execute("select * from windows")] == expected and
                db.execute("pragma integrity_check").fetchone()[0] == "ok", "Ledger readback differs")


def boot(run, number, name, runtime, out, accounts, binding, windows, private, watch, claim=None, offline=None):
    folder = out / ("boot-" + str(number))
    folder.mkdir(mode=0o700)
    b = accounts["B"]
    guest = cycle.Habitat(run, number, runtime, runtime / "vmlinuz", runtime / "followup.cpio", accounts,
                          folder, watch, base.Events(folder))
    guest.unit = name
    grant = (h36.prior.Opportunity(run, number, guest, binding, folder) if claim is None
             else h32.Due(windows, claim, guest, folder, offline))
    receipts = {}
    cut = None

    def submit(request, phase):
        nonlocal cut
        require(phase in ("first", "retry") and request["guest_boot"] == guest.boot and request["op"] ==
                ("submit-plan" if number == 1 else "submit-note"), "Submission outside the authenticated activity")
        if number == 2:
            offline()
            require(claim["operation"] == request["window_operation"] and windows.snapshot() == [claim]
                    and time.monotonic_ns() < claim["expires_ns"], "The note has no matching current claim")
        accepted = private(request)
        require(accepted == {"status": "authorized", "request": request}, "B did not authorize this request")
        before = cycle.sha(B / "head.json")
        started = stamp()
        receipt = store.publish(B, b.pw_uid, b.pw_gid, accepted["request"])
        h36.append(out / "publications.jsonl", {"phase": phase, "scope": folder.name, "request": request, "receipt": receipt,
                   "before_head_sha256": before, "after_head_sha256": cycle.sha(B / "head.json"),
                   "euid": os.geteuid(), "started": started, "finished": stamp()})
        if phase == "first":
            require(not receipts, "More than one new publication in this Habitat")
            place = out / ("after-plan" if number == 1 else "after-note")
            place.mkdir(mode=0o700)
            cut = capture(place, b)
            receipts["first"] = receipt
        else:
            require(receipts == {"first": receipt}, "Repeated save differs from the first")
            receipts["retry"] = receipt
        return receipt

    def register(window, delay, width):
        plan = receipts.get("first", {})
        require(number == 1 and plan.get("choice") == "review" and plan["window_operation"] == window
                and (plan["delay_seconds"], plan["width_seconds"]) == (delay, width) == (120, 60)
                and plan["guest_boot"] == guest.boot, "Opportunity does not match the published private plan")
        require(windows.grant(window, delay, width, guest.boot) == "pending", "Failed to register the one-shot return")
        pending, = windows.snapshot()
        require(pending["operation"] == window and pending["issued_guest"] == guest.boot, "Grant readback differs")
        h36.append(folder / "registrations.jsonl", {"guest_boot": guest.boot, "row": pending, **stamp()})
        return pending

    def claimed(window):
        require(number == 2 and claim["operation"] == window and windows.snapshot() == [claim],
                "Scheduled return was not claimed for the requested operation")
        offline()
        return claim

    try:
        guest.start(grant, number)
        require(guest.boot not in (binding["reef_boot"], h36.H35_BOOT, h36.h35.H34_BOOT,
                "22c090e8-b6b6-414c-8af7-6258e5b2570e", "0ad94ca0-ea02-4d73-99b0-911e942f5e49"),
                "Reused Habitat boot identity")
        authenticated = stamp()
        write(folder / "network-scope.json", base.network_scope(guest))
        if claim is not None:
            require(authenticated["monotonic_ns"] < claim["expires_ns"], "Due guest missed the grant")
        outcome, saved = protocol.exchange(guest, private, submit, register, claimed,
                                lambda row:h36.append(folder / "exchange.jsonl", {"recorded": stamp(), **row}))
        require(set(receipts) == {"first", "retry"} and outcome in (("planned", "rest") if number == 1 else ("noted",)),
                "Missing original save, retry or final choice")
        guest.release()
    finally:
        guest.close()
    h32.require_absent(name)
    watch.checkpoint("after verified guest exit " + str(number))
    require(capture(folder, b) == cut and private({"op": "open"}) == saved, "Released material differs from publication")
    result = {"index": number, "unit": name, "boot": guest.boot, "instance": guest.instance,
              "invocation": guest.unit_id, "qemu_pid": guest.pid, "outcome": outcome,
              "opportunity": grant.record["id"] if claim is None else claim["operation"],
              "authenticated": authenticated, "saved": saved, "released": stamp()}
    write(folder / "post-release.json", result)
    return result


def schedule(run, out):
    runtime, retained = paths(run)
    admission = read(out / "admission.json")
    result = {"run": run, "started": stamp(), "verdict": "incomplete", "boots": []}
    execution = {}
    names = []
    observer = None
    ssh = out / "ssh"
    try:
        principal = h32.principal()
        require(admission["run"] == run and admission["reef_boot"] == base.BOOT.read_text().strip()
                and principal["ppid"] == 1 and principal["tty_nr"] == 0 and not principal["ssh_environment_present"]
                and principal["invocation_id"] and principal["cgroup"] == ["0::/system.slice/" + unit(run)]
                and all(principal["fds"][str(i)] == "/dev/null" for i in range(3)), "Detached principal differs")
        write(out / "scheduler-identity.json", principal)
        ssh.mkdir(mode=0o700)
        observer = subprocess.Popen(command("observe", run, out), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 12
        while not (ssh / "armed.json").is_file():
            require(observer.poll() is None and time.monotonic() < deadline, "Witness failed to arm")
            time.sleep(.05)
        accounts = cycle.checked_accounts()
        b = accounts["B"]
        runtime.mkdir(mode=0o700)
        retained.mkdir(mode=0o700)
        ledger = retained / "ledger"
        ledger.mkdir(mode=0o700)
        windows = h32.windows.WindowStore.create(ledger, run, admission["reef_boot"], base.Events(out))
        binding = {k: admission[k] for k in ("run", "reef_boot", "admitted")}
        binding.update(frozen=freeze(runtime), role="B", accounts={k: [a.pw_name, a.pw_uid, a.pw_gid]
                                                                   for k, a in accounts.items()})
        write(out / "binding.json", binding)
        for src, target in (("index-offer/offer.json", "offer.json"), ("index-offer/source.txt", "sealed-source.txt"),
                           ("index-offer/base-head.json", "historical-head.json"), ("followup/base-head.json", "base-head.json")):
            (out / target).write_bytes(h36.store.sealed_bytes(B / src, b.pw_gid))
        require(cycle.sha(out / "sealed-source.txt") == h36.SOURCE_DIGEST, "Previous text SHA differs")
        before = out / "before"
        before.mkdir(mode=0o700)
        initial_stats = capture(before, b)
        write(out / "privacy-before.json", private_access(accounts, ledger, windows.path))
        scope = "before"
        def private(request):
            row = h36.h35.launch_worker(ENTRY / "persistent_store.py", None, b, request)
            h36.append(out / "private-workers.jsonl", {"scope": scope, **row})
            return row["reply"]
        initial = private({"op": "open"})
        require(initial["generation"] == 2 and initial["head_sha256"] == H36_EDITION
                and initial["plan"] is None and initial["note"] is None
                and initial["activity"]["status"] == "complete" and initial["history"]["disposition"] ==
                {"choice": "rest", "followup": None} and not windows.snapshot(), "Unexpected initial state")
        write(out / "private-before.json", initial)
        provider = h36.prior.ledger_hashes()
        write(out / "sources-before.json", {"provider": provider})
        outlet = h36.prior.Outlet(out)
        outlet.calibrate("opening-control")
        cut = outlet.cut("scored-start")

        def offline():
            require(observer.poll() is None and (ssh / "offline.json").is_file() and not (ssh / "failure.json").exists(),
                    "The disconnected witness is unavailable")

        with base.HabitatWatch(b.pw_uid, execution) as watch:
            scope = "boot-1"
            names.append("reef-g4-followup-" + run + "-initial-b.service")
            one = boot(run, 1, names[0], runtime, out, accounts, binding, windows, private, watch)
            result["boots"].append(one)
            rows = windows.snapshot()
            plan = one["saved"]["plan"]
            require(one["saved"]["generation"] == 3 and plan["guest_boot"] == one["boot"]
                    and one["saved"]["note"] is None, "First release lacks the guest's single decision")
            if one["outcome"] == "planned":
                pending, = rows
                require(plan["choice"] == "review" and pending["state"] == "pending"
                        and pending["issued_guest"] == one["boot"] and plan["window_operation"] == pending["operation"]
                        and pending["due_ns"] > time.monotonic_ns() + 10_000_000_000, "Expected B's live future window")
            else:
                pending = None
                require(plan["choice"] == "rest" and not rows and plan["window_operation"] is None,
                        "Rest registered a return")
            require(outlet.cut("released-1") == cut and observer.poll() is None
                    and not (ssh / "offline.json").exists(), "Unexpected gateway activity or premature disconnect")
            write(out / "disconnect-ready.json", {"run": run, "pending": pending, "choice": plan["choice"], **stamp()})
            until = time.monotonic() + 60
            while not (ssh / "offline.json").exists():
                require(observer.poll() is None and time.monotonic() < until, "Disconnect was not observed")
                time.sleep(.075)
            offline()
            watch.checkpoint("driver exited and management SSH disconnected")
            if pending is not None:
                require(read(ssh / "offline.json")["monotonic_ns"] < pending["due_ns"], "Late disconnect")
                while time.monotonic_ns() < pending["due_ns"]:
                    offline()
                    time.sleep(.055)
                op = pending["operation"]
                due = windows.replay(op)
                require(due is not None and windows.replay(op) is None, "A duplicate or missing due claim")
                write(out / "due-claim.json", {"original": pending, "claim": due, "duplicate_claim": None, **stamp()})
                names.append(due["unit"])
                scope = "boot-2"
                two = boot(run, 2, names[-1], runtime, out, accounts, binding, windows, private, watch, due, offline)
                result["boots"].append(two)
                require(two["saved"]["generation"] == 4 and two["saved"]["plan"] == plan
                        and two["saved"]["note"]["guest_boot"] == two["boot"]
                        and all(one[k] != two[k] for k in ("unit", "instance", "invocation", "boot", "qemu_pid")),
                        "Unexpected due release or reused identity")
                completed = windows.finish(op, two["unit"], two["invocation"], two["boot"])
                reopened = h32.windows.WindowStore(ledger, run, binding["reef_boot"])
                require(reopened.replay(op) is None and reopened.snapshot() == [completed]
                        and completed["state"] == "completed", "Completed grant could launch a guest")
                write(out / "completion-replay.json", {"row": completed, "replay_claim": None, **stamp()})
                require(outlet.cut("released-2") == cut, "Due boot generated gateway traffic")
            else:
                began = stamp()
                end = time.monotonic() + REST_SECONDS
                while time.monotonic() < end:
                    offline()
                    require(not windows.snapshot() and windows.claim() is None, "Unexpected return while resting")
                    time.sleep(.15)
                write(out / "rest-observation.json", {"from": began, "to": stamp(), "seconds": REST_SECONDS,
                                                   "ledger": windows.snapshot()})
            offline()
            watch.checkpoint("end of the disconnected observation")
        require(outlet.cut("scored-end") == cut, "Model gateway counters changed")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [r["qemu_pid"] for r in result["boots"]],
                "Missing or unbound QEMU execution")
        scope = "after"
        final = private({"op": "open"})
        require(final == result["boots"][-1]["saved"] and final["history"] == initial["history"]
                and final["activity"] == initial["activity"] and entry_files() == {
                    n:binding["frozen"]["files"][n] for n in MODULES}, "Historical material or installed code changed")
        last_cut = read(out / ("boot-" + str(len(result["boots"]))) / "storage.json")
        require(all(initial_stats[k] == last_cut[k] for k in ("legacy", "index")), "Original file identity changed")
        write(out / "private-after.json", final)
        write(out / "privacy-after.json", private_access(accounts, ledger, windows.path))
        after = h36.prior.ledger_hashes()
        write(out / "sources-after.json", {"provider": after})
        require(after == provider, "Historical provider ledger changed")
        ledger_copy(windows, out, [] if pending is None else [completed])
        result.update(verdict="pass", outcome=one["outcome"], generation_before=2, generation_after=final["generation"],
                      measured_qemu_pids=measured, new_scoped_model_requests=0)
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        if observer is not None:
            write(ssh / "stop.json", stamp())
            if observer.wait(timeout=12) or not (ssh / "final.json").is_file():
                result.update(verdict="incomplete", disconnect_witness="incomplete")
        absent = all(cycle.properties(name)["LoadState"] == "not-found" and not (cycle.CGROUP / name).exists()
                     for name in names)
        if runtime.is_dir() and absent:
            shutil.rmtree(runtime)
        if not absent:
            result["verdict"] = "incomplete"
        result.update(runtime_removed=not runtime.exists(), units_absent=absent, finished=stamp())
        write(out / "execution-watch.json", execution)
        base.finalize(out, result)
        write(out.parent / ("followup-seal-" + run + ".json"), {"run": run, "verdict": result["verdict"],
              "manifest_sha256": cycle.sha(out / "evidence-manifest.json"), **stamp()})
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("install", "arm", "schedule", "observe"))
    parser.add_argument("--run")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--ssh-connection")
    parser.add_argument("--relay-port", type=int)
    args = parser.parse_args()
    os.umask(0o077)
    require(socket.gethostname() == "reef-core-01" and os.getresuid() == (0, 0, 0),
            "Requires the bound Reef operator principal")
    if args.mode == "install":
        print(json.dumps(install()))
    elif args.run is None or args.out is None:
        parser.error("Both --run and --out are required")
    elif args.mode == "arm":
        arm(args.run, args.out, args.ssh_connection, args.relay_port)
    elif args.mode == "observe":
        h32.observe_ssh(read(args.out / "admission.json"), args.out)
    else:
        raise SystemExit(schedule(args.run, args.out))

