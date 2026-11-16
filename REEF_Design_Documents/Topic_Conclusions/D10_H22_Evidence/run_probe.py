"""Observe reef's original H20 writer across two crashes of the Windows decision witness."""

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import traceback
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
H21 = HERE.parent / "D10_H21_Evidence"
spec = importlib.util.spec_from_file_location("h21_probe", H21 / "run_probe.py")
h21 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h21)
h20, h17, h16 = h21.h20, h21.h17, h21.h16
BRANCHES = ("decided", "undecided")


def exec_original(root, domain, ready):
    """Publish the PID first. exec preserves that PID for the original unmodified worker."""
    h16.save(ready, {"writer_pid":os.getpid(), "utc":h16.now(), "domain_id":domain})
    args = [sys.executable, "-B", str(h21.H20 / "run_probe.py"), "--worker", str(root), domain,
            json.dumps({"cmd":"accept", "actor":"standing", "tick":8})]
    os.execv(sys.executable, args)


def guest_observation(root, domain):
    # All source rows below are read locally. An observer must never call the parked witness.
    persisted = h21.inspection(root, domain)
    history = h21.observe_history(root, domain)
    return {"domain_visible":h16.state(root), "history":history, "proof":history["proof"],
            "journal":history["journal"], "verified_receipt":history["verified_receipt"],
            "claim_sha256":persisted["claim_sha256"], "logical_sha256":persisted["logical_sha256"],
            "integrity":persisted["integrity"], "original_target":h21.original_target(root, domain)}


class Branch(h21.Branch):
    def original(self):
        baseline = self.report["initial"][self.name]
        ready = self.area / "writer-ready.json"
        if ready.exists():
            raise FileExistsError(ready)
        command = [sys.executable, "-B", __file__, "--exec-original", str(self.root), self.domain, str(ready)]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            service = h21.Service(self.root, self.domain)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and writer.poll() is None:
                with closing(h21.fixture.connect(service.journal, readonly=True)) as journal:
                    attempt = journal.execute("SELECT 1 FROM attempt WHERE slot=1").fetchone()
                if attempt:
                    break
                time.sleep(0.008)
            else:
                raise RuntimeError("Original writer never reached a durable reservation")
            started = json.loads(ready.read_bytes())
            observed = guest_observation(self.root, self.domain)
            marker = {"branch":self.name, "domain_id":self.domain, "writer_pid":writer.pid,
                      "writer_ready_utc":started["utc"], "utc":h16.now(), **observed}
            checks = {
                "live_original_worker":started["writer_pid"] == writer.pid and started["domain_id"] == self.domain
                    and writer.poll() is None,
                "only_committed_base_visible":observed["domain_visible"] == baseline
                    and h16.original_domain(baseline["domain"], False) and not observed["verified_receipt"]["present"],
                "original_journal_retained":h16.journal_open(observed["journal"])
                    and len(observed["claim_sha256"]) == 64 and observed["original_target"]["target"] != baseline["domain"]["domain_digest"],
                "prepared_authenticated_marker":observed["proof"]["state"] == "prepared" and observed["proof"]["authenticated"],
                "all_persistent_inputs_intact":set(observed["logical_sha256"]) == {"domain","checkpoint","attempt","manifest"}
                    and all(v == "ok" for v in observed["integrity"].values()),
            }
            self.record("original-reservation-visible", marker, baseline, observed["domain_visible"], checks,
                        original_target=observed["original_target"], claim_sha256=observed["claim_sha256"],
                        history=observed["history"])
            h20.require(checks)
            h16.save(self.area / "at-request.json", marker)
            wire, errors = writer.communicate(timeout=14)
        packet = json.loads(wire)
        trace = packet["rpc_trace"]
        after = guest_observation(self.root, self.domain)
        failure = trace[-1]
        outcome = {"branch":self.name, "domain_id":self.domain, "writer_pid":writer.pid, "exit_status":writer.returncode,
                   "writer_ready_utc":started["utc"], "observed_utc":h16.now(), "reply":packet["reply"], "rpc_trace":trace,
                   "transport_failure":{k:failure.get(k) for k in ("exception_type","cause_type","errno","started_utc","ended_utc")},
                   "caller_packet_bytes":len(wire), "stderr_bytes":len(errors), **after}
        checks = {
            "same_worker_exited_normally":packet["pid"] == writer.pid and writer.returncode == 0 and not errors,
            "actual_caller_unavailable":packet["reply"] == h16.OFFLINE,
            "decision_request_failed_without_successful_ack":
                [(x["op"], x["ok"]) for x in trace] == [("read",True),("begin_accept",True),("read",True),("decide_commit",False)],
            "transport_closed_on_decision":failure["exception_type"] == "Unavailable"
                and failure["cause_type"] in {"RemoteDisconnected","ConnectionResetError","ConnectionAbortedError","BrokenPipeError"},
            "no_local_acceptance_or_lost_reservation":after == observed,
        }
        self.record("original-call-during-witness-crash", outcome, baseline, after["domain_visible"], checks)
        h16.save(self.area / "after-witness-death.json", outcome)
        h20.require(checks)
        self.outage_queries()

    def outage_queries(self):
        # The host keeps the witness down until this phase returns.
        def failed_read(trace):
            return (len(trace) == 1 and trace[0]["op"] == "read" and not trace[0]["ok"]
                    and trace[0]["exception_type"] == "Unavailable")

        self.call("outage-diagnostic", "inspect", lambda r:r["held"] and r["reason"] == "external checkpoint unavailable"
                  and r["generation"] is None, trace_check=failed_read)
        requests = (("decision","status",{"actor":"A"}), ("delivery","status",{"actor":"A","kind":"delivery"}),
                    ("outsider-status","status",{"actor":"outsider"}), ("recovery","recover",{"actor":"B"}),
                    ("replacement","replace",{"actor":"A"}), ("acceptance","accept",{"actor":"B"}),
                    ("fresh-write","admit",{"actor":"A","invitation":"I3"}))
        for name, cmd, params in requests:
            self.call("outage-"+name, cmd, lambda r:r == h16.OFFLINE, trace_check=failed_read, tick=10, **params)

    def kill_case(self):
        return next(c for c in self.report["cases"] if c["branch"] == self.name and c["case"] == "original-reservation-visible")

    def restart(self):
        self.committed = False  # Both application databases still hold the open I1.
        self.call("durable-proof-on-reopen","proof",lambda r:r["state"] == "prepared" and r["present"] and r["authenticated"])
        h17.Branch.restart(self)
        cases = {c["case"]:c for c in self.report["cases"] if c["branch"] == self.name}
        original = cases["original-call-during-witness-crash"]["actual"]
        resolution = cases["resolve-original"]
        final = cases["final-checkpoint"]["after"]["domain"]
        self.report["safety"][self.name] = {
            "original_caller_reply":original["reply"], "original_transport_failure":original["transport_failure"],
            "original_writer_pid":original["writer_pid"], "original_writer_exit":original["exit_status"],
            "guest_commitments_after_original":original["domain_visible"]["domain"]["commitment_count"],
            "recovery_reply":resolution["actual"], "recovery_evidence":resolution["recovery_evidence"],
            "recovery_commitment_count":resolution["after"]["domain"]["commitment_count"],
            "final_commitment_count":final["commitment_count"], "replacement_reply":cases["replacement-after-recovery"]["actual"],
            "final_queue_ids":final["queue_ids"], "final_receipts":final["receipts"], "final_links":final["replacement_links"],
            "final_effects":final["effects"], "final_grant_rows":final["grant_rows"], "final_awake":final["awake"],
        }


def run(phase, work, branch):
    work = work.resolve()
    log = work / "transcript.json"
    if phase == "prepare":
        work.mkdir(exist_ok=False, parents=True)
        report = h17.new_report()
        report["domains"] = {b:"h22-"+report["run_id"]+"-"+b for b in BRANCHES}
        report["safety"] = {}
        for src in (HERE/"run_probe.py", H21/"run_probe.py", h21.H20/"run_probe.py", h21.H20/"decision_service.py",
                    h20.H19/"snapshot.py", h20.H18/"run_probe.py", h20.H18/"proof_service.py"):
            report["source_sha256"][src.relative_to(HERE.parent).as_posix()] = hashlib.sha256(src.read_bytes()).hexdigest()
        report["filesystem"] = subprocess.check_output(["findmnt","-n","-o","FSTYPE","-T",str(work)],text=True).strip()
    else:
        report = json.loads(log.read_bytes())
    done = {(p["phase"],p["branch"]) for p in report["phases"]}
    if ((phase,branch) in done or (phase != "prepare" and ("prepare",None) not in done)
            or (phase == "restart" and ("original",branch) not in done)
            or (phase == "report" and not all(("restart",b) in done for b in BRANCHES))):
        raise ValueError("Invalid or repeated phase")
    start, offset = h16.now(), len(report["cases"])
    try:
        if phase == "prepare":
            for name in BRANCHES:
                Branch(work,name,phase,report).prepare()
        elif phase in ("original","restart"):
            getattr(Branch(work,branch,phase,report),phase)()
    except Exception:
        detail = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token:
            detail = detail.replace(token,"[redacted]")
        report["cases"].append({"case":"execution-error","branch":branch,"phase":phase,
                                "actual":detail,"verdict":"INCONCLUSIVE","utc":h16.now()})
    new = report["cases"][offset:]
    report["phases"].append({"phase":phase,"branch":branch,"started_utc":start,"ended_utc":h16.now(),
                             "totals":dict(Counter(c["verdict"] for c in new))})
    report["totals"] = dict(Counter(c["verdict"] for c in report["cases"]))
    if phase == "report":
        report["ended_utc"] = h16.now()
        h16.save(work/"results.json",report)
    h16.save(log,report)
    print(json.dumps({"phase":phase,"branch":branch,"domains":report["domains"],"totals":report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:2] == ["--exec-original"]:
        exec_original(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase",choices=("prepare","original","restart","report"))
    parser.add_argument("work",type=Path)
    parser.add_argument("branch",choices=BRANCHES,nargs="?")
    args = parser.parse_args()
    if (args.phase in ("original","restart")) != bool(args.branch):
        parser.error("Specify a branch for original and restart only")
    sys.exit(run(args.phase,args.work,args.branch))
