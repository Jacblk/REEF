"""Drive one bounded native supervisor-recovery chain and retain raw evidence."""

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
import sys
import time
from uuid import uuid4

from experiments.task_lifecycle.task_evidence import Evidence
from experiments.task_lifecycle.task_live import inspect_native
from experiments.task_lifecycle.task_live_recovery import provision
from experiments.task_lifecycle.task_recovery import ConnectorClient, append_json, connect, process_alive, process_start, read_json, require


APPROVAL = "user-authorized-ssh-model-recovery-2026-11-25"
FAULTS = (
    "before-dispatch:cognition",
    "after-dispatch:cognition",
    "after-outcome:1",
    "after-claim:2",
    "after-dispatch:result",
    "after-outcome:2",
    "after-release-record:2",
    "after-dispatch:ack",
    "after-dispatch:completion",
    "after-summary-record",
)
SHOW = ("LoadState,ActiveState,SubState,MainPID,InvocationID,ControlGroup,Result,ExecMainCode,"
        "ExecMainStatus,User,Group,Transient,NoNewPrivileges,CapabilityBoundingSet")


def command(arguments, timeout=15):
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout,
                            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"})
    require(result.returncode == 0, "Native driver command failed: " + arguments[0] + ": " + result.stderr[-512:])
    return result.stdout


def properties(unit):
    output = command(["/usr/bin/systemctl", "show", "--all", unit, "-p", SHOW])
    return dict(line.split("=", 1) for line in output.splitlines())


def backup(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        with closing(sqlite3.connect(Path(source).as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as target:
            require(tuple(src.iterdump()) == tuple(target.iterdump()), "Captured database differs")
        return
    with closing(sqlite3.connect(Path(source).as_uri() + "?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(destination)) as target:
        src.backup(target)


class LiveFaultDriver:
    def __init__(self, run_id, task_id, bootstrap_id, provider_id, credential_file):
        require(sys.platform.startswith("linux") and os.geteuid() == 0,
                "Native fault injection requires Linux root")
        require(all(type(value) is str and len(value) == 32
                    and all(char in "0123456789abcdef" for char in value)
                    for value in (run_id, task_id, bootstrap_id, provider_id)), "Invalid fresh identities")
        require(len({run_id, task_id, bootstrap_id, provider_id}) == 4, "Run identities must be distinct")
        self.run_id = run_id
        self.source = Path("/opt/reef-recovery-" + run_id)
        self.root = Path("/var/lib/reef-recovery-" + run_id)
        self.proof = Path("/var/lib/reef-recovery-proof-" + run_id)
        self.runtime = Path("/run/reef-task-" + run_id)
        self.credential_file = Path(credential_file)
        self.manifest = provision(run_id, task_id, bootstrap_id, provider_id,
                                  self.root, self.proof, self.runtime)
        self.evidence = Evidence(self.proof, existing=True)
        self.client = ConnectorClient(self.root)
        self.connector_unit = "reef-recovery-connector-" + run_id + ".service"
        self.current = None
        self.sequence = 0
        self.grant = Path("/var/lib/reef-task-grants") / provider_id

    def record(self, value):
        self.sequence += 1
        append_json(self.proof / "harness-processes.jsonl", {"sequence": self.sequence, **value})

    def start(self, unit, hold=None):
        args = ["/usr/bin/systemd-run", "--quiet", "--no-ask-password", "--service-type=exec",
                "--slice=system.slice", "--unit=" + unit, "--property=WorkingDirectory=" + str(self.source),
                "--property=UMask=0077", "--property=StandardInput=null", "--property=StandardOutput=journal",
                "--property=StandardError=journal", "--property=Restart=no", "--property=NoNewPrivileges=yes",
                "--", "/usr/bin/python3", "-B", "-m", "experiments.task_lifecycle.task_recovery"]
        if hold is None:
            args.append("connector" if unit == self.connector_unit else "supervise")
        else:
            args.append("supervise")
        args.extend(["--run-dir", str(self.root)])
        if unit != self.connector_unit:
            args.extend(["--credential-file", str(self.credential_file)])
        if hold is not None:
            args.extend(["--hold-after", hold])
        command(args)
        row = properties(unit)
        require(row["ActiveState"] == "active" and row["MainPID"].isdecimal() and int(row["MainPID"]) > 1
                and row["Transient"] == "yes" and row["NoNewPrivileges"] == "yes",
                "Detached native test service binding differs")
        row["pid"] = int(row["MainPID"])
        row["process_start"] = process_start(row["pid"])
        require(row["process_start"] is not None, "Native service process-start identity is unavailable")
        text = (Path("/proc") / str(row["pid"]) / "status").read_text()
        fields = dict(line.split(":", 1) for line in text.splitlines() if ":" in line)
        credentials = {key: " ".join(fields[key].split()) for key in ("Uid", "Gid", "NoNewPrivs")}
        require(credentials["Uid"] == credentials["Gid"] == "0 0 0 0" and credentials["NoNewPrivs"] == "1",
                "Detached native test service is not the expected root process")
        row["credentials"] = credentials
        return row

    def capture(self, unit, label):
        text = command(["/usr/bin/journalctl", "-b", "-u", unit, "--no-pager", "-o", "short-iso-precise"])
        self.evidence.write("processes/" + label + ".json", {"unit": unit, "journal": text})
        return text

    def wait_hold(self, unit, point):
        path = self.root / "holds.jsonl"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if path.exists():
                for line in path.read_bytes().splitlines():
                    row = json.loads(line)
                    if row["point"] == point and self.current is not None and row["pid"] == self.current["pid"]:
                        state = {**self.current, **properties(unit)}
                        require(state["MainPID"] == str(row["pid"]), "Fault-gate PID differs from its unit")
                        return row, state
            state = properties(unit)
            require(state["ActiveState"] == "active", "Supervisor exited before its requested fault gate")
            time.sleep(.02)
        raise TimeoutError("Timed out waiting for the original supervisor fault gate")

    def checkpoint(self, point, hold):
        observed = {"point": point, "pid": hold["pid"], "supervisor_id": hold["supervisor_id"],
                    "observed_ns": time.time_ns()}
        with closing(connect(self.root / "supervisor.sqlite")) as supervisor, \
                closing(connect(self.root / "connector.sqlite")) as connector, \
                closing(connect(self.root / "private/task.sqlite")) as memory, \
                closing(connect(self.root / "messages.sqlite")) as messages, \
                closing(connect(self.root / "windows/windows.sqlite")) as windows:
            if point == "before-dispatch:cognition":
                observed["cognition_dispatches"] = supervisor.execute(
                    "SELECT COUNT(*) FROM dispatches WHERE json_extract(request,'$.capability')='cognition'").fetchone()[0]
                observed["cognition_intents"] = memory.execute(
                    "SELECT COUNT(*) FROM events WHERE json_extract(request,'$.event')='intent' "
                    "AND json_extract(request,'$.data.slot')='cognition'").fetchone()[0]
                require(observed["cognition_dispatches"] == 0 and observed["cognition_intents"] == 1,
                        "F1 durable-intent boundary differs")
            elif point == "after-dispatch:cognition":
                correlation = hold["values"]["correlation"]
                observed["request_state"] = connector.execute(
                    "SELECT state FROM requests WHERE correlation=?", (correlation,)).fetchone()[0]
                observed["dispatch_response"] = supervisor.execute(
                    "SELECT response FROM dispatches WHERE correlation=?", (correlation,)).fetchone()[0]
                observed["provider_outcome"] = (self.grant / "outcome.json").is_file()
                observed["provider_response"] = (self.grant / "provider-response.json").is_file()
                require(observed["request_state"] == "pending" and observed["dispatch_response"] is None
                        and observed["provider_outcome"] and observed["provider_response"],
                        "F2 durable-candidate/reply gap differs")
                observed["provider_records"] = {}
                for name in ("reservation.json", "request-body.raw", "tls.json", "send-enter.json",
                             "send-return.json", "response-headers.json", "response-body.raw",
                             "provider-response.json", "outcome.json"):
                    path = self.grant / name
                    observed["provider_records"][name] = {
                        "bytes": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            elif point.startswith("after-outcome:"):
                visit = int(point.rsplit(":", 1)[1])
                row = connector.execute("SELECT state,release FROM guests WHERE visit=?", (visit,)).fetchone()
                observed.update(state=row[0], release=row[1], visit=visit)
                require(row[0] == "outcome" and row[1] is None, "Guest outcome/release boundary differs")
            elif point == "after-claim:2":
                row = windows.execute("SELECT state,operation FROM windows WHERE purpose='visit-2'").fetchone()
                observed.update(window_state=row[0], operation=row[1], guests=connector.execute(
                    "SELECT COUNT(*) FROM guests").fetchone()[0])
                require(row[0] == "claimed" and row[1] == self.manifest["operations"]["visit-2"]
                        and observed["guests"] == 1, "Original claim/launch boundary differs")
            elif point == "after-release-record:2":
                observed["visit_state"] = supervisor.execute(
                    "SELECT state FROM visits WHERE visit=2").fetchone()[0]
                observed["window_state"] = windows.execute(
                    "SELECT state FROM windows WHERE purpose='visit-2'").fetchone()[0]
                require(observed["visit_state"] == "released" and observed["window_state"] == "claimed",
                        "Release-record/window-completion gap differs")
            elif point in ("after-dispatch:result", "after-dispatch:ack"):
                kind = "result" if point.endswith(":result") else "acknowledgement"
                observed["messages"] = messages.execute(
                    "SELECT COUNT(*) FROM messages WHERE kind=?", (kind,)).fetchone()[0]
                observed["correlation"] = hold["values"]["correlation"]
                observed["dispatch_response"] = supervisor.execute(
                    "SELECT response FROM dispatches WHERE correlation=?", (observed["correlation"],)).fetchone()[0]
                require(observed["messages"] == 1 and observed["dispatch_response"] is None,
                        "Result or ACK receipt/reply boundary differs")
            elif point == "after-dispatch:completion":
                observed["completion_records"] = memory.execute(
                    "SELECT COUNT(*) FROM events WHERE json_extract(request,'$.event')='completion'").fetchone()[0]
                observed["correlation"] = hold["values"]["correlation"]
                observed["dispatch_response"] = supervisor.execute(
                    "SELECT response FROM dispatches WHERE correlation=?", (observed["correlation"],)).fetchone()[0]
                require(observed["completion_records"] == 1 and observed["dispatch_response"] is None,
                        "Completion/reply boundary differs")
            elif point == "after-summary-record":
                observed["journal_summaries"] = supervisor.execute("SELECT COUNT(*) FROM summary").fetchone()[0]
                observed["summary_file"] = (self.root / "summary.json").exists()
                require(observed["journal_summaries"] == 1 and not observed["summary_file"],
                        "Summary journal/read-model gap differs")
            else:
                raise ValueError("Unsupported fault point")
        self.evidence.append("fault-observations.jsonl", observed)

    def kill(self, label, point):
        hold, before = self.wait_hold(self.current["unit"], point)
        pid = hold["pid"]
        require(process_alive(pid, hold["process_start"]) and before["MainPID"] == str(pid),
                "Original supervisor identity changed before SIGKILL")
        pidfd = os.pidfd_open(pid)
        try:
            current = properties(self.current["unit"])
            require(process_start(pid) == hold["process_start"] and current["MainPID"] == str(pid)
                    and current["InvocationID"] == before["InvocationID"],
                    "Original supervisor identity changed after pidfd binding")
            self.checkpoint(point, hold)
            killed_ns = time.time_ns()
            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
            require(select.select([pidfd], [], [], 10)[0], "Original supervisor pidfd did not report exit")
        finally:
            os.close(pidfd)
        deadline = time.monotonic() + 10
        while properties(self.current["unit"])["MainPID"] != "0" and time.monotonic() < deadline:
            time.sleep(.02)
        after = properties(self.current["unit"])
        require(after["MainPID"] == "0" and after["ExecMainStatus"] == "9" and after["Result"] == "signal"
                and after["InvocationID"] == before["InvocationID"], "Supervisor SIGKILL was not externally established")
        journal = self.capture(self.current["unit"], label)
        self.record({"kind": "supervisor", "label": label, "pid": pid, "unit": self.current["unit"],
                     "point": point, "hold": hold, "before": before, "after": after, "externally_killed": True,
                     "pidfd_exit": True, "returncode": -signal.SIGKILL, "recorded_ns": killed_ns,
                     "journal_sha256": hashlib.sha256(journal.encode()).hexdigest()})
        self.current = None

    def finish(self, label):
        unit = self.current["unit"]
        deadline = time.monotonic() + 90
        while properties(unit)["ActiveState"] == "active" and time.monotonic() < deadline:
            time.sleep(.05)
        after = properties(unit)
        journal = self.capture(unit, label)
        require(after["MainPID"] == "0" and after["ActiveState"] in ("inactive", "failed"),
                "Final supervisor did not exit within its bound")
        self.record({"kind": "supervisor", "label": label, "pid": self.current["pid"], "unit": unit,
                     "point": None, "hold": None, "before": self.current, "after": after,
                     "externally_killed": False, "returncode": int(after["ExecMainStatus"]),
                     "recorded_ns": time.time_ns(), "journal_sha256": hashlib.sha256(journal.encode()).hexdigest()})
        self.current = None
        require(after["ExecMainStatus"] == "0" and after["Result"] == "success",
                "Recovered supervisor did not complete: " + journal[-1600:])

    def supervise(self, label, point=None):
        unit = "reef-recovery-supervisor-" + label + "-" + self.run_id + ".service"
        self.current = self.start(unit, point)
        self.current["unit"] = unit
        if point is not None:
            self.kill(label, point)
        else:
            self.finish(label)

    def preserve(self):
        after = inspect_native()
        before = read_json(self.proof / "admission.json")
        keys = ("reef_boot", "hostname", "bios_uuid", "identities", "source_files", "source_sha256",
                "entry_files", "head", "head_file_sha256", "rule_ref", "enrolled_inventory", "entry_inventory", "images")
        require(all(after[key] == before[key] for key in keys), "Native enrolled state or source changed")
        self.evidence.write("native-after.json", after)
        self.evidence.write("native-preservation.json", {key: {"before": before[key], "after": after[key],
                                                                 "preserved": True} for key in keys})

    def capture_copy(self, source, name):
        target = self.proof / name
        if target.exists():
            require(target.read_bytes() == Path(source).read_bytes(), "Captured evidence differs: " + name)
        else:
            self.evidence.copy(source, name)

    def capture_stores(self):
        for name in ("run.json", "authority.json", "summary.json", "connector-ready.json", "holds.jsonl"):
            self.capture_copy(self.root / name, name)
        if (self.root / "quiet-observation.json").exists():
            self.capture_copy(self.root / "quiet-observation.json", "quiet-observation.json")
        else:
            require((self.proof / "quiet-observation.json").is_file(), "Quiet observation is missing")
        for name in ("workers.jsonl", "entry-workers.jsonl", "message-transport.jsonl"):
            self.capture_copy(self.proof / name, "observations/" + name)
        for source, target in ((self.root / "supervisor.sqlite", "supervisor.sqlite"),
                               (self.root / "connector.sqlite", "connector.sqlite"),
                               (self.root / "private/task.sqlite", "memory/task.sqlite"),
                               (self.root / "messages.sqlite", "messages.sqlite"),
                               (self.root / "windows/windows.sqlite", "wakeup.sqlite")):
            backup(source, self.proof / target)
        allowed = {"grant.json", "reservation.json", "outcome.json", "request-body.raw", "provider-response.json",
                   "response-body.raw", "tls.json", "send-enter.json", "send-return.json", "response-headers.json"}
        for path in self.grant.iterdir():
            require(path.name in allowed and path.is_file() and not path.is_symlink(),
                    "Unexpected provider evidence member")
            self.capture_copy(path, "cognition/" + path.name)
        self.capture_copy(Path("/var/lib/reef-task-grants") /
                          ("bootstrap-" + self.manifest["bootstrap"]["grant_id"] + ".json"), "bootstrap.json")

    def run(self):
        ready = self.start(self.connector_unit)
        ready["unit"] = self.connector_unit
        journal = self.capture(self.connector_unit, "connector")
        self.record({"kind": "connector", "pid": int(ready["MainPID"]), "unit": self.connector_unit,
                     "before": ready, "journal_sha256": hashlib.sha256(journal.encode()).hexdigest(),
                     "recorded_ns": time.time_ns()})
        deadline = time.monotonic() + 20
        binding = None
        while binding is None and time.monotonic() < deadline:
            try:
                binding = read_json(self.root / "connector-ready.json")
            except (FileNotFoundError, ValueError):
                require(properties(self.connector_unit)["ActiveState"] == "active",
                        "Connector exited before its ready observation")
                time.sleep(.02)
        require(binding is not None and binding["run_id"] == self.run_id
                and binding["pid"] == int(ready["MainPID"])
                and process_alive(binding["pid"], binding["process_start"]) and
                binding["process_start"] == ready["process_start"], "Surviving connector identity differs")
        for index, point in enumerate(FAULTS, 1):
            self.supervise("fault-" + str(index), point)
        self.supervise("recovered")
        summary = read_json(self.root / "summary.json")
        require(summary["task_state"] == "completed" and summary["guest_starts"] == 3
                and summary["provider_submissions"] == 1 and summary["original_claims"] == 2,
                "Integrated recovery did not preserve its original budgets")
        self.supervise("terminal-replay")
        return self.finish_capture()

    def finish_capture(self):
        report = self.client.call("execution-report", {})
        if (self.proof / "native-execution.json").exists():
            require(read_json(self.proof / "native-execution.json") == report,
                    "Closed native execution observation differs")
        else:
            self.evidence.write("native-execution.json", report)
        if not all((self.proof / name).exists() for name in ("native-after.json", "native-preservation.json")):
            self.preserve()
        self.capture_stores()
        require(not (self.proof / "manifest.json").exists(), "A sealed proof must not be replaced")
        self.evidence.seal({"format": "reef-live-supervisor-recovery-proof-v1", "mode": "native-habitat",
            "provider_mode": "live", "scenario": "INTEGRATED", "expected_state": "completed",
            "run_id": self.run_id, "task_id": self.manifest["task_id"], "reef_boot": self.manifest["reef_boot"],
            "source_sha256": self.manifest["source_sha256"], "controller_sha256": self.manifest["images"]["controller_sha256"],
            "limits": self.manifest["limits"], "fault_points": list(FAULTS),
            "supervisor_source_sha256": self.manifest["source_files"]["experiments/task_lifecycle/task_recovery.py"]["sha256"],
            "created_ns": time.time_ns()})
        return {"verdict": "evidence-captured", "run_id": self.run_id, "task_id": self.manifest["task_id"],
                "reef_boot": self.manifest["reef_boot"], "proof": str(self.proof),
                "summary": read_json(self.root / "summary.json"),
                "fault_points": list(FAULTS), "supervisor_processes": len(FAULTS) + 2}


def capture_existing(run_id):
    require(type(run_id) is str and len(run_id) == 32
            and all(char in "0123456789abcdef" for char in run_id), "Invalid existing run identity")
    driver = LiveFaultDriver.__new__(LiveFaultDriver)
    driver.run_id = run_id
    driver.source = Path("/opt/reef-recovery-" + run_id)
    driver.root = Path("/var/lib/reef-recovery-" + run_id)
    driver.proof = Path("/var/lib/reef-recovery-proof-" + run_id)
    driver.runtime = Path("/run/reef-task-" + run_id)
    driver.manifest = read_json(driver.root / "run.json")
    require(driver.manifest["run_id"] == run_id and not (driver.proof / "manifest.json").exists()
            and all((driver.proof / name).exists() for name in
                    ("native-execution.json", "native-after.json", "native-preservation.json")),
            "Existing run cannot be sealed without its completed native observations")
    driver.evidence = Evidence(driver.proof, existing=True)
    driver.client = ConnectorClient(driver.root, historical=True)
    driver.grant = Path("/var/lib/reef-task-grants") / driver.manifest["provider_grant"]["grant_id"]
    driver.current = None
    driver.sequence = 0
    driver.credential_file = None
    return driver.finish_capture()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--bootstrap-id", required=True)
    parser.add_argument("--provider-id", required=True)
    parser.add_argument("--credential-file", type=Path, required=True)
    parser.add_argument("--approval-ref", required=True)
    args = parser.parse_args()
    require(args.approval_ref == APPROVAL, "The reviewed bounded approval reference differs")
    os.umask(0o077)
    driver = LiveFaultDriver(args.run_id, args.task_id, args.bootstrap_id, args.provider_id, args.credential_file)
    try:
        result = driver.run()
    except Exception as error:
        if driver.current is not None:
            current = properties(driver.current["unit"])
            if current["MainPID"] == str(driver.current["pid"]) and process_alive(
                    driver.current["pid"], driver.current["process_start"]):
                os.kill(driver.current["pid"], signal.SIGKILL)
        driver.evidence.write("driver-failure.json", {"exception_type": type(error).__name__,
                                                        "reason": str(error)[:512], "created_ns": time.time_ns()})
        raise
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
