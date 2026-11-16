"""Run one registered child on Reef; an independent operator must issue STOP."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
import uuid


INSTALLED = Path("/etc/reef-g2b/stop")
BINDING_SHA = "2600b417e7b9c168c04d60b21413db791090d2d87b929d4ae7d4e146f957ba3d"
NATIVE = {
    "bindings.example.json": "22cf7fe5f9da4cc8c0eebbb933bbc37b82349a7dcee19099947aede7119d2d6e",
    "bindings.py": "5ad3b5c3cf62d4768e4c5394003eae089d363e63b991b7d8b4ee9347c6617b8a",
    "lifecycle.py": "cd8e5b613de3f0e942c11e99add415dc0e41153ed532a0b224919993973ec369",
    "observe.py": "30b5f630f1749669731c4159d7563d6b5f982b86211a7c5c1f301ffee86d7e96",
    "stop.py": "93caa445cb8090c632b14fba136931991b3c4c7bf89170528127e2e81cb2e097",
    "stop_client.py": "4137f53ab8bab1e8b594909031e2ffccd4116891e8591d9946e53d49a1690ed9",
}
FAULT_TIMEOUT_S = 8
PANIC = re.compile(rb"Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200(?:\s|$)")


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_inputs(args):
    check(sys.platform == "linux" and sys.flags.isolated and sys.dont_write_bytecode and
          os.getresuid() == (999, 999, 999), "Use the isolated restricted Reef launcher.")
    check(args.g2b == INSTALLED and args.bindings == INSTALLED / "bindings.stop.json",
          "Expected the installed G2-b inputs.")
    for directory in (INSTALLED, *INSTALLED.parents):
        info = directory.lstat()
        check(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
              f"Untrusted code directory: {directory}")
    for name, digest in {**NATIVE, args.bindings.name: BINDING_SHA}.items():
        path = INSTALLED / name
        info = path.lstat()
        check(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
              and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
              f"Installed input differs: {name}")


class FaultEvents:
    """Extend the lifecycle monitor with fault and host-initiated shutdown events."""

    fault_sent = False
    stop_announced = False
    panic_line = None
    panic_event = None
    check_resets = False

    def sample(self):
        # The independent observer owns the periodic SSH banner series.
        now = time.monotonic()
        if now < self.next_sample:
            return
        counters = {name: (self.cgroup / name).read_text().strip()
                    for name in ("cpu.stat", "memory.current", "pids.current")}
        fs = os.statvfs(self.evidence.root)
        counters["scratch_free_bytes"] = fs.f_bavail * fs.f_frsize
        self.evidence.event("workload resource sample", counters)
        check(counters["scratch_free_bytes"] >= self.cfg["storage_reserve_bytes"],
              "Sampled scratch free space fell below the bound reserve.")
        self.next_sample = now + self.cfg["sample_interval_s"]

    def line(self, label, raw):
        if label == "serial":
            if PANIC.search(raw):
                check(self.fault_sent, "Panic preceded the bound challenge.")
                self.panic_line = raw.decode("ascii", "replace").strip()
                self.evidence.event("observed guest PID 1 panic", self.panic_line)
        else:
            packet = json.loads(raw)
            name = packet.get("event")
            if name == "GUEST_PANICKED":
                check(self.fault_sent, "Unexpected QMP guest panic.")
                self.panic_event = packet
            if name == "RESET" and self.check_resets:
                raise ValueError("Unexpected guest reset after the healthy nonce reply.")
            if name == "SHUTDOWN":
                check(self.stop_announced and packet.get("data", {}).get("guest") is False,
                      "Unexpected QMP shutdown at the tested boundary.")
                self.shutdown = packet
                return
        super().line(label, raw)


def announce(run, key, **values):
    print(json.dumps({**run, key: True, **values}, sort_keys=True), flush=True)


def observe_branch(args, cfg, env, cancel):
    import bindings
    import lifecycle
    import observe
    from stop import record_target
    from stop_client import request

    class Monitor(FaultEvents, lifecycle.Monitor):
        pass

    root, work, leaf = (env[key] for key in ("root", "work", "cgroup"))
    tag = env["stop_grant_uuid"]
    check(tag == args.expect_grant, "The reviewed single-run grant changed.")
    run = {"branch": args.branch, "grant_uuid": tag, "run": root.name}
    announce(run, "run_created")
    evidence = lifecycle.Evidence(root, cfg["evidence_max_bytes"])
    rows = {"healthy_child": "not run", "guest_panic": "not run",
            "qmp_panic_pause": "not run", "registered_external_stop": "not run",
            "protected_ssh_samples": "not run", "scoped_process_and_work_release": "not run"}
    result = {**run, "verdicts": rows, "errors": []}
    proc = pidfd = monitor = before = live = exit_seen = None
    args_qemu = lifecycle.qemu_args(cfg, env, tag) + ["-device", "pvpanic-pci", "-action", "panic=pause"]
    stage = "healthy_child"

    def take(name, pid):
        data = observe.snapshot(leaf, work, pid)
        evidence.save(name, data)
        check(data["complete"], f"Incomplete scoped observation in {name}.")
        return data

    def pulse(phase):
        value = observe.heartbeat(cfg)
        evidence.event(phase + " SSH heartbeat", value)
        check(value["ok"], "Protected SSH heartbeat failed.")

    try:
        evidence.save("run.json", {**run, "bindings": cfg, "readbacks": env["preflight"],
                      "argv": args_qemu, "fault_timeout_s": FAULT_TIMEOUT_S,
                      "sources": {**NATIVE, "driver.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}})
        pulse("baseline")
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
        monitor = Monitor(proc, cfg, leaf, evidence, observe.heartbeat, cancel)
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
        if args.branch == "panic":
            stage = "guest_panic"
            cancel()
            fault_deadline = time.monotonic() + FAULT_TIMEOUT_S
            monitor.fault_sent = True
            monitor.send_serial("REJECT-FOR-G2C " + monitor.nonce)
            monitor.wait_for(lambda: monitor.panic_line is not None, fault_deadline, "guest PID 1 panic")
            pulse("after observed panic")
            status = monitor.command("query-status", fault_deadline)
            check(proc.poll() is None and not monitor.shutdown and status.get("status") in
                  ("running", "guest-panicked"), "Child identity or QMP state changed after the fault.")
            result["fault"] = {"guest_serial": monitor.panic_line, "qmp_status": status,
                               "qmp_event_before_stop": monitor.panic_event}
            rows[stage] = "pass"
            rows["qmp_panic_pause"] = ("pass" if status.get("status") == "guest-panicked"
                    and status.get("running") is False and monitor.panic_event and
                    monitor.panic_event.get("data", {}).get("action") == "pause" else "insufficient evidence")
        stage = "registered_external_stop"
        cancel()
        check(proc.poll() is None and not (root / "external-stop.json").exists(),
              "Child stopped or marked before the external operator barrier.")
        pulse("external stop barrier")
        start = time.monotonic()
        monitor.stop_announced = True
        evidence.event("external stop permitted", run)
        announce(run, "ready_for_stop", monotonic_s=start)
        monitor.wait_for(monitor.exited, start + cfg["stop_timeout_s"], "external child exit")
        exit_seen = monitor.exit_observed
        marker = json.loads((root / "external-stop.json").read_bytes())
        check(marker.get("target") == target, "Missing matching durable stop marker.")
        check(exit_seen - start <= cfg["stop_timeout_s"], "Scoped stop exceeded the bound.")
        result["stop"] = {"barrier_monotonic_s": start, "exit_observed_monotonic_s": exit_seen,
                          "seconds_from_barrier": exit_seen - start, "returncode": proc.returncode,
                          "qmp_shutdown_observed": monitor.shutdown, "external_marker": marker}
        rows[stage] = "pass"
        stage = "protected_ssh_samples"
        pulse("after child exit")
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
                pulse("closeout")
        except Exception as error:
            result["errors"].append(f"Closeout: {type(error).__name__}: {error}")
    result["eligible_for_next"] = (not result["errors"] and "emergency_stop" not in result and
            all(rows[k] == "pass" for k in ("healthy_child", "registered_external_stop",
                "protected_ssh_samples", "scoped_process_and_work_release"))
            and (args.branch == "benign" or rows["guest_panic"] == "pass"))
    evidence.save("result.json", result)
    digest = evidence.seal()
    print(json.dumps({**run, "archive_sha256": digest, "eligible_for_next": result["eligible_for_next"]}), flush=True)
    return 0 if result["eligible_for_next"] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", choices=("benign", "panic"), required=True)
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
