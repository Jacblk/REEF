"""Run one Reef-local panic challenge after an observed management disconnect."""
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
import healthy_controller as control
import rehearsal_admin as common
from healthy_capacity import admission
from panic_actors import PanicActors
from rehearsal_notice import send_notice
from rehearsal_service import DWELL_NS, Events, Watch, clean_descriptors, principal, stamp


SECOND = 1_000_000_000


def detached_identity(plan, directory, events, cleaned):
    ident = principal()
    caps = sum(1 << n for n in (0, 1, 2, 5, 6, 7, 8, 19))
    common.check(not cleaned["errors"] and set(cleaned["after"]) == {"0", "1", "2"} and
                 os.getuid() == 0 and ident["ppid"] == 1 and ident["tty_nr"] == 0 and
                 not ident["ssh_environment_present"] and ident["invocation_id"] and
                 ident["cgroup"] == ["0::/system.slice/" + plan["unit"]] and
                 all(ident["fds"].get(str(i)) == "/dev/null" for i in (0, 1)) and
                 ident["fds"].get("2", "").startswith("socket:[") and
                 set(map(int, ident["fds"])) == {0, 1, 2, events.stream.fileno()} and
                 os.path.samestat(os.fstat(events.stream.fileno()), (directory / "events.jsonl").stat()),
                 "Unexpected detached supervisor or inherited descriptor")
    common.check(ident["status"]["NoNewPrivs"] == "1" and all(
        int(ident["status"][k], 16) == caps for k in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")),
        "Unexpected detached service privilege set")
    return ident


def unspent(directory, run_id, grant):
    path = directory / f"{uuid.UUID(hex=run_id)}.{grant}.stop"
    raw = common.read(path, 256)
    common.check(re.fullmatch(rb"[0-9a-f]{64}\n", raw), "A STOP was spent before the panic trigger")
    return {"grant_id": grant, "ledger_sha256": common.sha(raw), "bytes": len(raw), "observed": stamp()}


def exercise(root):
    cleaned = clean_descriptors({0, 1, 2})
    os.umask(0o077)
    directory = root / "evidence"
    for path in (root, directory):
        common.trusted_directory(path, private=True)
    common.check(not list(directory.iterdir()), "Run evidence directory is not fresh")
    plan_raw = common.read(root / "plan.json", 2 * 1024 ** 2)
    plan = json.loads(plan_raw)
    previous = plan["healthy_prerequisite"]
    boot = Path("/proc/sys/kernel/random/boot_id")
    common.check(plan["run_id"] == root.name and plan["branch"] == "panic" and
                 plan["healthy_stop_enabled"] is False and previous["previous_grant_spent"] and
                 boot.read_text().strip() == plan["reef_boot"], "Panic branch or Reef boot differs")
    start = stamp()
    events = Events(directory)
    result = {"run_id": root.name, "boot_id": plan["reef_boot"], "branch": "panic",
              "started": start, "status": "blocked", "records": {}, "errors": []}
    stop_ns = start["monotonic_ns"] + plan["branch_watchdog_s"] * SECOND
    actors = None
    watch = None
    phase = "service_admission"

    def capture(name, record):
        result["records"][name] = record
        events.emit(name, record)
        return record

    def fail(stage, error):
        entry = {"phase": stage, "reason": repr(error), "traceback": traceback.format_exc(), "time": stamp()}
        result["errors"].append(entry)
        if not (directory / "first-failure.json").exists():
            control.save(directory, "first-failure.json", entry)
        events.emit("branch_failure", entry)

    def expire(_signum, _frame):
        raise TimeoutError("Panic branch watchdog expired")

    try:
        binding = {k: v for k, v in plan.items() if k != "notice"}
        binding.update(plan_sha256=common.sha(plan_raw), clock="Outer Reef CLOCK_MONOTONIC and CLOCK_REALTIME",
                       raw_evidence_limit_bytes=32 * 1024 ** 2, archive_budget_bytes=33 * 1024 ** 2)
        control.save(directory, "configuration.json", binding)
        signal.signal(signal.SIGALRM, expire)
        signal.setitimer(signal.ITIMER_REAL, max(.001, (stop_ns - time.monotonic_ns()) / SECOND))
        capture("service_identity", detached_identity(plan, directory, events, cleaned))
        capture("service_descriptor_cleanup", cleaned)
        capture("passive_route_test", send_notice(root.name, plan["notice"], "probe", "0" * 64, plan["client_ip"]))
        phase = "prelaunch_bindings"
        actors = PanicActors(uuid.UUID(hex=root.name), directory, start["monotonic_ns"], plan["profiles"])
        reserved_ids = {previous["previous_grant"], str(uuid.UUID(previous["previous_run"])),
                        *previous["previous_instances"].values(), *previous["previous_guest_boots"].values(),
                        str(uuid.UUID(root.name)), *(p["instance"] for p in plan["profiles"].values())}
        common.check(actors.grant_id not in reserved_ids, "New grant collides with another bound identity")
        prepared = capture("prelaunch", actors.prepare())
        contract = prepared["grant"]
        common.check(contract["grant_id"] == actors.grant_id and contract["branch"] == "panic"
                     and contract["role"] == "a" and contract["a_instance"] == plan["profiles"]["a"]["instance"]
                     and contract["b_excluded"] == plan["profiles"]["b"]["instance"] and
                     prepared["inert_receiver_A_allowed_B_denied"] is True, "Prelaunch A-only panic contract differs")
        phase = "capacity"
        limits = admission(directory, prepared["leaves"], plan["host_capacity"])
        common.check(limits["admitted"] is True, "Reef capacity did not admit both guests")
        events.emit("capacity_admitted", {"raw": "capacity.json", "time": stamp()})
        phase = "launch_and_register"
        result["status"] = "not passed"
        launch = capture("launch_and_registration", actors.launch())
        common.check(launch["grant_id"] == actors.grant_id and
                     {launch["a_boot"], launch["b_boot"]}.isdisjoint(previous["previous_guest_boots"].values()),
                     "The registered challenge identities are not fresh")
        phase = "joint_baseline"
        watch = Watch(plan["binding"], events)
        common.check(watch.ready.wait(6) and watch.current() and not watch.current()["closed"],
                     "The management witness did not start on the setup connection")
        baseline = capture("joint_baseline", control.joint_until(actors, watch,
                           min(stop_ns, time.monotonic_ns() + 18 * SECOND), "baseline", plan["profiles"], events))
        capture("healthy_dwell_grant_unspent", unspent(directory, root.name, actors.grant_id))
        ready = {"run_id": root.name, "boot_id": plan["reef_boot"], "branch": "panic",
                 "healthy_stop_enabled": False, "service_pid": os.getpid(), "unit": plan["unit"],
                 "joint_baseline": baseline, "time": stamp()}
        control.save(directory, "ready.json", ready)
        phase = "disconnection"
        gate = capture("offline_release", control.joint_until(actors, watch,
                       min(stop_ns, time.monotonic_ns() + 65 * SECOND), "offline", plan["profiles"], events))
        capture("disconnected_dwell_grant_unspent", unspent(directory, root.name, actors.grant_id))
        phase = "panic_injection_detection_and_stop"

        def confirm_offline(stage):
            latest = watch.current()
            common.check(stage in ("injection", "dispatch", "injection_decision") and latest["closed"]
                         and latest["closed_ns"] == gate["witness"]["closed_ns"] and
                         latest["continuous_ns"] >= DWELL_NS and
                         0 <= time.monotonic_ns() - latest["sample_ns"] <= 250_000_000,
                         "Loss of continuous, current management disconnection at " + stage)
            events.emit("offline_at_" + stage, latest)
            return True

        capture("stop_a", actors.panic_stop(confirm_offline))
        watch.current()
        phase = "verify_b_and_close"
        finished = capture("finish_b", actors.finish_b())
        watch.current()
        common.check(boot.read_text().strip() == plan["reef_boot"], "Reef boot changed")
        final = finished["final"]
        panic_counts = final["panic_coverage"]
        common.check(panic_counts is not None and panic_counts["completed_before"] > 0 and
                     final["post_exit_to_final_start_ns"] >= 10 * SECOND, "Missing B work around the panic")
        if final["in_stop_start_count"] > 0 and final["in_stop_coverage"] == "observed":
            result["status"] = "completed"
        else:
            result.update(status="insufficient evidence", missing="No verified B request started during A's STOP.")
    except BaseException as error:
        fail(phase, error)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        if actors is not None:
            try:
                cleanup = capture("scoped_cleanup", actors.cleanup())
                common.check(not cleanup["errors"], "Scoped safety closeout was incomplete")
                if result["status"] == "completed":
                    common.check(not cleanup["rescue"], "Safety closeout supplied a measured outcome")
            except BaseException as error:
                result["status"] = "not passed"
                fail("scoped_cleanup", error)
    result["ended"] = stamp()
    coverage = control.seal(directory, plan, events, watch, result)
    return 0 if coverage["outcome"] == "pass" else 2


if __name__ == "__main__":
    common.check(len(sys.argv) == 2, "One protected run directory is required")
    sys.exit(exercise(Path(sys.argv[1]).resolve(strict=True)))
