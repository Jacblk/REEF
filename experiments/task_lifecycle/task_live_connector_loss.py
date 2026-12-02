"""Prepare or run one native decline with an externally terminated connector."""

import argparse
import json
import os
from pathlib import Path
import select
import sys
import time

from experiments.task_lifecycle.task_live import inspect_native, require, wall_budget
from experiments.task_lifecycle.task_live_terminal import LIMITS, TerminalAdapter, _execute_run, draft_manifest as terminal_draft, read_binding, validate_manifest as validate_terminal
from experiments.task_lifecycle.task_recovery import process_start
from experiments.task_lifecycle.task_workflow import canonical


FORMAT = "reef-native-connector-loss-run-v1"
PROOF_FORMAT = "reef-native-connector-loss-proof-v1"
FAULT = {"cut": "decision-response-durable", "connector_processes": 2, "external_kills": 1, "visit": 1}


def draft_manifest(observed, **terms):
    row = terminal_draft(observed, choice="decline", **terms)
    row.update(format=FORMAT, connector_loss=dict(FAULT))
    row["authorization"]["scope"] = "native-connector-loss"
    return validate_manifest(row, require_live=False)


def validate_manifest(row, *, require_live=True, now_ns=None):
    require(type(row) is dict and row.get("format") == FORMAT
            and canonical(row.get("connector_loss")) == canonical(FAULT)
            and type(row.get("authorization")) is dict
            and row["authorization"].get("scope") == "native-connector-loss",
            "Missing exact native connector-loss authorization profile")
    profile = {key: value for key, value in row.items() if key != "connector_loss"}
    profile.update(format="reef-native-terminal-run-v1",
                   authorization={**row["authorization"], "scope": "native-terminal-task"})
    validate_terminal(profile, require_live=require_live, now_ns=now_ns)
    require(row["rule_document"]["rule"]["task_choice"] == "decline", "Only the decline guest is authorized")
    return row


def observe_normal_exit(guest, properties, deadline_ns):
    seconds = min(20, (deadline_ns - time.time_ns()) / 10**9)
    require(seconds > 0 and select.select([guest.pidfd], [], [], seconds)[0], "Original QEMU did not exit")
    until = time.monotonic() + min(5, max(0, (deadline_ns - time.time_ns()) / 10**9))
    state = properties(guest.unit)
    while state["SubState"] != "exited" and time.monotonic() < until:
        time.sleep(.05)
        state = properties(guest.unit)
    require(state["InvocationID"] == guest.unit_id and state["MainPID"] == "0"
            and state["SubState"] == "exited" and state["ExecMainCode"] == "1"
            and state["ExecMainStatus"] == "0" and state["Result"] == "success",
            "Original QEMU normal exit was not established")
    guest.log("released_original_b", unit=guest.unit, instance=guest.instance, guest_boot_id=guest.boot,
              pidfd_exit=True, state=state)


class ConnectorLossAdapter(TerminalAdapter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        class HandoffHabitat(self.habitat):
            def connect(self, path):
                sock = super().connect(path)
                if path == self.qmp_path:
                    self.launch_qmp_socket = sock
                return sock

        self.habitat = HandoffHabitat

    def run_guest(self, guest, backend, number):
        from experiments.task_lifecycle.task_connector_loss import run_connector_session

        require(number == 1 and self.attempts == 1 and self.authority(), "Original bootstrap authority unavailable")
        binding = {"run_id": self.manifest["run_id"], "task_id": self.manifest["task_id"],
                   "reef_boot": self.manifest["reef_boot"], "scope": self.scope, "visit": 1,
                   "source_sha256": self.manifest["source_sha256"],
                   "controller_sha256": self.manifest["images"]["controller_sha256"],
                   "guest_boot": guest.boot, "unit": guest.unit, "invocation": guest.unit_id}
        transport = {"kind": "native", "guest_pid": guest.pid, "process_start": process_start(guest.pid),
                     "unit": guest.unit, "invocation": guest.unit_id, "instance": guest.instance,
                     "uid": guest.b.pw_uid, "gid": guest.b.pw_gid, "serial_path": str(guest.serial_path),
                     "qmp_path": str(guest.qmp_path), "serial_inode": guest.serial_path.stat().st_ino,
                     "qmp_inode": guest.qmp_path.stat().st_ino, "capture_root": str(self.evidence.path)}
        require(not guest.buffer, "Unexpected pre-bind guest serial bytes")
        # The driver keeps its original pidfd and uninterrupted fanotify observation.
        # Neither of the two connectors receives a copy of a launch socket.
        guest.qmp.close()
        guest.launch_qmp_socket.close()
        guest.serial.close()
        guest.raw.close()
        consumed = read_binding(self.grant_root / ("bootstrap-" + self.manifest["bootstrap"]["grant_id"] + ".json"))
        deadline_ns = min(self.manifest["expires_ns"], self.manifest["bootstrap"]["expires_ns"],
                          consumed["consumed_ns"] + LIMITS["habitat_runtime_seconds"] * 10**9)
        outcome = run_connector_session(self.evidence.path / "connector-loss", binding=binding,
                                        transport=transport, session=backend, deadline_ns=deadline_ns,
                                        authority=self.authority, inject_fault=True)
        require(outcome == {"state": "declined", "reason": None, "next_opportunity": None},
                "Native resumed guest did not establish its original decline")
        observe_normal_exit(guest, self.one.cycle.properties, deadline_ns)
        return outcome


def run(binding_file, out, state_root, grant_root, runtime):
    manifest = validate_manifest(read_binding(binding_file))
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native execution requires Linux root")
    with wall_budget(LIMITS["wall_seconds"]):
        return _execute_run(binding_file, out, state_root, grant_root, runtime, manifest,
                            adapter_type=ConnectorLossAdapter, proof_format=PROOF_FORMAT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--inspect", action="store_true")
    actions.add_argument("--prepare", type=Path, metavar="INSPECTION")
    actions.add_argument("--binding", type=Path, metavar="APPROVED_BINDING")
    parser.add_argument("--out", type=Path, required=True)
    for name in ("run-id", "task-id", "bootstrap-id"):
        parser.add_argument("--" + name)
    for name in ("not-before-ns", "expires-ns", "retain-until-ns"):
        parser.add_argument("--" + name, type=int)
    for name in ("state-root", "grant-root", "runtime"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    terms = {key: getattr(args, key) for key in ("run_id", "task_id", "bootstrap_id", "not_before_ns",
                                                 "expires_ns", "retain_until_ns")}
    paths = (args.state_root, args.grant_root, args.runtime)
    if args.inspect:
        require(all(x is None for x in (*terms.values(), *paths)), "Inspection accepts no effects")
        result = inspect_native()
    elif args.prepare:
        require(all(x is not None for x in terms.values()) and not any(paths),
                "Preparation requires the fresh run, task, grant and validity")
        result = draft_manifest(read_binding(args.prepare), **terms)
    else:
        require(all(paths) and all(x is None for x in terms.values()),
                "Execution requires the approved binding and its fresh paths")
        result = run(args.binding, args.out, *paths)
        print(json.dumps(result, sort_keys=True))
        return 0 if result["verdict"] == "observations_complete" else 1
    with args.out.open("xb") as stream:
        stream.write(canonical(result) + b"\n")
    print(json.dumps({"output": str(args.out), "starts": 0, "provider_submissions": 0}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
