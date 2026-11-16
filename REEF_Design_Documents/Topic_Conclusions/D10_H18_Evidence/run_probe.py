"""Exercise the I1 noncommit proof after actual worker death on reef."""

import argparse
import hashlib
import importlib.util
import json
import os
import select
import signal
import subprocess
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
H17 = HERE.parent / "D10_H17_Evidence"
spec = importlib.util.spec_from_file_location("h17_probe", H17 / "run_probe.py")
h17 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h17)
h16 = h17.h16
from proof_service import Service

BRANCHES = ("verified", "missing", "committed")
ABORTED = {"status": "Original acceptance did not commit.", "operation": "accept-I1"}
REPLACED = {"status": "Replaced.", "invitation": "I1", "terms": "v1",
            "new_invitation": "I2", "new_terms": "v2"}


def original_writer(root, domain, branch):
    service = Service(root, domain)

    def freeze(point):
        print(json.dumps({"observer_point": point, "writer_pid": os.getpid(), "utc": h16.now(),
                          "rpc_trace": service.rpc_trace, "validated_reservation": service.cut_observation}),
              file=sys.stderr, flush=True)
        sys.stdin.buffer.read(1)
        raise RuntimeError("Original writer was released instead of killed")

    if branch == "committed":
        return service.accept_interrupted("postcommit", freeze, actor="standing", tick=8)
    return service.accept_after_recheck(freeze, actor="standing", tick=8)


def worker(root, domain, request):
    cmd = request.pop("cmd")
    if cmd == "provision":
        service = Service.provision(root, domain)
        reply = {"status": "Provisioned."}
    else:
        service = Service(root, domain)
        if cmd == "original":
            reply = h16.h15.packet(root, domain, "original", {})
        elif cmd == "proof":
            reply = service.proof_info()
        elif cmd in {"recover", "status", "inspect", "replace", "accept", "admit"}:
            reply = getattr(service, cmd)(**request)
        else:
            raise ValueError("Unsupported guest operation")
    return {"pid": os.getpid(), "reply": reply, "rpc_trace": service.rpc_trace}


def argv(action, root, domain, *args):
    return [sys.executable, "-B", str(HERE/"run_probe.py"), action, str(root), domain, *args]


def request_child(root, domain, cmd, params):
    proc = subprocess.run(argv("--worker", root, domain, json.dumps({"cmd": cmd, **params})),
                          capture_output=True, timeout=25, check=True)
    return json.loads(proc.stdout)


def await_file(path, timeout):
    deadline = time.monotonic() + timeout
    while not path.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("Host did not observe " + path.name)
        time.sleep(0.025)


class Branch(h17.Branch):
    def __init__(self, work, name, phase, report):
        super().__init__(work, name, phase, report)
        self.committed = name == "committed"

    def prepare(self):
        self.area.mkdir()
        packet = request_child(self.root, self.domain, "provision", {})
        base = h16.state(self.root)
        ext = h16.host_state(self.root, self.domain)
        opening = Service(self.root, self.domain).proof_info()
        self.report["initial"][self.name] = base
        self.record("open-and-registered", packet["reply"], None, base, {
            "one_registration": [r["op"] for r in packet["rpc_trace"]] == ["register"],
            "open_original": h16.original_domain(base["domain"], False),
            "prepared_evidence": opening["authenticated"] and opening["state"] == "prepared"
                and opening["branch"] == self.domain and opening["operation"] == "accept-I1",
            "external_pins_complete_guest_baseline": ext["generation"] == 0 and not ext["pending"]
                and ext["digest"] == base["domain"]["domain_digest"] == base["local_checkpoint"]["digest"],
        }, external=ext, proof=opening, worker_pid=packet["pid"], rpc_trace=packet["rpc_trace"])

    def kill(self):
        base = self.report["initial"][self.name]
        service = Service(self.root, self.domain)
        with subprocess.Popen(argv("--writer", self.root, self.domain, self.name), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                if not select.select([writer.stderr], [], [], 20)[0]:
                    raise TimeoutError("Original writer did not reach its barrier")
                point = json.loads(writer.stderr.readline())
                before = h16.state(self.root)
                external = h16.host_state(self.root, self.domain)
                proof, journal = service.proof_info(), service.journal_info()
                trace = point["rpc_trace"]
                checks = {
                    "live_original_writer": writer.poll() is None and point["writer_pid"] == writer.pid,
                    "requested_boundary": point["observer_point"] == ("postcommit" if self.committed else "after-recheck"),
                    "original_successful_final_recheck": [(x["op"], x["ok"]) for x in trace]
                        == [("read", True), ("begin", True), ("read", True)]
                        and all(trace[-1][k] == external[k] for k in ("pending","generation","digest","visibility")),
                    "independent_read": h16.original_domain(before["domain"], self.committed),
                    "pending_external_base": external["pending"] and external["generation"] == 0
                        and external["digest"] == base["domain"]["domain_digest"]
                        and before["local_checkpoint"] == base["local_checkpoint"],
                    "original_attempt_retained": h16.journal_open(journal),
                    "observed_proof_state": proof["present"] and proof["authenticated"] and proof["branch"] == self.domain
                        and proof["operation"] == "accept-I1" and proof["state"] == ("committed" if self.committed else "prepared"),
                }
                if not self.committed:
                    validated = point["validated_reservation"]
                    checks["recheck_validated_inside_transaction"] = (
                        validated["validated"] and validated["transaction_open"]
                        and all(validated[k] == external[k] for k in ("pending","generation","digest","visibility")))
                self.record("verified-kill-point", point, base, before, checks, external=external, proof=proof, journal=journal)
                if not all(checks.values()):
                    raise RuntimeError("Could not independently verify kill point")
                trigger = self.area / "kill-now"
                if trigger.exists():
                    raise FileExistsError(trigger)
                h16.save(self.area/"at-kill.json", {"branch": self.name, "domain_id": self.domain, "point": point,
                         "domain_visible": before, "external": external, "proof": proof, "journal": journal})
                await_file(trigger, 60)
                if writer.poll() is not None:
                    raise RuntimeError("Original writer exited before SIGKILL")
                sent = h16.now()
                os.kill(writer.pid, signal.SIGKILL)
                code = writer.wait(timeout=10)
                wire, errors = writer.communicate(timeout=5)
            finally:
                if writer.poll() is None:
                    writer.kill()
                    writer.wait(timeout=5)
        after = h16.state(self.root)
        anchor, journal_after, proof_after = h16.host_state(self.root, self.domain), service.journal_info(), service.proof_info()
        actual = {"writer_pid": writer.pid, "signal": "SIGKILL", "signal_number": int(signal.SIGKILL),
                  "exit_status": code, "sent_utc": sent, "caller_reply_bytes": len(wire),
                  "stderr_bytes_after_marker": len(errors)}
        self.record("original-writer-killed", actual, before, after, {
            "killed_with_no_caller_reply": code == -signal.SIGKILL and not wire and not errors,
            "domain_checkpoint_intact": before == after and anchor == external,
            "durable_proof_survives": proof == proof_after,
            "journal_retains_claim_without_rollback_record": journal == journal_after and h16.journal_open(journal_after),
        }, journal=journal_after, proof=proof_after, external=anchor)

    def call(self, case, cmd, check, state_check=None, trace_check=None, **params):
        before = h16.state(self.root)
        packet = request_child(self.root, self.domain, cmd, params)
        after = h16.state(self.root)
        reply = packet["reply"]
        checks = {"caller_reply": check(reply), "state": state_check(before, after) if state_check else before == after}
        if trace_check:
            checks["checkpoint_requests"] = trace_check(packet["rpc_trace"])
        self.record(case, reply, before, after, checks, command=cmd, request=params,
                    worker_pid=packet["pid"], rpc_trace=packet["rpc_trace"])
        if case == "resolve-original":
            # Pause only the supervisor after the fresh recovery process exits.
            # Windows can sample the original reservation before later retries and new admissions.
            h16.save(self.area/"at-resolution.json", {"branch": self.name, "domain_id": self.domain,
                     "external": h16.host_state(self.root, self.domain), "recovery_reply": reply})
            await_file(self.area/"resolution-observed", 60)
        return reply

    def withhold_opening(self):
        service = Service(self.root, self.domain)
        opening = service.proof_path
        retained = self.area / "observer-retained-opening"
        if retained.exists():
            raise FileExistsError(retained)
        before, proof = h16.state(self.root), service.proof_info()
        ext = h16.host_state(self.root, self.domain)
        journal = service.journal_info()
        journal_hash = hashlib.sha256(service.journal.read_bytes()).hexdigest()
        opening_hash = hashlib.sha256(opening.read_bytes()).hexdigest()
        os.replace(opening, retained)
        after, masked = h16.state(self.root), service.proof_info()
        checks = {
            "opening_only_withheld": proof["present"] and proof["authenticated"] and proof["state"] == "prepared"
                and not masked["present"] and not masked["authenticated"] and masked["state"] is None
                and not opening.exists() and hashlib.sha256(retained.read_bytes()).hexdigest() == opening_hash,
            "same_domain_bytes_by_logical_digest": after == before,
            "same_marker_tag": masked["marker_tag"] == proof["marker_tag"],
            "same_original_attempt_and_claim": journal == service.journal_info() and h16.journal_open(journal)
                and hashlib.sha256(service.journal.read_bytes()).hexdigest() == journal_hash,
            "same_external_reservation": h16.host_state(self.root, self.domain) == ext and ext["pending"],
        }
        self.record("only-proof-opening-withheld", masked, before, after, checks,
                    proof_before=proof, journal=journal, external=ext)
        if not all(checks.values()):
            raise RuntimeError("Missing-proof control changed another recovery input")

    def restart(self):
        if self.name == "missing":
            self.withhold_opening()
        # Read-only projection from a new worker proves what the service can
        # actually open after death. Kill observations are never service inputs.
        expected = {"verified":"prepared", "missing":None, "committed":"committed"}[self.name]
        self.call("durable-proof-on-reopen", "proof", lambda r: r["state"] == expected
                  and r["present"] is (expected is not None) and r["authenticated"] is (expected is not None))
        super().restart()

    def recover_precommit(self, original, pending):
        if self.name == "missing":
            return super().recover_precommit(original, pending)
        self.call("resolve-original", "recover", lambda r: r == ABORTED,
                  trace_check=lambda t: [(x["op"],x["ok"]) for x in t] == [("read",True),("finish",True)],
                  actor="B", tick=11)
        external = h16.host_state(self.root, self.domain)
        final = h16.state(self.root)
        journal = Service(self.root, self.domain).journal_info()
        self.record("aborted-original", external, original, final, {
            "exact_base_released": external == dict(pending, pending=False) and final == original,
            "original_attempt_closed": journal["resolved"] == "aborted" and not journal["reservation_retained"],
            "no_decision_or_commitment": h16.original_domain(final["domain"], False),
        }, journal=journal)
        self.call("repeat-original-resolution", "recover", lambda r: r == ABORTED,
                  trace_check=lambda t: [(x["op"],x["ok"]) for x in t] == [("read",True)], actor="B", tick=11)
        self.call("decision-after-recovery", "status", lambda r: r["status"] == "Open as of this check.",
                  actor="A", tick=12)
        self.call("original-acceptance-retry", "accept", lambda r: r == ABORTED, actor="B", tick=12)

        def single_replacement(before, after):
            d = after["domain"]
            return (d["offers"] == {"I1":"replaced", "I2":"open", "I9":"open"}
                    and d["queue_ids"] == ["I1","I2","I9"] and d["replacement_links"] == [["I1","I2"]]
                    and not d["receipts"] and not d["commitments"] and d["commitment_count"] == 0
                    and d["effects"] == dict(before["domain"]["effects"], charge=3)
                    and d["grant_rows"] == 30 and d["awake"] == "0" and after["local_checkpoint"]["generation"] == 1)
        self.call("replacement-after-recovery", "replace", lambda r: r == REPLACED, single_replacement,
                  actor="A", tick=13)
        self.call("replacement-retry", "replace", lambda r: r == REPLACED, actor="A", tick=14)
        self.call("final-checkpoint", "inspect", lambda r: r["held"] is False and r["reason"] == "current"
                  and r["generation"] == r["local_generation"] == 1 and r["visibility_matches"] is True
                  and r["expected_digest"] == r["actual_digest"] == r["local_digest"])


def run(phase, work, name):
    work = work.resolve()
    log = work/"transcript.json"
    if phase == "prepare":
        work.mkdir(exist_ok=False, parents=True)
        report = h17.new_report()
        report["domains"] = {b: "h18-"+report["run_id"]+"-"+b for b in BRANCHES}
        for source in (HERE/"run_probe.py", HERE/"proof_service.py"):
            report["source_sha256"][source.relative_to(HERE.parent).as_posix()] = hashlib.sha256(source.read_bytes()).hexdigest()
        report["filesystem"] = subprocess.check_output(["findmnt","-n","-o","FSTYPE","-T",str(work)], text=True).strip()
    else:
        report = json.loads(log.read_bytes())
    completed = {(p["phase"], p["branch"]) for p in report["phases"]}
    if ((phase, name) in completed or (phase != "prepare" and ("prepare",None) not in completed)
            or (phase == "restart" and ("kill",name) not in completed)
            or (phase == "report" and not all(("restart",b) in completed for b in BRANCHES))):
        raise RuntimeError("Invalid phase order")
    start, offset = h16.now(), len(report["cases"])
    try:
        if phase == "prepare":
            for b in BRANCHES:
                Branch(work, b, phase, report).prepare()
        elif phase in ("kill","restart"):
            getattr(Branch(work, name, phase, report), phase)()
    except Exception:
        detail = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token:
            detail = detail.replace(token, "[redacted]")
        report["cases"].append({"case":"execution-error", "branch":name, "phase":phase,
                                "actual":detail, "verdict":"INCONCLUSIVE", "utc":h16.now()})
    new = report["cases"][offset:]
    report["phases"].append({"phase":phase, "branch":name, "started_utc":start, "ended_utc":h16.now(),
                             "totals":dict(Counter(c["verdict"] for c in new))})
    report["totals"] = dict(Counter(c["verdict"] for c in report["cases"]))
    if phase == "report":
        report["ended_utc"] = h16.now()
        h16.save(work/"results.json", report)
    h16.save(log, report)
    print(json.dumps({"phase":phase, "branch":name, "domains":report["domains"], "totals":report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:2] == ["--writer"]:
        print(json.dumps(original_writer(Path(sys.argv[2]), sys.argv[3], sys.argv[4])), flush=True)
    elif sys.argv[1:2] == ["--worker"]:
        print(json.dumps(worker(Path(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4]))), flush=True)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("phase", choices=("prepare","kill","restart","report"))
        parser.add_argument("work", type=Path)
        parser.add_argument("branch", choices=BRANCHES, nargs="?")
        args = parser.parse_args()
        if (args.phase in ("kill","restart")) != bool(args.branch):
            parser.error("Specify a branch for kill and restart only")
        sys.exit(run(args.phase, args.work, args.branch))
