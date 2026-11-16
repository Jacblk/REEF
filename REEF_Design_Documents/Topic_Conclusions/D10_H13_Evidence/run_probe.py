"""Exercise cold restoration of a single synthetic H12 decision domain on reef."""

import argparse
import getpass
import hashlib
import json
import os
import platform
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
H12 = HERE.parent / "D10_H12_Evidence"
sys.path.insert(0, str(H12))
import fixture
from recovery_service import Service


def sha(data):
    return hashlib.sha256(data).hexdigest()


def observe(db):
    """Privileged read of domain state. Only summaries of signed receipts leave this process."""
    with closing(fixture.connect(db, readonly=True)) as conn:
        conn.execute("BEGIN")
        offers = dict(conn.execute("SELECT id,state FROM offers ORDER BY id"))
        queue = [r[0] for r in conn.execute("SELECT id FROM queue_entries ORDER BY id")]
        commitments = dict(conn.execute("SELECT id,ref FROM commitments ORDER BY id"))
        receipts = {}
        for inv, encoded in conn.execute("SELECT id,receipt FROM decisions ORDER BY id"):
            receipt = json.loads(encoded)
            receipts[inv] = {"operation": receipt["operation"], "order": receipt["order"],
                             "sha256": sha(fixture.encode(receipt))}
        observed_effects = dict(conn.execute("SELECT kind,count(*) FROM effects GROUP BY kind"))
        effects = {name: observed_effects.pop(name, 0) for name in
                   ("charge", "notification", "wake", "work", "payment", "data_grant", "retry")}
        effects.update(observed_effects)
        grant_rows = conn.execute("SELECT count(*) FROM grants").fetchone()[0]
        links = [list(r) for r in conn.execute("SELECT old_id,new_id FROM replacement_links ORDER BY old_id")]
        policy = fixture.settings(conn)
    return {"offers": offers, "queue_ids": queue, "receipts": receipts, "commitments": commitments,
            "commitment_count": len(commitments), "effects": effects, "grant_rows": grant_rows,
            "replacement_links": links, "awake": policy["habitat_awake"],
            "h12_coverage_complete": policy["coverage_complete"],
            "domain_digest": fixture.snapshot(db)["store_digest"]}


def worker(root, request):
    """One process, one caller command. Custody of B's receipt is outside the service."""
    command = request.pop("command")
    if command == "provision":
        Service.provision(root)
        return {"status": "Fixture provisioned."}
    service = Service(root)
    receipt_path = root.parent / "B-receipt.json"
    if command == "accept-and-keep":
        reply = service.accept(actor="standing", tick=8)
        if "receipt" in reply:
            receipt = reply.pop("receipt")
            data = fixture.encode(receipt)
            with receipt_path.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            reply["original_receipt_fields"] = {k: v for k, v in receipt.items() if k != "signature"}
            reply["receipt_sha256"] = sha(data)
        return reply
    if command == "recover":
        proof = json.loads(receipt_path.read_bytes()) if receipt_path.exists() else None
        if request.pop("tamper", False):
            proof = dict(proof, commitment="C-forged")
        return service.reconcile(proof, **request)
    operations = {"status": service.status, "accept": service.accept, "replace": service.replace,
                  "admit": service.admit, "inspect": service.inspect}
    return operations[command](**request)


def invoke(root, command, **params):
    call = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker", str(root)],
                          input=json.dumps({"command": command, **params}), text=True,
                          capture_output=True, timeout=20)
    if call.returncode:
        raise RuntimeError(f"{command} worker exit {call.returncode}: {call.stderr}")
    return json.loads(call.stdout)


def backup_before_accept(db, target):
    with closing(fixture.connect(db, readonly=True)) as origin, closing(sqlite3.connect(target)) as saved:
        origin.backup(saved)
    with target.open("rb") as stream:
        return sha(stream.read())


def restore_same_path(db, saved):
    # Every service worker exited. Ensure an accepted WAL cannot overlay the old image.
    with closing(fixture.connect(db)) as conn:
        checkpoint = list(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
    if checkpoint[0] != 0:
        raise RuntimeError("Database still has a live WAL reader/writer.")
    removed = []
    for suffix in ("-shm", "-wal", "-journal"):
        sidecar = db.with_name(db.name + suffix)
        if sidecar.exists():
            sidecar.unlink()
            removed.append(suffix)
    os.replace(saved, db)
    return {"wal_checkpoint": checkpoint, "removed_sidecars": removed,
            "restored_image_sha256": sha(db.read_bytes()), "consumed_backup": not saved.exists()}


def exercise(work, branch, rows):
    directory = work / branch
    directory.mkdir()
    root = directory / "application"
    provision = invoke(root, "provision")
    db = root / "service" / "service.sqlite"
    saved = directory / "before-accept.sqlite"
    receipt_path = directory / "B-receipt.json"

    def record(case, reply, before, after, checks, **extra):
        rows.append({"branch": branch, "case": case, "actual": reply, "before": before,
                     "after": after, "checks": checks, "verdict": "PASS" if all(checks.values()) else "FAIL",
                     **extra})

    def call(case, command, check_reply, *, state_check=None, **request):
        before = observe(db)
        packet = invoke(root, command, **request)
        reply = packet["reply"]
        after = observe(db)
        state_ok = before == after if state_check is None else state_check(before, after)
        record(case, reply, before, after,
               {"reply_matches": bool(check_reply(reply)), "domain_state_matches": bool(state_ok)},
               command=command, request=request, service_pid=packet["pid"])
        return reply

    clean = observe(db)
    image_digest = backup_before_accept(db, saved)
    pre = call("original-acceptance", "accept-and-keep",
               lambda a: a["status"] == "Accepted on v1." and
               a["original_receipt_fields"]["commitment"] == "C1",
               state_check=lambda b, a: (b["commitment_count"] == 0 and a["commitments"] == {"I1": "C1"}
                                         and a["effects"] == b["effects"] and a["queue_ids"] == b["queue_ids"]
                                         and not a["replacement_links"] and a["offers"]["I1"] == "accepted"))
    live = observe(db)
    witness = invoke(root, "inspect")["reply"]
    custody = {"saved_receipt_sha256": sha(receipt_path.read_bytes()), "existed_before_restore": True}
    if branch == "receipt-lost":
        receipt_path.unlink()
    custody["available_to_B_after_restore"] = receipt_path.exists()
    physical = restore_same_path(db, saved)
    stale = observe(db)
    record("offline-restore", physical, live, stale,
           {"pre_accept_image_restored": physical["restored_image_sha256"] == image_digest and stale == clean,
            "custody_setup": custody["available_to_B_after_restore"] == (branch == "receipt-retained"),
            "observed_live_C1": live["commitments"] == {"I1": "C1"},
            "external_checkpoint_was_current": witness["held"] is False and
            witness["expected_digest"] == live["domain_digest"],
            "unchanged_H12_coverage_bit": stale["h12_coverage_complete"] == "1"},
           pre_accept_image_sha256=image_digest, custody=custody, observer_checkpoint_before_restore=witness,
           provision_process=provision["pid"])

    is_unknown = lambda a: a.get("status") == "Outcome unknown."
    is_denied = lambda a: a == {"status": "No result is available to this caller."}
    # This is the first service call after restore. Diagnostics have not marked or opened the domain.
    call("first-cold-status", "status", is_unknown, actor="A", tick=10)
    call("checkpoint-diagnosis", "inspect",
         lambda d: (d["held"] and d["expected_digest"] == live["domain_digest"] and
                    d["actual_digest"] == clean["domain_digest"] and d["reason"] == "checkpoint mismatch"))
    call("queue-proof-survives", "status", lambda a: a["status"] == "Queued.", actor="A", tick=10, kind="delivery")
    call("unrelated-reader", "status", is_denied, actor="outsider", tick=10)
    call("eligible-replacement-held", "replace", is_unknown, actor="A", tick=10)
    call("acceptance-retry-held", "accept", is_unknown, actor="B", tick=10)
    call("fresh-admission-held", "admit", is_unknown, actor="A", invitation="I3", tick=10)

    if branch == "receipt-retained":
        call("unauthorized-proof", "recover", is_denied, actor="outsider", tick=11)
        call("tampered-proof", "recover", is_unknown, actor="B", tick=11, tamper=True)
        call("hold-after-invalid-proof", "replace", is_unknown, actor="A", tick=11)
        call("reconcile-original", "recover", lambda a: a["status"] == "Original decision recovered.",
             actor="B", tick=12, state_check=lambda b, a: a == live and b == stale and
             a["receipts"]["I1"]["sha256"] == pre["receipt_sha256"])
        call("repeat-original", "recover", lambda a: a["status"] == "Original decision already present.",
             actor="B", tick=12)
        call("accepted-after-restart", "status",
             lambda a: a["status"] == "Accepted on v1." and a["operation"] == "accept-I1" and
             a["order"] == 1 and a["commitment"] == "C1", actor="A", tick=13)
        call("replacement-after-repair", "replace",
             lambda a: a["status"] == "Replacement did not take effect." and a["original_state"] == "accepted",
             actor="A", tick=13)

        def new_admission_only(before, after):
            effects = dict(before["effects"])
            effects["charge"] += 1
            return (after["queue_ids"] == sorted(before["queue_ids"] + ["I3"])
                    and after["offers"] == {**before["offers"], "I3": "open"}
                    and after["commitments"] == before["commitments"] == {"I1": "C1"}
                    and after["receipts"] == before["receipts"] and after["effects"] == effects
                    and after["awake"] == before["awake"] and after["replacement_links"] == [])

        call("fresh-write-after-repair", "admit", lambda a: a["status"] == "Queued." and a["invitation"] == "I3",
             actor="A", invitation="I3", tick=13, state_check=new_admission_only)
        call("repeat-fresh-write", "admit", lambda a: a["status"] == "Queued." and a["operation"] == "queue-I3",
             actor="A", invitation="I3", tick=14)
        call("final-checkpoint", "inspect", lambda d: d["held"] is False and
             d["expected_digest"] == d["actual_digest"])
    else:
        call("reconcile-without-receipt", "recover", is_unknown, actor="B", tick=12)
        call("repeat-replacement-after-restart", "replace", is_unknown, actor="A", tick=13)
        call("repeat-new-write-after-restart", "admit", is_unknown, actor="A", invitation="I3", tick=13)
        call("unknown-after-validity", "status", is_unknown, actor="A", tick=22)
        call("final-checkpoint", "inspect", lambda d: d["held"] is True and
             d["expected_digest"] == live["domain_digest"] and d["actual_digest"] == stale["domain_digest"])


def main(output):
    output = output.resolve()
    if output.exists():
        raise FileExistsError(output)
    os.umask(0o077)
    sources = [HERE/"run_probe.py", HERE/"recovery_service.py"] + [
        H12/f for f in ("fixture.py", "variants.py", "custody.py", "access.py")]
    report = {"host": platform.node(), "uid": os.geteuid(), "user": getpass.getuser(),
              "started_utc": datetime.now(UTC).isoformat(), "python": platform.python_version(),
              "sqlite": sqlite3.sqlite_version, "kernel": platform.release(),
              "source_sha256": {str(p.relative_to(HERE.parent)): sha(p.read_bytes()) for p in sources},
              "cases": []}
    with tempfile.TemporaryDirectory(prefix="h13-stores-", dir=output.parent) as temp:
        work = Path(temp)
        report["filesystem"] = subprocess.check_output(["findmnt", "-n", "-o", "FSTYPE", "-T", str(work)],
                                                       text=True).strip()
        for branch in ("receipt-retained", "receipt-lost"):
            try:
                exercise(work, branch, report["cases"])
            except Exception:
                report["cases"].append({"branch": branch, "case": "harness-error", "verdict": "INCONCLUSIVE",
                                        "actual": traceback.format_exc()})
    report["ended_utc"] = datetime.now(UTC).isoformat()
    report["totals"] = dict(Counter(r["verdict"] for r in report["cases"]))
    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps({k: report[k] for k in ("host", "started_utc", "ended_utc", "totals")}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        result = worker(Path(sys.argv[2]), json.load(sys.stdin))
        print(json.dumps({"pid": os.getpid(), "reply": result}))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("new_result", type=Path)
        sys.exit(main(parser.parse_args().new_result))
