"""Externally terminate a parked receiver before a fresh coordinator can dispatch."""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import time

from experiments.task_lifecycle.task_evidence import Evidence
from experiments.task_lifecycle.task_opportunity import HASH, ID
from experiments.task_lifecycle.task_recovery import observe_outer_boot, outer_boot_matches, process_alive, process_start, read_json, require, write_json


def _identity(reef_boot):
    pid = os.getpid()
    started = process_start(pid)
    require(started is not None, "Coordinator process identity unavailable")
    return {"pid": pid, "process_start": started, "reef_boot": reef_boot,
            "outer_boot_observation": observe_outer_boot(reef_boot), "monotonic_ns": time.monotonic_ns()}


def park_after_queue(directory, reef_boot):
    """The receiver has closed its commit and cannot claim, launch, or exit successfully."""
    write_json(Path(directory) / "handoff-receiver.json", _identity(reef_boot))
    sys.stdin.buffer.read(1)
    raise RuntimeError("Receiver fault barrier lost its external observer")


def begin_dispatch(directory, reef_boot):
    """Present the successor's kernel identity before its first opportunity operation."""
    write_json(Path(directory) / "handoff-successor.json", _identity(reef_boot))
    require(sys.stdin.buffer.readline(10) == b"dispatch\n", "Dispatch observer unavailable")


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Opportunity handoff deadline expired")
    return seconds


def resume_claim(ledger, messages, receipt, *, authority, observe, timeout_seconds=120):
    """Wait only for the original wake window. All other denials are final for this dispatch."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        _remaining(deadline)
        result = ledger.claim(messages, receipt, authority=authority, observe=observe)
        if result.status != "rejected" or result.reason != "not_due":
            return result
        time.sleep(min(.25, _remaining(deadline)))


@contextmanager
def _worker(command, phase, directory):
    # Each worker owns only its own log. There is no inherited policy, receipt or launch grant on stdin.
    with (directory / f"handoff-{phase}.log").open("xb") as log:
        child = subprocess.Popen([*command, "--handoff-phase", phase], stdin=subprocess.PIPE,
                                 stdout=log, stderr=subprocess.STDOUT, close_fds=True)
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
            child.stdin.close()


def _await_identity(child, path, observer, deadline):
    while not path.exists():
        require(child.poll() is None, f"Coordinator exited before publishing {path.name}")
        time.sleep(min(.02, _remaining(deadline)))
    identity = read_json(path)
    require(identity["pid"] == child.pid and process_alive(child.pid, identity["process_start"])
            and child.poll() is None, "Coordinator identity differs from the external process handle")
    require(identity["reef_boot"] == observer["reef_boot"] and outer_boot_matches(identity)
            and outer_boot_matches(observer), "Coordinator outer boot changed")
    return identity


def _check_queue(checkpoint):
    require(set(checkpoint) == {"receipt_id", "operation_id", "receipt_sha256", "policy_sha256", "claim", "launch"}
            and checkpoint["claim"] is None and checkpoint["launch"] is None,
            "Fault point requires the original queued receipt before any claim or launch")
    for name in ("receipt_id", "operation_id"):
        ID.validate(checkpoint[name])
    for name in ("receipt_sha256", "policy_sha256"):
        HASH.validate(checkpoint[name])


def run_handoff(command, directory, *, reef_boot, inspect_queue, between=None, timeout_seconds=120):
    """Run two coordinators serially under one independent observer and original deadline.

    Both invocations get the same command and persistent run references. The profile's
    inspect_queue callback independently reads the original message and adopted policy.
    An optional between callback changes policy or waits for expiry after confirmed death.
    """
    directory = Path(directory)
    deadline = time.monotonic() + timeout_seconds
    observer = _identity(reef_boot)
    # Exclusive creation gives each case one observer and one external fault budget.
    Evidence(directory, existing=True).write("handoff-observer.json", observer)
    with _worker(command, "receive", directory) as first:
        receiver = _await_identity(first, directory / "handoff-receiver.json", observer, deadline)
        checkpoint = inspect_queue()
        _check_queue(checkpoint)
        checked = time.monotonic_ns()
        require(first.poll() is None and process_alive(first.pid, receiver["process_start"]),
                "Original coordinator died before external termination")
        requested = time.monotonic_ns()
        first.kill()
        code = first.wait(timeout=_remaining(deadline))
        exited = time.monotonic_ns()
        require(code == (1 if os.name == "nt" else -9) and not process_alive(first.pid, receiver["process_start"]),
                "Original coordinator termination was not observed")
        kill = {"pid": first.pid, "process_start": receiver["process_start"],
                "requested_ns": requested, "exited_ns": exited, "returncode": code}
    write_json(directory / "handoff-fault.json", {"checkpoint": checkpoint, "checked_ns": checked, "kill": kill})
    if between is not None:
        between()
    _remaining(deadline)
    require(outer_boot_matches(observer), "Outer boot changed before dispatch")
    with _worker(command, "dispatch", directory) as second:
        successor = _await_identity(second, directory / "handoff-successor.json", observer, deadline)
        require((successor["pid"], successor["process_start"]) != (receiver["pid"], receiver["process_start"]),
                "Receiver and successor process identities coincide")
        released = time.monotonic_ns()
        second.stdin.write(b"dispatch\n")
        second.stdin.flush()
        code = second.wait(timeout=_remaining(deadline))
        require(code == 0, "Successor failed; inspect handoff-dispatch.log")
    require(outer_boot_matches(observer), "Outer boot changed during dispatch")
    report = {"format": "reef-opportunity-coordinator-handoff-v1", "observer": observer,
              "receiver": receiver, "checkpoint": checkpoint, "checked_ns": checked, "kill": kill,
              "successor": successor, "dispatch_released_ns": released, "completed_ns": time.monotonic_ns(),
              "successor_returncode": code}
    write_json(directory / "handoff.json", report)
    return report
