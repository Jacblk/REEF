"""Verify reef recovery after a second witness restart from an H24 hot journal."""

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
spec = importlib.util.spec_from_file_location("h22_guest_probe_for_h26", H22 / "run_probe.py")
h22 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h22)
BRANCHES = ("unsynced", "synced")
h22.BRANCHES = BRANCHES


def prepare(work):
    work.mkdir(exist_ok=False, parents=True)
    report = h22.h17.new_report()
    report["domains"] = {branch: f"h26-{report['run_id']}-{branch}" for branch in BRANCHES}
    report["safety"] = {}
    report["filesystem"] = subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", str(work)], text=True
    ).strip()
    sources = (HERE / "run_probe.py", H22 / "run_probe.py", h22.H21 / "run_probe.py",
               h22.h21.H20 / "run_probe.py", h22.h21.H20 / "decision_service.py",
               h22.h20.H19 / "snapshot.py", h22.h20.H18 / "run_probe.py", h22.h20.H18 / "proof_service.py")
    for src in sources:
        report["source_sha256"][src.relative_to(HERE.parent).as_posix()] = hashlib.sha256(src.read_bytes()).hexdigest()
    start = h22.h16.now()
    try:
        for name in BRANCHES:
            h22.Branch(work, name, "prepare", report).prepare()
    except Exception:
        detail = traceback.format_exc()
        token = os.getenv("H14_WITNESS_TOKEN")
        if token:
            detail = detail.replace(token, "[redacted]")
        report["cases"].append({"case": "execution-error", "branch": name, "phase": "prepare",
                                "actual": detail, "verdict": "INCONCLUSIVE", "utc": h22.h16.now()})
    totals = dict(Counter(case["verdict"] for case in report["cases"]))
    report["phases"].append({"phase": "prepare", "branch": None, "started_utc": start,
                             "ended_utc": h22.h16.now(), "totals": totals})
    report["totals"] = totals
    h22.h16.save(work / "transcript.json", report)
    print(json.dumps({"phase": "prepare", "branch": None, "domains": report["domains"], "totals": totals}))
    return 0 if set(totals) == {"PASS"} else 1


class Branch(h22.Branch):
    def call(self, case, *args, **kwargs):
        reply = super().call(case, *args, **kwargs)
        if case == "resolve-original":
            resolved = json.loads((self.area / "at-resolution.json").read_bytes())
            self.replay_after_abort(resolved)
        return reply


h22.Branch = Branch


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "original", "restart", "report"))
    parser.add_argument("work", type=Path)
    parser.add_argument("branch", choices=BRANCHES, nargs="?")
    args = parser.parse_args()
    if (args.phase in ("original", "restart")) != bool(args.branch):
        parser.error("Specify a branch for original and restart only")
    work = args.work.resolve()
    if args.phase == "prepare":
        sys.exit(prepare(work))
    sys.exit(h22.run(args.phase, work, args.branch))
