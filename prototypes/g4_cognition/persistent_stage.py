"""Install B's private continuation once and exercise a later identity-only opening."""

import argparse
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import stat
import subprocess
import tempfile
import time
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("normal_resume", HERE / "resume_stage.py")
resume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resume)
base, cycle, require, stamp = resume.base, resume.cycle, resume.require, resume.stamp
store = base.load("persistent_state", HERE / "persistent_store.py")
REGISTRY = Path("/var/lib/reef-g4-private-state")
B = REGISTRY / "B"
ENTRY = REGISTRY / "entry"
MODULES = ("persistent_store.py", "resume_store.py", "review_store.py")
H34 = Path("/var/lib/reef-g4-resume-47c9249055c04aac96c8df13fbbc1750/private-b/checkpoint.sqlite")
H34_DIGEST = "45ff35f0fb37af935946c6bb4bdad57f9764210335e5fc883ad62f018e8b75fb"
H34_BOOT = "9f588e78-ecba-42ff-bf5a-8d78ca3221ca"


def entry_hashes():
    store.root_directory(ENTRY)
    require(set(p.name for p in ENTRY.iterdir()) == set(MODULES), "Unbound installed entry contents")
    result = {}
    for name in MODULES:
        path = ENTRY / name
        info = path.lstat()
        require(info.st_uid == 0 and info.st_nlink == 1 and info.st_mode == (stat.S_IFREG | 0o444),
                "Unbound installed entry module")
        result[name] = cycle.sha(path)
        require(result[name] == cycle.sha(HERE / name), "Installed entry differs from the staged source")
    return result


def install_entry():
    if not os.path.lexists(ENTRY):
        with tempfile.TemporaryDirectory(prefix=".entry-", dir=REGISTRY) as tmp:
            stage = Path(tmp) / "entry"
            stage.mkdir(mode=0o700)
            for name in MODULES:
                with (stage / name).open("xb") as dest, (HERE / name).open("rb") as src:
                    shutil.copyfileobj(src, dest)
                    dest.flush()
                    os.fchmod(dest.fileno(), 0o444)
                    os.fsync(dest.fileno())
            stage.chmod(0o711)
            store.sync_directory(stage)
            try:
                stage.rename(ENTRY)
            except OSError:
                if not os.path.lexists(ENTRY):
                    raise
            store.sync_directory(REGISTRY)
    return entry_hashes()


def install():
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == "reef-core-01",
            "One-time installation requires the bound Reef identity")
    owner = cycle.checked_accounts()["B"]
    if not REGISTRY.exists():
        REGISTRY.mkdir(mode=0o711)
        REGISTRY.chmod(0o711)
        fd = os.open(REGISTRY.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    require(REGISTRY.resolve(strict=True) == REGISTRY and REGISTRY.stat().st_uid == 0
            and stat.S_IMODE(REGISTRY.stat().st_mode) == 0o711, "Unbound registry")
    installed = install_entry()
    record = store.install(B, H34, H34_DIGEST, owner.pw_uid, owner.pw_gid)
    print(json.dumps({"installation": record, "entry": installed, "source_sha256": cycle.sha(H34), "reef_boot":
                     base.BOOT.read_text().strip(), **stamp()}))


def freeze(runtime):
    kernel = runtime / "vmlinuz"
    shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
    kernel.chmod(0o444)
    files = {"vmlinuz": cycle.sha(kernel), **entry_hashes()}
    require(files["vmlinuz"] == cycle.KERNEL, "Unbound guest kernel")
    init = HERE / "resume_guest.sh"
    image, report = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), init.read_bytes())
    require(report["base_sha256"] == base.image_builder.STOCK_SHA256, "Unbound stock initramfs")
    target = runtime / "resume.cpio"
    target.write_bytes(image)
    target.chmod(0o444)
    require(cycle.sha(target) == report["image_sha256"] and cycle.sha(init) == report["init_sha256"],
            "Frozen guest differs")
    runtime.chmod(0o711)
    return {"files": files, "image": report, "protocol_sha256": cycle.sha(HERE / "resume_protocol.py")}


def launch_worker(program, role_dir, owner, request):
    argv = ["/usr/bin/python3", "-I", "-B", str(program), "private"]
    if role_dir is not None:
        argv.append(str(role_dir))
    started = stamp()
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          cwd="/", user=owner.pw_uid, group=owner.pw_gid, extra_groups=[], umask=0o077,
                          env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}) as proc:
        try:
            stdout, stderr = proc.communicate(json.dumps(request).encode("ascii"), timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
        require(proc.returncode == 0, "Private worker failed: " + stderr.decode(errors="replace")[-800:])
        return {"request": request, "reply": json.loads(stdout), "pid": proc.pid, "uid": owner.pw_uid,
                "argv": argv, "started": started, "returncode": proc.returncode, "realtime_ns": time.time_ns(),
                **stamp()}


def stale_control(folder, runtime, worker, owner, state, current_sha256):
    folder.mkdir(mode=0o700)
    isolated = runtime / "B"
    db = isolated / "private" / "checkpoint.sqlite"
    head = isolated / "head.json"
    store.install(isolated, B / "private" / "checkpoint.sqlite", current_sha256, owner.pw_uid, owner.pw_gid)
    require(head.read_bytes() == (B / "head.json").read_bytes(), "Isolated authority differs")
    positive = launch_worker(worker, isolated, owner, {"op": "open"})
    require(positive["reply"] == state, "Isolated copy was unavailable before rollback")
    # Reconstruct the pre-disposition logical state only in the isolated copy.
    with sqlite3.connect(db) as con:
        require(con.execute("DELETE FROM disposition WHERE choice='rest' AND followup IS NULL").rowcount == 1,
                "Expected exactly one existing rest decision")
    with resume.read_only_db(db) as con:
        [(integrity,)] = con.execute("PRAGMA integrity_check")
        [(count,)] = con.execute("SELECT COUNT(*) FROM completion")
        [(decisions,)] = con.execute("SELECT COUNT(*) FROM disposition")
    require((integrity, count, decisions) == ("ok", 1, 0), "Old copy is not a valid pre-disposition record")
    probe = """import hashlib,json,os,sqlite3,sys
from pathlib import Path
db=Path(sys.argv[1])
with sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True) as con:
    rows=con.execute('SELECT operation FROM completion').fetchall()
    choices=con.execute('SELECT choice FROM disposition').fetchall()
print(json.dumps(dict(uid=os.geteuid(),groups=os.getgroups(),operations=rows,choices=choices,
                      sha256=hashlib.sha256(db.read_bytes()).hexdigest())))
"""
    readable = cycle.as_role(owner, probe, db)
    shutil.copyfile(db, folder / "old-before.sqlite")
    db_before, head_before = cycle.sha(db), cycle.sha(head)
    require(db_before != current_sha256, "Old copy matches the released state")
    operation = state["task"]["operation"]
    require(readable == {"uid": owner.pw_uid, "groups": [], "operations": [[operation]],
                         "choices": [], "sha256": db_before}, "B cannot read the reconstructed state")
    attempt = {"op": "decide", "operation": operation, "revision_sha256": state["task"]["revision_sha256"],
               "choice": "rest", "followup": None}
    records = []
    for request in ({"op": "open"}, attempt, {"op": "open"}, attempt):
        record = launch_worker(worker, isolated, owner, request)
        records.append(record)
        require(record["reply"] == {"status": "unknown", "writes_paused": True},
                "Old copy allowed an uncorroborated read or write")
        require(cycle.sha(db) == db_before and cycle.sha(head) == head_before and
                set(db.parent.iterdir()) == {db}, "Old-copy probe modified private storage")
    require(len(set(r["pid"] for r in records)) == len(records), "Stale probes reused a process ID")
    shutil.copyfile(db, folder / "old-after.sqlite")
    base.write(folder / "control.json", {"initial": {"integrity": integrity, "completion_count": count,
               "disposition_count": decisions}, "records": records, "positive_open": positive,
               "readable_by_b": readable, "head_before_sha256": head_before,
               "head_after_sha256": cycle.sha(head), "db_before_sha256": db_before, "db_after_sha256": cycle.sha(db)})


def run(run_id, out):
    runtime = Path("/run") / ("reef-g4-persistent-" + run_id)
    admission = base.preflight(out, runtime, Path("/var/lib") / ("reef-g4-persistent-" + run_id), run_id)
    accounts = cycle.checked_accounts()
    owner = accounts["B"]
    unit = "reef-g4-persistent-" + run_id + "-b.service"
    db = B / "private" / "checkpoint.sqlite"
    execution = {}
    result = {"run": run_id, "started": stamp(), "verdict": "incomplete", "boots": []}
    runtime.mkdir(mode=0o700)
    try:
        outlet = resume.previous.Outlet(out)
        provider = resume.previous.ledger_hashes()
        base.write(out / "sources-before.json", {"provider": provider})
        admission.update(frozen=freeze(runtime), role="B", role_directory=str(B),
                         accounts={k: [a.pw_name, a.pw_uid, a.pw_gid] for k, a in accounts.items()})
        base.write(out / "binding.json", admission)
        worker = ENTRY / "persistent_store.py"
        before = out / "before"
        before.mkdir(mode=0o700)
        first = resume.previous.snapshot(db, before)
        shutil.copyfile(B / "head.json", out / "registry-head.json")
        head = cycle.sha(out / "registry-head.json")
        roles = base.unix_access(accounts, db.parent, db)
        base.write(out / "privacy-before.json", roles)
        def private(request):
            record = launch_worker(worker, None, owner, request)
            with (out / "private-workers.jsonl").open("a", encoding="utf8") as stream:
                stream.write(json.dumps(record) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            return record["reply"]

        initial = private({"op": "open"})
        require(initial["status"] == "ready" and initial["result_count"] == 1
                and initial["disposition"] == {"choice": "rest", "followup": None},
                "Installed state lacks the released rest decision")
        base.write(out / "private-before.json", initial)
        stale_control(out / "stale", runtime, worker, owner, initial, first)
        folder = out / "boot-1"
        folder.mkdir(mode=0o700)
        outlet.calibrate("opening-control")
        scored = outlet.cut("scored-start")
        with base.HabitatWatch(owner.pw_uid, execution) as watch:
            guest = cycle.Habitat(run_id, 1, runtime, runtime / "vmlinuz", runtime / "resume.cpio",
                                  accounts, folder, watch, base.Events(folder))
            guest.unit = unit
            watch.checkpoint("before single persistent-state opportunity")
            grant = resume.ResumeOpportunity(run_id, guest, admission, folder)
            try:
                guest.start(grant, 1)
                require(guest.boot not in (admission["reef_boot"], H34_BOOT), "Reused boot identity")
                base.write(folder / "network-scope.json", base.network_scope(guest))
                with (folder / "exchange.jsonl").open("x", encoding="utf8") as stream:
                    def trace(record):
                        stream.write(json.dumps({"recorded": stamp(), **record}) + "\n")
                        stream.flush()
                        os.fsync(stream.fileno())

                    saved = resume.protocol.exchange(guest, private, trace)
                guest.release()
            finally:
                guest.close()
            watch.checkpoint("after original B pidfd exit")
            require(cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists(),
                    "Released unit or cgroup still present")
            require(outlet.cut("released-1") == scored, "IP activity before release")
        require(outlet.cut("scored-end") == scored, "IP activity during scored window")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [guest.pid], "Unexpected QEMU execution")
        final = private({"op": "open"})
        require(initial == saved == final, "Private state changed")
        digest = resume.capture_snapshot(db, folder, saved)
        require(digest == first and cycle.sha(B / "head.json") == head and
                all(admission["frozen"]["files"][name] == value for name, value in entry_hashes().items()),
                "Durable entry, head or checkpoint changed")
        frames = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        verbs = Counter(e["line"].split()[2] for e in frames
                        if e["event"] == "from_guest" and e["line"].startswith("G4 REQ "))
        require(verbs == {"OPEN": 1, "LOOKUP": 2, "READ_DECISION": 2}, "Unexpected guest request")
        row = {"index": 1, "unit": unit, "instance": guest.instance, "invocation": guest.unit_id,
               "boot": guest.boot, "qemu_pid": guest.pid, "opportunity": grant.record["id"],
               "private_sha256": digest, "saved": saved, "guest_requests": dict(verbs), **stamp()}
        base.write(folder / "post-release.json", row)
        base.write(out / "privacy-after.json", base.unix_access(accounts, db.parent, db))
        after = resume.previous.ledger_hashes()
        base.write(out / "sources-after.json", {"provider": after})
        require(after == provider, "Historical model ledger changed")
        result.update(verdict="pass", boots=[row], outcome=saved["disposition"]["choice"],
                      measured_qemu_pids=measured, new_scoped_model_requests=0, new_disposition_writes=0,
                      new_observation_results=0, private_sha256=digest)
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        absent = cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists()
        if absent:
            shutil.rmtree(runtime)
        else:
            result["verdict"] = "incomplete"
        result.update(runtime_removed=not runtime.exists(), unit_absent=absent, finished=stamp())
        base.write(out / "execution-watch.json", execution)
        base.finalize(out, result)
    print(json.dumps({"verdict": result["verdict"], "manifest_sha256": cycle.sha(out / "evidence-manifest.json")}))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--install", action="store_true")
    action.add_argument("--run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.install:
        if args.out:
            parser.error("--out applies to --run")
        install()
    elif not args.out:
        parser.error("--run requires --out")
    else:
        raise SystemExit(run(args.run, args.out))
