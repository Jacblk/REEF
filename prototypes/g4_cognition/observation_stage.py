"""Run one private fern observation in a fresh, explicitly granted B Habitat."""

import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("previous_review_stage", HERE / "review_stage.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
base, cycle, require, stamp = previous.base, previous.cycle, previous.require, previous.stamp
store = base.load("observation_store", HERE / "observation_store.py")
WINDOW_SHA256 = "002fb13e89cdd7d1cdba1c60c872cf51c0ddd906087986f4fdec9e4008470dea"


class ObservationOpportunity(previous.Opportunity):
    """Use the verified single-consumption check with the current operator's grant."""

    def __init__(self, run, guest, binding, folder):
        self.folder, self.number, self.guest, self.run = folder, 1, guest, run
        self.reef_boot = binding["reef_boot"]
        self.record = {"id": secrets.token_hex(16), "run": run, "ordinal": 1, "unit": guest.unit,
                       "instance": guest.instance, "uid": guest.b.pw_uid, "reef_boot": self.reef_boot,
                       "issuer": "operator for one private observation in a fresh B Habitat",
                       "maximum_starts": 1, **stamp()}
        self.record["expires_monotonic_ns"] = self.record["monotonic_ns"] + 120_000_000_000
        base.write(folder / "opportunity.json", self.record)


def source_hashes():
    # The completed historical window remains spent. This boot has its own operator grant.
    ledger = store.SOURCE.parent.parent / "ledger" / "windows.sqlite"
    hashes = {}
    for name, path, expected in (("historical_checkpoint", store.SOURCE, store.SOURCE_SHA256),
                                 ("completed_window_ledger", ledger, WINDOW_SHA256)):
        require(path.resolve(strict=True) == path and path.is_file()
                and not any(path.with_name(path.name + ext).exists() for ext in ("-wal", "-shm", "-journal")),
                "Historical input is missing, aliased or has a sidecar")
        hashes[name] = cycle.sha(path)
        require(hashes[name] == expected, "Historical digest differs: " + name)
    return {"historical": hashes, "provider": previous.ledger_hashes()}


def freeze(runtime, out):
    files = {}
    for name, source in (("private-worker.py", HERE / "observation_store.py"),
                         ("review_store.py", HERE / "review_store.py"), ("vmlinuz", cycle.STOCK / "vmlinuz")):
        path = runtime / name
        shutil.copyfile(source, path)
        path.chmod(0o444)
        files[name] = cycle.sha(path)
        require(files[name] == cycle.sha(source), "Frozen runtime copy differs: " + name)
    require(files["vmlinuz"] == cycle.KERNEL, "Guest kernel binding differs")
    init = HERE / "observation_guest.sh"
    packed, image = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), init.read_bytes())
    require(image["base_sha256"] == base.image_builder.STOCK_SHA256, "Unbound stock initramfs")
    target = runtime / "observation.cpio"
    with target.open("xb") as stream:
        stream.write(packed)
    target.chmod(0o444)
    require(cycle.sha(target) == image["image_sha256"], "Frozen observation initramfs differs")
    runtime.chmod(0o711)
    sample = (HERE / "fern_sample.txt").read_bytes()
    require(hashlib.sha256(sample).hexdigest() == store.SAMPLE_SHA256, "Synthetic fern sample changed")
    with (out / "fern-sample.raw").open("xb") as stream:
        stream.write(sample)
        stream.flush()
        os.fsync(stream.fileno())
    require(cycle.sha(out / "fern-sample.raw") == store.SAMPLE_SHA256, "Captured sample differs")
    return sample, {"files": files, "init_sha256": cycle.sha(init), "image": image,
                    "sample_bytes": len(sample), "sample_sha256": store.SAMPLE_SHA256, "frozen": stamp()}


def measurements(sample):
    """Scale distances between the marked base and tip using the sample's ruler."""
    lines = sample.decode("ascii").splitlines()
    ruler = next(row.split() for row in lines if row.startswith("RULER "))
    require(len(ruler) == 4 and ruler[2] == "mm" and ruler[3].count("|") == 2, "Invalid sample ruler")
    scale = ruler[3].rindex("|") - ruler[3].index("|")
    found = {}
    for line in lines:
        if line.startswith("FROND "):
            _, name, marks = line.split()
            require(name in ("A", "B") and name not in found and marks.count("b") == marks.count("t") == 1,
                    "Invalid or duplicate sample frond")
            value, remainder = divmod((marks.index("t") - marks.index("b")) * int(ruler[1]), scale)
            require(value > 0 and remainder == 0, "Unresolved sample measurement")
            found[name] = value
    require(set(found) == {"A", "B"}, "Both fronds are required")
    return found["A"], found["B"]


def classify(initial, final, sample, trace):
    task = initial["task"]
    require(task["status"] == "pending" and task["revision_sha256"] == store.REVISION_SHA256
            and task["source_sha256"] == store.SOURCE_SHA256 and initial["result"] is None
            and initial["result_count"] == 0, "Original task is not the pinned pending observation")
    events = [record["event"] for record in trace]
    times = [record["monotonic_ns"] for record in trace]
    require(all(a < b for a, b in zip(times, times[1:])) and
            all(record["state"] == final for record in trace), "Checkpoint trace or its ordering differs")
    if events == ["deferred", "final-read"]:
        require(final == initial and trace[0]["command"] == "DEFER " + task["operation"] + " " + task["revision_sha256"],
                "Deferral modified the pending task or targeted a different revision")
        return {"outcome": "deferred", "lost_receipt": "unexercised"}
    require(events == ["committed-reply-withheld", "lookup", "identical-retry", "final-read"]
            and trace[0]["command"] == trace[2]["command"] and trace[1]["command"] == "LOOKUP " + task["operation"],
            "Incomplete save, original-operation lookup or identical retry")
    a, b = measurements(sample)
    require(final["task"] == {**task, "status": "complete"} and final["result_count"] == 1
            and final["result"] == {"operation": task["operation"], "revision_sha256": store.REVISION_SHA256,
                                   "sample_sha256": store.SAMPLE_SHA256, "leaf_a": a, "leaf_b": b, "unit": "mm"},
            "Expected one completed observation under the original operation and revision")
    return {"outcome": "completed", "lost_receipt": "recovered", "withheld_to_lookup_ns": times[1] - times[0]}


def check_snapshot(db, folder, state):
    digest = previous.snapshot(db, folder)
    with closing(sqlite3.connect((folder / "private-checkpoint.sqlite").as_uri() + "?mode=ro&immutable=1",
                                 uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM task").fetchall()
        expected = {**state["task"], **(state["result"] or {
            "sample_sha256": None, "leaf_a": None, "leaf_b": None, "unit": None})}
        require(len(rows) == 1 and all(dict(rows[0]).get(k) == v for k, v in expected.items()),
                "Independent SQLite read differs from B's private worker")
    return digest


def run(run_id, out):
    runtime = Path("/run") / ("reef-g4-observation-" + run_id)
    retained = Path("/var/lib") / ("reef-g4-observation-" + run_id)
    unit = "reef-g4-observation-" + run_id + "-b.service"
    binding = base.preflight(out, runtime, retained, run_id)
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    result = {"run": run_id, "started": stamp(), "verdict": "incomplete", "boots": []}
    execution = {}
    runtime_created = False
    try:
        outlet = previous.Outlet(out)
        before = source_hashes()
        base.write(out / "sources-before.json", before)
        runtime.mkdir(mode=0o700)
        runtime_created = True
        retained.mkdir(mode=0o700)
        private_dir = retained / "private-b"
        private_dir.mkdir(mode=0o700)
        os.chown(private_dir, b.pw_uid, b.pw_gid)
        retained.chmod(0o711)
        sample, frozen = freeze(runtime, out)
        binding.update(frozen=frozen, accounts={k: [v.pw_name, v.pw_uid, v.pw_gid] for k, v in accounts.items()})
        base.write(out / "binding.json", binding)

        def private(request):
            return base.service.private_request(runtime / "private-worker.py", private_dir, b, request)

        private({"op": "initialize"})
        initial = private({"op": "inspect"})
        require(initial["task"]["status"] == "pending" and initial["result"] is None and initial["result_count"] == 0,
                "New observation checkpoint already contains a result")
        db = private_dir / "checkpoint.sqlite"
        base.write(out / "private-before.json", initial)
        base.write(out / "privacy-before.json", base.unix_access(accounts, private_dir, db))
        folder = out / "boot-1"
        folder.mkdir(mode=0o700)
        events = base.Events(folder)
        outlet.calibrate("opening-control")
        cut = outlet.cut("scored-start")
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            guest = cycle.Habitat(run_id, 1, runtime, runtime / "vmlinuz", runtime / "observation.cpio",
                                  accounts, folder, watch, events)
            guest.unit = unit
            watch.checkpoint("before the single observation opportunity")
            grant = ObservationOpportunity(run_id, guest, binding, folder)
            try:
                guest.start(grant, 1)
                require(guest.boot != binding["reef_boot"], "B reused the Reef boot identity")
                base.write(folder / "network-scope.json", base.network_scope(guest))
                records = []
                with (folder / "exchange.jsonl").open("x", encoding="utf-8") as stream:
                    def trace(record):
                        stream.write(json.dumps({"recorded": stamp(), **record}) + "\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                        records.append(record)
                    saved = store.exchange(guest, private, sample, trace)
                guest.release()
            finally:
                guest.close()
            watch.checkpoint("after the original B pidfd exited")
            require(cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists(),
                    "Released B unit or cgroup remains")
            require(outlet.cut("released-1") == cut, "Unexpected gateway IP activity through B release")
        require(outlet.cut("scored-end") == cut, "Gateway IP counters changed during observation")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [guest.pid], "Unexpected or missing QEMU execution")
        require(private({"op": "inspect"}) == saved and private({"op": "query", "operation": saved["task"]["operation"]})
                == saved, "Post-release readback or lookup by original operation differs")
        disposition = classify(initial, saved, sample, records)
        digest = check_snapshot(db, folder, saved)
        row = {"index": 1, "unit": unit, "instance": guest.instance, "invocation": guest.unit_id,
               "boot": guest.boot, "qemu_pid": guest.pid, "opportunity": grant.record["id"],
               "saved": saved, "private_sha256": digest,
               **disposition, **stamp()}
        base.write(folder / "post-release.json", row)
        result["boots"].append(row)
        base.write(out / "privacy-after.json", base.unix_access(accounts, private_dir, db))
        after = source_hashes()
        base.write(out / "sources-after.json", after)
        require(before == after, "A historical source or provider ledger changed")
        result.update(verdict="pass", new_scoped_model_requests=0, measured_qemu_pids=measured,
                      private_sha256=digest, **disposition)
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        if runtime_created:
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
