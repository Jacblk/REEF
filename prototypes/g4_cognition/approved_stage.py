"""Execute the one approved DeepSeek operation from B's normal Habitat on Reef."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("t24_base", HERE / "run_stage.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
cycle, require, stamp = base.cycle, base.require, base.stamp
provider = base.load("t24_deepseek", HERE / "deepseek_call.py")
store = base.load("t24_approved_checkpoint", HERE / "approved_checkpoint.py")
SOURCE = Path("/var/lib/reef-t24-9bfa692368604b488512ea1b450c6d42/missing-budget")
# This authorization has a single exclusive ledger even if an operator changes the run ID.
GRANT = Path("/var/lib/reef-t24-deepseek-fern-grant-v1")


def run(args):
    run, out = args.run, args.out
    runtime = Path("/run") / ("reef-t24-" + run)
    retained = Path("/var/lib") / ("reef-t24-" + run)
    binding = base.preflight(out, runtime, retained, run)
    require(not GRANT.exists() and not GRANT.is_symlink(), "Approval ledger already exists; reconcile it offline")
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    with os.fdopen(args.key_fd, "rb") as stream:
        key = stream.readline(2049).strip().decode("ascii")
    require(re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", key), "Missing or malformed credential")
    result = {"run": run, "started": stamp(), "verdict": "incomplete"}
    execution = {}
    runtime_created = False
    ledger_created = False
    unit = f"reef-g4-t24-{run}-1-b.service"
    try:
        runtime.mkdir(mode=0o700)
        runtime_created = True
        retained.mkdir(mode=0o700)
        private_dir = retained / "approved"
        private_dir.mkdir(mode=0o700)
        os.chown(private_dir, b.pw_uid, b.pw_gid)
        retained.chmod(0o711)
        worker = runtime / "private-worker.py"
        shutil.copyfile(HERE / "approved_checkpoint.py", worker)
        kernel = runtime / "vmlinuz"
        shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
        source = HERE / "approved_init.sh"
        image = runtime / "approved.cpio"
        packed, image_report = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(),
                                                                source.read_bytes())
        require(image_report["base_sha256"] == base.image_builder.STOCK_SHA256, "Unexpected stock image")
        with image.open("xb") as dest:
            dest.write(packed)
        for path in (worker, kernel, image):
            path.chmod(0o444)
        runtime.chmod(0o711)
        require(cycle.sha(image) == image_report["image_sha256"] and cycle.sha(kernel) == cycle.KERNEL and
                cycle.sha(worker) == cycle.sha(HERE / "approved_checkpoint.py"), "Frozen runtime differs")
        def read_original():
            return base.service.private_request(worker, SOURCE, b, {"op": "source"})
        def private(request):
            return base.service.private_request(worker, private_dir, b, request)
        original = read_original()
        private({"op": "initialize", "note": original["note"]})
        database = private_dir / "checkpoint.sqlite"
        base.write(out / "privacy-before.json", base.unix_access(accounts, private_dir, database))
        binding.update(image=image_report, original_sha256=original["original_sha256"], note_sha256=store.NOTE_DIGEST,
                       grant_path=str(GRANT), guest_source_sha256=cycle.sha(source), kernel_sha256=cycle.sha(kernel),
                       accounts={k: [a.pw_name, a.pw_uid, a.pw_gid] for k, a in accounts.items()})
        base.write(out / "binding.json", binding)
        def submit(op, note):
            nonlocal ledger_created
            # mkdir is the grant-level interlock; a fresh trial cannot spend the approval again.
            GRANT.mkdir(mode=0o700)
            ledger_created = True
            parent = os.open(GRANT.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
            return provider.submit_once(GRANT, op, note, key)
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            watch.checkpoint("before approved B bootstrap")
            guest = cycle.Habitat(run, 1, runtime, kernel, image, accounts, out, watch, base.Events(out))
            guest.unit = unit
            try:
                guest.start(base.Bootstrap("approved", 0, unit, out), 0)
                require(guest.boot != binding["reef_boot"], "Guest identity equals Reef")
                base.write(out / "network-scope.json", base.network_scope(guest))
                saved, response = store.ask(guest, private, submit)
                guest.release()
            finally:
                guest.close()
            watch.checkpoint("after approved B exit")
        pids = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and pids == [guest.pid], "Wrong measured normal B execution count")
        require(private({"op": "inspect"})["saved"] == saved and read_original() == original,
                "Post-release private save or original note differs")
        base.write(out / "privacy-after.json", base.unix_access(accounts, private_dir, database))
        archive = out / "private-checkpoint.sqlite"
        shutil.copyfile(database, archive)
        require(cycle.sha(database) == cycle.sha(archive), "Private checkpoint copy differs")
        result.update(guest_boot=guest.boot, qemu_pid=guest.pid, unit=unit, invocation=guest.unit_id,
                      original_sha256=original["original_sha256"], private_database=str(database),
                      private_sha256=cycle.sha(database), operation=saved["operation"], state=saved["state"],
                      candidate_sha256=store.digest(saved["candidate"]) if saved["candidate"] is not None else None,
                      usage=response.get("usage"), verdict="pass" if saved["state"] == "candidate" else "unknown")
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        if ledger_created:
            shutil.copytree(GRANT, out / "provider")
        absent = cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists()
        result["unit_absent"] = absent
        if not absent:
            result["verdict"] = "incomplete"
        elif runtime_created:
            shutil.rmtree(runtime)
        result["finished"] = stamp()
        base.write(out / "execution-watch.json", execution)
        base.finalize(out, result)
    print(json.dumps({"verdict": result["verdict"], "manifest_sha256": cycle.sha(out / "evidence-manifest.json")}))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key-fd", type=int, default=0)
    os.umask(0o077)
    raise SystemExit(run(parser.parse_args()))
