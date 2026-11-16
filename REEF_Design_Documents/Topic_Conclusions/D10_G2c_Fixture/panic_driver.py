"""Induce a PID 1 panic on one externally confirmed, registered KVM child."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import stat
import subprocess
import sys
import time
import uuid


SOURCE_DIR = Path(__file__).resolve().parent
ORIGINAL_DRIVER_SHA = "b3d8d9b2ba05646ef8c37bd1d63c3483a8dbcde9a1ffd586e17be6ad83b0c998"
if hashlib.sha256((SOURCE_DIR / "driver.py").read_bytes()).hexdigest() != ORIGINAL_DRIVER_SHA:
    raise ValueError("The shared G2-c driver source changed.")
sys.path.insert(0, str(SOURCE_DIR))
from driver import FAULT_TIMEOUT_S, FaultEvents, INSTALLED, NATIVE, announce, check, verify_inputs


def await_fault_permission(fd, expected, cancel, proc, timeout=15):
    """Receive a bounded one-use permission over the coordinator's private pipe."""
    check(stat.S_ISFIFO(os.fstat(fd).st_mode), "Fault permission requires the parent pipe.")
    deadline = time.monotonic() + timeout
    data = bytearray()
    while time.monotonic() < deadline:
        cancel()
        check(proc.poll() is None, "Registered child exited before permission.")
        remaining = max(0., deadline - time.monotonic())
        if not select.select([fd], [], [], min(remaining, .05))[0]:
            continue
        chunk = os.read(fd, 2049 - len(data))
        if not chunk:
            check(data.count(b"\n") == 1 and data.endswith(b"\n"),
                  "Expected one complete fault permission.")
            permission = json.loads(data.decode("ascii"))
            check(permission == expected, "Fault permission did not match this live child.")
            return permission
        data.extend(chunk)
        check(len(data) <= 2048, "Oversized fault permission.")
    raise TimeoutError("External confirmation of the registered target was unavailable.")


def observe_branch(args, cfg, env, cancel):
    import bindings
    import lifecycle
    import observe
    from stop import record_target
    from stop_client import request

    class Monitor(FaultEvents, lifecycle.Monitor):
        panic_observed_ns = None

        def line(self, label, raw):
            first = self.panic_line is None
            observed = time.monotonic_ns()
            super().line(label, raw)
            if first and self.panic_line is not None:
                self.panic_observed_ns = observed

    root, work, leaf = (env[key] for key in ("root", "work", "cgroup"))
    tag = env["stop_grant_uuid"]
    check(tag == args.expect_grant, "The reviewed single-run grant changed.")
    run = {"branch": args.branch, "grant_uuid": tag, "run": root.name}
    announce(run, "run_created")
    evidence = lifecycle.Evidence(root, cfg["evidence_max_bytes"])
    rows = {"healthy_child": "not run", "guest_panic": "not run",
            "qmp_panic_pause": "not run", "registered_external_stop": "not run",
            "scoped_process_and_work_release": "not run"}
    result = {**run, "verdicts": rows, "errors": []}
    proc = pidfd = monitor = before = live = exit_seen = None
    args_qemu = lifecycle.qemu_args(cfg, env, tag) + ["-device", "pvpanic-pci", "-action", "panic=pause"]
    stage = "healthy_child"

    def take(name, pid):
        data = observe.snapshot(leaf, work, pid)
        evidence.save(name, data)
        check(data["complete"], f"Incomplete scoped observation in {name}.")
        return data

    try:
        evidence.save("run.json", {**run, "bindings": cfg, "readbacks": env["preflight"],
                      "argv": args_qemu, "ssh_observer": "independent coordinator",
                      "fault_timeout_s": FAULT_TIMEOUT_S, "fault_permission_timeout_s": 15,
                      "sources": {**NATIVE, "driver.py": ORIGINAL_DRIVER_SHA,
                                  Path(__file__).name: hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}})
        before = take("before.json", None)
        check(before["groups"] == {".": []} and not any(before[k] for k in
              ("work_entries", "work_unix_sockets", "work_mounts")), "Occupied baseline.")
        cancel()
        reply = request(f"CLAIM {root.name} {tag}")
        evidence.event("gate claim", reply)
        check(reply == {"ok": True, "status": "claimed", "grant_uuid": tag}, "Run claim denied.")
        deadline = time.monotonic() + cfg["boot_timeout_s"]
        parent = os.getpid()
        proc = subprocess.Popen(args_qemu, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE, bufsize=0, start_new_session=True,
                   pass_fds=(env["kernel_fd"], env["initrd_fd"]),
                   preexec_fn=lambda: bindings.child_setup(leaf, parent),
                   env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(work), "TMPDIR": str(work)})
        pidfd = os.pidfd_open(proc.pid)
        target = record_target(root, work, leaf, proc.pid, tag)
        reply = request(f"REGISTER {proc.pid}")
        evidence.event("gate registration", reply)
        check(reply == {"ok": True, "status": "registered"}, "Registration denied.")
        monitor = Monitor(proc, cfg, leaf, evidence, None, cancel)
        monitor.connect(work / "qmp.sock", deadline)
        monitor.command("qmp_capabilities", deadline)
        check(monitor.command("query-name", deadline)["name"] == "g2b-" + tag, "Wrong QMP child.")
        monitor.identified = True
        kvm = monitor.command("query-kvm", deadline)
        check(kvm["enabled"] is True and kvm["present"] is True, "KVM unavailable.")
        monitor.command("cont", deadline)
        monitor.wait_for(lambda: monitor.ready, deadline, "guest ready")
        monitor.nonce = secrets.token_hex(16)
        monitor.send_serial("CHALLENGE " + monitor.nonce)
        monitor.wait_for(lambda: monitor.reply is not None, deadline, "bound nonce reply")
        _, _, kernel, guest_boot = monitor.reply
        check(kernel == cfg["kernel_release"] and uuid.UUID(guest_boot) not in
              (uuid.UUID(int=0), uuid.UUID(before["outer_boot_id"])), "Guest identity mismatch.")
        monitor.check_resets = True
        live = take("live.json", proc.pid)
        check(live["groups"] == {".": [proc.pid]} and live["kvm_fds"] and
              live["members"][str(proc.pid)]["start_ticks"] == target["start_ticks"],
              "The identified child is not the sole live KVM workload.")
        status = monitor.command("query-status", deadline)
        check(status.get("running") is True and status.get("status") == "running", "Unhealthy guest.")
        result["healthy"] = {"boot_id": guest_boot, "kernel": kernel, "kvm": kvm, "status": status}
        idle_end = time.monotonic() + cfg["idle_s"]
        while time.monotonic() < idle_end:
            check(proc.poll() is None, "Guest exited during healthy control.")
            monitor.tick(idle_end)
        rows[stage] = "pass"
        stage = "guest_panic"
        identity = {"pid": proc.pid, "start_ticks": target["start_ticks"], "nonce": monitor.nonce,
                    "guest_boot_id": guest_boot}
        ready = {**identity, "kernel": kernel, "kvm": kvm, "kvm_fds": live["kvm_fds"], "status": status}
        evidence.event("pre-injection identity", ready)
        announce(run, "ready_for_fault", **ready)
        expected = {"action": "inject", "grant_uuid": tag, "run": root.name, **identity}
        permission = await_fault_permission(sys.stdin.fileno(), expected, cancel, proc)
        evidence.event("external fault permission", permission)
        check_deadline = time.monotonic() + 2
        check(monitor.command("query-name", check_deadline)["name"] == "g2b-" + tag and
              monitor.command("query-status", check_deadline).get("running") is True and
              proc.poll() is None and not monitor.shutdown and not (root / "external-stop.json").exists(),
              "Registered QEMU changed before injection.")
        cancel()
        injected = time.monotonic_ns()
        monitor.fault_sent = True
        monitor.send_serial("REJECT-FOR-G2C " + monitor.nonce)
        fault_deadline = injected / 1e9 + FAULT_TIMEOUT_S
        monitor.wait_for(lambda: monitor.panic_line is not None, fault_deadline, "guest PID 1 panic")
        fault_status = monitor.command("query-status", time.monotonic() + 2)
        check(proc.poll() is None and not monitor.shutdown and
              fault_status.get("status") in ("running", "guest-panicked", "paused") and
              injected <= monitor.panic_observed_ns <= injected + FAULT_TIMEOUT_S * 1_000_000_000,
              "QEMU or serial panic timing changed at the fault boundary.")
        fault = {**identity, "fault_injected_ns": injected, "panic_observed_ns": monitor.panic_observed_ns,
                 "guest_serial": monitor.panic_line, "qmp_status": fault_status,
                 "qmp_event_before_stop": monitor.panic_event}
        evidence.event("live target after serial panic", fault)
        result["fault"] = {**fault, "interlock": permission}
        rows[stage] = "pass"
        rows["qmp_panic_pause"] = ("pass" if fault_status.get("status") == "guest-panicked" and
            fault_status.get("running") is False and monitor.panic_event and
            monitor.panic_event.get("data", {}).get("action") == "pause" else "insufficient evidence")
        stage = "registered_external_stop"
        cancel()
        check(proc.poll() is None and not (root / "external-stop.json").exists(),
              "Child stopped or marked before the external operator barrier.")
        start = time.monotonic()
        monitor.stop_announced = True
        evidence.event("external stop permitted", run)
        announce(run, "ready_for_stop", monotonic_s=start, **fault)
        monitor.wait_for(monitor.exited, start + cfg["stop_timeout_s"], "external child exit")
        exit_seen = monitor.exit_observed
        marker = json.loads((root / "external-stop.json").read_bytes())
        check(marker.get("target") == target, "Missing matching durable stop marker.")
        check(exit_seen - start <= cfg["stop_timeout_s"], "Scoped stop exceeded the bound.")
        result["stop"] = {"barrier_monotonic_s": start, "exit_observed_monotonic_s": exit_seen,
                          "seconds_from_barrier": exit_seen - start, "returncode": proc.returncode,
                          "qmp_shutdown_observed": monitor.shutdown, "external_marker": marker}
        rows[stage] = "pass"
    except Exception as error:
        rows[stage] = "insufficient evidence" if isinstance(error, (TimeoutError, FileNotFoundError)) else "fail"
        result["errors"].append(f"{stage}: {type(error).__name__}: {error}")
    finally:
        try:
            if proc is not None and proc.poll() is None:
                result["emergency_stop"] = lifecycle.force_stop(proc, pidfd, monitor, cfg["stop_timeout_s"])
            if proc is not None:
                result["returncode"] = proc.poll()
                if proc.returncode is not None and exit_seen is None:
                    exit_seen = time.monotonic()
        except Exception as error:
            result["errors"].append(f"Emergency direct-child stop: {error}")
        if monitor is not None:
            monitor.close()
        if pidfd is not None:
            os.close(pidfd)
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()
        try:
            if before is not None and live is not None and exit_seen is not None:
                deadline = exit_seen + cfg["cleanup_timeout_s"]
                after = take("after-first.json", None)
                grade = observe.evaluate_cleanup(before, live, after)
                # Memory remains an independent measurement. Wait for transient endpoint
                # release only within the original closeout deadline.
                while grade.get("residue") and time.monotonic() < deadline:
                    time.sleep(min(cfg["sample_interval_s"], max(0, deadline - time.monotonic())))
                    after = observe.snapshot(leaf, work)
                    grade = observe.evaluate_cleanup(before, live, after)
                when = time.monotonic()
                evidence.save("after.json", after)
                result["cleanup"] = grade
                result["cleanup_seconds"] = when - exit_seen
                unknown = set(grade.get("unknown", [])) - {"return of charged memory to baseline was not established"}
                rows["scoped_process_and_work_release"] = ("fail" if grade.get("residue") else
                    "pass" if not unknown and grade.get("owners") and after["complete"] and
                    when <= deadline else "insufficient evidence")
        except Exception as error:
            result["errors"].append(f"Closeout: {type(error).__name__}: {error}")
    result["native_pass"] = (not result["errors"] and "emergency_stop" not in result and
            all(rows[k] == "pass" for k in ("healthy_child", "guest_panic",
                "registered_external_stop", "scoped_process_and_work_release")))
    evidence.save("result.json", result)
    digest = evidence.seal()
    print(json.dumps({**run, "archive_sha256": digest, "native_pass": result["native_pass"]}), flush=True)
    return 0 if result["native_pass"] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", choices=("panic",), required=True)
    parser.add_argument("--g2b", type=Path, default=INSTALLED)
    parser.add_argument("--bindings", type=Path, default=INSTALLED / "bindings.stop.json")
    parser.add_argument("--expect-grant", required=True)
    args = parser.parse_args()
    verify_inputs(args)
    sys.path.insert(0, str(INSTALLED))
    from bindings import load_bindings, prepare_run
    from lifecycle import cancellation
    cfg = load_bindings(args.bindings)
    os.umask(0o077)
    with cancellation() as cancel, prepare_run(cfg) as env:
        return observe_branch(args, cfg, env, cancel)


if __name__ == "__main__":
    sys.exit(main())
