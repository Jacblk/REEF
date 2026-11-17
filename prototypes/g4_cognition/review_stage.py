"""Reopen B's original candidate at two bounded normal Habitat opportunities."""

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
import sys
import time
import traceback


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("t24_base", HERE / "run_stage.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
cycle, require, stamp = base.cycle, base.require, base.stamp
review = base.load("t24_review_store", HERE / "review_store.py")
LEDGER = Path("/var/lib/reef-t24-deepseek-fern-grant-v1")


class Outlet:
    """Observe all IP traffic in the private gateway namespace, including its workers."""

    def __init__(self, folder):
        self.folder = folder
        self.events = []
        original = os.readlink("/proc/self/ns/net")
        inherited = {}
        for fd in Path("/proc/self/fd").iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            if target.startswith("socket:"):
                inherited[fd.name] = target
        require(not inherited, "Unexpected inherited gateway socket")
        os.unshare(os.CLONE_NEWNET)
        self.namespace = os.readlink("/proc/self/ns/net")
        require(original != self.namespace, "Gateway network namespace did not change")
        cycle.invoke(["ip", "link", "set", "dev", "lo", "up"])
        routes = {v: cycle.invoke(["ip", v, "-json", "route", "show", "table", "all"]).decode()
                  for v in ("-4", "-6")}
        require(all(row.get("type") in ("unreachable", "prohibit", "blackhole")
                    or (row.get("dev") == "lo" and row.get("dst") != "default")
                    for raw in routes.values() for row in json.loads(raw)), "Unexpected gateway route")
        base.write(folder / "gateway-network.json", {
            "original_netns": original, "gateway_netns": self.namespace, "routes": routes,
            "inherited_sockets": inherited, "pid": os.getpid(), **stamp()})
        sys.addaudithook(self.audit)

    def audit(self, event, args):
        if event == "socket.__new__":
            family = args[1]
        elif event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
            family = args[0].family
        else:
            return
        if family in (socket.AF_INET, socket.AF_INET6):
            self.events.append({"event": event, "family": int(family), **stamp()})

    def cut(self, label):
        raw = Path("/proc/net/dev").read_text()
        rows = {line.split(":")[0].strip(): line.split(":")[1].split() for line in raw.splitlines()[2:]}
        require(set(rows) == {"lo"} and os.readlink("/proc/self/ns/net") == self.namespace,
                "Gateway acquired another network device or namespace")
        counts = {name: int(rows["lo"][i]) for name, i in
                  (("rx_bytes", 0), ("rx_packets", 1), ("tx_bytes", 8), ("tx_packets", 9))}
        base.write(self.folder / (label + ".json"), {"netdev_raw": raw, "counts": counts,
                   "gateway_inet_events": self.events, "scope": self.namespace, **stamp()})
        return counts, len(self.events)

    def calibrate(self, label):
        before, index = self.cut(label + "-start")
        marker = b"public-loopback-control"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver, (
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as sender:
            receiver.settimeout(2)
            receiver.bind(("127.0.0.1", 0))
            require(sender.sendto(marker, receiver.getsockname()) == len(marker)
                    and receiver.recv(128) == marker, "Loopback calibration missing")
        after, end = self.cut(label + "-end")
        require(all(after[k] > before[k] for k in before) and end > index
                and any(e["event"] == "socket.sendto" for e in self.events[index:end]),
                "Kernel or sender observation missed a real loopback datagram")


class Opportunity:
    def __init__(self, run, number, guest, binding, folder):
        self.folder = folder
        self.number = number
        self.guest = guest
        self.run = run
        self.reef_boot = binding["reef_boot"]
        self.record = {"id": secrets.token_hex(16), "run": run, "ordinal": number,
                       "unit": guest.unit, "instance": guest.instance, "uid": guest.b.pw_uid,
                       "reef_boot": self.reef_boot, "issuer": "operator for this two-boot trial",
                       "maximum_starts": 1, **stamp()}
        self.record["expires_monotonic_ns"] = self.record["monotonic_ns"] + 120_000_000_000
        base.write(folder / "opportunity.json", self.record)

    def consume(self, number):
        grant = json.loads((self.folder / "opportunity.json").read_bytes())
        current = time.monotonic_ns()
        require(grant == self.record and number == self.number and self.guest.unit == grant["unit"]
                and self.guest.instance == grant["instance"] and self.guest.b.pw_uid == grant["uid"]
                and base.BOOT.read_text().strip() == self.reef_boot
                and grant["monotonic_ns"] <= current < grant["expires_monotonic_ns"],
                "Opportunity already expired or mismatched")
        # Exclusive write precedes the only systemd launch; a partial claim also closes the window.
        base.write(self.folder / "consumed.json", {"grant": grant["id"], "run": self.run, **stamp()})
        fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def ledger_hashes():
    require(LEDGER.resolve(strict=True) == LEDGER and LEDGER.stat().st_uid == 0
            and stat.S_IMODE(LEDGER.stat().st_mode) == 0o700, "Unbound original provider ledger")
    files = {}
    for p in sorted(LEDGER.iterdir()):
        s = p.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0, "Unexpected ledger member")
        files[p.name] = {"bytes": s.st_size, "sha256": cycle.sha(p)}
    require(files["request-body.raw"]["sha256"] ==
            "c999f3a57c352ee320a2f623139e2fbe363dd2d8b50b2cd59a588a271a1e244e"
            and files["response-body.raw"]["sha256"] ==
            "4e4be346d763c2a12349ab2cd183b9088592b03f556936d3d644633ce39b2b74",
            "Original provider exchange differs")
    return files


def snapshot(db, folder):
    require(not any(db.with_name(db.name + ext).exists() for ext in ("-journal", "-wal", "-shm")),
            "Review store has an outstanding journal")
    archived = folder / "private-checkpoint.sqlite"
    expected = cycle.sha(db)
    shutil.copyfile(db, archived)
    require(cycle.sha(archived) == expected == cycle.sha(db), "Review checkpoint changed during readback")
    with closing(sqlite3.connect(archived.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        require(con.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Corrupt archived checkpoint")
    return expected


def prepare(runtime, binding):
    worker = runtime / "private-worker.py"
    kernel = runtime / "vmlinuz"
    image = runtime / "review.cpio"
    shutil.copyfile(HERE / "review_store.py", worker)
    shutil.copyfile(cycle.STOCK / "vmlinuz", kernel)
    guest_source = HERE / "review_guest.sh"
    packed, report = base.image_builder.replace_init((cycle.STOCK / "initramfs.cpio").read_bytes(),
                                                     guest_source.read_bytes())
    require(report["base_sha256"] == base.image_builder.STOCK_SHA256, "Unexpected stock image")
    with image.open("xb") as dest:
        dest.write(packed)
    for path in (kernel, image, worker):
        path.chmod(0o444)
    require(cycle.sha(worker) == cycle.sha(HERE / "review_store.py") and cycle.sha(kernel) == cycle.KERNEL
            and cycle.sha(image) == report["image_sha256"], "Frozen review image or worker differs")
    runtime.chmod(0o711)
    binding.update(image=report, source_sha256=cycle.sha(guest_source), worker_sha256=cycle.sha(worker),
                   kernel_sha256=cycle.sha(kernel))
    return worker, kernel, image


def run(run_id, out):
    runtime = Path("/run") / ("reef-t24-review-" + run_id)
    retained = Path("/var/lib") / ("reef-t24-review-" + run_id)
    binding = base.preflight(out, runtime, retained, run_id)
    accounts = cycle.checked_accounts()
    b = accounts["B"]
    units = [f"reef-g4-t24-review-{run_id}-{i}-b.service" for i in (1, 2)]
    result = {"run": run_id, "started": stamp(), "verdict": "incomplete", "boots": [],
              "private_state_root": str(retained)}
    execution = {}
    created = False
    try:
        outlet = Outlet(out)
        evidence_before = ledger_hashes()
        base.write(out / "provider-before.json", evidence_before)
        retained.mkdir(mode=0o700)
        runtime.mkdir(mode=0o700)
        created = True
        private_dir = retained / "private-b"
        private_dir.mkdir(mode=0o700)
        os.chown(private_dir, b.pw_uid, b.pw_gid)
        retained.chmod(0o711)
        worker, kernel, image = prepare(runtime, binding)
        binding["accounts"] = {k: [a.pw_name, a.pw_uid, a.pw_gid] for k, a in accounts.items()}
        base.write(out / "binding.json", binding)
        def private(request):
            return base.service.private_request(worker, private_dir, b, request)
        def sources():
            ref = private({"op": "reference"})
            return private({"op": "sources", "operation": ref["operation"]})
        original = sources()
        base.write(out / "source-binding.json", original)
        private({"op": "initialize"})
        db = private_dir / "checkpoint.sqlite"
        base.write(out / "privacy-before.json", base.unix_access(accounts, private_dir, db))
        require(private({"op": "inspect"})["saved"] is None, "New review state already holds a decision")
        outlet.calibrate("opening-control")
        first_cut = outlet.cut("scored-start")
        with base.HabitatWatch(b.pw_uid, execution) as watch:
            for idx, unit in enumerate(units, 1):
                folder = out / ("boot-" + str(idx))
                folder.mkdir(mode=0o700)
                guest = cycle.Habitat(run_id, idx, runtime, kernel, image, accounts, folder, watch, base.Events(folder))
                guest.unit = unit
                grant = Opportunity(run_id, idx, guest, binding, folder)
                watch.checkpoint("before boot " + str(idx))
                try:
                    guest.start(grant, idx)
                    require(guest.boot != binding["reef_boot"], "Guest boot equals Reef boot")
                    base.write(folder / "network-scope.json", base.network_scope(guest))
                    answer = review.exchange(guest, private)
                    guest.release()
                finally:
                    guest.close()
                watch.checkpoint("after release " + str(idx))
                require(cycle.properties(unit)["LoadState"] == "not-found" and not (cycle.CGROUP / unit).exists(),
                        "Guest unit or cgroup remained after release")
                saved = private({"op": "inspect"})["saved"]
                require(answer["mode"] == ("decided" if idx == 1 else "resumed")
                        and saved and all(answer[k] == v for k, v in saved.items())
                        and saved["operation"] == original["operation"]
                        and saved["candidate_sha256"] == original["candidate_sha256"]
                        and saved["decision_count"] == 1 and saved["todo_count"] == int(saved["decision"] == "adopt"),
                        "Post-release private decision or task count differs")
                row = {"number": idx, "unit": unit, "instance": guest.instance, "boot": guest.boot,
                       "qemu_pid": guest.pid, "invocation": guest.unit_id, "opportunity": grant.record["id"],
                       "saved": saved, "mode": answer["mode"], "private_sha256": snapshot(db, folder), **stamp()}
                base.write(folder / "post-release.json", row)
                result["boots"].append(row)
                require(outlet.cut("released-" + str(idx)) == first_cut, "Unexpected gateway IP activity")
        require(outlet.cut("scored-end") == first_cut, "Gateway IP activity during trial")
        outlet.calibrate("closing-control")
        one, two = result["boots"]
        for name in ("boot", "qemu_pid", "opportunity", "instance", "invocation"):
            require(one[name] != two[name], "Reused boot or launch identity")
        require(all(one["saved"][k] == two["saved"][k] for k in
                    ("decision", "operation", "plan_sha256", "candidate_sha256", "todo_count", "decided_boot"))
                and one["saved"]["decided_boot"] == one["boot"] and two["saved"]["resumed_boot"] == two["boot"],
                "Second boot did not continue the first decision")
        measured = [e["pid"] for e in execution["events"] if not e["phase"].endswith("-control")]
        require(execution["verdict"] == "pass" and measured == [one["qemu_pid"], two["qemu_pid"]],
                "QEMU execution count differs")
        evidence_after = ledger_hashes()
        base.write(out / "provider-after.json", evidence_after)
        base.write(out / "privacy-after.json", base.unix_access(accounts, private_dir, db))
        require(sources() == original and evidence_after == evidence_before, "An original input or ledger changed")
        result.update(verdict="pass", new_scoped_model_requests=0, measured_qemu_pids=measured)
    except Exception:
        result["failure"] = traceback.format_exc()
    finally:
        if created:
            absent = all(cycle.properties(u)["LoadState"] == "not-found" and not (cycle.CGROUP / u).exists()
                         for u in units)
            if absent:
                shutil.rmtree(runtime)
            else:
                result["verdict"] = "incomplete"
            result["runtime"] = {"removed": not runtime.exists(), "units_absent": absent}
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
