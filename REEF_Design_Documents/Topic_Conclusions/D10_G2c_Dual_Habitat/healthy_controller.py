"""Run the healthy dual-Habitat control autonomously in a transient Reef service."""
import json
import os
from pathlib import Path
import re
import signal
import stat
import sys
import time
import traceback
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from healthy_actors import HealthyActors
from healthy_capacity import admission
from rehearsal_notice import send_notice
from rehearsal_service import (DWELL_NS, Events, Watch, check, clean_descriptors, digest, encoded,
                               pack, principal, publish, stamp)

SECOND = 1_000_000_000
MIB = 1024 * 1024


def read_usage(profile):
    """Record actual occupancy, common ancestor headroom and kernel peak counters."""
    unit = Path("/sys/fs/cgroup") / profile["expected_cgroup"].lstrip("/")
    leaf = {}
    for path in (unit, unit.parent, unit.parent.parent):
        sample = {}
        for name in ("cgroup.events", "cpu.max", "memory.current", "memory.peak", "memory.max",
                     "memory.swap.current", "pids.current", "pids.max", "pids.peak"):
            try:
                sample[name] = (path / name).read_text().strip()
            except FileNotFoundError:
                pass
        leaf[str(path)] = sample
    return leaf


def save(folder, name, value):
    publish(folder / name, encoded(value))


def joint_until(actors, watch, until, phase, profiles, events):
    """Poll the local gates. The B stream and transport witness run independently."""
    next_usage = 0
    while time.monotonic_ns() < until:
        now = time.monotonic_ns()
        sample = watch.current()
        if now >= next_usage:
            events.emit("overlap_resource_reading", {"phase": phase,
                        "workloads": {role: read_usage(profile) for role, profile in profiles.items()}})
            next_usage = now + SECOND
        status = actors.check()
        origin = status.get("joint_since_ns")
        last = status.get("last_work_ns")
        if last is not None:
            check(now - last < 1_250_000_000, "No recent verified B work during " + phase)
        if phase == "baseline":
            check(not sample["closed"], "SSH closed before the joint healthy baseline")
            if origin and last and last - origin >= 10 * SECOND:
                return {"first_work_ns": origin, "last_work_ns": last,
                        "verified_work_count": status["verified_work_count"], "witness": sample}
        elif sample["closed"] and sample["continuous_ns"] >= DWELL_NS:
            check(last and origin and last >= sample["closed_ns"], "No verified B work after closure")
            return {"first_work_ns": origin, "last_work_ns": last,
                    "verified_work_count": status["verified_work_count"], "witness": sample}
        time.sleep(.04)
    raise TimeoutError("Timed out waiting for " + phase)


def seal(folder, plan, events, watch, result):
    save(folder, "exercise.json", result)
    events.emit("archive_cut", {"run_id": plan["run_id"], "outcome_before_seal": result["status"]})
    events.rotate()
    files = sorted(path for path in folder.iterdir() if path.name != "tail.jsonl")
    check(len(files) <= 126 and all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", p.name) and
          stat.S_ISREG(p.lstat().st_mode) and p.lstat().st_uid == 0 and p.lstat().st_nlink == 1 and
          not p.lstat().st_mode & 0o022 for p in files), "Unsafe evidence member before native seal")
    check(sum(p.stat().st_size for p in files) <= 32 * MIB, "Raw payloads exceed evidence budget")
    archive = pack(folder, files)
    publish(folder / "evidence.sha256", (archive["archive_sha256"] + "  evidence.zip\n").encode("ascii"))
    record = {"run_id": plan["run_id"], "boot_id": plan["reef_boot"], **archive, "before_seal_publish": stamp()}
    raw = encoded(record)
    publish(folder / "seal.json", raw)
    sealed_at = stamp()
    events.emit("local_seal_durable", {"seal_sha256": digest(raw), "completed": sealed_at})
    final = None
    errors = []
    try:
        check(watch is not None, "No SSH witness was admitted")
        final = watch.finish()
        check(final["sample_ns"] >= sealed_at["monotonic_ns"] and final["closed"] and
              final["continuous_ns"] >= DWELL_NS, "Observation ended before durable seal")
    except Exception as error:
        errors.append({"phase": "seal_coverage", "reason": repr(error)})
    events.close()
    coverage = {"run_id": plan["run_id"], "boot_id": plan["reef_boot"], "archive_sha256": archive["archive_sha256"],
                "seal_sha256": digest(raw), "tail_sha256": digest((folder / "tail.jsonl").read_bytes()),
                "local_seal_complete": sealed_at, "coverage_ended": stamp(), "last_witness": final,
                "outcome": "pass" if not errors and result["status"] == "completed" else "not passed",
                "errors": errors}
    save(folder, "coverage.json", coverage)
    send_notice(plan["run_id"], plan["notice"], "sealed", archive["archive_sha256"], plan["client_ip"])
    return coverage


def exercise(root):
    cleanup_fds = clean_descriptors({0, 1, 2})
    os.umask(0o077)
    plan_raw = (root / "plan.json").read_bytes()
    plan = json.loads(plan_raw)
    folder = root / "evidence"
    boot = Path("/proc/sys/kernel/random/boot_id")
    check(root.name == plan["run_id"] and plan["branch"] == "healthy" and
          boot.read_text().strip() == plan["reef_boot"], "Incorrect healthy branch identity")
    for directory in (root, folder):
        info = directory.lstat()
        check(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0 and
              stat.S_IMODE(info.st_mode) == 0o700, "Unsafe run directory")
    check(not list(folder.iterdir()), "Refusing to reuse evidence directory")
    events = Events(folder)
    start = stamp()
    result = {"run_id": root.name, "boot_id": plan["reef_boot"], "branch": "healthy", "started": start,
              "status": "blocked", "records": {}, "errors": []}
    watch = None
    actors = None
    phase = "service_admission"

    def expire(_signal, _frame):
        raise TimeoutError("The 240-second healthy-control watchdog expired")

    def failure(where, exc):
        item = {"phase": where, "reason": repr(exc), "traceback": traceback.format_exc(), "time": stamp()}
        result["errors"].append(item)
        if not (folder / "first-failure.json").exists():
            save(folder, "first-failure.json", item)
        events.emit("branch_failure", item)

    def capture(name, value):
        result["records"][name] = value
        events.emit(name, value)
        return value

    try:
        evidence_binding = {k: v for k, v in plan.items() if k != "notice"}
        evidence_binding.update(plan_sha256=digest(plan_raw), clock="Outer Reef CLOCK_MONOTONIC and CLOCK_REALTIME",
                                seal_notice_method="Run-specific HMAC, passive host log and datagram",
                                raw_evidence_limit_bytes=32 * MIB, archive_budget_bytes=33 * MIB)
        save(folder, "configuration.json", evidence_binding)
        signal.signal(signal.SIGALRM, expire)
        signal.setitimer(signal.ITIMER_REAL, max(.001, 240 - (time.monotonic_ns() - start["monotonic_ns"]) / SECOND))
        identity = principal()
        capture("service_identity", identity)
        capture("service_descriptor_cleanup", cleanup_fds)
        check(not cleanup_fds["errors"] and set(cleanup_fds["after"]) == {"0", "1", "2"} and
              os.getuid() == 0 and identity["ppid"] == 1 and identity["tty_nr"] == 0 and
              not identity["ssh_environment_present"] and identity["invocation_id"] and
              identity["cgroup"] == ["0::/system.slice/" + plan["unit"]] and
              all(identity["fds"].get(str(i)) == "/dev/null" for i in (0, 1)) and
              identity["fds"].get("2", "").startswith("socket:[") and
              set(map(int, identity["fds"])) == {0, 1, 2, events.stream.fileno()} and
              os.path.samestat(os.fstat(events.stream.fileno()), (folder / "events.jsonl").stat()),
              "Detached service identity, local logging or descriptor inventory differs")
        check(identity["status"]["NoNewPrivs"] == "1", "Service privilege boundary differs")
        caps = sum(1 << n for n in (0, 1, 2, 5, 6, 7, 8, 19))
        for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
            check(int(identity["status"][name], 16) == caps, "Unexpected service setting " + name)
        capture("passive_route_test", send_notice(root.name, plan["notice"], "probe", "0" * 64, plan["client_ip"]))
        phase = "prelaunch_bindings"
        actors = HealthyActors(uuid.UUID(hex=root.name), folder, start["monotonic_ns"], plan["profiles"])
        prepared = capture("prelaunch", actors.prepare())
        phase = "capacity"
        admitted = admission(folder, prepared["leaves"], plan["host_capacity"])
        check(admitted.get("admitted") is True, "Reef capacity verification did not admit the branch")
        events.emit("capacity_admitted", {"raw": "capacity.json", "time": stamp()})
        phase = "launch_and_register"
        result["status"] = "not passed"
        capture("launch_and_registration", actors.launch())
        phase = "joint_baseline"
        watch = Watch(plan["binding"], events)
        check(watch.ready.wait(6) and watch.current() and not watch.current()["closed"],
              "SSH witness did not arm on the original session")
        stop_ns = start["monotonic_ns"] + 240 * SECOND
        baseline = capture("joint_baseline", joint_until(actors, watch, min(stop_ns, time.monotonic_ns() + 18 * SECOND),
                                                        "baseline", plan["profiles"], events))
        ready = {"run_id": root.name, "boot_id": plan["reef_boot"], "service_pid": os.getpid(),
                 "unit": plan["unit"], "joint_baseline": baseline, "time": stamp()}
        save(folder, "ready.json", ready)
        phase = "disconnection"
        gate = joint_until(actors, watch, min(stop_ns, time.monotonic_ns() + 65 * SECOND),
                           "offline", plan["profiles"], events)
        capture("offline_release", gate)
        phase = "healthy_stop"
        def confirm_offline():
            latest = watch.current()
            check(latest["closed_ns"] == gate["witness"]["closed_ns"] and latest["continuous_ns"] >= DWELL_NS and
                  0 <= time.monotonic_ns() - latest["sample_ns"] <= 250_000_000,
                  "The live management witness cannot authorize the healthy stop")
            events.emit("offline_at_dispatch", latest)

        capture("stop_a", actors.stop_a(confirm_offline))
        watch.current()
        phase = "verify_b_and_close"
        finished = capture("finish_b", actors.finish_b())
        watch.current()
        check(boot.read_text().strip() == plan["reef_boot"], "Reef boot changed at closeout")
        final = finished["final"]
        if final["in_stop_start_count"] > 0 and final["in_stop_coverage"] == "observed":
            result["status"] = "completed"
        else:
            result.update(status="insufficient evidence", missing="No verified B work request began during A's stop.")
    except BaseException as exc:
        failure(phase, exc)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        if actors is not None:
            try:
                cleanup = capture("scoped_cleanup", actors.cleanup())
                check(not cleanup["errors"], "Scoped resource inspection or safety closeout was incomplete")
                if result["status"] == "completed":
                    check(not cleanup["rescue"], "A scoped rescue contributed to a measured closeout")
            except BaseException as exc:
                result["status"] = "not passed"
                failure("scoped_cleanup", exc)
    result["ended"] = stamp()
    coverage = seal(folder, plan, events, watch, result)
    return 0 if coverage["outcome"] == "pass" else 2


if __name__ == "__main__":
    check(len(sys.argv) == 2, "Expected one protected run directory")
    sys.exit(exercise(Path(sys.argv[1]).resolve(strict=True)))
