"""Observe the two H16 checkpoint interruptions from independent processes on reef."""

import argparse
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
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
H15 = HERE.parent / "D10_H15_Evidence"
sys.path.insert(0, str(H15))
from boundary_service import Service

spec = importlib.util.spec_from_file_location("h15_probe", H15 / "run_probe.py")
h15 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h15)
state, host_state, now, save = h15.state, h15.host_state, h15.now, h15.save
BRANCHES = ("lost-ack", "after-recheck")
UNKNOWN = {"status": "Outcome unknown."}
OFFLINE = {"status": "External checkpoint unavailable."}
DENIED = {"status": "No result is available to this caller."}
COMMITTED = {"status": "Original acceptance committed.", "operation": "accept-I1", "commitment": "C1"}
ACCEPTED = {"status": "Accepted on v1.", "invitation": "I1", "terms": "v1", "source": "S",
            "operation": "accept-I1", "order": 1, "commitment": "C1"}
QUEUED = {"status": "Queued.", "invitation": "I3", "terms": "v1", "operation": "queue-I3"}


def worker(root, domain, request):
    operation = request.pop("cmd")
    service = Service(root, domain)
    if operation == "provision":
        service = Service.provision(root, domain)
        reply = {"status": "Provisioned."}
    elif operation == "interrupt":
        if request["branch"] == "lost-ack":
            reply = service.accept(actor="standing", tick=8)
        else:
            def pause(point):
                observation = {"observer_point": point, "writer_pid": os.getpid(), "utc": now(),
                               "validated_reservation": service.cut_observation}
                print(json.dumps(observation), file=sys.stderr, flush=True)
                if sys.stdin.buffer.readline() != b"release\n":
                    raise RuntimeError("Original writer lost its barrier controller")
            reply = service.accept_after_recheck(pause, actor="standing", tick=8)
    elif operation == "original":
        reply = h15.packet(root, domain, "original", {})
    elif operation in {"inspect", "status", "replace", "admit", "recover", "accept"}:
        reply = getattr(service, operation)(**request)
    else:
        raise ValueError("Unsupported operation")
    return {"pid": os.getpid(), "reply": reply, "rpc_trace": service.rpc_trace}


def child_argv(root, domain, operation, params):
    return [sys.executable, "-B", str(HERE / "run_probe.py"), "--worker", str(root), domain,
            json.dumps({"cmd": operation, **params})]


def original_domain(domain, committed):
    return h15.original_domain_is(domain, committed) and domain["grant_rows"] == 20


def journal_open(journal):
    return (journal.get("recorded") is True and journal["operation"] == "accept-I1"
            and journal["generation"] == 0 and journal["resolved"] is None
            and journal["rollback_completed"] is False and journal["reservation_retained"] is True)


class Branch(h15.Branch):
    @property
    def lost_ack(self):
        return self.name == "lost-ack"

    def call(self, case, cmd, check, state_check=None, trace_check=None, **request):
        before = state(self.root)
        proc = subprocess.run(child_argv(self.root, self.domain, cmd, request),
                              capture_output=True, timeout=25, check=True)
        packet = json.loads(proc.stdout)
        after = state(self.root)
        checks = {"caller_reply": check(packet["reply"]),
                  "state": state_check(before, after) if state_check else before == after}
        if trace_check:
            checks["checkpoint_requests"] = trace_check(packet["rpc_trace"])
        self.record(case, packet["reply"], before, after, checks, command=cmd, request=request,
                    worker_pid=packet["pid"], rpc_trace=packet["rpc_trace"])

    def prepare(self):
        self.area.mkdir()
        proc = subprocess.run(child_argv(self.root, self.domain, "provision", {}),
                              capture_output=True, timeout=25, check=True)
        result = json.loads(proc.stdout)
        base = state(self.root)
        ext = host_state(self.root, self.domain)
        self.report["initial"][self.name] = base
        self.record("open-and-registered", result["reply"], None, base, {
            "original_open": original_domain(base["domain"], False),
            "generation_zero_matches": ext["generation"] == 0 and not ext["pending"]
                and ext["digest"] == base["domain"]["domain_digest"] == base["local_checkpoint"]["digest"]
        }, external=ext, worker_pid=result["pid"], rpc_trace=result["rpc_trace"])

    def boundary(self, writer):
        if self.lost_ack:
            # The relay holds the first successful finish reply. Independent reads through
            # the same forwarding endpoint can already see the durable new generation.
            deadline = time.monotonic() + 12
            while writer.poll() is None and time.monotonic() < deadline:
                external = host_state(self.root, self.domain)
                if external.get("generation") == 1 and external["pending"] is False:
                    return ({"observer_point": self.name, "writer_pid": writer.pid, "utc": now(),
                             "source": "independent external read while original writer awaited finish"},
                            external)
                time.sleep(0.015)
            raise RuntimeError("Could not observe confirmation while the original request was outstanding")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(writer.stderr.readline)
            try:
                point = json.loads(future.result(timeout=15))
            except BaseException:
                writer.kill()
                raise
        return point, host_state(self.root, self.domain)

    def interrupt(self):
        original = self.report["initial"][self.name]
        argv = child_argv(self.root, self.domain, "interrupt", {"branch": self.name})
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as writer:
            try:
                point, ext = self.boundary(writer)
                visible = state(self.root)
                journal = Service(self.root, self.domain).journal_info()
                checks = {
                    "correct_writing_process": point["writer_pid"] == writer.pid and point["observer_point"] == self.name,
                    "writer_live": writer.poll() is None,
                    "independent_local_state": original_domain(visible["domain"], self.lost_ack),
                    "guest_mirror_still_at_base": original["local_checkpoint"] == visible["local_checkpoint"],
                    "durable_original_attempt": journal_open(journal),
                    "checkpoint_at_boundary": ext["generation"] == int(self.lost_ack)
                        and ext["pending"] is (not self.lost_ack) and ext["digest"] == visible["domain"]["domain_digest"],
                }
                if not self.lost_ack:
                    observed = point["validated_reservation"]
                    checks["final_check_succeeded_inside_uncommitted_transaction"] = (
                        observed["validated"] is True and observed["transaction_open"] is True
                        and all(observed[k] == ext[k] for k in ("pending", "generation", "digest", "visibility")))
                self.record("verified-cut-point", point, original, visible, checks, external=ext, journal=journal)
                if not all(checks.values()):
                    raise RuntimeError("Cut conditions did not match the live writer and independent observers")
                save(self.area / "at-cut.json", {"branch": self.name, "domain_id": self.domain,
                     "point": point, "external": ext, "domain_visible": visible, "utc": now()})
                deadline = time.monotonic() + 65
                while not (self.area / "link-down").exists():
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Controller did not confirm the tunnel cut")
                    time.sleep(0.025)
                disconnected = host_state(self.root, self.domain)
                if disconnected.get("status") != OFFLINE["status"]:
                    raise RuntimeError("Guest can still reach the checkpoint")
                live_before_release = writer.poll() is None
                release = None if self.lost_ack else b"release\n"
                wire, diagnostics = writer.communicate(input=release, timeout=15)
            finally:
                if writer.poll() is None:
                    writer.kill()
                    writer.wait(timeout=5)
        if writer.returncode or diagnostics:
            raise RuntimeError(f"Writer exit {writer.returncode}: {diagnostics.decode(errors='replace')}")
        packet = json.loads(wire)
        trace = packet["rpc_trace"]
        settled = state(self.root)
        journal = Service(self.root, self.domain).journal_info()
        checks = {"writer_exited": writer.returncode == 0 and packet["pid"] == writer.pid,
                  "original_reply": packet["reply"] == OFFLINE,
                  "reserve_recheck_then_failed_finish": [entry["op"] for entry in trace] == ["read","begin","read","finish"]
                      and all(entry["ok"] for entry in trace[:-1]) and trace[-1]["ok"] is False
                      and trace[-1]["exception_type"] == "Unavailable",
                  "retained_original_attempt": journal_open(journal),
                  "one_original_decision_after_settlement": original_domain(settled["domain"], True),
                  "stale_guest_mirror": original["local_checkpoint"] == settled["local_checkpoint"]}
        if self.lost_ack:
            checks["lost_confirmation_not_timeout"] = trace[-1]["cause_type"] in {
                "RemoteDisconnected", "ConnectionResetError", "IncompleteRead", "ConnectionAbortedError"}
            checks["committed_rows_unchanged"] = visible == settled
        else:
            checks["writer_live_until_release"] = live_before_release
            checks["original_committed_after_cut"] = visible["domain"]["commitment_count"] == 0
            checks["finish_could_not_connect"] = trace[-1]["cause_type"] == "ConnectionRefusedError"
        self.record("settled-original-writer", packet["reply"], visible, settled, checks, worker_pid=writer.pid,
                    writer_exit=writer.returncode, rpc_trace=trace, disconnected_observation=disconnected, journal=journal)
        for name, cmd, params in (
            ("status", "status", {"actor": "A"}), ("delivery", "status", {"actor": "A", "kind": "delivery"}),
            ("replacement", "replace", {"actor": "A"}), ("acceptance", "accept", {"actor": "B"}),
            ("fresh-admission", "admit", {"actor": "A", "invitation": "I3"}),
            ("recovery", "recover", {"actor": "B"})):
            self.call(name + "-while-offline", cmd, lambda a: a == OFFLINE, tick=9, **params)

    def reconnect(self):
        initial = self.report["initial"][self.name]
        stored = state(self.root)
        ext = host_state(self.root, self.domain)
        expected = stored["domain"]["domain_digest"] if self.lost_ack else initial["domain"]["domain_digest"]
        self.record("reconnected-checkpoint", ext, stored, stored, {
            "original_committed_and_mirror_stale": original_domain(stored["domain"], True)
                and stored["local_checkpoint"] == initial["local_checkpoint"],
            "expected_external_history": ext["pending"] is (not self.lost_ack)
                and ext["generation"] == int(self.lost_ack) and ext["digest"] == expected,
        })
        self.call("original-status-before-recovery", "status", lambda a: a == UNKNOWN, actor="A", tick=10)
        reason = "external checkpoint mismatch" if self.lost_ack else "write pending"
        self.call("hold-diagnostic", "inspect", lambda a: a["held"] is True and a["reason"] == reason
                  and a["local_generation"] == 0 and a["generation"] == int(self.lost_ack)
                  and a["actual_digest"] == stored["domain"]["domain_digest"] and a["expected_digest"] == expected)
        self.call("delivery-remains-observable", "status", lambda a: a["status"] == "Queued."
                  and a["operation"] == "queue-I1", actor="A", kind="delivery", tick=10)
        self.call("outsider-lookup", "status", lambda a: a == DENIED, actor="outsider", tick=10)
        self.call("replacement-held", "replace", lambda a: a == UNKNOWN, actor="A", tick=10)
        self.call("acceptance-retry-held", "accept", lambda a: a == UNKNOWN, actor="B", tick=10)
        self.call("new-write-held", "admit", lambda a: a == UNKNOWN, actor="A", invitation="I3", tick=10)
        self.call("outsider-recovery", "recover", lambda a: a == DENIED, actor="outsider", tick=10)
        expected_receipt = {"action": "accept", "issuer": "S", "invitation": "I1", "terms": "v1", "tick": 8,
                            "order": 1, "commitment": "C1", "operation": "accept-I1", "actor": "standing"}
        self.call("verify-original-receipt", "original", lambda a: a == {
            "present": True, "verified": True, "binding": expected_receipt})
        self.withhold_journal(ext)

        def synchronized(before, after):
            mirror = after["local_checkpoint"]
            return (before["domain"] == after["domain"] and mirror["generation"] == 1
                    and not mirror["pending"] and mirror["digest"] == after["domain"]["domain_digest"])
        recovery_ops = ["read"] if self.lost_ack else ["read", "finish"]
        self.call("resolve-original", "recover", lambda a: a == COMMITTED, synchronized,
                  lambda trace: [x["op"] for x in trace] == recovery_ops and all(x["ok"] for x in trace),
                  actor="B", tick=11)
        synced = state(self.root)
        closed = host_state(self.root, self.domain)
        journal = Service(self.root, self.domain).journal_info()
        mirror = synced["local_checkpoint"]
        self.record("confirmed-original", closed, synced, synced, {
            "one_confirmed_generation": closed["generation"] == 1 and closed["pending"] is False
                and closed["digest"] == mirror["digest"] == synced["domain"]["domain_digest"]
                and closed["visibility"] == mirror["visibility"],
            "attempt_resolved_once": journal.get("resolved") == "committed"
                and journal["reservation_retained"] is False and journal["rollback_completed"] is False,
        }, journal=journal)
        self.call("repeat-original-resolution", "recover", lambda a: a == COMMITTED,
                  trace_check=lambda trace: [x["op"] for x in trace] == ["read"], actor="B", tick=11)
        self.call("accepted-after-cold-reopen", "status", lambda a: a == ACCEPTED, actor="A", tick=12)
        self.call("acceptance-retry-preserves-C1", "accept", lambda a: a == COMMITTED, actor="B", tick=12)
        self.call("replacement-loses-to-C1", "replace", lambda a: a == {
            "status": "Replacement did not take effect.", "original_state": "accepted"}, actor="A", tick=12)

        def new_admission(before, after):
            old, new = before["domain"], after["domain"]
            return (new["offers"] == {"I1":"accepted", "I3":"open", "I9":"open"}
                    and new["queue_ids"] == ["I1","I3","I9"] and new["commitments"] == {"I1":"C1"}
                    and new["receipts"] == old["receipts"] and not new["replacement_links"]
                    and new["effects"] == dict(old["effects"], charge=3) and new["grant_rows"] == 28
                    and new["awake"] == "0" and after["local_checkpoint"]["generation"] == 2)
        self.call("admit-I3", "admit", lambda a: a == QUEUED, new_admission, actor="A", invitation="I3", tick=13)
        self.call("replay-I3", "admit", lambda a: a == QUEUED, actor="A", invitation="I3", tick=14)
        self.call("final-checkpoint", "inspect", lambda a: a["held"] is False and a["reason"] == "current"
                  and a["generation"] == a["local_generation"] == 2
                  and a["expected_digest"] == a["actual_digest"] == a["local_digest"]
                  and a["visibility_matches"] is True)

    def withhold_journal(self, external):
        path = Service(self.root, self.domain).journal
        held = self.area / "original-attempt-held.sqlite"
        if held.exists() or any(path.with_name(path.name + s).exists() for s in ("-wal", "-shm", "-journal")):
            raise RuntimeError("Journal custody control requires a closed independent file")
        os.replace(path, held)
        try:
            self.call("missing-attempt-record", "recover", lambda a: a == UNKNOWN, actor="B", tick=10)
            self.call("replacement-held-without-attempt-record", "replace", lambda a: a == UNKNOWN, actor="A", tick=10)
            current = host_state(self.root, self.domain)
            snapshot = state(self.root)
            self.record("withholding-keeps-checkpoint", current, snapshot, snapshot, {
                "same_external_checkpoint": current == external,
                "business_state_intact": original_domain(snapshot["domain"], True)})
        finally:
            os.replace(held, path)


def run(phase, work, name):
    os.umask(0o077)
    work = work.resolve()
    log = work / "transcript.json"
    if phase == "prepare":
        work.mkdir(parents=True, exist_ok=True)
        if log.exists():
            raise FileExistsError(log)
        identifier = secrets.token_hex(8)
        sources = [HERE / "run_probe.py", HERE / "boundary_service.py", H15 / "run_probe.py", H15 / "pending_service.py",
                   h15.H14 / "external_service.py", h15.H13 / "run_probe.py", h15.H13 / "recovery_service.py",
                   *(h15.H12 / f for f in ("fixture.py", "access.py", "variants.py", "custody.py"))]
        report = {"run_id": identifier, "started_utc": now(), "hostname": platform.node(), "uid": os.getuid(),
                  "user": getpass.getuser(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                  "kernel": platform.release(), "filesystem": subprocess.check_output(
                      ["findmnt", "-n", "-o", "FSTYPE", "-T", str(work)], text=True).strip(),
                  "domains": {n: "h16-" + identifier + "-" + n for n in BRANCHES}, "cases": [], "phases": [],
                  "initial": {}, "source_sha256": {s.relative_to(HERE.parent).as_posix():
                      hashlib.sha256(s.read_bytes()).hexdigest() for s in sources}}
    else:
        report = json.loads(log.read_bytes())
    completed = {(p["phase"], p["branch"]) for p in report["phases"]}
    if ((phase, name) in completed or (phase != "prepare" and ("prepare", None) not in completed)
            or (phase == "reconnect" and ("interrupt", name) not in completed)
            or (phase == "report" and not all(("reconnect", n) in completed for n in BRANCHES))):
        raise RuntimeError("Invalid phase order")
    start, offset = now(), len(report["cases"])
    try:
        if phase == "prepare":
            for branch in BRANCHES:
                Branch(work, branch, phase, report).prepare()
        elif phase in ("interrupt", "reconnect"):
            getattr(Branch(work, name, phase, report), phase)()
    except Exception:
        detail = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token:
            detail = detail.replace(token, "[redacted]")
        report["cases"].append({"case": "execution-error", "branch": name, "phase": phase,
                                "actual": detail, "verdict": "INCONCLUSIVE", "utc": now()})
    new = report["cases"][offset:]
    report["phases"].append({"phase": phase, "branch": name, "started_utc": start, "ended_utc": now(),
                             "totals": dict(Counter(x["verdict"] for x in new))})
    report["totals"] = dict(Counter(x["verdict"] for x in report["cases"]))
    save(log, report)
    if phase == "report":
        report["ended_utc"] = now()
        save(work / "results.json", report)
    print(json.dumps({"phase": phase, "branch": name, "domains": report["domains"], "totals": report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        print(json.dumps(worker(Path(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4]))), flush=True)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("phase", choices=("prepare", "interrupt", "reconnect", "report"))
        parser.add_argument("work", type=Path)
        parser.add_argument("branch", choices=BRANCHES, nargs="?")
        args = parser.parse_args()
        if (args.phase in ("interrupt", "reconnect")) != bool(args.branch):
            parser.error("Specify a branch for interrupt and reconnect only")
        sys.exit(run(args.phase, args.work, args.branch))
