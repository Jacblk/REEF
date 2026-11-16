"""Run the H11 cases in fresh synthetic stores and retain the observations as JSON."""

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
from datetime import UTC, datetime
from pathlib import Path

import access
import pending_delivery
import principal
import transport
import variants


def run(output):
    os.umask(0o077)
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"Use a new results path: {output}")
    source = Path(__file__).resolve().parent
    report = {
        "started_utc": datetime.now(UTC).isoformat(),
        "hostname": platform.node(),
        "user": getpass.getuser(),
        "uid": os.geteuid(),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "source_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(source.glob("*.py"))
        },
        "cases": [],
    }
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="stores-") as work:
        report["filesystem"] = subprocess.check_output(
            ["findmnt", "-n", "-o", "FSTYPE", "-T", work], text=True
        ).strip()
        for module in (transport, principal, access, variants, pending_delivery):
            group = Path(work) / module.__name__
            group.mkdir()
            try:
                rows = module.run(group)
                for row in rows:
                    for key in ("id", "actual", "before", "after", "verdict"):
                        if key not in row:
                            raise ValueError(f"{module.__name__}: missing {key}")
                    if row["verdict"] not in ("PASS", "FAIL", "INCONCLUSIVE"):
                        raise ValueError(f"Unexpected verdict: {row['verdict']}")
                    report["cases"].append(dict(suite=module.__name__, **row))
            except Exception:
                report["cases"].append({
                    "suite": module.__name__, "id": "harness-error",
                    "verdict": "INCONCLUSIVE", "actual": traceback.format_exc(),
                    "before": None, "after": None,
                })
    report["ended_utc"] = datetime.now(UTC).isoformat()
    report["totals"] = dict(Counter(row["verdict"] for row in report["cases"]))
    with output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps({k: report[k] for k in ("hostname", "started_utc", "ended_utc", "totals")}))
    return 0 if report["totals"] and set(report["totals"]) == {"PASS"} else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New JSON file on the test filesystem")
    sys.exit(run(parser.parse_args().output))
