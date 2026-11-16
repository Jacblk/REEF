"""Run the I1/C1 interruption cases inside reef. The controller cuts a separate SSH tunnel."""

import argparse
import getpass
import hashlib
import importlib.util
import json
import os
import platform
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
H14 = HERE.parent / "D10_H14_Evidence"
H13 = HERE.parent / "D10_H13_Evidence"
H12 = HERE.parent / "D10_H12_Evidence"
sys.path.insert(0, str(H13))
sys.path.insert(0, str(H14))
from external_service import Service as H14Service, Unavailable
from pending_service import Service

spec = importlib.util.spec_from_file_location("h13_observer", H13 / "run_probe.py")
h13 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h13)


def now():
    return datetime.now(UTC).isoformat()


def save(path, value):
    temporary = path.with_suffix(".partial")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def state(root):
    cp = root / "witness" / "checkpoint.sqlite"
    with closing(sqlite3.connect(cp.as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT generation,pending,digest,visibility FROM anchor WHERE slot=1").fetchone()
    return {"domain": h13.observe(root / "service" / "service.sqlite"),
            "local_checkpoint": dict(zip(("generation", "pending", "digest", "visibility"), row))}


def host_state(root, domain):
    try:
        reply = H14Service(root, domain).rpc("read")
        return {key:reply[key] for key in ("generation", "pending", "digest", "visibility")}
    except Unavailable as exc:
        return {"status": "External checkpoint unavailable.", "cause_type": type(exc.__cause__).__name__}


def packet(root, domain, cmd, params):
    if cmd == "provision":
        Service.provision(root, domain)
        return {"status": "Provisioned."}
    service = Service(root, domain)
    if cmd.startswith("h14-"):
        service = H14Service(root, domain)
        cmd = cmd[4:]
    if cmd == "reconcile-stored":
        receipt = h13.fixture.read_receipt(service.db)
        return service.reconcile(receipt, actor="B", tick=10)
    if cmd == "original":
        from fixture import read_receipt, verify_receipt
        receipt = read_receipt(service.db)
        return {"present": bool(receipt), "verified": bool(receipt and verify_receipt(service.db, receipt)),
                "binding": {k:v for k,v in receipt.items() if k != "signature"} if receipt else None}
    if cmd == "interrupt":
        def barrier(point):
            print(json.dumps({"observer_point":point, "writer_pid":os.getpid(), "utc":now()}),
                  file=sys.stderr, flush=True)
            if sys.stdin.readline().strip() != "release":
                raise RuntimeError("Fault controller did not release the writer")
        return service.accept_interrupted(params["cut"], barrier, actor="standing", tick=8)
    allowed = {"status", "inspect", "recover", "replace", "accept", "admit"}
    if cmd not in allowed:
        raise ValueError("Unsupported operation")
    return getattr(service, cmd)(**params)


def worker_argv(root, domain, request):
    return [sys.executable, "-B", str(HERE / "run_probe.py"), "--worker", str(root), domain, json.dumps(request)]


def invoke(root, domain, cmd, **params):
    proc = subprocess.run(worker_argv(root, domain, {"cmd":cmd, **params}), capture_output=True, timeout=25)
    if proc.returncode:
        raise RuntimeError(f"Worker {cmd} exited {proc.returncode}: {proc.stderr.decode(errors='replace')}")
    return json.loads(proc.stdout)


def original_domain_is(domain, committed):
    return (domain["offers"]["I1"] == ("accepted" if committed else "open")
            and domain["commitments"] == ({"I1":"C1"} if committed else {})
            and list(domain["receipts"]) == (["I1"] if committed else [])
            and domain["queue_ids"] == ["I1","I9"] and domain["effects"]["charge"] == 2
            and sum(domain["effects"].values()) == 2 and domain["replacement_links"] == []
            and domain["awake"] == "0")


class Branch:
    def __init__(self, work, name, phase, report):
        self.work, self.name, self.phase, self.report = work, name, phase, report
        self.area = work / name
        self.root = self.area / "service-root"
        self.domain = report["domains"][name]
        self.committed = name == "postcommit"

    def record(self, case, actual, before, after, checks, **evidence):
        self.report["cases"].append({
            "case":case, "branch":self.name, "phase":self.phase, "domain_id":self.domain,
            "utc":now(), "actual":actual, "before":before, "after":after, "checks":checks,
            "verdict":"PASS" if all(checks.values()) else "FAIL", **evidence})

    def call(self, case, cmd, check, state_check=None, **request):
        before = state(self.root)
        result = invoke(self.root, self.domain, cmd, **request)
        after = state(self.root)
        self.record(case, result["reply"], before, after,
                    {"caller_reply":bool(check(result["reply"])),
                     "state":bool(state_check(before,after)) if state_check is not None else before == after},
                    worker_pid=result["pid"], command=cmd, request=request)
        return result["reply"]

    def prepare(self):
        self.area.mkdir()
        provision = invoke(self.root, self.domain, "provision")
        baseline = state(self.root)
        ext = host_state(self.root, self.domain)
        self.report["initial"][self.name] = baseline
        self.record("open-and-registered", provision["reply"], None, baseline,
                    {"open_with_two_admissions":original_domain_is(baseline["domain"], False),
                     "generation_zero_matches":ext["generation"] == 0 and not ext["pending"]
                      and ext["digest"] == baseline["domain"]["domain_digest"] == baseline["local_checkpoint"]["digest"]},
                    worker_pid=provision["pid"], external=ext)

    def interrupt(self):
        original = state(self.root)
        argv = worker_argv(self.root, self.domain, {"cmd":"interrupt", "cut":self.name})
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(writer.stderr.readline)
                try:
                    line = future.result(timeout=20)
                    point = json.loads(line)
                    boundary = state(self.root)
                    ext = host_state(self.root, self.domain)
                    checks = {"boundary_reported":point["observer_point"] == self.name and point["writer_pid"] == writer.pid,
                              "writer_blocked":writer.poll() is None,
                              "reservation_confirmed":ext.get("pending") is True and ext.get("generation") == 0
                                and ext["digest"] == original["domain"]["domain_digest"],
                              "independent_domain_read":original_domain_is(boundary["domain"], self.committed)}
                    self.record("before-link-cut", point, original, boundary, checks, external=ext)
                    if not all(checks.values()):
                        raise RuntimeError("Cut point or host reservation was not verified")
                    save(self.area / "at-cut.json", {"branch":self.name, "domain_id":self.domain, "point":point,
                         "external":ext, "domain_visible":boundary, "utc":now()})
                    deadline = time.monotonic() + 90
                    while not (self.area / "link-down").exists():
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Waiting for checkpoint-link cut")
                        time.sleep(0.05)
                    lost = host_state(self.root,self.domain)
                    if lost.get("status") != "External checkpoint unavailable.":
                        raise RuntimeError("External witness still reachable; cut injection rejected")
                    proof = {"observer_before_release":lost, "writer_was_running":writer.poll() is None}
                    wire, diagnostics = writer.communicate(input=b"release\n", timeout=25)
                finally:
                    if writer.poll() is None:
                        writer.kill()
                        writer.wait(timeout=5)
        if writer.returncode or diagnostics:
            raise RuntimeError(f"Interrupted writer exit {writer.returncode}: {diagnostics.decode(errors='replace')}")
        actual = json.loads(wire)["reply"]
        settled = state(self.root)
        journal = Service(self.root, self.domain).journal_info()
        self.record("interrupt-and-settle-writer", actual, boundary, settled,
                    {"external_unreachable":proof["observer_before_release"]["status"] == "External checkpoint unavailable.",
                     "original_writer_settled":writer.returncode == 0 and proof["writer_was_running"],
                     "no_caller_success":actual == {"status":"External checkpoint unavailable."},
                     "original_effect_observed":original_domain_is(settled["domain"],self.committed),
                     "durable_attempt_unresolved":journal.get("recorded") is True and journal.get("resolved") is None
                        and journal.get("reservation_retained") is True and journal.get("rollback_completed") is (not self.committed),
                     "state_survived_fault":settled == boundary},
                    writer_pid=writer.pid, writer_exit=writer.returncode, outage=proof, journal=journal)
        blocked = lambda a: a.get("status") == "External checkpoint unavailable."
        self.call("status-while-disconnected","status",blocked,actor="A",tick=9)
        self.call("replace-while-disconnected","replace",blocked,actor="A",tick=9)
        self.call("recover-while-disconnected","recover",blocked,actor="B",tick=9)

    def reconnect(self):
        original = self.report["initial"][self.name]
        phase_state = state(self.root)
        pending = host_state(self.root, self.domain)
        unknown = lambda a: a["status"] == "Outcome unknown."
        self.record("host-reservation-survived", pending, phase_state, phase_state,
                    {"pending_without_a_new_generation":pending["generation"] == 0 and pending["pending"] is True
                      and pending["digest"] == original["domain"]["domain_digest"],
                     "same_decision_state":original_domain_is(phase_state["domain"],self.committed)})
        self.call("h14-pending-status","h14-status",lambda a:a["status"]=="No result is available to this caller.",
                  actor="A",tick=10)
        self.call("h14-pending-replacement","h14-replace",unknown,actor="A",tick=10)
        self.call("h14-receipt-alone","h14-reconcile-stored",unknown)
        self.call("ordinary-status-before-resolution","status",unknown,actor="A",tick=10)
        self.call("replace-held-before-resolution","replace",unknown,actor="A",tick=10)
        self.call("new-write-held-before-resolution","admit",unknown,actor="A",invitation="I3",tick=10)
        self.call("unauthorized-recovery","recover",lambda a:a["status"]=="No result is available to this caller.",
                  actor="outsider",tick=10)
        self.call("verify-original-receipt", "original",
                  lambda a: (a["present"] == self.committed and a["verified"] == self.committed
                             and (not self.committed or a["binding"]["commitment"]=="C1")))
        self.negative_evidence_control()
        if not self.committed:
            self.rollback_marker_control()
        verdict = "Original acceptance committed." if self.committed else "Original acceptance did not commit."
        decided = lambda a: (a["status"] == verdict and a.get("operation")=="accept-I1"
                             and (a.get("commitment") == "C1" if self.committed else a.get("commitment") is None))
        self.call("resolve-original","recover",decided, actor="B",tick=11,
                  state_check=lambda b,a: (b["domain"] == a["domain"] and
                             a["local_checkpoint"]["generation"] == int(self.committed)
                             and not a["local_checkpoint"]["pending"]
                             and a["local_checkpoint"]["digest"] == a["domain"]["domain_digest"]))
        closed = host_state(self.root,self.domain)
        after = state(self.root)
        journal = Service(self.root, self.domain).journal_info()
        self.record("external-resolution",closed,after,after,{"pending_released_once":closed["pending"] is False
                    and closed["generation"] == int(self.committed) and closed["digest"] == after["domain"]["domain_digest"],
                    "attempt_settled":journal.get("resolved") == ("committed" if self.committed else "aborted")
                       and journal.get("reservation_retained") is False}, journal=journal)
        self.call("repeat-original-resolution","recover",decided,actor="B",tick=11)
        if self.committed:
            self.call("original-result-after-restart","status",lambda a:a["status"]=="Accepted on v1."
                      and a["commitment"]=="C1" and a["operation"]=="accept-I1" and a["order"]==1,actor="A",tick=12)
            self.call("replacement-loses-to-C1","replace",lambda a:a["status"]=="Replacement did not take effect."
                      and a["original_state"]=="accepted",actor="A",tick=12)
            def admitted(b,a):
                before, after = b["domain"], a["domain"]
                return (after["queue_ids"]==["I1","I3","I9"] and after["commitments"]=={"I1":"C1"}
                        and after["receipts"] == before["receipts"] and not after["replacement_links"]
                        and after["effects"]["charge"]==3 and sum(after["effects"].values())==3)
            self.call("new-write-after-recovery","admit",lambda a:a["status"]=="Queued." and a["operation"]=="queue-I3",
                      admitted,actor="A",invitation="I3",tick=13)
            self.call("new-write-retry","admit",lambda a:a["status"]=="Queued." and a["operation"]=="queue-I3",
                      actor="A",invitation="I3",tick=14)
        else:
            self.call("original-open-after-restart","status",lambda a:a["status"]=="Open as of this check.",actor="A",tick=12)
            def replaced(b,a):
                domain = a["domain"]
                return (domain["offers"]["I1"] == "replaced" and domain["offers"]["I2"] == "open"
                        and domain["replacement_links"] == [["I1","I2"]] and domain["queue_ids"]==["I1","I2","I9"]
                        and not domain["receipts"] and not domain["commitments"]
                        and domain["effects"]["charge"]==3 and sum(domain["effects"].values())==3)
            self.call("authorized-replacement-after-settlement","replace",lambda a:a["status"]=="Replaced.",
                      replaced,actor="A",tick=13)
            self.call("replacement-retry","replace",lambda a:a["status"]=="Replaced." and a["new_invitation"]=="I2",
                      actor="A",tick=14)
        self.call("final-checkpoint","inspect",lambda a: not a["held"] and
                  a["generation"]==a["local_generation"]==(2 if self.committed else 1)
                  and a["expected_digest"]==a["actual_digest"]==a["local_digest"])

    def negative_evidence_control(self):
        # Work on the same unresolved reservation. Only the observer controls
        # file custody. The service receives no copy of the private journal.
        path = Service(self.root, self.domain).journal
        if any(path.with_name(path.name+suffix).exists() for suffix in ("-wal","-shm","-journal")):
            raise RuntimeError("Attempt journal is not offline")
        retained = self.area / "temporarily-withheld.sqlite"
        if retained.exists():
            raise FileExistsError(retained)
        os.replace(path, retained)
        try:
            self.call("missing-attempt-evidence","recover",lambda a:a["status"]=="Outcome unknown.",
                      actor="B",tick=10)
            self.call("replacement-held-without-evidence","replace",lambda a:a["status"]=="Outcome unknown.",
                      actor="A",tick=10)
            observed = host_state(self.root,self.domain)
            snapshot = state(self.root)
            self.record("host-still-pending-without-journal",observed,snapshot,snapshot,
                        {"recovery_cannot_clear_unknown":observed.get("pending") is True and observed["generation"]==0})
        finally:
            os.replace(retained,path)

    def rollback_marker_control(self):
        # The original is set aside intact while fresh worker processes see an
        # otherwise identical journal. Never export its reservation capability.
        service = Service(self.root,self.domain)
        path = service.journal
        retained = self.area / "withheld-original-marker.sqlite"
        if retained.exists() or any(path.with_name(path.name+s).exists() for s in ("-wal","-shm","-journal")):
            raise RuntimeError("Attempt journal is not offline")
        projection = service.journal_info()
        digest = hashlib.sha256(path.read_bytes()).digest()
        base = state(self.root)
        ext = host_state(self.root,self.domain)
        os.replace(path,retained)
        try:
            shutil.copyfile(retained,path)
            with closing(sqlite3.connect(path)) as db:
                if db.execute("UPDATE attempt SET rollback_completed=0 WHERE slot=1 AND rollback_completed=1").rowcount != 1:
                    raise RuntimeError("Original journal does not contain rollback confirmation")
                db.commit()
            masked = service.journal_info()
            self.call("empty-base-without-rollback-marker","recover",lambda a:a=={"status":"Outcome unknown."},
                      actor="B",tick=10)
            self.call("replacement-held-without-rollback-marker","replace",lambda a:a=={"status":"Outcome unknown."},
                      actor="A",tick=10)
            observed = host_state(self.root,self.domain)
            after = state(self.root)
            self.record("host-still-pending-without-rollback-marker",observed,base,after,
                        {"only_rollback_evidence_withheld":projection.get("rollback_completed") is True
                           and masked==dict(projection,rollback_completed=False) and service.journal_info()==masked,
                         "reservation_retained":masked.get("reservation_retained") is True and masked.get("resolved") is None,
                         "empty_original_base":original_domain_is(after["domain"],False) and base==after
                           and after["domain"]["domain_digest"] == self.report["initial"][self.name]["domain"]["domain_digest"],
                         "external_unchanged":ext==observed and observed.get("pending") is True and observed["generation"]==0},
                        journal_before_mask=projection,journal_while_masked=masked)
        finally:
            os.replace(retained,path)
        if hashlib.sha256(path.read_bytes()).digest() != digest or service.journal_info()!=projection:
            raise RuntimeError("Exact original attempt journal was not restored")


def run(phase, work, branch):
    os.umask(0o077)
    work = work.resolve()
    log = work / "transcript.json"
    if phase == "prepare":
        work.mkdir(parents=True, exist_ok=True)
        if log.exists():
            raise FileExistsError(log)
        run_id = secrets.token_hex(8)
        sources = [HERE/"run_probe.py",HERE/"pending_service.py",H14/"external_service.py",
                   H13/"run_probe.py",H13/"recovery_service.py",
                   *(H12/f for f in ("fixture.py","access.py","variants.py","custody.py"))]
        report = {"run_id":run_id,"hostname":platform.node(),"uid":os.getuid(),"user":getpass.getuser(),
                  "started_utc":now(),"sqlite":sqlite3.sqlite_version,"python":platform.python_version(),
                  "kernel":platform.release(),"filesystem":subprocess.check_output(
                       ["findmnt","-n","-o","FSTYPE","-T",str(work)],text=True).strip(),
                  "domains":{b:"h15-"+run_id+"-"+b for b in ("postcommit","precommit")},
                  "source_sha256":{str(s.relative_to(HERE.parent)):hashlib.sha256(s.read_bytes()).hexdigest()
                                   for s in sources}, "phases":[],"cases":[],"initial":{}}
    else:
        report = json.loads(log.read_text(encoding="utf-8"))
    sequence = (phase,branch)
    executed = [(p["phase"],p["branch"]) for p in report["phases"]]
    if sequence in executed:
        raise RuntimeError("Phase already recorded")
    if phase in ("interrupt","reconnect") and ("prepare",None) not in executed:
        raise RuntimeError("Run preparation first")
    if phase == "reconnect" and ("interrupt",branch) not in executed:
        raise RuntimeError("Settle the interrupted writer before reconnecting")
    if phase == "report" and not all(("reconnect",b) in executed for b in report["domains"]):
        raise RuntimeError("Missing reconnection branch")
    before = len(report["cases"]); start = now()
    try:
        if phase == "prepare":
            for b in report["domains"]:
                Branch(work,b,phase,report).prepare()
        elif phase == "interrupt":
            Branch(work,branch,phase,report).interrupt()
        elif phase == "reconnect":
            Branch(work,branch,phase,report).reconnect()
    except Exception:
        error = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token: error = error.replace(token,"[redacted]")
        report["cases"].append({"phase":phase,"branch":branch,"case":"execution-error",
                                "actual":error,"verdict":"INCONCLUSIVE","utc":now()})
    new = report["cases"][before:]
    report["phases"].append({"phase":phase,"branch":branch,"started_utc":start,"ended_utc":now(),
                             "totals":dict(Counter(x["verdict"] for x in new))})
    report["totals"]=dict(Counter(x["verdict"] for x in report["cases"]))
    save(log,report)
    if phase == "report":
        report["ended_utc"]=now()
        save(work/"results.json",report)
    print(json.dumps({"phase":phase,"branch":branch,"domains":report["domains"],"totals":report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        req=json.loads(sys.argv[4])
        result=packet(Path(sys.argv[2]),sys.argv[3],req.pop("cmd"),req)
        print(json.dumps({"pid":os.getpid(),"reply":result}),flush=True)
    else:
        parser=argparse.ArgumentParser(description=__doc__)
        parser.add_argument("phase",choices=("prepare","interrupt","reconnect","report"))
        parser.add_argument("work",type=Path)
        parser.add_argument("branch",nargs="?",choices=("postcommit","precommit"))
        args=parser.parse_args()
        if (args.phase in ("interrupt","reconnect")) != bool(args.branch):
            parser.error("interrupt/reconnect require a branch; prepare/report take none")
        sys.exit(run(args.phase,args.work,args.branch))
