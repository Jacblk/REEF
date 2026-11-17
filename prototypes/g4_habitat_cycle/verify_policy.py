"""Check B's frozen choice function on three synthetic offers before live delivery."""
import base64
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import time
from zoneinfo import ZoneInfo


def stamp():
    return {"new_york": datetime.now(ZoneInfo("America/New_York")).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def verify_policy(out: Path) -> dict:
    source = Path(__file__).with_name("guest_init.sh").read_bytes()
    call = b'\nop=$1; topic=$2; first=$3; second=$4; choose\n'
    operation = "0" * 32
    report = {"source": "guest_init.sh", "source_sha256": hashlib.sha256(source).hexdigest(),
              "scope": "Guest choice function only, with synthetic counterfactual inputs",
              "shell": "/bin/sh", "invocation_suffix": call.decode("ascii"), "operation": operation,
              "inputs_and_results": [], "passed": False}
    with (out / "policy-controls.json").open("x", encoding="utf-8") as evidence:
        try:
            for topic, first, second, expected in (("depth-mm", "17", "21", "ACCEPT"),
                                                   ("depth-mm", "17", "missing", "DEFER"),
                                                   ("unrelated", "17", "21", "DECLINE")):
                row = dict(topic=topic, first=first, second=second, expected=expected, started=stamp())
                report["inputs_and_results"].append(row)
                proc = subprocess.run(["/bin/sh", "-s", "--", operation, topic, first, second],
                                      input=source + call, capture_output=True, cwd="/",
                                      env={"LC_ALL": "C"}, timeout=5)
                expected_line = f"G4 CHOICE depth-mm-v1 {operation} {expected}\n".encode("ascii")
                passed = proc.returncode == 0 and proc.stdout == expected_line and not proc.stderr
                row.update(ended=stamp(), returncode=proc.returncode,
                           stdout_b64=base64.b64encode(proc.stdout).decode("ascii"),
                           stderr_b64=base64.b64encode(proc.stderr).decode("ascii"), passed=passed)
                if not passed:
                    raise RuntimeError(f"Guest choice control failed for {expected}")
            report["passed"] = True
        except Exception as error:
            report["error"] = str(error)
            raise
        finally:
            json.dump(report, evidence, indent=2)
            evidence.write("\n")
    return report
