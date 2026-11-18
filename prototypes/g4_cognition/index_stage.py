"""Offer one sealed text to B, then observe its decision and independent normal re-entry."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import traceback

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("h35_stage", HERE / "persistent_stage.py")
h35 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h35)
base, cycle, require, stamp = h35.base, h35.cycle, h35.require, h35.stamp
prior = h35.resume.previous
store = base.load("current_index", HERE / "index_store.py")
wire = base.load("index_protocol", HERE / "index_protocol.py")
B, ENTRY = h35.B, h35.ENTRY
SOURCE = HERE / "index_pages.txt"
SOURCE_DIGEST = "a66048db0ff8df2c4a7a1789cbbe66e7ae88bea545d4ba38a763c83d407a63a7"
OLD_ENTRY = "138d7eba06753aab675b08102f807cdfd72b8e6fb8f3a438bbb8cd4eb66876d9"
H35_BOOT = "1ab56cda-5ba2-4d74-a83d-336ae03d4bbf"
MODULES = (*h35.MODULES, "index_store.py")
DB = B / "private" / "checkpoint.sqlite"


def append(path, record):
    with path.open("a", encoding="utf8") as stream:
        stream.write(json.dumps(record) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def checked_entry(upgrade=False):
    h35.store.root_directory(ENTRY)
    present = {p.name for p in ENTRY.iterdir()}
    require(set(h35.MODULES) <= present <= set(MODULES), "Unexpected stable entry membership")
    hashes = {}
    for name in MODULES:
        path = ENTRY / name
        want = cycle.sha(HERE / name)
        if name in present:
            info = path.lstat()
            require(info.st_mode == stat.S_IFREG | 0o444 and info.st_uid == 0 and info.st_nlink == 1,
                    "Untrusted persistent entry")
            actual = cycle.sha(path)
            if actual == want:
                hashes[name] = actual
                continue
            require(upgrade and name == "persistent_store.py" and actual == OLD_ENTRY,
                    "Unrecognized installed entry bytes")
        else:
            require(upgrade and name == "index_store.py", "Missing installed entry")
        hashes[name] = None
    if upgrade:
        for name in ("index_store.py", "persistent_store.py"):
            if hashes[name] is not None:
                continue
            with tempfile.TemporaryDirectory(prefix=".index-entry-", dir=ENTRY.parent) as tmp:
                stage = Path(tmp) / name
                with stage.open("xb") as dest:
                    dest.write((HERE / name).read_bytes())
                    dest.flush()
                    os.fchmod(dest.fileno(), 0o444)
                    os.fsync(dest.fileno())
                os.replace(stage, ENTRY / name)
                h35.store.sync_directory(ENTRY)
        return checked_entry()
    return hashes


def guest_controls():
    # Run the tested init script and its exact stock BusyBox without starting any Habitat.
    image = base.load("index_stock_cpio", base.image_builder.HELPERS / "cpu_guest_image.py")
    raw = (cycle.STOCK / "initramfs.cpio").read_bytes()
    require(image.sha(raw) == base.image_builder.STOCK_SHA256, "Unexpected guest-control archive")
    bb = image.members(raw)["bin/busybox"][1]
    require(image.sha(bb) == image.BUSYBOX_SHA256, "Unexpected guest-control BusyBox")
    b = cycle.checked_accounts()["B"]
    with tempfile.TemporaryDirectory(prefix="reef-index-guest-control-", dir="/var/tmp") as tmp:
        folder = Path(tmp)
        for name in ("test_index_guest.py", "test_approved_habitat.py", "approved_checkpoint.py",
                     "index_protocol.py", "index_pages.txt", "index_guest.sh"):
            shutil.copyfile(HERE / name, folder / name)
            (folder / name).chmod(0o444)
        program = folder / "busybox"
        program.write_bytes(bb)
        program.chmod(0o555)
        # Python's FileFinder enumerates the module directory even for named imports.
        os.chown(folder, 0, b.pw_gid)
        folder.chmod(0o750)
        opts = {"user": b.pw_uid, "group": b.pw_gid, "extra_groups": [], "cwd": "/", "capture_output": True,
                "env": {"LC_ALL": "C", "PATH": "/usr/bin:/bin", "REEF_INDEX_BUSYBOX": str(program)}}
        applets = subprocess.run([str(program), "--list"], timeout=5, **opts)
        required = {"awk", "base64", "mount", "poweroff", "sh", "sha256sum", "stty", "tr", "umount", "uname"}
        observed = set(applets.stdout.decode("ascii").splitlines())
        require(applets.returncode == 0 and required <= observed,
                "Stock BusyBox lacks required applets: " + ", ".join(sorted(required - observed)))
        proc = subprocess.run(["/usr/bin/python3", "-I", "-B", str(folder / "test_index_guest.py"), "-v"],
                              timeout=35, **opts)
    require(proc.returncode == 0, "Stock BusyBox guest controls failed: " + proc.stderr.decode()[-2400:])
    return {"busybox_sha256": image.sha(bb), "init_sha256": cycle.sha(HERE / "index_guest.sh"),
            "worker_uid": b.pw_uid, "verified_applets": sorted(required), "stderr": proc.stderr.decode(), **stamp()}


def install():
    owner = cycle.checked_accounts()["B"]
    original = store.history_bytes(B, owner.pw_uid, owner.pw_gid, h35.H34_DIGEST)
    require(cycle.sha(SOURCE) == SOURCE_DIGEST, "Unexpected sealed input")
    head = h35.store.read_head(B, owner.pw_uid, owner.pw_gid)
    require(head["generation"] == 1 and head["sha256"] == h35.H34_DIGEST, "The expected first generation is not current")
    control = guest_controls()
    hashes = checked_entry(upgrade=True)
    # Retries of this exact admission name the same offered activity.
    op = hashlib.sha256(b"REEF-B-three-page-index-v1\0" + bytes.fromhex(head["sha256"])
                        + bytes.fromhex(SOURCE_DIGEST)).hexdigest()[:32]
    bound = store.offer(B, owner.pw_uid, owner.pw_gid, op, SOURCE.read_bytes(), SOURCE_DIGEST)
    require(h35.store.read_head(B, owner.pw_uid, owner.pw_gid) == head and
            store.history_bytes(B, owner.pw_uid, owner.pw_gid, h35.H34_DIGEST) == original,
            "Offer admission advanced the head or changed the fern database")
    return {"offer": bound, "entry": hashes, "guest_controls": control, "retained_head": head,
            "reef_boot": base.BOOT.read_text().strip(), **stamp()}


def freeze(runtime):
    kernel = runtime / "vmlinuz"
    shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
    kernel.chmod(0o444)
    require(cycle.sha(kernel) == cycle.KERNEL, "Frozen kernel differs")
    init = HERE / "index_guest.sh"
    image, report = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(), init.read_bytes())
    target = runtime / "index.cpio"
    target.write_bytes(image)
    target.chmod(0o444)
    require(report["base_sha256"] == base.image_builder.STOCK_SHA256 and cycle.sha(target) == report["image_sha256"]
            and cycle.sha(init) == report["init_sha256"], "Frozen index guest differs")
    runtime.chmod(0o711)
    return {"files": {"vmlinuz": cycle.sha(kernel), **checked_entry()}, "image": report,
            "protocol_sha256": cycle.sha(HERE / "index_protocol.py"), "sealed_source_sha256": SOURCE_DIGEST}


def observation(path, verified_sha=None):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Unexpected observed file")
    return {"name": path.name, "sha256": verified_sha or cycle.sha(path), "bytes": info.st_size, "inode": info.st_ino,
            "mtime_ns": info.st_mtime_ns, "uid": info.st_uid, "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode)}


def capture(folder, owner):
    head = h35.store.read_head(B, owner.pw_uid, owner.pw_gid)
    headpath = B / "head.json"
    edition = None
    names = sorted(p.name for p in (B / "editions").iterdir())
    if head["generation"] == 2:
        path = store.edition_path(B, head["sha256"])
        require(names == [path.name], "Expected exactly one edition")
        edition = observation(path)
        shutil.copyfile(path, folder / "edition.json")
        require(cycle.sha(folder / "edition.json") == head["sha256"] == edition["sha256"], "Edition readback differs")
    else:
        require(head["generation"] == 1 and not names and head["sha256"] == h35.H34_DIGEST,
                "Unexpected initial edition or generation")
    archived = folder / "private-checkpoint.sqlite"
    data = store.history_bytes(B, owner.pw_uid, owner.pw_gid, h35.H34_DIGEST)
    with archived.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    legacy = cycle.sha(archived)
    shutil.copyfile(headpath, folder / "registry-head.json")
    stats = {"head": observation(headpath), "legacy": observation(DB, legacy), "edition": edition, "edition_files": names}
    require(legacy == stats["legacy"]["sha256"] == h35.H34_DIGEST and
            cycle.sha(folder / "registry-head.json") == stats["head"]["sha256"] and
            json.loads((folder / "registry-head.json").read_bytes()) == head, "Private snapshot changed")
    base.write(folder / "storage.json", stats)
    return stats


def privacy(accounts):
    result = base.unix_access(accounts, DB.parent, DB)
    paths = [B / "index-offer", B / "editions", B / "head.json", B / "index-offer" / "source.txt",
             B / "index-offer" / "offer.json", B / "index-offer" / "base-head.json",
             *sorted((B / "editions").glob("*.json"))]
    probe = """import json,os,sys
def access(path):
    try:
        if os.path.isdir(path):
            os.listdir(path)
            readable = True
        else:
            with open(path, 'rb') as stream:
                readable = bool(stream.read(1))
    except PermissionError:
        readable = False
    return [readable, os.access(path, os.W_OK)]
print(json.dumps([access(p) for p in sys.argv[1:]]))"""
    checks = {r: cycle.as_role(accounts[r], probe, *paths) for r in ("A", "B", "core")}
    require(all(rows == [[r == "B", False]] * len(paths) for r, rows in checks.items()),
            "Sealed source or edition grants unexpected access")
    result.update(sealed_resources=[str(p.relative_to(B)) for p in paths], sealed_role_read_write=checks)
    return result


def run(run_id, out):
    require(re.fullmatch(r"[0-9a-f]{32}", run_id), "Invalid run identifier")
    runtime = Path("/run") / ("reef-g4-index-" + run_id)
    binding = base.preflight(out, runtime, Path("/var/lib") / ("reef-g4-index-" + run_id), run_id)
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    units = [f"reef-g4-index-{run_id}-{i}-b.service" for i in (1, 2)]
    worker = ENTRY / "persistent_store.py"
    result = {"run": run_id, "started": stamp(), "verdict": "incomplete", "boots": []}
    execution = {}
    scope = "before"
    runtime.mkdir(mode=0o700)
    try:
        outlet = prior.Outlet(out)
        provider = prior.ledger_hashes()
        base.write(out / "sources-before.json", {"provider": provider})
        binding.update(frozen=freeze(runtime), role="B", role_directory=str(B),
                       accounts={k: [a.pw_name, a.pw_uid, a.pw_gid] for k, a in accounts.items()})
        base.write(out / "binding.json", binding)
        for source, target in (("source.txt", "sealed-source.txt"), ("offer.json", "offer.json"),
                               ("base-head.json", "base-head.json")):
            shutil.copyfile(B / "index-offer" / source, out / target)
        require(cycle.sha(out / "sealed-source.txt") == SOURCE_DIGEST == cycle.sha(SOURCE),
                "Offered source differs from the presealed source")
        before_dir = out / "before"
        before_dir.mkdir(mode=0o700)
        before = capture(before_dir, b)
        require(before["edition"] is None and cycle.sha(out / "base-head.json") == before["head"]["sha256"],
                "The current head differs from the preserved H35 head")
        base.write(out / "privacy-before.json", privacy(accounts))

        def private(request):
            row = h35.launch_worker(worker, None, b, request)
            append(out / "private-workers.jsonl", {"scope": scope, **row})
            return row["reply"]

        first_save = None
        def submit(request, phase):
            nonlocal first_save
            require(scope == "boot-1" and phase in ("first", "retry"), "Save outside the first guest")
            accepted = private(request)
            require(accepted == {"status": "authorized", "request": request}, "B receiver rejected the request")
            old = cycle.sha(B / "head.json")
            started = stamp()
            receipt = store.publish(B, b.pw_uid, b.pw_gid, accepted["request"])
            append(out / "publications.jsonl", {"phase": phase, "request": request, "receipt": receipt,
                   "before_head_sha256": old, "after_head_sha256": cycle.sha(B / "head.json"),
                   "euid": os.geteuid(), "started": started, "finished": stamp()})
            if phase == "first":
                folder = out / "after-save"
                folder.mkdir(mode=0o700)
                first_save = capture(folder, b)
            return receipt

        initial = private({"op": "open"})
        require(initial["generation"] == 1 and initial["activity"]["receipt"] is None and
                initial["activity"]["status"] == "pending" and initial["history"]["result_count"] == 1 and
                initial["history"]["disposition"] == {"choice": "rest", "followup": None},
                "The expected prior history and pending offer were not corroborated")
        base.write(out / "private-before.json", initial)
        outlet.calibrate("opening-control")
        scored = outlet.cut("scored-start")
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            for ordinal, unit in enumerate(units, 1):
                scope = f"boot-{ordinal}"
                folder = out / scope
                folder.mkdir(mode=0o700)
                guest = cycle.Habitat(run_id, ordinal, runtime, runtime / "vmlinuz", runtime / "index.cpio",
                                      accounts, folder, watch, base.Events(folder))
                guest.unit = unit
                watch.checkpoint("before independent opportunity " + str(ordinal))
                grant = prior.Opportunity(run_id, ordinal, guest, binding, folder)
                try:
                    guest.start(grant, ordinal)
                    require(guest.boot not in (binding["reef_boot"], h35.H34_BOOT, H35_BOOT,
                            *(r["boot"] for r in result["boots"])), "Reused Habitat boot identity")
                    base.write(folder / "network-scope.json", base.network_scope(guest))
                    outcome, recalled = wire.exchange(guest, private, submit, lambda row:
                            append(folder / "exchange.jsonl", {"recorded": stamp(), **row}))
                    guest.release()
                finally:
                    guest.close()
                watch.checkpoint("after original B pidfd exit " + str(ordinal))
                require(cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists(),
                        "Released unit or cgroup remains")
                require(outlet.cut("released-" + str(ordinal)) == scored, "Scoped IP activity before release")
                snap = capture(folder, b)
                require(first_save and snap == first_save and first_save["legacy"] == before["legacy"] and
                        recalled["history"] == initial["history"], "Post-release storage changed")
                row = {"index": ordinal, "unit": unit, "instance": guest.instance, "invocation": guest.unit_id,
                       "boot": guest.boot, "qemu_pid": guest.pid, "opportunity": grant.record["id"],
                       "outcome": outcome, "generation": recalled["generation"], "receipt": recalled["activity"]["receipt"],
                       **stamp()}
                base.write(folder / "post-release.json", row)
                result["boots"].append(row)
        require(outlet.cut("scored-end") == scored, "Scoped IP activity during the trial")
        outlet.calibrate("closing-control")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        boots = result["boots"]
        require(execution["verdict"] == "pass" and measured == [r["qemu_pid"] for r in boots] and
                all(len({r[key] for r in boots}) == 2 for key in ("opportunity", "invocation", "instance", "boot")),
                "Unexpected QEMU execution or identity reuse")
        scope = "after"
        final = private({"op": "open"})
        base.write(out / "private-after.json", final)
        base.write(out / "privacy-after.json", privacy(accounts))
        after = prior.ledger_hashes()
        base.write(out / "sources-after.json", {"provider": after})
        require(after == provider and final == recalled and checked_entry() == {
                name: binding["frozen"]["files"][name] for name in MODULES}, "Ledger, entry or recalled state changed")
        result.update(verdict="pass", outcome=final["activity"]["status"], generation_before=initial["generation"],
                      generation_after=final["generation"], new_private_indexes=int(final["activity"]["status"] == "complete"),
                      measured_qemu_pids=measured, new_scoped_model_requests=0)
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        absent = all(cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists()
                     for unit in units)
        if absent:
            shutil.rmtree(runtime)
        else:
            result["verdict"] = "incomplete"
        result.update(runtime_removed=not runtime.exists(), units_absent=absent, finished=stamp())
        base.write(out / "execution-watch.json", execution)
        base.finalize(out, result)
    print(json.dumps({"verdict": result["verdict"], "manifest_sha256": cycle.sha(out / "evidence-manifest.json")}))
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--install", action="store_true")
    action.add_argument("--guest-controls", action="store_true")
    action.add_argument("--run")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    require(os.getresuid() == (0, 0, 0) and socket.gethostname() == "reef-core-01",
            "Requires the bound Reef identity and authorized operator")
    if args.run and args.out:
        raise SystemExit(run(args.run, args.out))
    if args.out or args.run:
        parser.error("--out is required only for --run")
    print(json.dumps(install() if args.install else guest_controls()))
