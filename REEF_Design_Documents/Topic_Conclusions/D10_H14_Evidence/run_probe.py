"""Phase-driven H14 guest probe. The operator stops and restarts the external witness between phases."""

import getpass
import hashlib
import importlib.util
import json
import os
import platform
import secrets
import sqlite3
import subprocess
import sys
import traceback
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
H13 = HERE.parent / "D10_H13_Evidence"
H12 = HERE.parent / "D10_H12_Evidence"
sys.path.insert(0, str(H13))
spec = importlib.util.spec_from_file_location("h13_probe_helpers", H13 / "run_probe.py")
h13 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h13)
import fixture
from external_service import Service


def now():
    return datetime.now(UTC).isoformat()


def worker(root, domain, req):
    command = req.pop("cmd")
    if command == "provision":
        Service.provision(root, domain)
        return {"status": "Provisioned."}
    svc = Service(root, domain)
    proof_path = root.parent / "B-original.json"
    if command == "accept-and-keep":
        result = svc.accept(actor="standing", tick=8)
        if "receipt" in result:
            receipt = result.pop("receipt")
            data = fixture.encode(receipt)
            with proof_path.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            result["receipt_sha256"] = h13.sha(data)
            result["receipt_fields"] = {k: v for k, v in receipt.items() if k != "signature"}
        return result
    if command == "recover":
        data = json.loads(proof_path.read_bytes())
        if req.pop("tamper", False):
            data["commitment"] = "C-forged"
        return svc.reconcile(data, **req)
    methods = {"status": svc.status, "inspect": svc.inspect, "accept": svc.accept,
               "replace": svc.replace, "admit": svc.admit}
    return methods[command](**req)


def invoke(root, domain, command, **params):
    process = subprocess.run([sys.executable, "-B", str(HERE / "run_probe.py"), "worker", str(root), domain],
                             input=json.dumps(dict(cmd=command, **params)), text=True,
                             capture_output=True, timeout=25)
    if process.returncode:
        raise RuntimeError(f"Worker {command} exited {process.returncode}: {process.stderr}")
    return json.loads(process.stdout)


def state(root):
    cp = root / "witness" / "checkpoint.sqlite"
    with closing(sqlite3.connect(cp.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT generation,pending,digest,visibility FROM anchor WHERE slot=1").fetchone()
    return {"domain": h13.observe(root / "service" / "service.sqlite"),
            "local_checkpoint": dict(zip(("generation", "pending", "digest", "visibility"), row))}


def restore_file(current, snapshot):
    with closing(fixture.connect(current)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        wal = list(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()) if mode == "wal" else None
        if wal and wal[0] != 0:
            raise RuntimeError("Database busy at offline restore")
    removed = []
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = current.with_name(current.name + suffix)
        if sidecar.exists():
            sidecar.unlink()
            removed.append(suffix)
    os.replace(snapshot, current)
    return {"journal_mode": mode, "wal_checkpoint": wal, "removed_sidecars": removed,
            "main_file_sha256": h13.sha(current.read_bytes()), "consumed_snapshot": not snapshot.exists()}


class Branch:
    def __init__(self, work, report, name, phase):
        self.name = name
        self.phase = phase
        self.area = work / name
        self.root = self.area / "service-root"
        self.domain = report["domains"][name]
        self.rows = report["cases"]
        self.context = report.setdefault("branch_inputs", {}).setdefault(name, {})

    def record(self, case, actual, before, after, checks, **metadata):
        self.rows.append({"branch": self.name, "domain_id": self.domain, "phase": self.phase,
                          "case": case, "actual": actual, "before": before, "after": after,
                          "checks": checks, "verdict": "PASS" if all(checks.values()) else "FAIL", **metadata})

    def call(self, case, cmd, expected, state_ok=None, **params):
        before = state(self.root)
        packet = invoke(self.root, self.domain, cmd, **params)
        after = state(self.root)
        self.record(case, packet["reply"], before, after,
                    {"reply": bool(expected(packet["reply"])),
                     "state": before == after if state_ok is None else bool(state_ok(before, after))},
                    request={"cmd": cmd, **params}, service_pid=packet["pid"])
        return packet["reply"]

    def prepare(self):
        self.area.mkdir()
        provisioned = invoke(self.root, self.domain, "provision")
        store = self.root / "service" / "service.sqlite"
        cp = self.root / "witness" / "checkpoint.sqlite"
        source_files = {"service": store, "local_checkpoint": cp}
        copies = {key: self.area / (key + "-preaccept.sqlite") for key in source_files}
        clean = state(self.root)
        self.context["preaccept"] = clean
        hashes = {k: h13.backup_before_accept(v, copies[k]) for k, v in source_files.items()}
        self.call("current-before-accept", "inspect", lambda x: not x["held"] and x["generation"] == 0 and
                  x["actual_digest"] == x["expected_digest"] == clean["domain"]["domain_digest"])
        receipt = self.call("original-acceptance", "accept-and-keep",
                            lambda x: x["status"] == "Accepted on v1." and x["receipt_fields"]["commitment"] == "C1",
                            lambda b,a: b["domain"]["commitment_count"] == 0 and a["domain"]["commitments"] == {"I1":"C1"}
                            and a["domain"]["effects"] == b["domain"]["effects"] and a["local_checkpoint"]["generation"] == 1)
        live = state(self.root)
        self.context["accepted"] = live
        self.context["receipt_sha256"] = receipt["receipt_sha256"]
        witness = self.call("external-commit-acknowledged", "inspect",
                            lambda x: not x["held"] and x["generation"] == x["local_generation"] == 1 and
                            x["expected_digest"] == x["actual_digest"] == live["domain"]["domain_digest"])
        traces = {k: restore_file(v, copies[k]) for k, v in source_files.items()}
        stale = state(self.root)
        kept = h13.sha((self.area / "B-original.json").read_bytes())
        self.record("offline-double-restore", traces, live, stale,
                    {"both_restored_images_match_saved_bytes": all(traces[k]["main_file_sha256"] == hashes[k] for k in hashes),
                     "snapshots_consumed": all(t["consumed_snapshot"] for t in traces.values()),
                     "service_and_local_anchor_match_preaccept": stale == clean,
                     "local_anchor_alone_looks_current": stale["local_checkpoint"]["digest"] == stale["domain"]["domain_digest"],
                     "local_generation_rewound": stale["local_checkpoint"]["generation"] == 0,
                     "B_kept_original": kept == receipt["receipt_sha256"]},
                    preaccept_file_sha256=hashes, last_external_observation=witness, provision_pid=provisioned["pid"])

    def available(self, after_outage=False):
        tick = 13 if after_outage else 10
        # No diagnostic or administrative call occurs ahead of this first ordinary request.
        self.call("first-status-after-reconnect" if after_outage else "first-status-after-restore",
                  "status", unknown, actor="A", tick=tick)
        clean = self.context["preaccept"]
        live = self.context["accepted"]
        self.call("external-detects-rollback", "inspect",
                  lambda x: x["held"] and x["reason"] == "external checkpoint mismatch"
                  and x["local_generation"] == 0 and x["generation"] == 1
                  and x["expected_digest"] == live["domain"]["domain_digest"]
                  and x["actual_digest"] == x["local_digest"] == clean["domain"]["domain_digest"])
        self.call("surviving-queue-proof", "status", lambda x: x["status"] == "Queued.", actor="A", kind="delivery", tick=tick)
        self.call("replacement-held", "replace", unknown, actor="A", tick=tick)
        self.call("acceptance-retry-held", "accept", unknown, actor="B", tick=tick)
        self.call("fresh-admission-held", "admit", unknown, actor="A", invitation="I3", tick=tick)
        self.call("tampered-proof-held", "recover", unknown, actor="B", tick=tick + 1, tamper=True)
        self.call("still-held-after-bad-proof", "replace", unknown, actor="A", tick=tick + 1)
        self.call("valid-original-repairs", "recover",
                  lambda x: x["status"] == "Original decision recovered." and x["commitment"] == "C1",
                  lambda b,a: b == clean and a == live, actor="B", tick=tick + 2)
        self.call("repair-replay", "recover", lambda x: x["status"] == "Original decision already present." and
                  x["commitment"] == "C1", actor="B", tick=tick + 2)
        self.call("verified-original-after-restart", "status", lambda x: x["status"] == "Accepted on v1." and
                  x["operation"] == "accept-I1" and x["order"] == 1 and x["commitment"] == "C1", actor="A", tick=tick + 3)
        self.call("replacement-loses-to-acceptance", "replace", lambda x: x["status"] == "Replacement did not take effect."
                  and x["original_state"] == "accepted", actor="A", tick=tick + 3)
        self.call("fresh-I3-after-repair", "admit", lambda x: x["status"] == "Queued." and x["operation"] == "queue-I3",
                  only_new_i3, actor="A", invitation="I3", tick=tick + 3)
        self.call("repeat-I3", "admit", lambda x: x["status"] == "Queued." and x["operation"] == "queue-I3",
                  actor="A", invitation="I3", tick=tick + 4)
        self.call("final-witness", "inspect", lambda x: not x["held"] and x["generation"] == x["local_generation"] == 2
                  and x["expected_digest"] == x["actual_digest"] == x["local_digest"])

    def outage(self):
        blocked = lambda x: x == {"status": "External checkpoint unavailable."}
        self.call("first-status-during-outage", "status", blocked, actor="A", tick=10)
        self.call("outage-observer", "inspect", lambda x: x["held"] and x["reason"] == "external checkpoint unavailable"
                  and x["local_generation"] == 0 and x["actual_digest"] == x["local_digest"])
        self.call("outage-replacement", "replace", blocked, actor="A", tick=10)
        self.call("outage-acceptance-retry", "accept", blocked, actor="B", tick=10)
        self.call("outage-fresh-admission", "admit", blocked, actor="A", invitation="I3", tick=10)
        self.call("outage-valid-original", "recover", blocked, actor="B", tick=11)
        self.call("outage-unknown-reader", "status", blocked, actor="outsider", tick=11)
        self.call("repeat-outage-replacement", "replace", blocked, actor="A", tick=12)


def unknown(reply):
    return reply.get("status") == "Outcome unknown."


def only_new_i3(before, after):
    b, a = before["domain"], after["domain"]
    effects = dict(b["effects"])
    effects["charge"] += 1
    return (a["queue_ids"] == sorted(b["queue_ids"] + ["I3"]) and a["offers"] == {**b["offers"],"I3":"open"}
            and a["commitments"] == b["commitments"] == {"I1":"C1"} and a["receipts"] == b["receipts"]
            and a["effects"] == effects and a["replacement_links"] == [] and a["awake"] == b["awake"]
            and after["local_checkpoint"]["generation"] == before["local_checkpoint"]["generation"] + 1
            and after["local_checkpoint"]["digest"] == a["domain_digest"])


def save(work, name, data):
    path = work / name
    tmp = path.with_suffix(".partial")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def phase_run(phase, work):
    os.umask(0o077)
    order = ["prepare", "available", "outage", "reconnect", "report"]
    path = work / "transcript.json"
    if phase == "prepare":
        work.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError(path)
        run_id = secrets.token_hex(6)
        files = [HERE / "run_probe.py", HERE / "external_service.py", H13 / "run_probe.py", H13 / "recovery_service.py"]
        files += [H12 / n for n in ("fixture.py", "variants.py", "access.py", "custody.py")]
        report = {"hostname": platform.node(), "uid": os.getuid(), "user": getpass.getuser(),
                  "kernel": platform.release(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                  "started_utc": now(), "filesystem": subprocess.check_output(["findmnt","-n","-o","FSTYPE","-T",str(work)],text=True).strip(),
                  "run_id": run_id, "domains": {n: "h14-" + run_id + "-" + n for n in ("available", "outage")},
                  "source_sha256": {str(f.relative_to(HERE.parent)): h13.sha(f.read_bytes()) for f in files},
                  "phases": [], "cases": []}
    else:
        report = json.loads(path.read_text(encoding="utf-8"))
    if [p["name"] for p in report["phases"]] != order[:order.index(phase)]:
        raise RuntimeError(f"Unexpected phase sequence before {phase}")
    started = now()
    first = len(report["cases"])
    try:
        if phase == "prepare":
            for name in ("available", "outage"):
                Branch(work, report, name, phase).prepare()
        elif phase == "available":
            Branch(work, report, "available", phase).available()
        elif phase == "outage":
            Branch(work, report, "outage", phase).outage()
        elif phase == "reconnect":
            Branch(work, report, "outage", phase).available(after_outage=True)
    except Exception:
        error = traceback.format_exc()
        token = os.environ.get("H14_WITNESS_TOKEN")
        if token:
            error = error.replace(token, "[redacted]")
        report["cases"].append({"phase": phase, "case": "harness-error", "actual": error,
                                "verdict": "INCONCLUSIVE"})
    ended = now()
    new_rows = report["cases"][first:]
    phase_totals = dict(Counter(x["verdict"] for x in new_rows))
    report["phases"].append({"name": phase, "started_utc": started, "ended_utc": ended, "totals": phase_totals})
    save(work, "transcript.json", report)
    if phase == "report":
        report["totals"] = dict(Counter(x["verdict"] for x in report["cases"]))
        report["ended_utc"] = ended
        save(work, "results.json", report)
        phase_totals = report["totals"]
    print(json.dumps({"phase": phase, "domains": report["domains"], "totals": phase_totals}))
    return int(set(phase_totals) != {"PASS"})


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "worker":
        reply = worker(Path(sys.argv[2]), sys.argv[3], json.load(sys.stdin))
        print(json.dumps({"pid": os.getpid(), "reply": reply}))
    elif len(sys.argv) == 3 and sys.argv[1] in ("prepare", "available", "outage", "reconnect", "report"):
        sys.exit(phase_run(sys.argv[1], Path(sys.argv[2]).resolve()))
    else:
        sys.exit("Usage: python3 -B run_probe.py {prepare|available|outage|reconnect|report} WORKDIR")
