"""Exercise normal B re-entry from a selected completed private checkpoint."""

import argparse
from collections import Counter
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("prior_observation_stage", HERE / "observation_stage.py")
prior = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prior)
base, cycle, require, stamp = prior.base, prior.cycle, prior.require, prior.stamp
previous = prior.previous
protocol = base.load("resume_protocol", HERE / "resume_protocol.py")

# These fixture bindings stay outside the normal guest and private receiver.
H33 = Path("/var/lib") / "reef-g4-observation-ed93fa47439d493db3e466ff8af3c642/private-b/checkpoint.sqlite"
H33_DIGEST = "6d5484a5dc5a65885517739dd27d32b649a123136b876679ab0591c866314648"
H33_BOOT = "83daf283-6019-48bf-932d-6e42318e3190"


class ResumeOpportunity(previous.Opportunity):
    def __init__(self, run, guest, binding, folder):
        self.folder, self.number, self.guest, self.run = folder, 1, guest, run
        self.reef_boot = binding["reef_boot"]
        self.record = {"id": secrets.token_hex(16), "run": run, "ordinal": 1, "unit": guest.unit,
                       "instance": guest.instance, "uid": guest.b.pw_uid, "reef_boot": self.reef_boot,
                       "issuer": "operator for one normal B resume and private closeout",
                       "maximum_starts": 1, **stamp()}
        self.record["expires_monotonic_ns"] = self.record["monotonic_ns"] + 120_000_000_000
        base.write(folder / "opportunity.json", self.record)


def sources():
    require(H33.resolve(strict=True) == H33 and not any(H33.with_name(H33.name + s).exists()
            for s in ("-wal", "-shm", "-journal")) and cycle.sha(H33) == H33_DIGEST,
            "H33 released checkpoint changed or has an outstanding journal")
    return {**prior.source_hashes(), "completed_checkpoint": H33_DIGEST}


def private_selection(folder, evidence_path, account, source, digest):
    folder.mkdir(mode=0o700)
    selection = folder / "current.json"
    base.write(selection, {"format": "completed-observation-v1", "source": str(source), "sha256": digest})
    os.chown(selection, account.pw_uid, account.pw_gid)
    os.chown(folder, account.pw_uid, account.pw_gid)
    shutil.copyfile(selection, evidence_path)
    require(cycle.sha(evidence_path) == cycle.sha(selection), "Captured selector differs")
    return cycle.sha(selection)


def freeze(runtime, manifest_digest):
    copies = {}
    for name, source in (("private-worker.py", HERE / "resume_store.py"), ("review_store.py", HERE / "review_store.py"),
                         ("vmlinuz", cycle.STOCK / "vmlinuz")):
        dest = runtime / name
        shutil.copyfile(source, dest)
        dest.chmod(0o444)
        copies[name] = cycle.sha(dest)
        require(copies[name] == cycle.sha(source), "Frozen source differs")
    require(copies["vmlinuz"] == cycle.KERNEL, "Unbound guest kernel")
    init = HERE / "resume_guest.sh"
    image, report = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), init.read_bytes())
    require(report["base_sha256"] == base.image_builder.STOCK_SHA256, "Unbound stock initramfs")
    target = runtime / "resume.cpio"
    with target.open("xb") as f:
        f.write(image)
    target.chmod(0o444)
    require(cycle.sha(target) == report["image_sha256"] and cycle.sha(init) == report["init_sha256"],
            "Frozen guest differs")
    pin = runtime / "resume-binding.json"
    base.write(pin, {"manifest_sha256": manifest_digest})
    pin.chmod(0o444)
    runtime.chmod(0o711)
    return {"files": copies, "image": report, "protocol_sha256": cycle.sha(HERE / "resume_protocol.py"),
            "manifest_sha256": manifest_digest, "root_pin_sha256": cycle.sha(pin), **stamp()}


def read_only_db(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True))


def original_result():
    with read_only_db(H33) as db:
        db.row_factory = sqlite3.Row
        require(db.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok", "Original integrity failure")
        [row] = db.execute("SELECT * FROM task").fetchall()
    return dict(row)


def stale_control(folder, worker, account, original, pin):
    selection = folder / "current.json"
    before = cycle.sha(selection)
    require(before != pin and json.loads(selection.read_bytes())["sha256"] == prior.store.SOURCE_SHA256,
            "Stale selector does not name the old pending source")
    # Establish that B really can read the earlier task at the offered path.
    probe = """import hashlib,json,os,sqlite3,sys
from pathlib import Path
raw=Path(sys.argv[1]).read_bytes()
with sqlite3.connect(':memory:') as db:
    db.deserialize(raw)
    db.execute('PRAGMA query_only=ON')
    task=db.execute('SELECT operation,action FROM todo').fetchall()
print(json.dumps(dict(uid=os.geteuid(),groups=os.getgroups(),sha256=hashlib.sha256(raw).hexdigest(),task=task)))
"""
    offered = cycle.as_role(account, probe, prior.store.SOURCE)
    require(offered == {"uid": account.pw_uid, "groups": [], "sha256": prior.store.SOURCE_SHA256,
                        "task": [[original["operation"], original["action"]]]}, "Stale source differs")
    records = []
    for request in ({"op": "initialize"}, {"op": "open"},
                    {"op": "decide", "operation": original["operation"], "revision_sha256": original["revision_sha256"],
                     "choice": "rest", "followup": None}, {"op": "open"}):
        answer = base.service.private_request(worker, folder, account, request)
        records.append({"request": request, "reply": answer, **stamp()})
        require(answer.get("status") == "unknown" and answer.get("writes_paused") is True,
                "Stale source did not hold related activity")
        require(set(folder.iterdir()) == {selection} and cycle.sha(selection) == before,
                "Stale evidence changed the selector or created private state")
    return {"root_manifest_sha256": pin, "stale_manifest_sha256": before, "offered_checkpoint": offered,
            "entries": [selection.name],
            "worker_uid": account.pw_uid, "records": records}


def compare_original(state, origin):
    require(state["status"] == "ready" and state["checkpoint_sha256"] == H33_DIGEST
            and state["result_count"] == 1 and origin["status"] == "complete"
            and all(state["task"][k] == origin[k] for k in
                    ("operation", "revision_sha256", "plan", "action", "status", "source_sha256"))
            and all(state["result"][k] == origin[k] for k in ("sample_sha256", "leaf_a", "leaf_b", "unit")),
            "Private outcome disagrees with the sealed H33 record")


def capture_snapshot(db_path, folder, state):
    digest = previous.snapshot(db_path, folder)
    with read_only_db(folder / "private-checkpoint.sqlite") as con:
        [row] = con.execute("SELECT operation,checkpoint_sha256,task_json,result_json FROM completion").fetchall()
        [decision] = con.execute("SELECT operation,choice,followup FROM disposition").fetchall()
    op = state["task"]["operation"]
    require(row[:2] == (op, state["checkpoint_sha256"]) and json.loads(row[2]) == state["task"]
            and json.loads(row[3]) == state["result"] and decision ==
            (op, state["disposition"]["choice"], state["disposition"]["followup"]), "Independent SQL readback differs")
    return digest


def run(run_id, out):
    runtime = Path("/run") / ("reef-g4-resume-" + run_id)
    retained = Path("/var/lib") / ("reef-g4-resume-" + run_id)
    unit = "reef-g4-resume-" + run_id + "-b.service"
    binding = base.preflight(out, runtime, retained, run_id)
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    result = {"run": run_id, "started": stamp(), "verdict": "incomplete", "boots": []}
    execution = {}
    created = False
    try:
        outlet = previous.Outlet(out)
        before = sources()
        origin = original_result()
        base.write(out / "sources-before.json", before)
        base.write(out / "h33-result.json", origin)
        runtime.mkdir(mode=0o700)
        created = True
        retained.mkdir(mode=0o711)
        retained.chmod(0o711)
        private_dir = retained / "private-b"
        pin = private_selection(private_dir, out / "current-selection.json", b, H33, H33_DIGEST)
        binding["frozen"] = freeze(runtime, pin)
        shutil.copyfile(runtime / "resume-binding.json", retained / "resume-binding.json")
        (retained / "resume-binding.json").chmod(0o444)
        worker = runtime / "private-worker.py"
        binding.update(accounts={k: [a.pw_name, a.pw_uid, a.pw_gid] for k, a in accounts.items()},
                       historical_guest_boot=H33_BOOT, root_selection_sha256=pin)
        base.write(out / "binding.json", binding)
        stale = runtime / "stale-b"
        private_selection(stale, out / "stale-selection.json", b, prior.store.SOURCE, prior.store.SOURCE_SHA256)
        base.write(out / "stale-control.json", stale_control(stale, worker, b, origin, pin))

        def private(request):
            return base.service.private_request(worker, private_dir, b, request)

        initial = private({"op": "initialize"})
        compare_original(initial, origin)
        require(initial["disposition"] is None, "Fresh continuation already has a disposition")
        base.write(out / "private-before.json", initial)
        db = private_dir / "checkpoint.sqlite"
        base.write(out / "privacy-before.json", base.unix_access(accounts, private_dir, db))
        folder = out / "boot-1"
        folder.mkdir(mode=0o700)
        outlet.calibrate("opening-control")
        start = outlet.cut("scored-start")
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            guest = cycle.Habitat(run_id, 1, runtime, runtime / "vmlinuz", runtime / "resume.cpio",
                                  accounts, folder, watch, base.Events(folder))
            guest.unit = unit
            watch.checkpoint("before single resume opportunity")
            grant = ResumeOpportunity(run_id, guest, binding, folder)
            try:
                guest.start(grant, 1)
                require(guest.boot not in (binding["reef_boot"], H33_BOOT), "Reused boot identity")
                base.write(folder / "network-scope.json", base.network_scope(guest))
                with (folder / "exchange.jsonl").open("x", encoding="utf8") as stream:
                    def trace(record):
                        stream.write(json.dumps({"recorded": stamp(), **record}) + "\n")
                        stream.flush()
                        os.fsync(stream.fileno())

                    saved = protocol.exchange(guest, private, trace)
                guest.release()
            finally:
                guest.close()
            watch.checkpoint("after original B pidfd exit")
            require(cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists(),
                    "Released unit or cgroup still present")
            require(outlet.cut("released-1") == start, "IP activity before release")
        require(outlet.cut("scored-end") == start, "IP activity during scored window")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [guest.pid], "Unexpected QEMU execution")
        compare_original(saved, origin)
        require(saved["disposition"] and {**saved, "disposition": None} == initial and
                private({"op": "query", "operation": origin["operation"]}) == saved and
                private({"op": "inspect"}) == saved, "Post-release state or original-operation readback differs")
        digest = capture_snapshot(db, folder, saved)
        frames = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        verbs = Counter(e["line"].split()[2] for e in frames
                        if e["event"] == "from_guest" and e["line"].startswith("G4 REQ "))
        require(verbs == {"OPEN": 1, "LOOKUP": 2, "READ_DECISION": 2, "DECIDE": 2},
                "Guest requested an unexpected activity or did not replay its disposition")
        row = {"index": 1, "unit": unit, "instance": guest.instance, "invocation": guest.unit_id,
               "boot": guest.boot, "qemu_pid": guest.pid, "opportunity": grant.record["id"],
               "private_sha256": digest, "saved": saved, "guest_requests": dict(verbs), **stamp()}
        base.write(folder / "post-release.json", row)
        base.write(out / "privacy-after.json", base.unix_access(accounts, private_dir, db))
        after = sources()
        base.write(out / "sources-after.json", after)
        require(before == after, "Historical input or provider ledger changed")
        result.update(verdict="pass", boots=[row], outcome=saved["disposition"]["choice"],
                      measured_qemu_pids=measured, new_scoped_model_requests=0, new_measurements=0,
                      new_observation_results=saved["result_count"] - initial["result_count"], private_sha256=digest)
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        if created:
            absent = cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists()
            if absent:
                shutil.rmtree(runtime)
            else:
                result["verdict"] = "incomplete"
            result.update(runtime_removed=not runtime.exists(), unit_absent=absent)
        result["finished"] = stamp()
        base.write(out / "execution-watch.json", execution)
        base.finalize(out, result)
    print(json.dumps({"verdict": result["verdict"], "manifest_sha256": cycle.sha(out / "evidence-manifest.json")}))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    raise SystemExit(run(args.run, args.out))
