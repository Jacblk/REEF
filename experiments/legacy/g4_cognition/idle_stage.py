"""Verify one normal B Habitat can recall a completed reading and release without a write."""

import argparse
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import tempfile
import time
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("h37_stage", HERE / "followup_stage.py")
h37 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h37)
h36, h32 = h37.h36, h37.h32
base, cycle, require, stamp = h37.base, h37.cycle, h37.require, h37.stamp
wire = base.load("idle_protocol", HERE / "idle_protocol.py")
B, ENTRY, write = h37.B, h37.ENTRY, base.write

H37_RUN = "fa07039093e342099b576c8ce4f3f7e7"
H37_REEF_BOOT = "4a33cec2-998d-40b0-b06c-036836f96304"
H37_WINDOW = "3ee4d0d7dcfa4c46840a24da4a8d9e7a"
H37_LEDGER_SHA = "8cd415a3ffd13262e301a5b1954468d5a7484f8e4f5a3a620b64448ed140496b"
H37_HEAD = "5f22e61da2aa60406a570c50d919bcad5968150759cc1d13a45c532479df2f39"
H37_PLAN = "7b40ea091d8477d143ec45830473c9ada712744d1852c097166d14572fc1b8a6"
H37_BOOTS = {"46387805-05a8-4eae-a457-3ac963c084f4", "b860cf57-6417-4ba6-956d-5c00e0bd6f66"}
LEDGER = h37.paths(H37_RUN)[1] / "ledger"
QUIET_SECONDS = 20


def original_window():
    require(base.BOOT.read_text().strip() == H37_REEF_BOOT, "Original H37 scheduler boot is unavailable")
    path = LEDGER / "windows.sqlite"
    require(path.resolve(strict=True) == path and LEDGER.stat().st_uid == 0 and
            stat.S_IMODE(LEDGER.stat().st_mode) == 0o700 and path.stat().st_uid == 0 and
            stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_nlink == 1 and
            not any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal", "-shm")) and
            cycle.sha(path) == H37_LEDGER_SHA, "Original H37 window ledger binding differs")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
                db.execute("SELECT run_id,reef_boot FROM scope").fetchall() == [(H37_RUN, H37_REEF_BOOT)],
                "Unexpected H37 window scope")
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute("SELECT * FROM windows")]
    require(len(rows) == 1 and rows[0]["state"] == "completed" and rows[0]["operation"] == H37_WINDOW and
            {rows[0]["issued_guest"], rows[0]["completed_guest"]} == H37_BOOTS, "Expected H37's completed window")
    return rows, h36.observation(path)


def origin(owner):
    head = h36.h35.store.read_head(B, owner.pw_uid, owner.pw_gid)
    require(head["generation"] == 4 and head["sha256"] == H37_HEAD, "The H37 head is not current")
    original, stat_record = original_window()
    h32.require_absent(original[0]["unit"])
    return {"head": head, "entry": h37.entry_files(), "rows": original, "ledger": stat_record,
            "reef_boot": base.BOOT.read_text().strip()}


def guest_controls(owner):
    stock = base.load("idle_stock_cpio", base.image_builder.HELPERS / "cpu_guest_image.py")
    source = (cycle.STOCK / "initramfs.cpio").read_bytes()
    require(stock.sha(source) == base.image_builder.STOCK_SHA256, "Unbound stock image")
    binary = stock.members(source)["bin/busybox"][1]
    require(stock.sha(binary) == stock.BUSYBOX_SHA256, "Unbound stock BusyBox")
    with tempfile.TemporaryDirectory(prefix="reef-idle-controls-", dir="/var/tmp") as tmp:
        folder = Path(tmp)
        for name in ("idle_guest.sh", "idle_protocol.py", "test_idle_guest.py", "followup_guest.sh",
                     "followup_protocol.py", "test_followup_guest.py", "index_protocol.py", "index_pages.txt",
                     "test_approved_habitat.py", "approved_checkpoint.py"):
            shutil.copyfile(HERE / name, folder / name)
            (folder / name).chmod(0o444)
        bb = folder / "busybox"
        bb.write_bytes(binary)
        bb.chmod(0o555)
        os.chown(folder, 0, owner.pw_gid)
        folder.chmod(0o750)
        args = ["/usr/bin/python3", "-I", "-B", str(folder / "test_idle_guest.py"), "-v"]
        tested = subprocess.run(args, cwd=folder, user=owner.pw_uid, group=owner.pw_gid, extra_groups=[],
                                env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "REEF_INDEX_BUSYBOX": str(bb)},
                                capture_output=True, timeout=60)
        log = tested.stderr.decode()
        require(tested.returncode == 0 and "Ran " in log and "OK" in log and "skipped" not in log.lower(),
                "H38 stock guest controls failed: " + log[-3200:])
    return {"uid": owner.pw_uid, "busybox_sha256": stock.sha(binary), "stderr": log, **stamp()}


def freeze(runtime):
    kernel = runtime / "vmlinuz"
    shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
    kernel.chmod(0o444)
    require(cycle.sha(kernel) == cycle.KERNEL, "Kernel digest changed")
    init = wire.guest_init()
    image, record = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), init)
    target = runtime / "normal.cpio"
    target.write_bytes(image)
    target.chmod(0o444)
    runtime.chmod(0o711)
    require(record["base_sha256"] == base.image_builder.STOCK_SHA256 and cycle.sha(target) == record["image_sha256"],
            "Normal image readback differs")
    return {"files": {"vmlinuz": cycle.KERNEL, **h37.entry_files()}, "image": record,
            "guest_sources": {n: cycle.sha(HERE / n) for n in ("idle_guest.sh", "followup_guest.sh")},
            "protocol_sha256": cycle.sha(HERE / "idle_protocol.py"), "sealed_source_sha256": h36.SOURCE_DIGEST}


class SingleStart(h36.prior.Opportunity):
    def __init__(self, run, guest, binding, folder):
        self.folder, self.number, self.guest = folder, 1, guest
        self.run, self.reef_boot = run, binding["reef_boot"]
        self.record = {"id": secrets.token_hex(16), "run": run, "ordinal": 1, "unit": guest.unit,
                       "instance": guest.instance, "uid": guest.b.pw_uid, "reef_boot": self.reef_boot,
                       "issuer": "operator for one normal B start", "maximum_starts": 1, **stamp()}
        self.record["expires_monotonic_ns"] = self.record["monotonic_ns"] + 120_000_000_000
        require(self.record["id"] != H37_WINDOW, "Fresh grant collides with the consumed H37 operation")
        write(folder / "opportunity.json", self.record)


def management_read(core, unit):
    # Core sees only a fixed set of systemd properties and the unit's cgroup presence.
    probe = """import json,os,subprocess,sys
from pathlib import Path
fields = 'LoadState,ActiveState,SubState,MainPID,ExecMainCode,ExecMainStatus,Result,InvocationID'
p = subprocess.run(['/usr/bin/systemctl','show','--property='+fields,sys.argv[1]],capture_output=True,text=True,timeout=5)
records = dict(line.split('=',1) for line in p.stdout.splitlines() if '=' in line)
assert 'LoadState' in records and (p.returncode==0 or (p.returncode==4 and records['LoadState']=='not-found'))
print(json.dumps({'uid':os.geteuid(),'groups':os.getgroups(),'properties':records,
                  'cgroup_present':Path(sys.argv[2]).exists()}))"""
    result = cycle.as_role(core, probe, unit, cycle.CGROUP / unit)
    require(result["uid"] == core.pw_uid > 0 and result["groups"] == [], "Unexpected management principal")
    return result


def replay_and_observe(out, original, ledger_stat, watch):
    before, initial_stat = original_window()
    require(before == original and initial_stat == ledger_stat, "Historical window changed before replay")
    windows = h32.windows.WindowStore(LEDGER, H37_RUN, H37_REEF_BOOT)
    began = stamp()
    claim = windows.replay(H37_WINDOW)
    finished = stamp()
    after, final_stat = original_window()
    write(out / "old-window-replay.json", {"original_run": H37_RUN, "operation": H37_WINDOW, "before": before,
          "after": after, "claim": claim, "started": began, "finished": finished,
          "ledger_before": initial_stat, "ledger_after": final_stat})
    require(claim is None and after == before and final_stat == initial_stat, "Completed window replay changed state")
    watch.checkpoint("after completed-window replay")
    started = stamp()
    time.sleep(QUIET_SECONDS)
    # Exercise the same polling method the scheduler uses for eligible pending work.
    later = windows.claim()
    watch.checkpoint("end of quiet interval")
    quiet = {"started": started, "finished": stamp(), "seconds": QUIET_SECONDS, "claim_after": later}
    write(out / "quiet-observation.json", quiet)
    require(later is None and original_window() == (before, initial_stat), "A return window became eligible")
    h32.require_absent(original[0]["unit"])


def run(run_id, out):
    runtime = Path("/run") / ("reef-g4-idle-" + run_id)
    binding = base.preflight(out, runtime, Path("/var/lib") / runtime.name, run_id)
    accounts = cycle.checked_accounts()
    b, core = accounts["B"], accounts["core"]
    trial_unit = "reef-g4-idle-" + run_id + "-b.service"
    h32.require_absent(trial_unit)
    execution = {}
    result = {"run": run_id, "verdict": "incomplete", "started": stamp(), "boots": []}
    runtime.mkdir(mode=0o700)
    scope = "before"
    try:
        original = origin(b)
        rows = original["rows"]
        write(out / "h37-origin.json", original)
        write(out / "guest-controls.json", guest_controls(b))
        binding.update(frozen=freeze(runtime), role="B", accounts={k: [a.pw_name, a.pw_uid, a.pw_gid]
                                                                  for k, a in accounts.items()})
        write(out / "binding.json", binding)
        for src, name in (("index-offer/offer.json", "offer.json"), ("index-offer/source.txt", "sealed-source.txt"),
                          ("index-offer/base-head.json", "historical-head.json"), ("followup/base-head.json","base-head.json")):
            (out / name).write_bytes(h36.store.sealed_bytes(B / src, b.pw_gid))
        require(cycle.sha(out / "sealed-source.txt") == h36.SOURCE_DIGEST, "Sealed text differs from H37")
        first, folder = out / "before", out / "boot-1"
        first.mkdir(mode=0o700)
        folder.mkdir(mode=0o700)
        storage = h37.capture(first, b)
        require(storage["plan"]["sha256"] == H37_PLAN and storage["note"]["sha256"] == H37_HEAD,
                "Prior editions differ")
        shutil.copyfile(LEDGER / "windows.sqlite", first / "windows.sqlite")
        write(out / "privacy-before.json", h37.private_access(accounts, LEDGER, LEDGER / "windows.sqlite"))

        def private(request):
            require(request == {"op": "open"} or (set(request) == {"op", "operation"} and request["op"] == "query"),
                    "This opportunity permits only private reads")
            row = h36.h35.launch_worker(ENTRY / "persistent_store.py", None, b, request)
            h36.append(out / "private-workers.jsonl", {"scope": scope, **row})
            return row["reply"]

        initial = private({"op": "open"})
        write(out / "private-before.json", initial)
        require(initial["generation"] == 4 and initial["head_sha256"] == H37_HEAD and
                initial["note"]["window_operation"] == initial["plan"]["window_operation"] == H37_WINDOW,
                "Expected completed H37 reading")
        provider = h36.prior.ledger_hashes()
        write(out / "sources-before.json", {"provider": provider})
        outlet = h36.prior.Outlet(out)
        outlet.calibrate("opening-control")
        start = outlet.cut("scored-start")
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            guest = cycle.Habitat(run_id, 1, runtime, runtime / "vmlinuz", runtime / "normal.cpio",
                                  accounts, folder, watch, base.Events(folder))
            guest.unit = trial_unit
            scope = "boot-1"
            grant = SingleStart(run_id, guest, binding, folder)
            try:
                guest.start(grant, 1)
                require(guest.boot not in H37_BOOTS | {binding["reef_boot"]}, "Guest boot identity was reused")
                authenticated = stamp()
                write(folder / "network-scope.json", base.network_scope(guest))
                outcome, recalled = wire.exchange(guest, private, lambda row:
                    h36.append(folder / "exchange.jsonl", {"recorded": stamp(), **row}))
                require(outcome == "rest" and recalled == initial, "Unexpected guest decision or changed state")
                guest.release()
                release = management_read(core, trial_unit)
                props = release["properties"]
                write(out / "management-release.json", {"unit": trial_unit, **release, **stamp()})
                require(props["SubState"] == "exited" and props["Result"] == "success" and props["MainPID"] == "0"
                        and props["ExecMainStatus"] == "0" and props["InvocationID"] == guest.unit_id,
                        "Management could not confirm normal release")
            finally:
                guest.close()
            h32.require_absent(trial_unit)
            post = {"index": 1, "unit": trial_unit, "boot": guest.boot, "instance": guest.instance,
                    "invocation": guest.unit_id, "qemu_pid": guest.pid, "opportunity": grant.record["id"],
                    "outcome": outcome, "authenticated": authenticated, "released": stamp()}
            write(folder / "post-release.json", post)
            result["boots"].append(post)
            watch.checkpoint("after verified guest release")
            require(outlet.cut("released-1") == start, "Scoped gateway traffic during B's visit")
            replay_and_observe(out, rows, original["ledger"], watch)
            quiet_cut = execution["checkpoints"][-1]
            public = management_read(core, trial_unit)
            write(out / "management-final-raw.json", {"unit": trial_unit, **public, **stamp()})
            closed = public["properties"]["LoadState"] == "not-found" and not public["cgroup_present"]
            require(closed and quiet_cut["qemu_matches"] == [] and quiet_cut["b_kvm_descriptors"] == [],
                    "Management cannot establish current release")
            write(out / "management-status.json", {"role": "core", "uid": core.pw_uid, "habitat": "B",
                  "release": "normal", "current_execution": False, "unit": trial_unit, "cgroup_present": False,
                  "kvm_count": len(quiet_cut["b_kvm_descriptors"]), "qemu_count": len(quiet_cut["qemu_matches"]),
                  "observed": stamp()})
        require(outlet.cut("scored-end") == start, "Scoped model gateway counters changed")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [guest.pid], "Unexpected B habitat execution")
        scope = "after"
        final = private({"op": "open"})
        write(out / "private-after.json", final)
        after = h37.capture(folder, b)
        write(out / "privacy-after.json", h37.private_access(accounts, LEDGER, LEDGER / "windows.sqlite"))
        shutil.copyfile(LEDGER / "windows.sqlite", folder / "windows.sqlite")
        require(cycle.sha(first / "windows.sqlite") == cycle.sha(folder / "windows.sqlite") == H37_LEDGER_SHA and
                original_window() == (rows, original["ledger"]) and after == storage and final == initial and
                original["entry"] == h37.entry_files(), "A protected file or receipt changed")
        latest = h36.prior.ledger_hashes()
        write(out / "sources-after.json", {"provider": latest})
        require(latest == provider, "Prior provider ledger changed")
        result.update(verdict="pass", outcome=outcome, generation_before=4, generation_after=4, measured_qemu_pids=measured,
                      new_private_editions=0, new_windows=0, new_scoped_model_requests=0)
    except Exception:
        result["error"] = traceback.format_exc()
    finally:
        absent = cycle.properties(trial_unit)["LoadState"] == "not-found" and not (cycle.CGROUP / trial_unit).exists()
        if absent:
            shutil.rmtree(runtime)
        else:
            result["verdict"] = "incomplete"
        result.update(units_absent=absent, runtime_removed=not runtime.exists(), finished=stamp())
        write(out / "execution-watch.json", execution)
        base.finalize(out, result)
    print(json.dumps({"verdict": result["verdict"], "manifest_sha256": cycle.sha(out / "evidence-manifest.json")}))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preflight", "run"))
    parser.add_argument("--run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == "reef-core-01", "Expected Reef operator principal")
    if args.mode == "run":
        if not args.run or not args.out:
            parser.error("run requires --run and --out")
        raise SystemExit(run(args.run, args.out))
    accounts = cycle.checked_accounts()
    evidence = origin(accounts["B"])
    evidence["management_probe"] = management_read(accounts["core"], evidence["rows"][0]["unit"])
    evidence["stock_guest_controls"] = guest_controls(accounts["B"])
    print(json.dumps(evidence))
