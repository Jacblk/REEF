"""Kill the original I1 writer on reef and query the existing service from fresh processes."""

import argparse
import getpass
import hashlib
import importlib.util
import json
import os
import platform
import secrets
import select
import signal
import sqlite3
import subprocess
import sys
import time
import traceback
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
H16 = HERE.parent / "D10_H16_Evidence"
sys.path.insert(0, str(H16))
spec = importlib.util.spec_from_file_location("h16_probe", H16 / "run_probe.py")
h16 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h16)
BRANCHES = ("precommit", "postcommit")


def original_writer(root, domain, branch):
    service = h16.Service(root, domain)

    def freeze(point):
        observation = {"writer_pid": os.getpid(), "observer_point": point, "utc": h16.now(),
                       "rpc_trace": service.rpc_trace, "validated_reservation": service.cut_observation}
        print(json.dumps(observation), file=sys.stderr, flush=True)
        # Only the supervisor holds the write end. Any EOF or byte indicates a
        # failed experiment. This barrier has no path returning to the writer.
        sys.stdin.buffer.read(1)
        raise RuntimeError("Supervisor closed or wrote to the kill barrier")

    if branch == "precommit":
        return service.accept_after_recheck(freeze, actor="standing", tick=8)
    return service.accept_interrupted("postcommit", freeze, actor="standing", tick=8)


def check_storage(root, domain):
    service = h16.Service(root, domain)
    checks = {}
    for label, path in (("domain", service.db), ("checkpoint", service.checkpoint), ("attempt", service.journal)):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            checks[label] = [row[0] for row in db.execute("PRAGMA quick_check")]
    # Acquire the same gate and domain writer locks used by ordinary recovery.
    # Roll back only our own empty transactions and leave the attempt journal alone.
    with service.local._gate() as (gate, _), closing(sqlite3.connect(service.db.as_uri()+"?mode=rw", uri=True)) as db:
        db.execute("BEGIN IMMEDIATE")
        locked = gate.in_transaction and db.in_transaction
        db.rollback()
        gate.rollback()
        released = not gate.in_transaction and not db.in_transaction
    return {"observer_pid": os.getpid(), "sqlite_quick_check": checks, "both_write_locks_acquired": locked,
            "observer_transactions_rolled_back": released, "original_attempt": service.journal_info()}


def child_args(root, domain, action, *args):
    return [sys.executable, "-B", str(HERE / "run_probe.py"), action, str(root), domain, *args]


class Branch(h16.Branch):
    def kill(self):
        base = self.report["initial"][self.name]
        service = h16.Service(self.root, self.domain)
        with subprocess.Popen(child_args(self.root, self.domain, "--writer", self.name), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                if not select.select([writer.stderr], [], [], 20)[0]:
                    raise TimeoutError("Original worker failed to reach its kill point")
                point = json.loads(writer.stderr.readline())
                before = h16.state(self.root)
                external = h16.host_state(self.root, self.domain)
                journal = service.journal_info()
                trace = point["rpc_trace"]
                checks = {
                    "original_worker_is_live": point["writer_pid"] == writer.pid and writer.poll() is None,
                    "at_requested_boundary": point["observer_point"] == ("postcommit" if self.committed else "after-recheck"),
                    "original_final_read_succeeded": [r["op"] for r in trace] == ["read", "begin", "read"]
                        and all(r["ok"] for r in trace) and trace[-1]["pending"] is True
                        and all(trace[-1][k] == external[k] for k in ("digest", "generation", "visibility")),
                    "independent_domain_reader": h16.original_domain(before["domain"], self.committed),
                    "guest_checkpoint_still_at_base": before["local_checkpoint"] == base["local_checkpoint"],
                    "witness_pending_at_base": external["generation"] == 0 and external["pending"] is True
                        and external["digest"] == base["domain"]["domain_digest"],
                    "original_attempt_retained": h16.journal_open(journal),
                }
                if not self.committed:
                    validated = point["validated_reservation"]
                    checks["paused_inside_transaction_after_validation"] = (
                        validated["validated"] is True and validated["transaction_open"] is True
                        and all(validated[k] == external[k] for k in ("digest", "pending", "generation", "visibility")))
                self.record("verified-kill-point", point, base, before, checks, external=external, journal=journal)
                if not all(checks.values()):
                    raise RuntimeError("Writer, domain read, or external reservation failed boundary verification")
                marker = self.area / "kill-now"
                if marker.exists():
                    raise FileExistsError(marker)
                h16.save(self.area / "at-kill.json", {"branch": self.name, "domain_id": self.domain,
                         "point": point, "domain_visible": before, "external": external, "journal": journal})
                deadline = time.monotonic() + 60
                while not marker.exists():
                    if writer.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("Writer exited or timed out awaiting independent host observation")
                    time.sleep(0.025)
                if writer.poll() is not None:
                    raise RuntimeError("Original worker exited before SIGKILL")
                sent = h16.now()
                os.kill(writer.pid, signal.SIGKILL)
                result = writer.wait(timeout=10)
                wire, diagnostics = writer.communicate(timeout=5)
            finally:
                if writer.poll() is None:
                    writer.kill()
                    writer.wait(timeout=5)
        after = h16.state(self.root)
        witness = h16.host_state(self.root, self.domain)
        original = service.journal_info()
        actual = {"writer_pid": writer.pid, "signal": "SIGKILL", "signal_number": int(signal.SIGKILL),
                  "sent_utc": sent, "exit_status": result, "caller_reply_bytes": len(wire),
                  "stderr_bytes_after_marker": len(diagnostics)}
        self.record("original-writer-killed", actual, before, after, {
            "terminated_by_SIGKILL": result == -signal.SIGKILL,
            "no_caller_reply_or_post_barrier_code": not wire and not diagnostics,
            "domain_and_local_checkpoint_survive": after == before,
            "witness_reachable_and_still_pending": witness == external,
            "no_original_rollback_marker": h16.journal_open(original) and original == journal,
        }, external=witness, journal=original)

    def restart(self):
        base = self.report["initial"][self.name]
        # The first ordinary query starts a new process against the surviving files.
        self.call("first-decision-query", "status", lambda r: r == h16.UNKNOWN, actor="A", tick=10)
        saved = h16.state(self.root)
        external = h16.host_state(self.root, self.domain)
        health_child = subprocess.run(child_args(self.root, self.domain, "--storage"), capture_output=True,
                                      timeout=15, check=True)
        health = json.loads(health_child.stdout)
        self.record("cold-storage-check", health, saved, h16.state(self.root), {
            "all_three_databases_reopen": health["sqlite_quick_check"] == {k:["ok"] for k in ("domain","checkpoint","attempt")},
            "original_writer_locks_released": health["both_write_locks_acquired"] and health["observer_transactions_rolled_back"],
            "original_journal_unresolved": h16.journal_open(health["original_attempt"]),
            "original_domain_visible": h16.original_domain(saved["domain"], self.committed),
            "witness_reachable_pending": external.get("pending") is True and external["generation"] == 0
                and external["digest"] == base["domain"]["domain_digest"],
            "observer_left_domain_and_checkpoint_intact": saved == h16.state(self.root)
        })
        self.call("hold-diagnostic", "inspect", lambda r: r["held"] is True and r["reason"] == "write pending"
                  and r["generation"] == r["local_generation"] == 0 and r["actual_digest"] == saved["domain"]["domain_digest"]
                  and r["expected_digest"] == base["domain"]["domain_digest"])
        self.call("original-delivery", "status", lambda r: r["status"] == "Queued." and r["operation"] == "queue-I1",
                  actor="A", kind="delivery", tick=10)
        self.call("outsider-status", "status", lambda r: r == h16.DENIED, actor="outsider", tick=10)
        self.call("outsider-recovery", "recover", lambda r: r == h16.DENIED, actor="outsider", tick=10)
        self.call("replacement-held", "replace", lambda r: r == h16.UNKNOWN, actor="A", tick=10)
        self.call("acceptance-held", "accept", lambda r: r == h16.UNKNOWN, actor="B", tick=10)
        self.call("fresh-write-held", "admit", lambda r: r == h16.UNKNOWN, actor="A", invitation="I3", tick=10)
        receipt = {"action": "accept", "actor": "standing", "commitment": "C1", "invitation": "I1", "issuer": "S",
                   "operation": "accept-I1", "order": 1, "terms": "v1", "tick": 8}
        self.call("verify-original-receipt", "original", lambda r: r == {
            "present": self.committed, "verified": self.committed, "binding": receipt if self.committed else None})
        if self.committed:
            self.recover_committed()
        else:
            self.recover_precommit(saved, external)

    def recover_precommit(self, original, pending):
        for label in ("resolve-original", "repeat-original-resolution"):
            self.call(label, "recover", lambda r: r == h16.UNKNOWN,
                      trace_check=lambda t: [e["op"] for e in t] == ["read"] and t[0]["ok"], actor="B", tick=11)
        self.call("decision-after-recovery", "status", lambda r: r == h16.UNKNOWN, actor="A", tick=12)
        self.call("replacement-after-recovery", "replace", lambda r: r == h16.UNKNOWN, actor="A", tick=12)
        self.call("acceptance-after-recovery", "accept", lambda r: r == h16.UNKNOWN, actor="B", tick=12)
        for label in ("I3-after-recovery", "I3-retry"):
            self.call(label, "admit", lambda r: r == h16.UNKNOWN, actor="A", invitation="I3", tick=13)
        self.call("final-checkpoint", "inspect", lambda r: r["held"] is True and r["reason"] == "write pending"
                  and r["local_generation"] == r["generation"] == 0)
        final = h16.state(self.root)
        ext = h16.host_state(self.root, self.domain)
        journal = h16.Service(self.root, self.domain).journal_info()
        self.record("unresolved-reservation-survives-retries", ext, original, final, {
            "same_external_reservation_state": ext == pending, "unchanged_business_state": final == original,
            "empty_open_I1": h16.original_domain(final["domain"], False), "attempt_still_unresolved": h16.journal_open(journal),
        }, journal=journal)

    def recover_committed(self):
        def synchronized(before, after):
            checkpoint = after["local_checkpoint"]
            return (before["domain"] == after["domain"] and checkpoint["generation"] == 1
                    and checkpoint["pending"] == 0 and checkpoint["digest"] == after["domain"]["domain_digest"])
        self.call("resolve-original", "recover", lambda r: r == h16.COMMITTED, synchronized,
                  trace_check=lambda t: [e["op"] for e in t] == ["read","finish"] and all(e["ok"] for e in t),
                  actor="B", tick=11)
        synced = h16.state(self.root)
        ext = h16.host_state(self.root, self.domain)
        journal = h16.Service(self.root, self.domain).journal_info()
        self.record("confirmed-original", ext, synced, synced, {
            "witness_and_guest_confirmed_generation_one": ext["generation"] == 1 and not ext["pending"]
                and ext["digest"] == synced["domain"]["domain_digest"] and ext["visibility"] == synced["local_checkpoint"]["visibility"],
            "original_claim_released": journal["resolved"] == "committed" and not journal["reservation_retained"],
        }, journal=journal)
        self.call("repeat-original-resolution", "recover", lambda r: r == h16.COMMITTED,
                  trace_check=lambda t: [e["op"] for e in t] == ["read"] and t[0]["ok"], actor="B", tick=11)
        self.call("decision-after-recovery", "status", lambda r: r == h16.ACCEPTED, actor="A", tick=12)
        self.call("replacement-after-recovery", "replace", lambda r: r == {
            "status":"Replacement did not take effect.", "original_state":"accepted"}, actor="A", tick=12)
        self.call("acceptance-after-recovery", "accept", lambda r: r == h16.COMMITTED, actor="B", tick=12)
        def admitted(before, after):
            old, new = before["domain"], after["domain"]
            return (new["queue_ids"] == ["I1","I3","I9"] and new["offers"] == {"I1":"accepted","I3":"open","I9":"open"}
                    and new["receipts"] == old["receipts"] and new["commitments"] == {"I1":"C1"}
                    and new["effects"] == dict(old["effects"], charge=3) and new["grant_rows"] == 28
                    and not new["replacement_links"] and new["awake"] == "0" and after["local_checkpoint"]["generation"] == 2)
        self.call("I3-after-recovery", "admit", lambda r: r == h16.QUEUED, admitted, actor="A", invitation="I3", tick=13)
        self.call("I3-retry", "admit", lambda r: r == h16.QUEUED, actor="A", invitation="I3", tick=14)
        self.call("final-checkpoint", "inspect", lambda r: r["held"] is False and r["reason"] == "current"
                  and r["generation"] == r["local_generation"] == 2 and r["visibility_matches"] is True
                  and r["expected_digest"] == r["actual_digest"] == r["local_digest"])


def new_report():
    identifier = secrets.token_hex(8)
    h15 = h16.h15
    sources = [HERE/"run_probe.py", H16/"run_probe.py", H16/"boundary_service.py", h16.H15/"run_probe.py",
               h16.H15/"pending_service.py", h15.H14/"external_service.py", h15.H13/"run_probe.py",
               h15.H13/"recovery_service.py", *(h15.H12/p for p in ("fixture.py","access.py","variants.py","custody.py"))]
    return {"run_id": identifier, "started_utc": h16.now(), "hostname": platform.node(), "uid": os.getuid(),
            "user": getpass.getuser(), "kernel": platform.release(), "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version, "domains": {b:"h17-"+identifier+"-"+b for b in BRANCHES},
            "source_sha256": {s.relative_to(HERE.parent).as_posix(): hashlib.sha256(s.read_bytes()).hexdigest() for s in sources},
            "cases": [], "phases": [], "initial": {}}


def run(phase, work, branch):
    work = work.resolve()
    log = work / "transcript.json"
    if phase == "prepare":
        work.mkdir(exist_ok=False, parents=True)
        report = new_report()
        report["filesystem"] = subprocess.check_output(["findmnt","-n","-o","FSTYPE","-T",str(work)], text=True).strip()
    else:
        report = json.loads(log.read_bytes())
    completed = {(p["phase"], p["branch"]) for p in report["phases"]}
    if ((phase, branch) in completed or (phase != "prepare" and ("prepare", None) not in completed)
        or (phase == "restart" and ("kill", branch) not in completed)
        or (phase == "report" and not all(("restart", b) in completed for b in BRANCHES))):
        raise RuntimeError("Invalid phase order")
    start, offset = h16.now(), len(report["cases"])
    try:
        if phase == "prepare":
            for name in BRANCHES:
                Branch(work, name, phase, report).prepare()
        elif phase in ("kill", "restart"):
            getattr(Branch(work, branch, phase, report), phase)()
    except Exception:
        detail = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token:
            detail = detail.replace(token, "[redacted]")
        report["cases"].append({"case":"execution-error", "branch":branch, "phase":phase,
                                "actual":detail, "verdict":"INCONCLUSIVE", "utc":h16.now()})
    new = report["cases"][offset:]
    report["phases"].append({"phase":phase, "branch":branch, "started_utc":start, "ended_utc":h16.now(),
                             "totals":dict(Counter(x["verdict"] for x in new))})
    report["totals"] = dict(Counter(x["verdict"] for x in report["cases"]))
    if phase == "report":
        report["ended_utc"] = h16.now()
        h16.save(work / "results.json", report)
    h16.save(log, report)
    print(json.dumps({"phase":phase, "branch":branch, "domains":report["domains"], "totals":report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:2] == ["--writer"]:
        print(json.dumps(original_writer(Path(sys.argv[2]), sys.argv[3], sys.argv[4])), flush=True)
    elif sys.argv[1:2] == ["--storage"]:
        print(json.dumps(check_storage(Path(sys.argv[2]), sys.argv[3])), flush=True)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("phase", choices=("prepare", "kill", "restart", "report"))
        parser.add_argument("work", type=Path)
        parser.add_argument("branch", choices=BRANCHES, nargs="?")
        options = parser.parse_args()
        if (options.phase in ("kill", "restart")) != bool(options.branch):
            parser.error("Specify a branch for kill and restart only")
        sys.exit(run(options.phase, options.work, options.branch))
