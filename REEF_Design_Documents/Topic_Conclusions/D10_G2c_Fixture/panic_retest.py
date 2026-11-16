"""Coordinate a single registered KVM guest panic and an external scoped stop on Reef."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
import traceback
import uuid


HERE = Path(__file__).resolve().parent
for filename, expected in (
    ("coordinator.py", "e50bab1f6504c65ceae09b4707b81e77fb53a44e8fa5efc97f9fd0a743b7b727"),
    ("healthy_ssh_probes.py", "71d51550d0df459906d2a440cee4692a48b4295e69e590bf878f0aa11bf969a8"),
):
    if hashlib.sha256((HERE / filename).read_bytes()).hexdigest() != expected:
        raise ValueError("Reviewed support source differs: " + filename)
sys.path.insert(0, str(HERE))
import coordinator as c
from healthy_ssh_probes import Health
from panic_operator import request_external_stop


PRIOR = "49744a72-43e7-4278-9981-2a863b54a43e"
PRIOR_POLICY = "9cac676d35c12e9b2f582ee7e8615bb4be41c2a39f6ccfe2390d5985553dbae7"
PRIOR_UNIT = "72434d674d4bc440056d1c99a0dc3492d48ba65322e0fab8738dfeee0acf601d"
PRIOR_RECORDS = {"claim": "1b06daa7568438d41fc8769b5533de2425e584d17e6f1afa6713c488c61a5078",
                 "target": "49a90b4ee8bb8a31fb665c9148f8732f91bbb532152bda9d42df61478e3eb2e0"}
PANIC_LINE = re.compile(r"Kernel panic - not syncing: Attempted to kill init! exitcode=0x00000200(?:\s|$)")


class PanicHealth(Health):
    @Health.phase.setter
    def phase(self, value):
        if value not in ("fault_pending", "panic_observed"):
            Health.phase.fset(self, value)
            return
        with self.changed:
            self._phase = value
            self.transitions.append({"phase": value, **c.stamp()})
            self.pulse.set()
            self.changed.notify_all()

    def _grade(self, kind):
        grade = super()._grade(kind)
        for phase in ("fault_pending", "panic_observed"):
            grade["phase_counts_success"][phase] = sum(r["ok"] and r["phase"] == phase
                                                       for r in self.rows[kind])
        if not grade["phase_counts_success"]["panic_observed"] and grade["verdict"] == "pass":
            grade["verdict"] = "insufficient"
        return grade

    def confirm_during_panic(self):
        self._wait("panic_observed", 1, True)


def record_hashes(tag):
    return {key: c.sha(data) for key, data in c.records(tag).items()}


def preflight(driver):
    c.OLD = PRIOR
    c.EXPECTED = {**c.EXPECTED, c.AUTH: PRIOR_POLICY, c.UNIT: PRIOR_UNIT}
    result = c.preflight(driver)
    result["prior_records"] = record_hashes(PRIOR)
    c.require(result["prior_records"] == PRIOR_RECORDS, "Consumed healthy grant changed")
    for name in ("driver.py", "coordinator.py", "healthy_ssh_probes.py", "panic_operator.py", Path(__file__).name):
        path = HERE / name
        result["paths_sha256"][str(path)] = c.sha(c.data_at(path))
    return result


def launch(driver, grant, stdout, stderr):
    # A dedicated stdin pipe carries exactly one grant-, process- and nonce-bound permission.
    # The intermediate Python process drops privileges and execs the assigned restricted driver.
    setup = ("import os,sys;"
             "open(sys.argv[1]+'/cgroup.procs','w').write('0');"
             "os.initgroups('reef-g2b',983);os.setgid(983);os.setuid(999);os.umask(0o077);"
             "os.execv('/usr/bin/python3',['/usr/bin/python3','-I','-B',*sys.argv[2:]])")
    return subprocess.Popen([c.PY, "-I", "-B", "-c", setup, str(c.OBSERVER), str(driver),
                             "--branch", "panic", "--bindings", str(c.BINDINGS), "--g2b", str(c.BASE),
                             "--expect-grant", grant], stdin=subprocess.PIPE, stdout=stdout, stderr=stderr,
                            env=c.ENV, cwd="/", start_new_session=True)


def wait_event(log, proc, health, grant, row, *, index, name, timeout):
    deadline = time.monotonic() + timeout
    while True:
        health.check()
        events = c.messages(log)
        if events:
            first = events[0]
            c.require(first.get("run_created") is True and first.get("branch") == "panic" and
                      first.get("grant_uuid") == grant and re.fullmatch(r"g2b-[a-z0-9_]{8}", first["run"]),
                      "Unexpected run announcement")
            row["run"] = first["run"]
            if len(events) > index:
                event = events[index]
                c.require(event.get(name) is True and all(event.get(key) == first[key]
                          for key in ("grant_uuid", "run", "branch")), "Unexpected event at " + name)
                row[name] = event
                return event
        c.require(proc.poll() is None and time.monotonic() < deadline, "Missing " + name)
        time.sleep(.005)


def confirm_ready(ready, observation):
    target = observation["target"]["process"]
    c.require((ready["pid"], ready["start_ticks"]) == (target["pid"], target["start_ticks"]) and
              ready["kvm"].get("enabled") is True and ready["kvm"].get("present") is True and
              ready["status"].get("running") is True and ready["status"].get("status") == "running" and
              ready["kernel"] == "7.0.0-30-generic" and
              str(uuid.UUID(ready["guest_boot_id"])) == ready["guest_boot_id"] and
              uuid.UUID(ready["guest_boot_id"]) not in (uuid.UUID(int=0), uuid.UUID(c.BOOT)) and
              re.fullmatch(r"[0-9a-f]{32}", ready["nonce"]), "Healthy guest witness differs")
    fds = ready["kvm_fds"]
    device = Path("/dev/kvm").stat()
    c.require(stat.S_ISCHR(device.st_mode) and isinstance(fds, list) and fds and
              all(type(fd) is int and fd >= 0 for fd in fds), "Missing bound KVM device descriptors")
    checks = []
    for fd in fds:
        path = Path("/proc", str(target["pid"]), "fd", str(fd))
        actual = path.stat()
        c.require(stat.S_ISCHR(actual.st_mode) and actual.st_rdev == device.st_rdev and
                  os.path.samefile(path, "/dev/kvm"), "Live registered process KVM descriptor differs")
        checks.append({"fd": fd, "link": os.readlink(path), "device": [os.major(actual.st_rdev),
                       os.minor(actual.st_rdev)], "inode": actual.st_ino})
    observation["kvm_fd_checks"] = checks


def validate_panic(ready, panic, issued, observed):
    c.require(all(panic[key] == ready[key] for key in ("run", "branch", "grant_uuid", "pid",
              "start_ticks", "guest_boot_id", "nonce")) and PANIC_LINE.search(panic["guest_serial"]) and
              issued <= panic["fault_injected_ns"] <= panic["panic_observed_ns"] <= observed and
              panic["panic_observed_ns"] - panic["fault_injected_ns"] <= 8_000_000_000,
              "Guest, nonce, panic marker or event order differs")


def exercise(directory, log, grant, proc, health, row, operator_port, token):
    ready = wait_event(log, proc, health, grant, row, index=1, name="ready_for_fault", timeout=78)
    with ExitStack() as handles:
        poll, before = c.identify(handles, grant, row["run"], proc)
        confirm_ready(ready, before)
        row["target"] = before
        c.save(directory / "target-observed.json", before)
        health.phase = "healthy_child"
        health.pre_stop()
        rejected = c.status_or_invalid("STOP other-child")
        row["wrong_target"] = rejected
        c.require(rejected["returncode"] == 0 and json.loads(rejected["stdout"]) ==
                  {"ok": False, "status": "invalid-request"} and not poll.poll(0),
                  "Wrong-target request failed its negative control")
        health.check()
        # Target records must still be identical at permission issuance.
        c.require(record_hashes(grant) == before["records_sha256"] and not poll.poll(0),
                  "Registered target changed before fault permission")
        msg = {key: ready[key] for key in ("grant_uuid", "run", "pid", "start_ticks", "nonce", "guest_boot_id")}
        msg["action"] = "inject"
        health.phase = "fault_pending"
        row["fault_permission"] = {"message": msg, "issued": c.stamp()}
        c.save(directory / "fault-permission.json", row["fault_permission"])
        health.check()
        proc.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode("ascii"))
        proc.stdin.flush()
        proc.stdin.close()
        panic = wait_event(log, proc, health, grant, row, index=2, name="ready_for_stop", timeout=12)
        received = c.stamp()
        validate_panic(ready, panic, row["fault_permission"]["issued"]["monotonic_ns"], received["monotonic_ns"])
        row["panic_received"] = received
        c.save(directory / "panic-observed.json", {"event": panic, "received": received})
        c.require(not poll.poll(0), "Original registered pidfd exited before the confirmed guest panic")
        health.phase = "panic_observed"
        health.confirm_during_panic()
        second_poll, after = c.identify(handles, grant, row["run"], proc)
        c.require(after["target"] == before["target"] and after["records_sha256"] == before["records_sha256"]
                  and not poll.poll(0) and not second_poll.poll(0), "Registered process changed after panic")
        after["pre_fault_ready"] = ready
        after["kvm_fd_checks"] = before["kvm_fd_checks"]
        row["target_after_panic"] = after
        c.save(directory / "target-after-panic.json", after)
        row["windows_stop"] = request_external_stop(operator_port, token, grant, row["run"], after, panic)
        c.save(directory / "windows-stop.json", row["windows_stop"])
        c.require(not poll.poll(0) and record_hashes(grant) == before["records_sha256"],
                  "Target changed while obtaining the external operator command")
        c.stop_measured(directory, health, poll, row)


def finish_driver(directory, log, grant, proc, health, row):
    if not proc.stdin.closed:
        proc.stdin.close()
    try:
        if row.get("stop", {}).get("pidfd_readable"):
            proc.wait(timeout=30)
    finally:
        try:
            if proc.poll() is None:
                row["cancelled_driver_at"] = c.stamp()
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=33)
                except subprocess.TimeoutExpired:
                    with ExitStack() as handles:
                        c.identify(handles, grant, row["run"], proc)
                        row["emergency_broker_stop"] = c.command([str(c.CLIENT)], operator=True)
                    proc.wait(timeout=15)
        finally:
            row["driver_returncode"] = proc.poll()
            if row.get("stop", {}).get("pidfd_readable"):
                health.trailing()
            row["final_records_sha256"] = record_hashes(grant)
            claim = json.loads(c.records(grant)["claim"])
            c.require(claim["driver_pid"] == proc.pid and claim["grant_uuid"] == grant and
                      claim["boot_id"] == c.BOOT, "Unrelated native evidence")
            digest, native = c.collect_native(directory, claim["run"], claim)
            row["native_archive_sha256"] = digest
            row["driver_messages"] = c.messages(log)
            last = row["driver_messages"][-1]
            c.require(last["archive_sha256"] == digest and last["run"] == claim["run"] and
                      last["branch"] == "panic" and last["grant_uuid"] == grant and
                      last["native_pass"] == native["native_pass"], "Native receipt mismatch")
            row["native_pass"] = native["native_pass"]
            row["native_verdicts"] = native["verdicts"]


def run_child(directory, driver, grant, health, row, operator_port, token):
    reply = c.status_or_invalid("STATUS")
    row["unclaimed_status"] = reply
    c.require(reply["returncode"] == 0 and json.loads(reply["stdout"]) ==
              {"ok": True, "status": "unclaimed"}, "Fresh grant is not unclaimed")
    row["prelaunch"] = c.idle()
    log = directory / "driver.stdout"
    with log.open("xb") as out, (directory / "driver.stderr").open("xb") as err:
        health.check()
        health.phase = "driver_active"
        row["launch_requested"] = c.stamp()
        proc = launch(driver, grant, out, err)
        row["driver_pid"] = proc.pid
        try:
            exercise(directory, log, grant, proc, health, row, operator_port, token)
        finally:
            try:
                finish_driver(directory, log, grant, proc, health, row)
            except Exception as error:
                row["driver_closeout_error"] = repr(error)
    c.require(row.get("driver_returncode") == 0 and row.get("native_pass") and
              "cancelled_driver_at" not in row and "driver_closeout_error" not in row,
              "Native branch or closeout failed")


def coordinate(args):
    c.require(args.output_dir.parent == c.STORE and
              re.fullmatch(r"g2c-panic-[0-9a-f-]{36}", args.output_dir.name), "Unexpected session path")
    grant = args.grant
    c.require(str(uuid.UUID(grant)) == grant and uuid.UUID(grant).version == 4 and grant != PRIOR,
              "Expected a fresh UUID4 grant")
    directory = args.output_dir / "panic"
    driver = HERE / "panic_driver.py"
    c.check_path(c.STORE, True)
    c.same_host()
    os.umask(0o077)
    args.output_dir.mkdir(mode=0o700)
    directory.mkdir(mode=0o700)
    row = {"branch": "panic", "grant_uuid": grant, "start": c.stamp()}
    result = {"ok": False, "output_dir": str(args.output_dir), "branches": {"panic": row}}
    health = rotation = None
    try:
        result["preflight"] = preflight(driver)
        health = PanicHealth(directory, args.remote_port, args.token)
        health.start()
        health.baseline()
        row["baseline_completed"] = c.stamp()
        rotation = c.rotate(PRIOR, grant, PRIOR_RECORDS, PRIOR_POLICY, PRIOR_UNIT, directory)
        row["grant_installed"] = {key: rotation[key] for key in ("policy_sha256", "unit_sha256")}
        c.save(args.output_dir / "coordinator.json", result)
        run_child(directory, driver, grant, health, row, args.operator_port, args.token)
    except Exception as error:
        result.update(error=repr(error), traceback=traceback.format_exc(limit=10))
    finally:
        if health:
            try:
                health.close()
                row["protected_verdicts"] = health.verdicts
                row["protected_pass"] = health.passed
            except Exception as error:
                row["health_close_error"] = repr(error)
        if rotation:
            row["grant_closeout"] = c.close_unused(directory, grant, PRIOR, rotation, PRIOR_RECORDS)
        try:
            row["outer_identity_after"] = c.same_host()
            row["groups_after"] = {p.name: c.group(p) for p in (c.LEAF, c.OBSERVER)}
            row["empty_groups_after"] = all(
                group["id"] == {"workload": [29, 5256], "observer": [29, 5205]}[name] and not group["members"]
                and group["tasks"] == group["populated"] == 0 for name, group in row["groups_after"].items())
            c.require(record_hashes(PRIOR) == PRIOR_RECORDS, "Prior healthy records changed")
            if row.get("native_pass"):
                c.require(record_hashes(grant) == row["final_records_sha256"] and
                          c.sha(c.data_at(c.AUTH)) == rotation["policy_sha256"] and
                          c.sha(c.data_at(c.UNIT)) == rotation["unit_sha256"], "New consumed authority changed")
                row["effective_gate_after"] = c.service(grant)
        except Exception as error:
            row["closeout_error"] = repr(error)
        result["ok"] = bool("error" not in result and row.get("native_pass") and row.get("protected_pass")
                            and row.get("empty_groups_after") and row.get("grant_closeout", {}).get("status")
                            == "Consumed grant retained" and not any(k.endswith("_error") for k in row))
        row["finish"] = c.stamp()
        c.save(directory / "observations.json", row)
        c.save(args.output_dir / "coordinator.json", result)
    print(json.dumps({k: result[k] for k in ("ok", "output_dir", "error") if k in result}), flush=True)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--grant", required=True)
    parser.add_argument("--remote-port", type=int, required=True)
    parser.add_argument("--operator-port", type=int, required=True)
    parser.add_argument("--token", required=True)
    sys.exit(coordinate(parser.parse_args()))
