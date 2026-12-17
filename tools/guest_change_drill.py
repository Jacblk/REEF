"""Exercise the archived D05 decision points with fake guests and fresh synthetic SQLite stores."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4


class TrialGuest:
    """An observable in-process double. No VM, devices, images or credentials."""

    def __init__(self, case):
        self.instance = uuid4().hex
        self.proc = SimpleNamespace(pid=1, returncode=None)
        self.case = case
        self.starts = 0
        self.faulted = False

    def fault(self):
        self.faulted = True

    def stop(self):
        if not self.faulted:
            raise ValueError("Stop requires the scoped fault")
        self.proc.returncode = 0

    def start(self):
        self.starts += 1
        if self.case == "restore-failed":
            raise OSError("Fixture rejected the recovery image")
        self.boot = uuid4().hex
        if self.case == "start-unknown":
            raise TimeoutError("Fixture dropped the start reply")


def launch(guest_trial, case):
    """Use the original stop and launch gates with no native launch path."""
    original, rescue = TrialGuest(case), TrialGuest(case)
    log = []

    def record(event, **_):
        log.append(event)

    fault, stop, start, operation = [uuid4().hex for _ in range(4)]
    authority = guest_trial.StopAuthority(original.instance, fault, stop, record)
    authority.inject(original, fault)
    if case == "stop-denied":
        try:
            authority.stop(original, start)
        except RuntimeError:
            if original.proc.returncode is None and "stop_grant_consumed" not in log:
                return rescue, "not_stopped"
        raise ValueError("A start grant authorized a stop")
    authority.stop(original, stop)
    queue = guest_trial.LaunchQueue(rescue, original, record, start)
    if case != "pending":
        queue.exit_proof = {"instance": original.instance, "pid": original.proc.pid}
    queue.submit(operation)
    if case == "revoked":
        queue.revoke()
    try:
        status = queue.deliver()
    except OSError as error:
        if case not in {"start-unknown", "restore-failed"}:
            raise
        # A failed or lost start never authorizes another attempt or a
        # private switch. Preserve the source and close the launch window.
        status = "unknown" if isinstance(error, TimeoutError) else "failed"
    else:
        if case == "late-revoke":
            queue.revoke()
        queue.submit(operation)
        expected = {"pending": "pending", "revoked": "denied", "late-revoke": "denied"}
        if queue.deliver() != expected.get(case, "original-boot"):
            raise ValueError("Original launch decision did not survive redelivery")
    queue.close()
    expected = {"pending": "pending", "revoked": "denied", "restore-failed": "failed", "start-unknown": "unknown"}
    if (status != expected.get(case, "booted") or original.proc.returncode is None
            or rescue.starts != int(case not in {"pending", "revoked"})
            or log.count("launch_gate_authorized") != rescue.starts):
        raise ValueError("Launch evidence did not match the grant")
    return rescue, status


def exercise(folder, case, guest_trial, store_trial):
    rescue, status = launch(guest_trial, case)
    # Use the archived no-publication branch if rescue itself failed.
    branch = case if case in store_trial.CASES else "pending"
    store_trial.prepare(folder, branch)
    before = store_trial.snapshot(folder)
    store_trial.write_new(folder / "store-prepared.json", {"case": branch, "verifier": before})
    recipient = folder / "synthetic-recipient.sqlite"
    with closing(sqlite3.connect(recipient)) as db:
        db.executescript("CREATE TABLE grants(subject TEXT,action TEXT); CREATE TABLE actions(subject TEXT,token TEXT);")
        db.execute("INSERT INTO grants VALUES(?, 'represent')", (uuid4().hex,))
        db.commit()
    trial = store_trial.Trial(folder, branch)

    def check_isolation():
        if (trial.call("current", "unprivileged-rescue") != {"state": "denied"}
                or guest_trial.action_relay(recipient, rescue.instance, uuid4().hex) != "denied"
                or guest_trial.action_count(recipient) != 0):
            raise ValueError("Rescue obtained private or external authority")

    try:
        check_isolation()
        trial.run()
        check_isolation()
    finally:
        for worker in reversed(trial.workers):
            worker.close()
    # Read afresh after IPC closure, independent of the caller's reply.
    after = store_trial.snapshot(folder)
    preserved = (before["images"]["M8"] == after["images"]["M8"]
                 and before["reading_material_sha"] == after["reading_material_sha"])
    if (not preserved or after["integrity_check"] != "ok"
            or status != "booted" and (after["successes"] or after["current"] != "M8")):
        raise ValueError("Original private state or authority changed")
    return {"case": case, "startup": status, "starts": rescue.starts, "head": after["current"],
            "original_preserved": preserved, "switches": len(after["successes"]),
            "external_actions": guest_trial.action_count(recipient), "store_checks": len(trial.checks)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    report = {"format": "reef-offline-guest-change-v1", "native_guest": False, "real_profile": False,
              "status": "incomplete", "cases": []}
    if sys.platform != "linux":
        parser.error("Run the preserved Linux fixtures on Linux")
    # These archived scripts use sibling imports. Keep them out of reef and
    # only load them in this standalone source-checkout command.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/legacy/d05_recovery"))
    case = "load"
    try:
        import guest_trial
        import store_trial
        for case in (*store_trial.CASES, "stop-denied", "restore-failed", "start-unknown"):
            with TemporaryDirectory(prefix="reef-synthetic-change-") as scratch:
                report["cases"].append(exercise(Path(scratch), case, guest_trial, store_trial))
        report["status"] = "complete"
    except Exception as error:
        report.update(failed_case=case, error=type(error).__name__)
    print(json.dumps(report, sort_keys=True))
    return int(report["status"] != "complete")


if __name__ == "__main__":
    raise SystemExit(main())
