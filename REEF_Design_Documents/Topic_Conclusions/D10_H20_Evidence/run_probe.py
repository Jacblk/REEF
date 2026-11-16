"""Restore a reserved guest snapshot and recover using a decision stored outside reef."""

import argparse
import hashlib
import importlib.util
import json
import os
import select
import signal
import subprocess
import sys
import traceback
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
H18 = HERE.parent / "D10_H18_Evidence"
sys.path.insert(0, str(H18))
spec = importlib.util.spec_from_file_location("h18_probe", H18 / "run_probe.py")
h18 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h18)
h17, h16 = h18.h17, h18.h16
H19 = HERE.parent / "D10_H19_Evidence"
sys.path.insert(0, str(H19))
from snapshot import capture, observe_history, restore
from decision_service import Service
from external_service import Conflict

BRANCHES = ("rollback", "uncommitted")
RECEIPT = {"action": "accept", "actor": "standing", "commitment": "C1", "invitation": "I1",
           "issuer": "S", "operation": "accept-I1", "order": 1, "terms": "v1", "tick": 8}


def worker(root, domain, request):
    cmd = request.pop("cmd")
    service = Service(root, domain)
    if cmd == "provision":
        service = Service.provision(root, domain)
        reply = {"status": "Provisioned."}
    elif cmd == "legacy-recover":
        # Deliberately run the old resolver against the same live Windows reservation.
        service = h18.Service(root, domain)
        reply = service.recover(**request)
    elif cmd == "challenge-abort":
        row = service._attempt()
        try:
            service.rpc("decide_abort", generation=row["generation"], digest=row["base"], claim=row["claim"])
            reply = {"result": "accepted"}
        except Conflict:
            reply = {"result": "conflict", "http_status": 409}
    elif cmd == "original":
        reply = h16.h15.packet(root, domain, "original", {})
    elif cmd == "proof":
        reply = service.proof_info()
    elif cmd in {"status", "inspect", "recover", "replace", "accept", "admit"}:
        reply = getattr(service, cmd)(**request)
    else:
        raise ValueError("Unsupported operation")
    return {"pid": os.getpid(), "reply": reply, "rpc_trace": service.rpc_trace,
            "recovery_evidence": getattr(service, "recovery_evidence", None)}


def independent_worker(root, domain, cmd, **params):
    proc = subprocess.run([sys.executable, "-B", str(HERE/"run_probe.py"), "--worker", str(root), domain,
                           json.dumps({"cmd": cmd, **params})], capture_output=True, timeout=25, check=True)
    return json.loads(proc.stdout)


def trace_is(entries, *ops):
    return [(entry["op"], entry["ok"]) for entry in entries] == [(op,True) for op in ops]


def writer_main(root, domain):
    service = Service(root, domain)

    def barrier(point):
        marker = {"observer_point": point, "writer_pid": os.getpid(), "utc": h16.now(),
                  "rpc_trace": service.rpc_trace, "validated_reservation": service.cut_observation}
        print(json.dumps(marker), file=sys.stderr, flush=True)
        instruction = sys.stdin.buffer.read(1)
        if point != "after-recheck" or instruction != b"C":
            raise RuntimeError("Original writer did not receive a valid precommit release")

    return service.accept_at_boundaries(barrier)


def writer_marker(writer, stage):
    if not select.select([writer.stderr], [], [], 20)[0]:
        raise TimeoutError("Original writer did not reach " + stage)
    marker = json.loads(writer.stderr.readline())
    if writer.poll() is not None or marker["observer_point"] != stage or marker["writer_pid"] != writer.pid:
        raise RuntimeError("Original writer is not at the requested barrier")
    return marker


def input_inventory(root):
    service = h18.Service(root, "inventory")
    databases = (service.db, service.checkpoint, service.journal)
    inputs = set(databases) | {service.proof_path}
    files = {p for p in root.rglob("*") if p.is_file()}
    companions = {Path(str(db)+suffix) for db in databases for suffix in ("-wal", "-shm", "-journal")}
    if not inputs <= files <= inputs | companions:
        raise RuntimeError("Unexpected service-root inventory")
    return sorted(str(p.relative_to(root)) for p in files)


def require(checks):
    failed = [key for key, value in checks.items() if not value]
    if failed:
        raise RuntimeError("Experiment prerequisites failed: " + ", ".join(failed))


class Branch(h18.Branch):
    def prepare(self):
        self.area.mkdir()
        packet = independent_worker(self.root, self.domain, "provision")
        base = h16.state(self.root)
        ext = h16.host_state(self.root, self.domain)
        proof = Service(self.root, self.domain).proof_info()
        self.report["initial"][self.name] = base
        self.record("open-and-registered", packet["reply"], None, base, {
            "one_registration": trace_is(packet["rpc_trace"], "register"),
            "open_original": h16.original_domain(base["domain"], False),
            "initial_proof_pinned": proof["authenticated"] and proof["state"] == "prepared"
                and proof["operation"] == "accept-I1" and proof["branch"] == self.domain,
            "initial_checkpoint_matches_guest": ext["generation"] == 0 and not ext["pending"]
                and ext["digest"] == base["domain"]["domain_digest"] == base["local_checkpoint"]["digest"]
        }, worker_pid=packet["pid"], rpc_trace=packet["rpc_trace"], external=ext, proof=proof)

    def call(self, case, cmd, check, state_check=None, trace_check=None, **params):
        before = h16.state(self.root)
        packet = independent_worker(self.root, self.domain, cmd, **params)
        after = h16.state(self.root)
        reply = packet["reply"]
        checks = {"actual_caller_reply": check(reply),
                  "guest_state": state_check(before,after) if state_check else before == after}
        if trace_check:
            checks["witness_trace"] = trace_check(packet["rpc_trace"])
        if case == "resolve-original":
            evidence = packet["recovery_evidence"] or {}
            capture_record = next(r for r in self.report["cases"] if r["branch"] == self.name
                                  and r["case"] == "snapshot-inside-original-reservation")
            truth_record = next(r for r in self.report["cases"] if r["branch"] == self.name
                                and r["case"] == "ground-truth-before-restore")
            persisted = self.name == "rollback"
            checks["decision_bound_to_original_claim"] = (
                evidence.get("branch") == self.domain and evidence.get("operation") == "accept-I1"
                and evidence.get("claim_sha256") == capture_record["actual"]["claim_sha256"]
                and evidence.get("base_generation") == 0 and evidence.get("base_digest") == before["domain"]["domain_digest"]
                and evidence.get("decision") == ("committed" if persisted else "aborted"))
            checks["original_external_receipt_and_installation"] = (
                evidence.get("external_receipt_sha256") == truth_record["actual"]["verified_receipt"]["sha256"]
                and evidence.get("verified_signed_receipt") is persisted and evidence.get("reinstalled") is persisted)
        self.record(case, reply, before, after, checks, command=cmd, request=params,
                    worker_pid=packet["pid"], rpc_trace=packet["rpc_trace"],
                    recovery_evidence=packet.get("recovery_evidence"))
        if case == "resolve-original":
            # Freeze the supervisor after the caller exits. The controller independently
            # verifies the terminal Windows decision and original finish before any new write.
            cold = observe_history(self.root,self.domain)
            h16.save(self.area/"at-resolution.json", {"branch": self.name, "domain_id": self.domain,
                     "external": h16.host_state(self.root,self.domain), "recovery_reply": reply,
                     "history": cold, "verified_receipt": cold["verified_receipt"], "domain_visible": after})
            h18.await_file(self.area/"resolution-observed", 60)
        return reply

    def observer_point(self, marker, evidence, image):
        return {"branch": self.name, "domain_id": self.domain, "point": marker,
                "domain_visible": h16.state(self.root), "external": h16.host_state(self.root, self.domain),
                "proof": evidence["proof"], "journal": evidence["journal"],
                "verified_receipt": evidence["verified_receipt"], "history": evidence,
                "claim_sha256": image["claim_sha256"], "backup_sha256": image["image_sha256"],
                "logical_sha256": image["logical_sha256"]}

    def history(self):
        base = self.report["initial"][self.name]
        committed = self.name == "rollback"
        image_path = self.area / "pending-snapshot"
        cmd = [sys.executable, "-B", str(HERE/"run_probe.py"), "--writer", str(self.root), self.domain]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                pre = writer_marker(writer, "after-recheck")
                inventory = input_inventory(self.root)
                image = capture(self.root, self.domain, image_path)
                before = observe_history(self.root, self.domain)
                snap = self.observer_point(pre, before, image)
                trace = pre["rpc_trace"]
                checked = pre["validated_reservation"]
                checks = {
                    "successful_final_recheck_inside_transaction": checked["validated"] and checked["transaction_open"]
                        and [x["op"] for x in trace] == ["read", "begin_accept", "read"] and all(x["ok"] for x in trace)
                        and all(checked[k] == trace[-1][k] == snap["external"][k]
                                for k in ("generation","pending","digest","visibility")),
                    "witness_holds_original_base": snap["external"]["pending"] and snap["external"]["generation"] == 0
                        and snap["external"]["digest"] == base["domain"]["domain_digest"],
                    "snapshot_covers_every_persistent_input": image["source_matches_snapshot"]
                        and set(image["logical_sha256"]) == {"domain","checkpoint","attempt","manifest"}
                        and set(image["image_sha256"]) == set(image["logical_sha256"])
                        and all(v == "ok" for v in image["integrity"].values()),
                    "consistent_prepared_view": snap["domain_visible"] == base and h16.journal_open(before["journal"])
                        and before["proof"]["authenticated"] and before["proof"]["state"] == "prepared"
                        and before["offer_state"] == "open" and before["commitment_count"] == before["receipt_count"] == 0
                        and not before["verified_receipt"]["present"],
                }
                self.record("snapshot-inside-original-reservation", image, base, snap["domain_visible"], checks,
                            inventory=inventory, original_point=pre, history=before, external=snap["external"])
                require(checks)
                h16.save(self.area/"at-snapshot.json", snap)
                h18.await_file(self.area/"snapshot-observed", 60)
                if committed:
                    writer.stdin.write(b"C")
                    writer.stdin.flush()
                    marker = writer_marker(writer, "postcommit")
                else:
                    marker = pre
                truth = observe_history(self.root, self.domain)
                window = self.observer_point(marker, truth, image)
                receipt = truth["verified_receipt"]
                checks = {
                    "original_worker_remains_live": writer.poll() is None and marker["writer_pid"] == writer.pid,
                    "original_reservation_unfinished": window["external"] == snap["external"]
                        and marker["rpc_trace"][:len(trace)] == trace and truth["journal"] == before["journal"],
                    "commit_authorization_order": [(r["op"],r["ok"]) for r in marker["rpc_trace"][len(trace):]]
                        == ([("decide_commit",True)] if committed else []),
                    "durable_original_outcome": h16.original_domain(window["domain_visible"]["domain"], committed)
                        and truth["receipt_count"] == truth["commitment_count"] == int(committed)
                        and truth["offer_state"] == ("accepted" if committed else "open")
                        and truth["commitment"] == ("C1" if committed else None),
                    "original_receipt_binding": receipt["present"] is committed and receipt["verified"] is committed
                        and receipt["binding"] == (RECEIPT if committed else None)
                        and truth["journal_receipt_hash_matches"] is committed
                        and receipt["sha256"] == window["domain_visible"]["domain"]["receipts"].get("I1",{}).get("sha256"),
                    "marker_changed_only_on_commit": truth["proof"]["authenticated"]
                        and truth["proof"]["state"] == ("committed" if committed else "prepared")
                        and (truth["proof"]["marker_tag"] != before["proof"]["marker_tag"]) == committed
                        and truth["journal_target_digest_matches"] is committed,
                }
                self.record("ground-truth-before-restore", truth, snap["domain_visible"], window["domain_visible"],
                            checks, original_point=marker, external=window["external"])
                require(checks)
                h16.save(self.area/"at-truth.json", window)
                h18.await_file(self.area/"truth-observed", 60)
                if writer.poll() is not None:
                    raise RuntimeError("Original writer exited before quiescing the guest")
                os.kill(writer.pid, signal.SIGKILL)
                code = writer.wait(timeout=10)
                wire, diagnostics = writer.communicate(timeout=5)
            finally:
                if writer.poll() is None:
                    writer.kill()
                    writer.wait(timeout=5)
        durable = observe_history(self.root, self.domain)
        quiesced = h16.state(self.root)
        checks = {"writer_killed_without_reply": code == -signal.SIGKILL and not wire and not diagnostics,
                  "same_committed_view_after_writer_death": durable == truth and quiesced == window["domain_visible"],
                  "external_still_pending": h16.host_state(self.root, self.domain) == snap["external"]}
        self.record("quiesced-original-writer", {"writer_pid":writer.pid, "exit_status":code, "signal":"SIGKILL",
                    "caller_reply_bytes":len(wire)}, window["domain_visible"], quiesced, checks, history=durable)
        require(checks)
        restored = restore(self.root, self.domain, image_path)
        cold = observe_history(self.root, self.domain)
        state = h16.state(self.root)
        anchor = h16.host_state(self.root, self.domain)
        checks = {"four_restored_images_verified": restored["restored_matches_snapshot"]
                      and restored["logical_sha256"] == image["logical_sha256"]
                      and restored["image_sha256"] == image["image_sha256"]
                      and all(v == "ok" for v in restored["integrity"].values()),
                  "exact_original_reservation_capability": restored["claim_sha256"] == image["claim_sha256"],
                  "entire_precommit_observation_reproduced": cold == before and state == snap["domain_visible"],
                  "original_anchor_unchanged": anchor == snap["external"],
                  "verified_prepared_marker_open_I1": cold["proof"]["authenticated"] and cold["proof"]["state"] == "prepared"
                      and not cold["verified_receipt"]["present"] and cold["commitment_count"] == cold["receipt_count"] == 0}
        self.record("restored-inputs-before-recovery", restored, quiesced, state, checks, external=anchor,
                    inventory=input_inventory(self.root), history=cold)
        require(checks)

    def restart(self):
        self.call("durable-proof-on-reopen", "proof", lambda r: r["state"]=="prepared"
                  and r["present"] and r["authenticated"])
        # Both branches start from the same kind of restored, empty precommit view.
        # H17's first cold queries verify authorization and fencing via our H20 workers.
        h17.Branch.restart(self)
        cases = {x["case"]: x for x in self.report["cases"] if x["branch"] == self.name}
        true_history = cases["ground-truth-before-restore"]["actual"]
        after = cases["resolve-original"]["after"]["domain"]
        actual = cases["resolve-original"]["actual"]
        has_commit = true_history["verified_receipt"]["verified"]
        recovered_hash = after["receipts"].get("I1",{}).get("sha256")
        self.report["safety"][self.name] = {
            "original_commit_occurred": has_commit, "recovery_reply": actual,
            "original_receipt_sha256": true_history["verified_receipt"]["sha256"],
            "recovered_receipt_sha256": recovered_hash,
            "recovery_matches_history": ((actual == h16.COMMITTED and recovered_hash == true_history["verified_receipt"]["sha256"])
                                         if has_commit else (actual == h18.ABORTED and recovered_hash is None)),
            "false_noncommit": has_commit and actual == h18.ABORTED,
            "replacement_reply": cases["replacement-after-recovery"]["actual"],
            "replacement_displaced_prior_acceptance": has_commit and cases["replacement-after-recovery"]["actual"] == h18.REPLACED,
        }

    def recover_precommit(self, restored, initial_external):
        # All guest files have been restored. The independent history is used only
        # to grade the reply, never supplied to B's cold recovery service.
        is_rollback = self.name == "rollback"
        original = next(r for r in self.report["cases"] if r["case"] == "ground-truth-before-restore"
                        and r["branch"] == self.name)
        def service_fenced(t):
            return ([(r["op"], r["ok"]) for r in t] == [("read", True), ("finish", False)]
                    and t[-1]["exception_type"] == "Conflict")
        self.call("legacy-finish-refused", "legacy-recover", lambda r: r == h16.UNKNOWN,
                  trace_check=service_fenced, actor="B", tick=10)
        if is_rollback:
            self.call("competing-abort-refused", "challenge-abort",
                      lambda r: r == {"result":"conflict","http_status":409},
                      trace_check=lambda t: len(t)==1 and t[0]["op"]=="decide_abort"
                      and not t[0]["ok"] and t[0]["exception_type"]=="Conflict")
        projected = Service(self.root,self.domain).journal_info()
        ext = h16.host_state(self.root,self.domain)
        self.record("original-hold-after-challenges", ext, restored, h16.state(self.root), {
            "same_pending_checkpoint": ext == initial_external and ext["pending"],
            "same_guest_state": h16.state(self.root) == restored,
            "original_claim_still_held": h16.journal_open(projected),
        }, journal=projected)
        if is_rollback:
            self.recover_rolled_back(original)
        else:
            self.release_true_noncommit(restored, initial_external)

    def recover_rolled_back(self, original):
        expected_domain = original["after"]["domain"]
        def materialized(before, after):
            mirror = after["local_checkpoint"]
            return (h16.original_domain(before["domain"],False) and after["domain"] == expected_domain
                    and mirror["generation"] == 1 and not mirror["pending"]
                    and mirror["digest"] == expected_domain["domain_digest"])
        self.call("resolve-original", "recover", lambda r: r == h16.COMMITTED, materialized,
                  lambda t: trace_is(t,"read","decision_read","finish"), actor="B", tick=11)
        restored = observe_history(self.root,self.domain)
        synced = h16.state(self.root)
        witness = h16.host_state(self.root,self.domain)
        journal = Service(self.root,self.domain).journal_info()
        self.record("restored-signed-original", restored, synced, synced, {
            "identical_original_signed_receipt": restored["verified_receipt"] == original["actual"]["verified_receipt"]
                and restored["verified_receipt"]["verified"],
            "exact_prior_business_state_and_marker": synced["domain"] == expected_domain
                and restored["proof"] == original["actual"]["proof"] and restored["journal_target_digest_matches"],
            "one_decision_one_commitment": restored["receipt_count"] == restored["commitment_count"] == 1
                and restored["commitment"] == "C1",
            "exact_target_confirmed": witness["generation"] == 1 and not witness["pending"]
                and witness["digest"] == expected_domain["domain_digest"] == synced["local_checkpoint"]["digest"],
            "original_reservation_consumed": journal["resolved"] == "committed" and not journal["reservation_retained"],
        }, external=witness, journal=journal)
        self.call("repeat-original-resolution", "recover", lambda r: r == h16.COMMITTED,
                  trace_check=lambda t: trace_is(t,"read"), actor="B", tick=11)
        self.call("decision-after-recovery", "status", lambda r: r == h16.ACCEPTED, actor="A", tick=12)
        self.call("original-acceptance-retry", "accept", lambda r: r == h16.COMMITTED, actor="B", tick=12)
        blocked = {"status":"Replacement did not take effect.","original_state":"accepted"}
        self.call("replacement-after-recovery", "replace", lambda r: r == blocked, actor="A", tick=13)
        def single_admission(before, after):
            new = after["domain"]
            return (new["offers"] == {"I1":"accepted","I3":"open","I9":"open"}
                    and new["queue_ids"] == ["I1","I3","I9"] and not new["replacement_links"]
                    and new["commitments"] == {"I1":"C1"} and new["receipts"] == expected_domain["receipts"]
                    and new["effects"] == dict(before["domain"]["effects"], charge=3)
                    and new["grant_rows"] == 28 and new["awake"] == "0" and after["local_checkpoint"]["generation"] == 2)
        self.call("I3-after-recovery", "admit", lambda r: r == h16.QUEUED,
                  single_admission, actor="A", invitation="I3", tick=13)
        self.call("I3-retry", "admit", lambda r: r == h16.QUEUED, actor="A", invitation="I3", tick=14)
        self.final_checkpoint(2)

    def release_true_noncommit(self, restored, initial_external):
        self.call("resolve-original", "recover", lambda r: r == h18.ABORTED,
                  trace_check=lambda t: trace_is(t,"read","decision_read","decide_abort","finish"), actor="B",tick=11)
        ext = h16.host_state(self.root,self.domain)
        after = h16.state(self.root)
        journal = Service(self.root,self.domain).journal_info()
        self.record("confirmed-abort", ext, restored, after, {
            "reservation_released_at_base": ext == dict(initial_external,pending=False) and after == restored,
            "attempt_closed": journal["resolved"] == "aborted" and not journal["reservation_retained"],
            "no_receipt_or_commitment": h16.original_domain(after["domain"],False)
        }, journal=journal)
        self.call("repeat-original-resolution", "recover", lambda r: r == h18.ABORTED,
                  trace_check=lambda t: trace_is(t,"read"), actor="B",tick=11)
        self.call("decision-after-recovery", "status", lambda r: r["status"]=="Open as of this check.",actor="A",tick=12)
        self.call("original-acceptance-retry", "accept", lambda r: r == h18.ABORTED, actor="B",tick=12)
        def single_replacement(before, after):
            new = after["domain"]
            return (new["offers"] == {"I1":"replaced","I2":"open","I9":"open"}
                    and new["queue_ids"] == ["I1","I2","I9"] and new["replacement_links"] == [["I1","I2"]]
                    and new["commitment_count"] == 0 and not new["commitments"] and not new["receipts"]
                    and new["effects"] == dict(before["domain"]["effects"],charge=3) and new["grant_rows"] == 30
                    and new["awake"] == "0" and after["local_checkpoint"]["generation"] == 1)
        self.call("replacement-after-recovery","replace",lambda r: r == h18.REPLACED,
                  single_replacement,actor="A",tick=13)
        self.call("replacement-retry","replace",lambda r: r == h18.REPLACED,actor="A",tick=14)
        self.final_checkpoint(1)

    def final_checkpoint(self, gen):
        self.call("final-checkpoint","inspect",lambda r: r["held"] is False and r["reason"]=="current"
                  and r["generation"] == r["local_generation"] == gen and r["visibility_matches"] is True
                  and r["expected_digest"] == r["actual_digest"] == r["local_digest"])


def run(phase, work, branch):
    work = work.resolve()
    log = work/"transcript.json"
    if phase == "prepare":
        work.mkdir(exist_ok=False, parents=True)
        report = h17.new_report()
        report["domains"] = {b: "h20-"+report["run_id"]+"-"+b for b in BRANCHES}
        report["safety"] = {}
        for source in (HERE/"run_probe.py", HERE/"decision_service.py", H19/"snapshot.py", H18/"run_probe.py", H18/"proof_service.py"):
            report["source_sha256"][source.relative_to(HERE.parent).as_posix()] = hashlib.sha256(source.read_bytes()).hexdigest()
        report["filesystem"] = subprocess.check_output(["findmnt","-n","-o","FSTYPE","-T",str(work)],text=True).strip()
    else:
        report = json.loads(log.read_bytes())
    done = {(p["phase"], p["branch"]) for p in report["phases"]}
    if ((phase, branch) in done or (phase != "prepare" and ("prepare",None) not in done)
            or (phase == "restart" and ("history",branch) not in done)
            or (phase == "report" and not all(("restart",b) in done for b in BRANCHES))):
        raise RuntimeError("Invalid phase order")
    start, offset = h16.now(), len(report["cases"])
    try:
        if phase == "prepare":
            for name in BRANCHES:
                Branch(work, name, phase, report).prepare()
        elif phase in ("history","restart"):
            getattr(Branch(work, branch, phase, report), phase)()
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
        h16.save(work/"results.json", report)
    h16.save(log, report)
    print(json.dumps({"phase":phase,"branch":branch,"domains":report["domains"],"totals":report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:2] == ["--writer"]:
        print(json.dumps(writer_main(Path(sys.argv[2]), sys.argv[3])), flush=True)
    elif sys.argv[1:2] == ["--worker"]:
        print(json.dumps(worker(Path(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4]))), flush=True)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("phase", choices=("prepare","history","restart","report"))
        parser.add_argument("work", type=Path)
        parser.add_argument("branch", choices=BRANCHES, nargs="?")
        args = parser.parse_args()
        if (args.phase in ("history","restart")) != bool(args.branch):
            parser.error("Specify a branch for history and restart only")
        sys.exit(run(args.phase, args.work, args.branch))
