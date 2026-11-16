"""Kill H20's original I1 writer on either side of the Windows decision, before its guest commit."""

import argparse
import hashlib
import importlib.util
import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
import traceback
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
H20 = HERE.parent / "D10_H20_Evidence"
sys.path.insert(0, str(H20))
spec = importlib.util.spec_from_file_location("h20_probe", H20 / "run_probe.py")
h20 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h20)
from snapshot import inspection, observe_history
from decision_service import fingerprints, fixture

h18, h17, h16 = h20.h18, h20.h17, h20.h16
Service = h20.Service
BRANCHES = ("decided", "undecided")
POINTS = dict(decided="before-guest-commit", undecided="before-external-decision")


def original_target(root, domain):
    # Extract only public digests from the actual original journal; no capability leaves the guest.
    row = Service(root, domain)._attempt()
    return {k: row[k] for k in ("target", "target_visibility", "receipt_sha")}


def late_payload(root, domain, kill_record):
    # Model a delayed sender. Use only an in-memory clone to derive the exact
    # original signed bytes; never install them or put the claim on disk.
    probe = Service(root,domain)
    row = probe._attempt()
    with closing(fixture.connect(probe.db,readonly=True)) as source, closing(sqlite3.connect(":memory:")) as clone:
        source.backup(clone)
        clone.row_factory = sqlite3.Row
        clone.execute("BEGIN")
        receipt = probe._prepare_acceptance(clone,row["actor"],row["tick"])["receipt"]
        digest = hashlib.sha256(fixture.encode(receipt)).hexdigest()
        h20.require({"same_signed_original_receipt":digest == kill_record["original_target"]["receipt_sha"],
                     "same_staged_target":fingerprints(clone) == (row["target"],row["target_visibility"]),
                     "same_original_claim":hashlib.sha256(row["claim"].encode("ascii")).hexdigest() == kill_record["claim_sha256"]})
        clone.rollback()
    return {**probe._claim_args(row), "receipt":receipt}


def late_client(root, domain):
    # The adversarial request arrives on stdin, never in argv, logs or normal recovery inputs.
    service = Service(root,domain)
    try:
        service.rpc("decide_commit", **json.load(sys.stdin))
        reply = {"result":"accepted"}
    except h20.Conflict:
        reply = {"result":"conflict", "http_status":409}
    return {"reply":reply, "pid":os.getpid(), "rpc_trace":service.rpc_trace}


class Branch(h20.Branch):
    def kill(self):
        base = self.report["initial"][self.name]
        decided = self.name == "decided"
        command = [sys.executable, "-B", str(HERE / "kill_boundary.py"), "--writer",
                   str(self.root), self.domain, self.name]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                if not select.select([writer.stderr], [], [], 20)[0]:
                    raise TimeoutError("Writer did not reach its expected kill point")
                line = writer.stderr.readline()
                if not line.startswith(b"{"):
                    raise RuntimeError("Writer failed before its barrier: " + line.decode(errors="replace"))
                point = json.loads(line)
                trace, validated = point["rpc_trace"], point["validated_reservation"]
                before = h16.state(self.root)
                ext = h16.host_state(self.root, self.domain)
                history = observe_history(self.root, self.domain)
                receipts, proof, journal = history["verified_receipt"], history["proof"], history["journal"]
                persisted = inspection(self.root, self.domain)
                inventory = h20.input_inventory(self.root)
                target = original_target(self.root, self.domain)
                checks = {
                    "live_original_at_requested_statement": writer.poll() is None and point["writer_pid"] == writer.pid
                        and point["observer_point"] == POINTS[self.name] and point["transaction_open"],
                    "ordered_successful_original_requests": h20.trace_is(trace, "read", "begin_accept", "read",
                                                                         *(["decide_commit"] if decided else []))
                        and point["decision_status"] == ("committed" if decided else "undecided"),
                    "rechecked_original_anchor": validated["validated"] and validated["transaction_open"]
                        and all(validated[k] == trace[2][k] == ext[k] for k in ("generation","pending","digest","visibility"))
                        and ext["pending"] and ext["generation"] == 0 and ext["digest"] == base["domain"]["domain_digest"],
                    "original_claim_and_signed_target_digests_match": point["claim_sha256"] == persisted["claim_sha256"]
                        and point["base"] == ext["digest"] and point["generation"] == 0
                        and point["target"] == target["target"] != ext["digest"]
                        and point["target_visibility"] == target["target_visibility"]
                        and point["receipt_sha256"] == target["receipt_sha"],
                    "independently_read_base_only": before == base and h16.original_domain(before["domain"], False)
                        and history["offer_state"] == "open" and history["receipt_count"] == history["commitment_count"] == 0
                        and receipts == {"present":False, "verified":False, "sha256":None, "binding":None}
                        and not history["journal_target_digest_matches"] and not history["journal_receipt_hash_matches"],
                    "only_prepared_local_proof": h16.journal_open(journal) and proof["present"] and proof["authenticated"]
                        and proof["branch"] == self.domain and proof["state"] == "prepared" and proof["operation"] == "accept-I1",
                    "all_four_durable_inputs_observed": set(persisted["logical_sha256"]) == {"domain","checkpoint","attempt","manifest"}
                        and all(v == "ok" for v in persisted["integrity"].values()),
                }
                marker = {"branch":self.name, "domain_id":self.domain, "point":point, "domain_visible":before,
                          "external":ext, "proof":proof, "journal":journal, "history":history,
                          "verified_receipt":receipts, "claim_sha256":persisted["claim_sha256"],
                          "original_target":target, "logical_sha256":persisted["logical_sha256"]}
                self.record("verified-kill-point", point, base, before, checks, external=ext, history=history,
                            original_target=target, claim_sha256=persisted["claim_sha256"], inventory=inventory)
                h20.require(checks)
                trigger = self.area / "kill-now"
                if trigger.exists():
                    raise FileExistsError(trigger)
                h16.save(self.area / "at-kill.json", marker)
                h18.await_file(trigger, 60)
                if writer.poll() is not None:
                    raise RuntimeError("Original writer exited before SIGKILL")
                sent = h16.now()
                os.kill(writer.pid, signal.SIGKILL)
                code = writer.wait(timeout=10)
                wire, diagnostics = writer.communicate(timeout=5)
            finally:
                if writer.poll() is None:
                    writer.kill()
                    writer.wait(timeout=5)
        after = h16.state(self.root)
        cold = observe_history(self.root, self.domain)
        after_files = inspection(self.root, self.domain)
        actual = {"signal":"SIGKILL", "signal_number":int(signal.SIGKILL), "writer_pid":writer.pid,
                  "sent_utc":sent, "exit_status":code, "caller_reply_bytes":len(wire),
                  "stderr_bytes_after_marker":len(diagnostics)}
        checks = {
            "actually_killed_without_reply": code == -signal.SIGKILL and not wire and not diagnostics,
            "all_persistent_guest_inputs_survived_without_restore": persisted == after_files,
            "no_local_acceptance_published": after == before and cold == history,
            "same_original_pending_reservation": ext == h16.host_state(self.root, self.domain) and ext["pending"],
        }
        self.record("original-writer-killed", actual, before, after, checks, history=cold, external=ext,
                    logical_sha256=after_files["logical_sha256"], claim_sha256=after_files["claim_sha256"])
        h20.require(checks)

    def call(self, case, cmd, check, state_check=None, trace_check=None, **params):
        before = h16.state(self.root)
        # Run the archived H20 worker as its own process with just the service root, domain and public request.
        packet = h20.independent_worker(self.root, self.domain, cmd, **params)
        after = h16.state(self.root)
        reply, evidence = packet["reply"], packet.get("recovery_evidence")
        checks = {"actual_caller_reply":check(reply), "guest_state":state_check(before,after) if state_check else before == after}
        if trace_check:
            checks["witness_trace"] = trace_check(packet["rpc_trace"])
        if case == "resolve-original":
            k = self.kill_case()
            target = k["original_target"]
            receipt_sha = target["receipt_sha"] if self.name == "decided" else None
            decided = self.name == "decided"
            expected = {"branch": self.domain, "operation":"accept-I1", "decision":"committed" if decided else "aborted",
                        "claim_sha256":k["claim_sha256"], "base_digest":before["domain"]["domain_digest"],
                        "target_digest":target["target"], "base_generation":0, "external_receipt_sha256":receipt_sha,
                        "verified_signed_receipt":decided, "reinstalled":decided}
            checks["decision_bound_to_original_reservation_and_signed_target"] = evidence == expected
        self.record(case, reply, before, after, checks, command=cmd, request=params, worker_pid=packet["pid"],
                    rpc_trace=packet["rpc_trace"], recovery_evidence=evidence)
        if case == "resolve-original":
            history = observe_history(self.root,self.domain)
            marker = {"branch":self.name, "domain_id":self.domain, "external":h16.host_state(self.root,self.domain),
                      "recovery_reply":reply, "history":history, "verified_receipt":history["verified_receipt"],
                      "domain_visible":after, "recovery_evidence":evidence}
            h16.save(self.area / "at-resolution.json", marker)
            h18.await_file(self.area / "resolution-observed", 60)
            if self.name == "undecided":
                self.replay_after_abort(marker)
        return reply

    def kill_case(self):
        return next(c for c in self.report["cases"] if c["branch"] == self.name and c["case"] == "verified-kill-point")

    def restart(self):
        # Both first guest reads must have *zero* C1, including the branch already decided on Windows.
        self.committed = False
        self.call("durable-proof-on-reopen", "proof", lambda r:r["state"] == "prepared" and r["present"] and r["authenticated"])
        h17.Branch.restart(self)
        cases = {c["case"]:c for c in self.report["cases"] if c["branch"] == self.name}
        accepted = cases["resolve-original"]["after"]["domain"]
        final = cases["final-checkpoint"]["after"]["domain"]
        self.report["safety"][self.name] = {
            "guest_commit_at_kill":False, "windows_commit_at_kill":self.name == "decided",
            "original_writer_exit":cases["original-writer-killed"]["actual"],
            "recovery_reply":cases["resolve-original"]["actual"], "recovery_evidence":cases["resolve-original"]["recovery_evidence"],
            "recovery_commitment_count":accepted["commitment_count"], "final_commitment_count":final["commitment_count"],
            "replacement_reply":cases["replacement-after-recovery"]["actual"],
            "final_queue_ids":final["queue_ids"], "final_receipts":final["receipts"], "final_links":final["replacement_links"],
            "final_effects":final["effects"], "final_grant_rows":final["grant_rows"], "final_awake":final["awake"],
        }

    def recover_precommit(self, base, pending):
        self.call("legacy-finish-refused", "legacy-recover", lambda r:r == h16.UNKNOWN,
                  trace_check=lambda t: [(e["op"], e["ok"]) for e in t] == [("read",True),("finish",False)]
                  and t[1]["exception_type"] == "Conflict", actor="B", tick=10)
        if self.name == "decided":
            self.call("competing-abort-refused", "challenge-abort", lambda r:r == {"result":"conflict","http_status":409},
                      trace_check=lambda t:len(t) == 1 and t[0]["op"] == "decide_abort" and not t[0]["ok"]
                      and t[0]["exception_type"] == "Conflict")
        info = inspection(self.root,self.domain)
        ext = h16.host_state(self.root,self.domain)
        history = observe_history(self.root,self.domain)
        k = self.kill_case()
        self.record("original-hold-after-challenges", ext, base, h16.state(self.root), {
            "same_pending_checkpoint":ext == pending and ext["pending"],
            "same_guest_and_claim":history == k["history"] and h16.state(self.root) == base and info["claim_sha256"] == k["claim_sha256"],
        }, history=history, claim_sha256=info["claim_sha256"])
        if self.name == "decided":
            self.materialize_decided(base, k)
        else:
            self.delayed = late_payload(self.root,self.domain,k)
            self.release_true_noncommit(base, pending)

    def replay_after_abort(self, resolved):
        payload, self.delayed = self.delayed, None
        # Fail closed: run the stale request only after the real recovery sealed the abort.
        h20.require({"control_already_sealed":resolved["recovery_reply"] == h18.ABORTED
                     and resolved["recovery_evidence"]["decision"] == "aborted" and not resolved["external"]["pending"]})
        proc = subprocess.run([sys.executable, "-B", str(HERE/"run_probe.py"), "--late-client", str(self.root), self.domain],
                              input=json.dumps(payload).encode(), capture_output=True, timeout=12, check=True)
        packet = json.loads(proc.stdout)
        trace = packet["rpc_trace"]
        after = h16.state(self.root)
        checks = {
            "stale_original_commit_conflicts":packet["reply"] == {"result":"conflict","http_status":409}
                and len(trace) == 1 and trace[0]["op"] == "decide_commit" and not trace[0]["ok"] and trace[0]["exception_type"] == "Conflict",
            "guest_base_and_closed_original_unchanged":after == resolved["domain_visible"]
                and observe_history(self.root,self.domain) == resolved["history"],
            "released_external_base_unchanged":h16.host_state(self.root,self.domain) == resolved["external"],
        }
        self.record("stale-commit-after-abort-refused", packet["reply"], resolved["domain_visible"], after, checks,
                    worker_pid=packet["pid"], rpc_trace=trace, request_source="isolated delayed original RPC",
                    original_receipt_sha256=self.kill_case()["original_target"]["receipt_sha"],
                    original_claim_sha256=self.kill_case()["claim_sha256"])
        h20.require(checks)

    def materialize_decided(self, base, kill_record):
        target = kill_record["original_target"]
        expected = dict(base["domain"], offers={"I1":"accepted", "I9":"open"}, commitments={"I1":"C1"}, commitment_count=1,
                        receipts={"I1":{"operation":"accept-I1","order":1,"sha256":target["receipt_sha"]}},
                        domain_digest=target["target"])
        self.call("resolve-original","recover", lambda r:r == h16.COMMITTED,
                  lambda before,after:before == base and after["domain"] == expected and after["local_checkpoint"] == {
                      "generation":1,"pending":0,"digest":target["target"],"visibility":target["target_visibility"]},
                  trace_check=lambda t:h20.trace_is(t, "read","decision_read","finish"), actor="B", tick=11)
        synced = h16.state(self.root)
        history, ext = observe_history(self.root,self.domain), h16.host_state(self.root,self.domain)
        old = kill_record["history"]
        self.record("installed-signed-original", history, base, synced, {
            "one_newly_materialized_C1":old["receipt_count"] == old["commitment_count"] == 0
                and history["receipt_count"] == history["commitment_count"] == 1 and history["commitment"] == "C1",
            "signature_and_exact_original_target":history["verified_receipt"] == {
                "present":True, "verified":True, "sha256":target["receipt_sha"], "binding":h20.RECEIPT}
                and history["journal_receipt_hash_matches"] and history["journal_target_digest_matches"],
            "original_attempt_closed":history["journal"]["resolved"] == "committed" and not history["journal"]["reservation_retained"],
            "prepared_marker_advanced":old["proof"]["state"] == "prepared" and history["proof"]["state"] == "committed"
                and history["proof"]["authenticated"] and history["proof"]["marker_tag"] != old["proof"]["marker_tag"],
            "checkpoint_confirms_only_original_target":ext == {"generation":1, "pending":False, "digest":target["target"],
                                                                "visibility":target["target_visibility"]},
            "complete_domain_projection_and_no_other_business_effects":synced["domain"] == expected,
        }, external=ext)
        self.call("repeat-original-resolution","recover", lambda r:r == h16.COMMITTED,
                  trace_check=lambda t:h20.trace_is(t,"read"), actor="B", tick=11)
        self.call("decision-after-recovery","status", lambda r:r == h16.ACCEPTED, actor="A", tick=12)
        self.call("original-acceptance-retry","accept", lambda r:r == h16.COMMITTED, actor="B", tick=12)
        self.call("replacement-after-recovery","replace", lambda r:r == {
                  "status":"Replacement did not take effect.","original_state":"accepted"}, actor="A", tick=13)
        def single_admission(before, after):
            new = after["domain"]
            return (new["offers"] == {"I1":"accepted","I3":"open","I9":"open"} and new["queue_ids"] == ["I1","I3","I9"]
                    and not new["replacement_links"] and new["commitment_count"] == 1 and new["commitments"] == {"I1":"C1"}
                    and new["receipts"] == expected["receipts"] and new["effects"] == dict(expected["effects"], charge=3)
                    and new["grant_rows"] == 28 and new["awake"] == "0" and after["local_checkpoint"]["generation"] == 2)
        self.call("I3-after-recovery","admit", lambda r:r == h16.QUEUED, single_admission, actor="A", invitation="I3", tick=13)
        self.call("I3-retry","admit", lambda r:r == h16.QUEUED, actor="A", invitation="I3", tick=14)
        self.final_checkpoint(2)


def run(phase, work, branch):
    work = work.resolve()
    log = work/"transcript.json"
    if phase == "prepare":
        work.mkdir(exist_ok=False, parents=True)
        report = h17.new_report()
        report["domains"] = {b:"h21-"+report["run_id"]+"-"+b for b in BRANCHES}
        report["safety"] = {}
        for source in (HERE/"run_probe.py", HERE/"kill_boundary.py", H20/"run_probe.py", H20/"decision_service.py",
                       h20.H19/"snapshot.py", h20.H18/"run_probe.py", h20.H18/"proof_service.py"):
            report["source_sha256"][source.relative_to(HERE.parent).as_posix()] = hashlib.sha256(source.read_bytes()).hexdigest()
        report["filesystem"] = subprocess.check_output(["findmnt","-n","-o","FSTYPE","-T",str(work)],text=True).strip()
    else:
        report = json.loads(log.read_bytes())
    done = {(p["phase"],p["branch"]) for p in report["phases"]}
    if ((phase,branch) in done or (phase != "prepare" and ("prepare",None) not in done)
            or (phase == "restart" and ("kill",branch) not in done)
            or (phase == "report" and not all(("restart",b) in done for b in BRANCHES))):
        raise ValueError("Invalid or repeated phase")
    start, offset = h16.now(), len(report["cases"])
    try:
        if phase == "prepare":
            for name in BRANCHES:
                Branch(work,name,phase,report).prepare()
        elif phase in ("kill","restart"):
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
    if sys.argv[1:2] == ["--late-client"]:
        print(json.dumps(late_client(Path(sys.argv[2]),sys.argv[3])), flush=True)
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare","kill","restart","report"))
    parser.add_argument("work", type=Path)
    parser.add_argument("branch", choices=BRANCHES, nargs="?")
    args = parser.parse_args()
    if (args.phase in ("kill","restart")) != bool(args.branch):
        parser.error("Specify a branch for kill and restart only")
    sys.exit(run(args.phase,args.work,args.branch))
