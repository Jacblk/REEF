"""Run one bounded Linux stage of the D05/H4 recovery fixture."""

import argparse
import ctypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid
from zoneinfo import ZoneInfo


CASES = ("positive", "revoked", "stale", "lost-current", "lost-advanced",
         "pending", "late-revoke", "no-switch", "missing-experience",
         "precommit", "gap", "unauthorized")
EXIT = {"pass": 0, "blocked": 2, "insufficient evidence": 3, "fail": 4}
MIB = 1 << 20
BRANCH_SECONDS = 240
STAGE_SECONDS = 2400
EVIDENCE_BYTES = 384 * MIB
CLOSEOUT_BYTES = 32 * MIB
FILE_BYTES = 64 * MIB
MEMORY_MAX = 1024 * MIB
MIN_AVAILABLE = 1536 * MIB
TASKS_MAX = 128
CGROUP = Path("/sys/fs/cgroup")
NY = ZoneInfo("America/New_York")
HERE = Path(__file__).resolve().parent


def stamp():
    return {"new_york": datetime.now(NY).isoformat(timespec="microseconds"),
            "monotonic_ns": time.monotonic_ns()}


def save(path, value):
    temporary = path.with_suffix(".writing")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def used_bytes(directory):
    total = 0
    for folder, _, names in os.walk(directory):
        for name in names:
            try:
                total += (Path(folder) / name).lstat().st_size
            except FileNotFoundError:
                pass  # A file was renamed or removed between discovery and stat.
    return total


def scope_path(run_id):
    return CGROUP / "system.slice" / f"reef-d05-{run_id}.scope"


def mem_available():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:") and line.split()[-1] == "kB":
            return int(line.split()[1]) * 1024
    raise RuntimeError("Cannot read Reef MemAvailable")


def check_scope(run_id):
    target = scope_path(run_id)
    membership = Path("/proc/self/cgroup").read_text().splitlines()
    if "0::/" + target.relative_to(CGROUP).as_posix() not in membership:
        raise RuntimeError("Stage was not placed in the requested cgroup")
    caps = {key: (target / key).read_text().strip() for key in ("memory.max", "memory.swap.max", "pids.max")}
    if caps != {"memory.max": str(MEMORY_MAX), "memory.swap.max": "0", "pids.max": str(TASKS_MAX)}:
        raise RuntimeError(f"Unexpected cgroup limits: {caps}")
    return {"name": target.name, "cgroup": membership, "inode": target.stat().st_ino,
            "limits": caps, "observed": stamp()}


def set_subreaper():
    # Adopt descendants of the branch even if a helper creates its own session.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) < 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Cannot supervise orphan descendants")


def children():
    return [int(pid) for pid in Path("/proc/thread-self/children").read_text().split()]


def drain():
    """Reap only our children. Signal via a stable pidfd after checking ownership."""
    actions = []
    for sig, seconds in ((None, 1), (signal.SIGTERM, 2), (signal.SIGKILL, 5)):
        deadline = time.monotonic() + seconds
        while True:
            while True:
                try:
                    if not os.waitpid(-1, os.WNOHANG)[0]:
                        break
                except ChildProcessError:
                    break
            owned = children()
            if not owned:
                return actions, []
            # Python's resource tracker can outlive its parent briefly while closing.
            for pid in owned if sig is not None else ():
                try:
                    fd = os.pidfd_open(pid)
                except ProcessLookupError:
                    continue
                try:
                    if pid in children() and [pid, sig.name] not in actions:
                        signal.pidfd_send_signal(fd, sig)
                        actions.append([pid, sig.name])
                except ProcessLookupError:
                    pass
                finally:
                    os.close(fd)
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
    return actions, children()


def inherited_limits(expected_parent):
    import resource

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) < 0 or os.getppid() != expected_parent:
        os._exit(126)  # PR_SET_PDEATHSIG closes the stage-to-driver lifetime chain.
    _, ceiling = resource.getrlimit(resource.RLIMIT_FSIZE)
    limit = FILE_BYTES if ceiling == resource.RLIM_INFINITY else min(ceiling, FILE_BYTES)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))


class StopRequested(Exception):
    pass


def stop(signum, frame):
    raise StopRequested(signal.Signals(signum).name)


class Stage:
    def __init__(self, out, run_id):
        self.out = out
        self.begin = time.monotonic()
        self.state = {
            "run_id": run_id, "started": stamp(), "verdict": "not run",
            "branches": {
                case: {"branch_id": uuid.uuid4().hex, "verdict": "not run"}
                for case in CASES},
        }

    def post(self, event, **data):
        with (self.out / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": event, **stamp(), **data}) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def snapshot(self):
        save(self.out / "summary.json", self.state)

    def bind(self):
        bound = check_scope(self.state["run_id"])
        save(self.out / "scope-bound.json", bound)
        if mem_available() < MIN_AVAILABLE:
            raise RuntimeError("Reef MemAvailable fell below the 1536 MiB admission threshold")
        set_subreaper()
        if children():
            raise RuntimeError("Stage controller already owns a child")
        files = {"trial.py", "guest_trial.py", "guest_init.sh", "store_trial.py",
                 "build_initramfs.py", "g4_watch.py"}
        files.update(p.name for p in HERE.glob("guest_*.py"))
        files.update(p.name for p in HERE.glob("store_*.py"))
        digests = {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
                   for name in sorted(files)}
        for folder in ("branches", "transcripts"):
            (self.out / folder).mkdir()
        save(self.out / "bindings.json", {
            "run_id": self.state["run_id"], "bound_at": stamp(), "stage_uid": os.geteuid(),
            "source_sha256": digests, "reef_boot_id": Path(
                "/proc/sys/kernel/random/boot_id").read_text().strip(),
            "clock": "America/New_York with offset; monotonic_ns within this Reef boot",
            "branch_order": list(CASES),
            "branch_ids": {case: row["branch_id"] for case, row in self.state["branches"].items()},
            "gates": "Run sequentially. A passing positive control and clean closeout "
                     "are required before any fault. Stop at the first ungraded or nonpassing branch.",
            "authority": {
                "fault": "Synthetic K2 only; its bound fault recipient.",
                "stop": "Scoped to the bound K2 instance after the fault.",
                "start": "Independent grant for the named isolated K1; no K2 restart grant.",
                "conversion": "Private processor may read the retained M8 working copy.",
                "switch": "Separate selection grant for S8, expected M8 and sealed C8.",
                "query": "Read the original S8 result under current query authority.",
                "current": "Read the current private head under separate read authority.",
                "enforcement": "Per-branch endpoint bindings and changes are recorded by "
                               "the guest launcher and private store."},
            "limits": {"simultaneous_branches": 1, "branch_seconds": BRANCH_SECONDS,
                       "stage_seconds": STAGE_SECONDS, "retained_evidence_bytes": EVIDENCE_BYTES,
                       "min_free_closeout_bytes": CLOSEOUT_BYTES, "individual_file_bytes": FILE_BYTES,
                       "storage_scope": "Stage evidence tree. Other scratch is owned by the branch.",
                       "initial_free_bytes": shutil.disk_usage(self.out).free,
                       "scope": bound, "admission_mem_available_bytes": MIN_AVAILABLE,
                       "qemu_vcpus_per_instance": 1,
                       "monitor_interval_seconds": 1},
            "cleanup_owner": "Guest driver closes its own bound resources. The stage "
                             "adopts orphaned descendants and drains only its children using pidfds.",
            "status_exit_codes": EXIT,
        })
        self.post("stage_bound")

    def capacity(self):
        if used_bytes(self.out) >= EVIDENCE_BYTES:
            return "Stage evidence budget exhausted"
        if shutil.disk_usage(self.out).free < CLOSEOUT_BYTES:
            return "Stage volume is below its free-space floor"
        if time.monotonic() - self.begin >= STAGE_SECONDS:
            return "Stage deadline reached"
        return None

    def branch(self, case):
        row = self.state["branches"][case]
        row["started"] = stamp()
        row["verdict"] = "blocked"
        refusal = self.capacity()
        if refusal:
            row["reason"] = refusal
            return
        target = self.out / "branches" / case
        target.mkdir()
        env = dict(os.environ, D05_RUN_ID=self.state["run_id"], D05_BRANCH_ID=row["branch_id"],
                   PYTHONDONTWRITEBYTECODE="1")
        command = [sys.executable, "-B", str(HERE / "guest_trial.py"), "--out", str(target),
                   "--case", case, "--store-driver", str(HERE / "store_trial.py")]
        row["evidence_directory"] = f"branches/{case}"
        row["transcript_prefix"] = f"transcripts/{case}"
        row.update(phase="dispatch", verdict="insufficient evidence")
        self.snapshot()
        self.post("dispatch", case=case, branch_id=row["branch_id"])
        supervisor_pid = os.getpid()
        with (self.out / f"transcripts/{case}.stdout").open("xb") as stdout, (
                self.out / f"transcripts/{case}.stderr").open("xb") as stderr:
            try:
                proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                        env=env, start_new_session=True,
                                        preexec_fn=lambda: inherited_limits(supervisor_pid))
            except (OSError, subprocess.SubprocessError):
                row["verdict"] = "blocked"
                raise
            deadline = time.monotonic() + BRANCH_SECONDS
            try:
                while proc.poll() is None:
                    refusal = self.capacity()
                    if refusal or time.monotonic() >= deadline:
                        row["reason"] = refusal or "Branch deadline reached"
                        break
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
                row["returncode"] = proc.returncode
        grade_path = target / "guest-result.json"
        if grade_path.is_file():
            grade = json.loads(grade_path.read_text())
            verdict = grade.get("verdict")
            correlated = (grade.get("case"), grade.get("run_id"), grade.get("branch_id")) == (
                case, self.state["run_id"], row["branch_id"])
            if not correlated:
                row["reason"] = "Guest result does not name this stage and branch"
            elif verdict == "pass" and not (grade.get("all_created_guests_exited") is True
                                            and grade.get("observer_closed") is True):
                row["reason"] = "Guest result lacks complete exit and observer coverage"
            elif verdict == "fail":
                row["verdict"] = "fail"
            elif verdict in EXIT and not row.get("reason") and (
                    proc.returncode == (0 if verdict == "pass" else 2)):
                row["verdict"] = verdict
            else:
                row.setdefault("reason", "Missing or inconsistent branch grade and process result")
            row["grade"] = grade_path.relative_to(self.out).as_posix()
        else:
            row.setdefault("reason", "Driver did not seal a branch grade")

    def run(self):
        self.snapshot()
        try:
            self.bind()
        except (OSError, ValueError, RuntimeError) as exc:
            self.state.update(verdict="blocked", reason=str(exc))
            return
        for case in CASES:
            row = self.state["branches"][case]
            try:
                self.branch(case)
            except Exception as exc:
                if row["verdict"] == "not run":
                    row["verdict"] = "blocked"
                row["reason"] = f"{type(exc).__name__}: {exc}"
            finally:
                actions, left = drain()
                row.update(phase="closed", finished=stamp(), orphan_cleanup=actions,
                           remaining_children=left)
                if (actions or left) and row["verdict"] != "fail":
                    row.update(verdict="insufficient evidence", reason="Branch left live child processes")
                self.post("branch_closed", case=case, verdict=row["verdict"],
                          returncode=row.get("returncode"))
                self.snapshot()
            if row["verdict"] != "pass":
                self.state.update(verdict=row["verdict"], stopped_at=case)
                return
        self.state["verdict"] = "pass"


def close_scope(out, target):
    result = {"name": target.name, "forced": False}
    deadline = time.monotonic() + 5
    while True:
        try:
            text = (target / "cgroup.events").read_text()
            populated = dict(line.split() for line in text.splitlines())["populated"]
            result["last_events"] = text
            if populated == "0":
                result["state"] = "empty"
                break
            if time.monotonic() >= deadline:
                if result["forced"]:
                    raise RuntimeError("Registered stage cgroup remains populated after targeted cleanup")
                registered = json.loads((out / "scope-bound.json").read_text())
                if registered["name"] != target.name or registered["inode"] != target.stat().st_ino:
                    raise RuntimeError("Cgroup identity no longer matches its registered inode")
                (target / "cgroup.kill").write_text("1")
                result["forced"] = True
                deadline = time.monotonic() + 5
        except FileNotFoundError:
            if target.exists():
                raise
            result["state"] = "removed"
            break
        time.sleep(0.05)
    result["observed"] = stamp()
    return result


def launch_scoped(out):
    run_id = uuid.uuid4().hex
    stage = Stage(out, run_id)
    target = scope_path(run_id)
    launched = False
    reason = None
    closeout = {}
    try:
        free = mem_available()
        save(out / "scope-request.json", {"run_id": run_id, "observed": stamp(), "unit": target.name,
             "mem_available_bytes": free, "min_mem_available_bytes": MIN_AVAILABLE,
             "memory_max": MEMORY_MAX, "swap_max": 0, "tasks_max": TASKS_MAX})
        if free < MIN_AVAILABLE:
            raise RuntimeError("Reef MemAvailable is below the 1536 MiB admission threshold")
        if target.exists():
            raise RuntimeError("Cgroup for this fresh stage ID already exists")
        tool = shutil.which("systemd-run")
        if not tool:
            raise RuntimeError("systemd-run is unavailable")
        command = [tool, "--scope", "--quiet", "--no-ask-password", "--slice=system.slice",
                   "--unit=" + target.name, "--property=MemoryMax=" + str(MEMORY_MAX),
                   "--property=MemorySwapMax=0", "--property=TasksMax=" + str(TASKS_MAX),
                   "--", sys.executable, "-B", str(HERE / "trial.py"), "--out", str(out),
                   "--inside-scope", run_id]
        with (out / "scope.stdout").open("xb") as stdout, (out / "scope.stderr").open("xb") as stderr:
            launched = True
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                    timeout=STAGE_SECONDS + 45)
            closeout["scope_returncode"] = result.returncode
    except (OSError, RuntimeError, subprocess.SubprocessError, StopRequested) as exc:
        reason = f"{type(exc).__name__}: {exc}"
    finally:
        if launched:
            try:
                closeout.update(close_scope(out, target))
            except (OSError, KeyError, ValueError, RuntimeError) as exc:
                closeout.update(state="unverified", error=str(exc))
            save(out / "scope-closeout.json", closeout)
    if (out / "summary.json").is_file():
        stage.state = json.loads((out / "summary.json").read_text())
        if (reason or closeout.get("forced") or closeout.get("state") not in ("removed", "empty")
                or EXIT.get(stage.state["verdict"]) != closeout.get("scope_returncode")):
            if stage.state["verdict"] != "fail":
                stage.state["verdict"] = "insufficient evidence"
            stage.state["scope_reason"] = reason or "Controller exit or scope closeout requires review"
    else:
        stage.state.update(verdict="blocked", reason=reason or "Scoped controller did not start; see scope.stderr")
    stage.state["scope_closeout"] = closeout
    stage.state["finished"] = stamp()
    stage.snapshot()
    return stage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--inside-scope", help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    if sys.platform != "linux" or os.geteuid() != 0:
        parser.error("A Linux root stage controller is required")
    info = args.out.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
        parser.error("Output must be an existing root-owned directory with mode 0700")
    out = args.out.resolve(strict=True)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, stop)
    if args.inside_scope:
        expected = {"scope-request.json", "scope.stdout", "scope.stderr"}
        if not re.fullmatch("[0-9a-f]{32}", args.inside_scope) or {p.name for p in out.iterdir()} != expected:
            parser.error("Invalid internal scope invocation or output directory")
        if json.loads((out / "scope-request.json").read_text())["run_id"] != args.inside_scope:
            parser.error("Stage ID differs from scope request")
        stage = Stage(out, args.inside_scope)
        try:
            stage.run()
        except Exception as exc:
            stage.state.update(verdict="insufficient evidence", reason=f"{type(exc).__name__}: {exc}")
        stage.state["finished"] = stamp()
        if (out / "scope-bound.json").is_file():
            target = scope_path(args.inside_scope)
            stage.state["scope_last_readings"] = {key: (target / key).read_text().strip()
                for key in ("memory.current", "memory.peak", "memory.events", "pids.current", "pids.peak")
                if (target / key).is_file()}
        stage.snapshot()
        stage.post("stage_closed", verdict=stage.state["verdict"])
    else:
        if any(out.iterdir()):
            parser.error("Output directory must be empty")
        stage = launch_scoped(out)
    print(json.dumps({"run_id": stage.state["run_id"], "verdict": stage.state["verdict"],
                      "summary": "summary.json"}), flush=True)
    return EXIT[stage.state["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
