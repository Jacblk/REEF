"""Observe I1 on reef through the original witness crash and its interrupted journal playback."""

import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

HERE = Path(__file__).resolve().parent
H22 = HERE.parent / "D10_H22_Evidence"
spec = importlib.util.spec_from_file_location("h22_guest_probe", H22 / "run_probe.py")
h22 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h22)
BRANCHES = ("partial", "full")
BRANCH_PHASES = ("original", "replay-parked", "replay-outage", "restart")


class Branch(h22.Branch):
    def call(self, case, cmd, check, state_check=None, trace_check=None, **params):
        if self.phase == "replay-outage" and case.startswith("outage-"):
            case = "after-second-kill-" + case.removeprefix("outage-")
        reply = super().call(case, cmd, check, state_check, trace_check, **params)
        if case == "resolve-original":
            # Both named playback branches have a genuinely aborted original operation.
            # H21's exact-receipt stale commit challenge runs after Windows checks the release.
            resolved = json.loads((self.area / "at-resolution.json").read_bytes())
            self.replay_after_abort(resolved)
        return reply

    def verify_surviving_guest(self):
        original = json.loads((self.area / "at-request.json").read_bytes())
        current = h22.guest_observation(self.root, self.domain)
        local = current["domain_visible"]
        checks = {
            "same_original_reservation_and_target": current["claim_sha256"] == original["claim_sha256"]
                and current["original_target"] == original["original_target"],
            "same_original_guest_files": current["logical_sha256"] == original["logical_sha256"]
                and all(value == "ok" for value in current["integrity"].values()),
            "journal_retained_with_prepared_marker": current["journal"] == original["journal"]
                and current["proof"] == original["proof"] and current["proof"]["authenticated"]
                and current["proof"]["state"] == "prepared" and h22.h16.journal_open(current["journal"]),
            "no_guest_acceptance_or_other_effects": local == self.report["initial"][self.name]
                and current["history"] == original["history"] and h22.h16.original_domain(local["domain"], False),
        }
        self.record(self.phase + "-guest-observation", current, original["domain_visible"], local, checks)
        h22.h20.require(checks)

    def check_parked(self):
        def failed_read(trace):
            return (len(trace) == 1 and trace[0]["op"] == "read" and not trace[0]["ok"]
                    and trace[0]["exception_type"] == "Unavailable")

        self.call("parked-replay-diagnostic", "inspect", lambda r:r["held"]
                  and r["reason"] == "external checkpoint unavailable" and r["generation"] is None,
                  trace_check=failed_read)
        self.call("parked-replay-replacement", "replace", lambda r:r == h22.h16.OFFLINE,
                  trace_check=failed_read, actor="A", tick=10)
        self.verify_surviving_guest()

    def check_second_outage(self):
        self.outage_queries()
        self.verify_surviving_guest()


def new_report(work):
    work.mkdir(exist_ok=False, parents=True)
    report = h22.h17.new_report()
    report["domains"] = {name: f"h25-{report['run_id']}-{name}" for name in BRANCHES}
    report["safety"] = {}
    report["filesystem"] = subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", str(work)], text=True).strip()
    for path in (HERE/"run_probe.py", H22/"run_probe.py", h22.H21/"run_probe.py", h22.h21.H20/"run_probe.py",
                 h22.h21.H20/"decision_service.py", h22.h20.H19/"snapshot.py", h22.h20.H18/"run_probe.py",
                 h22.h20.H18/"proof_service.py"):
        report["source_sha256"][path.relative_to(HERE.parent).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return report


def run(phase, work, branch):
    work = work.resolve()
    log = work / "transcript.json"
    report = new_report(work) if phase == "prepare" else json.loads(log.read_bytes())
    done = {(entry["phase"], entry["branch"]) for entry in report["phases"]}
    if phase in BRANCH_PHASES:
        position = BRANCH_PHASES.index(phase)
        previous = (BRANCH_PHASES[position-1], branch) if position else ("prepare", None)
        if previous not in done:
            raise ValueError("Preceding guest phase has not completed")
    if (phase,branch) in done or (phase == "report" and not all(("restart", name) in done for name in BRANCHES)):
        raise ValueError("Invalid or repeated guest phase")
    start, offset = h22.h16.now(), len(report["cases"])
    try:
        if phase == "prepare":
            for name in BRANCHES:
                Branch(work, name, phase, report).prepare()
        elif phase in BRANCH_PHASES:
            fixture = Branch(work, branch, phase, report)
            if phase == "replay-parked":
                fixture.check_parked()
            elif phase == "replay-outage":
                fixture.check_second_outage()
            else:
                getattr(fixture, phase)()
    except Exception:
        detail = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token:
            detail = detail.replace(token, "[redacted]")
        report["cases"].append({"case":"execution-error", "branch":branch, "phase":phase, "actual":detail,
                                "verdict":"INCONCLUSIVE", "utc":h22.h16.now()})
    new = report["cases"][offset:]
    report["phases"].append({"phase":phase, "branch":branch, "started_utc":start, "ended_utc":h22.h16.now(),
                             "totals":dict(Counter(case["verdict"] for case in new))})
    report["totals"] = dict(Counter(case["verdict"] for case in report["cases"]))
    if phase == "report":
        report["ended_utc"] = h22.h16.now()
        h22.h16.save(work/"results.json", report)
    h22.h16.save(log, report)
    print(json.dumps({"phase":phase, "branch":branch, "domains":report["domains"], "totals":report["totals"]}))
    return 0 if set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", *BRANCH_PHASES, "report"))
    parser.add_argument("work", type=Path)
    parser.add_argument("branch", choices=BRANCHES, nargs="?")
    args = parser.parse_args()
    if (args.phase in BRANCH_PHASES) != bool(args.branch):
        parser.error("Specify a branch for a per-branch phase")
    sys.exit(run(args.phase, args.work, args.branch))
