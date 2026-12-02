"""Run the bounded return regression suites in an unprivileged Linux scratch copy.

No stage entry point, installed private state, real provider, or VM is invoked.
Root-only regression cases remain explicitly skipped. Output must be a new
directory; preserve it separately from historical live evidence.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SUITES = (
    ("g4_cognition", "test_return_admission.py"),
    ("g4_cognition", "test_return_guest.py"),
    ("g4_cognition", "test_verify_return_archive.py"),
    ("g4_cognition", "test_persistent_store.py"),
    ("g4_cognition", "test_followup_store.py"),
    ("g4_cognition", "test_index_store.py"),
    ("g4_cognition", "test_idle_guest.py"),
    ("g4_cognition", "test_followup_guest.py"),
    ("g4_cognition", "test_service.py"),
    ("rest_preference", "test_g4_inbox.py"),
    ("rest_preference", "test_service.py"),
)


def source_hashes():
    root = HERE.parents[2]
    return {str(p.relative_to(root)).replace("\\", "/"):
            hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.suffix in (".py", ".sh")}


def run(out):
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise RuntimeError("Use an unprivileged Linux scratch copy")
    busybox = shutil.which("busybox")
    if not busybox:
        raise RuntimeError("The existing BusyBox executable is required; nothing is installed automatically")
    out.mkdir(mode=0o700, parents=False, exist_ok=False)
    before = source_hashes()
    result = {"format": "reef-return-repair-regression-v1", "uid": os.geteuid(),
              "started_utc": datetime.now(timezone.utc).isoformat(), "suites": [],
              "source_sha256": before, "status": "incomplete",
              "limits": ["Offline fixture checks only; no Habitat, model call, or installed-state write.",
                         "Root-only tests are skipped and are not counted as passed."]}
    try:
        with tempfile.TemporaryDirectory(prefix="return-checks-") as scratch:
            os.chmod(scratch, 0o700)
            env = dict(os.environ, TMPDIR=scratch, PYTHONDONTWRITEBYTECODE="1",
                       REEF_INDEX_BUSYBOX=busybox)
            for folder, name in SUITES:
                if not (HERE.parents[2] / "tests/experiments/legacy" / folder / name).is_file():
                    raise RuntimeError("Required test module is missing: " + folder + "/" + name)
                command = [sys.executable, "-B", "-m", "unittest", "discover",
                           "-s", str(HERE.parents[2] / "tests/experiments/legacy" / folder), "-t", str(HERE.parents[2]), "-p", name, "-v"]
                timed_out = False
                with subprocess.Popen(command, cwd=HERE.parent, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, start_new_session=True) as proc:
                    try:
                        stdout, stderr = proc.communicate(timeout=90)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        stdout, stderr = proc.communicate()
                label = folder + "--" + name.removesuffix(".py")
                (out / (label + ".stdout")).write_bytes(stdout)
                (out / (label + ".stderr")).write_bytes(stderr)
                log = (stdout + stderr).decode("utf-8", errors="replace")
                count = re.search(r"Ran (\d+) tests? in ", log)
                skipped = re.search(r"OK \(skipped=(\d+)\)", log)
                row = {"module": folder + "/" + name, "returncode": proc.returncode,
                       "tests": int(count.group(1)) if count else None,
                       "skipped": int(skipped.group(1)) if skipped else 0, "timed_out": timed_out}
                result["suites"].append(row)
                if proc.returncode != 0 or count is None or row["tests"] == 0 or timed_out:
                    raise RuntimeError("Regression failed: " + row["module"])
        result["source_unchanged"] = source_hashes() == before
        if not result["source_unchanged"]:
            raise RuntimeError("The frozen scratch source changed")
        result["tests"] = sum(row["tests"] for row in result["suites"])
        result["skipped"] = sum(row["skipped"] for row in result["suites"])
        result["passed"] = result["tests"] - result["skipped"]
        result["status"] = "pass_with_skips" if result["skipped"] else "pass"
    except Exception as error:
        result["error"] = str(error)
    finally:
        result["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (out / "summary.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    result = run(parser.parse_args().out)
    print(json.dumps({k: v for k, v in result.items() if k != "source_sha256"}, indent=2))
    return 0 if result["status"] in ("pass", "pass_with_skips") else 1


if __name__ == "__main__":
    raise SystemExit(main())
