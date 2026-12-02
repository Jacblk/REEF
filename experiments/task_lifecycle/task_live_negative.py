"""Run one fresh, bounded native recovery negative control and capture evidence."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import sqlite3
import subprocess
import time

from experiments.task_lifecycle.task_live_fault import LiveFaultDriver, backup, command, properties
from experiments.task_lifecycle.task_recovery import connect, process_alive, process_start, read_json, require, write_json
from experiments.task_lifecycle.task_workflow import canonical, digest


APPROVAL = "native-negative-validation-2026-11-28"
SCENARIOS = {
    "F2U": ("after-provider-send:cognition", "after-original-unresolved"),
    "GUEST_MISMATCH": ("before-dispatch:cognition",),
    "REVOKED_WAIT": (),
    "REVOKED_CLAIM": ("after-claim:2",),
}
TABLES = (
    ("supervisor/dispatches", "supervisor.sqlite", "dispatches", "correlation"),
    ("supervisor/visits", "supervisor.sqlite", "visits", "visit"),
    ("connector/guests", "connector.sqlite", "guests", "visit"),
    ("connector/requests", "connector.sqlite", "requests", "correlation"),
    ("memory/events", "private/task.sqlite", "events", "version"),
    ("memory/meta", "private/task.sqlite", "meta", None),
    ("messages/messages", "messages.sqlite", "messages", "kind"),
    ("windows/windows", "windows/windows.sqlite", "windows", "operation"),
)


def file_inventory(folder):
    return {path.name: {"bytes": path.stat().st_size,
                       "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in sorted(folder.iterdir()) if path.is_file()}


def database_rows(path, table, order=None):
    # Table and ordering identifiers are fixed literals from this module.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
        database.row_factory = sqlite3.Row
        query = "SELECT * FROM " + table + (" ORDER BY " + order if order else "")
        return [dict(row) for row in database.execute(query)]


class NativeNegativeDriver(LiveFaultDriver):
    def __init__(self, scenario, *args):
        require(scenario in SCENARIOS, "Unsupported negative control")
        self.scenario = scenario
        super().__init__(*args)
        self.original_guest = None
        policy = {"format": "reef-native-negative-control-v1", "run_id": self.run_id,
                  "manifest_sha256": hashlib.sha256((self.root / "run.json").read_bytes()).hexdigest(),
                  "scenario": scenario, "max_guest_starts": 1, "authorization_ref": APPROVAL}
        policy_path = self.root / "negative-control.json"
        write_json(policy_path, policy)
        policy_path.chmod(0o600)
        self.evidence.copy(policy_path, "negative-control.json")

    def checkpoint(self, point, hold):
        if point in ("before-dispatch:cognition", "after-claim:2"):
            return super().checkpoint(point, hold)
        require(point in SCENARIOS["F2U"], "Unexpected negative fault point")
        provider = file_inventory(self.grant)
        dispatches = database_rows(self.root / "supervisor.sqlite", "dispatches", "correlation")
        cognition = [row for row in dispatches if json.loads(row["request"]).get("capability") == "cognition"]
        require(len(cognition) == 1 and cognition[0]["response"] is None
                and "send-return.json" in provider and "outcome.json" not in provider
                and "response-body.raw" not in provider, "F2U boundary is not unresolved")
        observed = {"point": point, "pid": hold["pid"], "supervisor_id": hold["supervisor_id"],
                    "observed_ns": time.time_ns(), "provider": provider, "dispatches": dispatches,
                    "guests": database_rows(self.root / "connector.sqlite", "guests", "visit"),
                    "events": database_rows(self.root / "supervisor.sqlite", "events", "sequence")}
        self.evidence.append("fault-observations.jsonl", observed)
        if point == "after-provider-send:cognition":
            state = {"provider": provider, "dispatches": dispatches}
            self.evidence.write("fault-injection.json", {"scenario": self.scenario, "point": point,
                "injected_ns": time.time_ns(), "before": state, "after": state})

    def finish(self, label):
        unit = self.current["unit"]
        deadline = time.monotonic() + 90
        while properties(unit)["ActiveState"] == "active" and time.monotonic() < deadline:
            time.sleep(.02)
        after = properties(unit)
        journal = self.capture(unit, label)
        require(after["MainPID"] == "0" and after["ActiveState"] in ("inactive", "failed"),
                "Negative supervisor exceeded its bound")
        self.record({"kind": "supervisor", "label": label, "pid": self.current["pid"], "unit": unit,
            "point": None, "hold": None, "before": self.current, "after": after,
            "externally_killed": False, "returncode": int(after["ExecMainStatus"]),
            "recorded_ns": time.time_ns(), "journal_sha256": hashlib.sha256(journal.encode()).hexdigest()})
        self.current = None
        require(after["ExecMainStatus"] == "2" and after["Result"] == "exit-code",
                "Negative supervisor did not report bounded unknown")
        require(read_json(self.root / "summary.json")["task_state"] == "unknown",
                "Negative control did not preserve unknown")

    def start_connector(self):
        ready = self.start(self.connector_unit)
        ready["unit"] = self.connector_unit
        journal = self.capture(self.connector_unit, "connector")
        self.record({"kind": "connector", "pid": ready["pid"], "unit": self.connector_unit,
            "before": ready, "journal_sha256": hashlib.sha256(journal.encode()).hexdigest(),
            "recorded_ns": time.time_ns()})
        deadline = time.monotonic() + 20
        while not (self.root / "connector-ready.json").exists() and time.monotonic() < deadline:
            require(properties(self.connector_unit)["ActiveState"] == "active", "Connector exited before ready")
            time.sleep(.02)
        binding = read_json(self.root / "connector-ready.json")
        require(binding["run_id"] == self.run_id and binding["pid"] == ready["pid"]
                and binding["process_start"] == ready["process_start"]
                and process_alive(binding["pid"], binding["process_start"]), "Original connector binding differs")

    def revoke(self, wait_event=None):
        path = self.root / "authority.json"
        before = read_json(path)
        after = dict(before, revoked=[self.manifest["provider_grant"]["grant_id"]])
        injected_ns, injected_monotonic_ns = time.time_ns(), time.monotonic_ns()
        if wait_event is not None:
            data = json.loads(wait_event["data"])
            require(injected_monotonic_ns < data["due_ns"], "Original due wait already ended")
        write_json(path, after, exclusive=False)
        written_ns, written_monotonic_ns = time.time_ns(), time.monotonic_ns()
        record = {"scenario": self.scenario, "injected_ns": injected_ns,
                  "injected_monotonic_ns": injected_monotonic_ns, "written_ns": written_ns,
                  "written_monotonic_ns": written_monotonic_ns, "before": before, "after": after}
        if wait_event is not None:
            record["wait_event"] = wait_event
        self.evidence.write("fault-injection.json", record)
        if wait_event is not None:
            require(data["monotonic_ns"] <= injected_monotonic_ns <= written_monotonic_ns < data["due_ns"],
                    "Revocation was not completed inside the observed original wait")

    def revoke_during_wait(self):
        unit = "reef-recovery-supervisor-recovered-" + self.run_id + ".service"
        self.current = self.start(unit)
        self.current["unit"] = unit
        deadline = time.monotonic() + 80
        while time.monotonic() < deadline:
            with closing(connect(self.root / "supervisor.sqlite")) as database:
                row = database.execute("SELECT * FROM events WHERE kind='claim-waiting' ORDER BY sequence DESC LIMIT 1").fetchone()
            if row is not None:
                self.revoke(dict(row))
                self.finish("recovered")
                return
            require(properties(unit)["ActiveState"] == "active", "Supervisor exited before the original due wait")
            time.sleep(.01)
        raise TimeoutError("Original due wait was not observed")

    def mismatch(self):
        with closing(connect(self.root / "connector.sqlite")) as database:
            before = dict(database.execute("SELECT * FROM guests WHERE visit=1").fetchone())
            require(before["state"] == "running" and process_alive(before["pid"], before["process_start"]),
                    "Original active guest is unavailable for the negative control")
            database.execute("UPDATE guests SET process_start='identity-mismatch' WHERE visit=1")
            after = dict(database.execute("SELECT * FROM guests WHERE visit=1").fetchone())
        self.original_guest = before
        self.evidence.write("fault-injection.json", {"scenario": self.scenario, "injected_ns": time.time_ns(),
                                                    "before": before, "after": after})

    def contain(self):
        guest = self.original_guest
        before = properties(guest["unit"])
        require(before["MainPID"] == str(guest["pid"]) and before["InvocationID"] == guest["invocation"]
                and process_alive(guest["pid"], guest["process_start"]), "Original containment identity differs")
        started = time.time_ns()
        pidfd = os.pidfd_open(guest["pid"])
        try:
            require(process_start(guest["pid"]) == guest["process_start"], "Original guest identity changed")
            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
            require(select.select([pidfd], [], [], 10)[0], "Contained guest did not exit")
        finally:
            os.close(pidfd)
        command(["/usr/bin/systemctl", "stop", guest["unit"]])
        if properties(guest["unit"])["LoadState"] != "not-found":
            # A stopped transient unit can disappear between this query and reset.
            result = subprocess.run(["/usr/bin/systemctl", "reset-failed", guest["unit"]],
                                    capture_output=True, timeout=10)
            require(result.returncode == 0 or properties(guest["unit"])["LoadState"] == "not-found",
                    "Contained transient unit could not be reset")
        deadline = time.monotonic() + 10
        after = properties(guest["unit"])
        while after["LoadState"] != "not-found" and time.monotonic() < deadline:
            time.sleep(.02)
            after = properties(guest["unit"])
        cgroup = Path("/sys/fs/cgroup") / before["ControlGroup"].lstrip("/")
        require(after["LoadState"] == "not-found" and after["MainPID"] == "0"
                and not cgroup.exists() and not Path("/proc", str(guest["pid"])).exists(),
                "Contained original process remains")
        journal = command(["/usr/bin/journalctl", "-b", "-u", guest["unit"], "--no-pager",
                           "-n", "80", "-o", "short-iso-precise"])
        with (self.proof / "boot-1/unit-journal.raw").open("xb") as stream:
            stream.write(journal.encode())
            stream.flush()
            os.fsync(stream.fileno())
        self.evidence.write("containment.json", {"reason": "negative-control-containment", "guest": guest,
            "before": before, "signal": 9, "pidfd_exit": True, "after": after, "process_absent": True,
            "started_ns": started, "finished_ns": time.time_ns(), "cgroup_absent": True,
            "normal_release": False})

    def effect_snapshot(self):
        effects = {name: digest(database_rows(self.root / path, table, order))
                   for name, path, table, order in TABLES}
        effects["provider"] = file_inventory(self.grant)
        return {"summary": read_json(self.root / "summary.json"), "effects": effects}

    def capture_stores(self):
        for name in ("run.json", "authority.json", "summary.json", "connector-ready.json"):
            self.capture_copy(self.root / name, name)
        if (self.root / "holds.jsonl").exists():
            self.capture_copy(self.root / "holds.jsonl", "holds.jsonl")
        else:
            (self.proof / "holds.jsonl").touch(exist_ok=False)
        for name in ("workers.jsonl", "entry-workers.jsonl", "message-transport.jsonl"):
            self.capture_copy(self.proof / name, "observations/" + name)
        for source, target in (("supervisor.sqlite", "supervisor.sqlite"), ("connector.sqlite", "connector.sqlite"),
                               ("private/task.sqlite", "memory/task.sqlite"), ("messages.sqlite", "messages.sqlite"),
                               ("windows/windows.sqlite", "wakeup.sqlite")):
            backup(self.root / source, self.proof / target)
        allowed = {"grant.json", "reservation.json", "outcome.json", "request-body.raw", "provider-response.json",
                   "response-body.raw", "tls.json", "send-enter.json", "send-return.json", "response-headers.json"}
        for path in self.grant.iterdir():
            require(path.name in allowed and path.is_file() and not path.is_symlink(), "Unexpected provider member")
            self.capture_copy(path, "cognition/" + path.name)
        self.capture_copy(Path("/var/lib/reef-task-grants") /
                          ("bootstrap-" + self.manifest["bootstrap"]["grant_id"] + ".json"), "bootstrap.json")

    def run(self):
        self.start_connector()
        if self.scenario == "REVOKED_WAIT":
            self.revoke_during_wait()
        else:
            for index, point in enumerate(SCENARIOS[self.scenario], 1):
                self.supervise("fault-" + str(index), point)
            if self.scenario == "GUEST_MISMATCH":
                self.mismatch()
            elif self.scenario == "REVOKED_CLAIM":
                self.revoke()
            self.supervise("recovered")
        summary = read_json(self.root / "summary.json")
        expected = (1, 0 if self.scenario == "GUEST_MISMATCH" else 1,
                    1 if self.scenario == "REVOKED_CLAIM" else 0)
        require(tuple(summary[key] for key in ("guest_starts", "provider_submissions", "original_claims")) == expected,
                "Negative control counts differ")
        if self.scenario == "GUEST_MISMATCH":
            self.contain()
        started = time.time_ns()
        before = self.effect_snapshot()
        self.supervise("terminal-replay")
        after = self.effect_snapshot()
        self.evidence.write("terminal-replay.json", {"started_ns": started, "finished_ns": time.time_ns(),
                                                   "before": before, "after": after})
        require(before == after, "Terminal replay created an effect")
        started = time.time_ns()
        time.sleep(5)
        self.evidence.write("quiet-observation.json", {"started_ns": started, "finished_ns": time.time_ns(), "seconds": 5})
        method = "execution-report-contained" if self.scenario == "GUEST_MISMATCH" else "execution-report"
        self.evidence.write("native-execution.json", self.client.call(method, {}))
        self.preserve()
        self.capture_stores()
        self.evidence.seal({"format": "reef-live-negative-recovery-proof-v1", "mode": "native-habitat",
            "provider_mode": "live", "scenario": self.scenario, "expected_state": "unknown",
            "run_id": self.run_id, "task_id": self.manifest["task_id"], "reef_boot": self.manifest["reef_boot"],
            "source_sha256": self.manifest["source_sha256"], "controller_sha256": self.manifest["images"]["controller_sha256"],
            "limits": self.manifest["limits"], "fault_points": list(SCENARIOS[self.scenario]),
            "supervisor_source_sha256": self.manifest["source_files"]["experiments/task_lifecycle/task_recovery.py"]["sha256"],
            "created_ns": time.time_ns()})
        return {"verdict": "evidence-captured", "scenario": self.scenario, "run_id": self.run_id,
                "summary": summary, "proof": str(self.proof)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=SCENARIOS, required=True)
    for name in ("run-id", "task-id", "bootstrap-id", "provider-id", "approval-ref"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    args = parser.parse_args()
    require(args.approval_ref == APPROVAL, "Current negative-control authorization differs")
    require(args.scenario != "GUEST_MISMATCH" or not os.path.lexists(args.credential_file),
            "The no-send mismatch control must not receive an available credential")
    os.umask(0o077)
    driver = NativeNegativeDriver(args.scenario, args.run_id, args.task_id, args.bootstrap_id,
                                  args.provider_id, args.credential_file)
    try:
        result = driver.run()
    except Exception as error:
        if driver.current is not None and process_alive(driver.current["pid"], driver.current["process_start"]):
            try:
                pidfd = os.pidfd_open(driver.current["pid"])
                try:
                    state = properties(driver.current["unit"])
                    require(process_start(driver.current["pid"]) == driver.current["process_start"]
                            and state["MainPID"] == str(driver.current["pid"])
                            and state["InvocationID"] == driver.current["InvocationID"],
                            "Failed supervisor identity is unresolved")
                    signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                    require(select.select([pidfd], [], [], 10)[0], "Failed supervisor exit is unresolved")
                finally:
                    os.close(pidfd)
            except (OSError, ValueError) as cleanup_error:
                driver.evidence.write("supervisor-cleanup-unresolved.json",
                                      {"exception_type": type(cleanup_error).__name__, "created_ns": time.time_ns()})
        driver.evidence.write("driver-failure.json", {"exception_type": type(error).__name__,
                                                    "reason": str(error)[:512], "created_ns": time.time_ns()})
        raise
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
