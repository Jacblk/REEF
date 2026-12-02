"""Real-process stopped-opportunity handoff with local shell and identity substitutes."""

import argparse
from contextlib import closing
from dataclasses import asdict
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from uuid import uuid4

from experiments.task_lifecycle.connector_bridge import LocalStream, start_local_bridge
from experiments.task_lifecycle.rules import RulesAdapter
from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_cognition import CognitionAdapter, PROJECTION
from experiments.task_lifecycle.task_evidence import Evidence, source_inventory
from experiments.task_lifecycle.task_live_terminal import terminal_authority
from experiments.task_lifecycle.task_memory import CONTROLLER_LABELS, MemoryAdapter, TaskLedger
from experiments.task_lifecycle.task_messaging import MessageStore, MessagingAdapter
from experiments.task_lifecycle.task_opportunity import OpportunityAdapter, OpportunityLedger, SECOND, build_policy, policy_hash
from experiments.task_lifecycle.task_protocol import GuestSession
from experiments.task_lifecycle.task_recovery import observe_outer_boot, outer_boot_matches, process_alive, require
from experiments.task_lifecycle.task_rules import FrozenTaskRule, build_rule, rule_reference
from experiments.task_lifecycle.task_workflow import a_worker, digest, operation_id
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.legacy.g4_cognition.trial_windows import WindowStore, live_boot


CASES = ("valid", "revoked", "expired")
STORES = ("opportunities.sqlite", "messaging/messages.sqlite", "memory/task.sqlite")


def read(root, name):
    return json.loads((root / name).read_bytes())


def provision(root, case):
    evidence = Evidence(root)
    inventory = source_inventory()
    evidence.freeze(inventory)
    source = digest(inventory)
    run, task, boot = uuid4().hex, uuid4().hex, live_boot() or str(uuid4())
    scope = run + ":" + boot
    now = time.time_ns()
    # Keep the message queryable after the separate wake policy expires.
    deadline = now + 180 * SECOND
    request = operation_id(task, "request")
    policy = build_policy(run_id=run, reef_boot=boot, task_id=task, source_sha256=source,
        fixture_sha256=digest(PROJECTION), identities={"A": 1001, "B": 1002},
        request_operation=request, arm_operation=uuid4().hex, revoke_operation=uuid4().hex,
        claim_operation=uuid4().hex, launch_operation=uuid4().hex, not_before_ns=now,
        expires_ns=now + 15 * SECOND if case == "expired" else deadline,
        retention_until_ns=deadline + 3600 * SECOND, wake_enabled=True)
    evidence.write("policy.json", policy)
    evidence.write("host.json", {"reef_boot": boot, "outer_boot_observation": observe_outer_boot(boot)})
    document = build_rule("decline", run_id=run, task_id=task, scope=scope)
    evidence.write("independent-rule.json", document)
    binding = {"task_id": task, "scope": scope, "principal": "B", "source_sha256": source,
        "fixture_sha256": policy["fixture_sha256"], "fixture": PROJECTION, "rule_ref": rule_reference(document),
        "request_ref": {"principal": "A", "scope": scope, "capability": "messaging", "version": 1,
                        "operation_id": request},
        "controller": {"version": 1, "operations": {"op:" + k: operation_id(task, k) for k in CONTROLLER_LABELS}}}
    evidence.write("memory/binding.json", binding)
    TaskLedger.create(root / STORES[2], binding)
    (root / "messaging").mkdir(mode=0o700)
    MessageStore.provision(root / STORES[1], scope=scope, task_id=task, identities=policy["identities"],
        fixture_sha256=policy["fixture_sha256"], source_sha256=source, expires_at_ns=deadline,
        retention_until_ns=policy["retention_until_ns"])
    OpportunityLedger.provision(root / STORES[0], policy)
    (root / "wakeup").mkdir(mode=0o700)
    WindowStore.create(root / "wakeup", run, boot)
    return policy


def snapshot(root, stage):
    """All writers are parked or in this caller during the evidence copies."""
    evidence = Evidence(root, existing=True)
    for name in STORES:
        evidence.copy(root / name, stage + "/" + name)


class LocalProfile:
    def __init__(self, root, expected_policy_sha256):
        self.root = root
        self.evidence = Evidence(root, existing=True)
        self.policy = p = read(root, "policy.json")
        require(policy_hash(p) == expected_policy_sha256, "Original policy digest changed")
        self.host = read(root, "host.json")
        self.inventory = digest(source_inventory(root / "source"))
        require(self.inventory == p["source_sha256"] and p["reef_boot"] == self.host["reef_boot"],
                "Frozen source or host differs")
        self.ledger = OpportunityLedger(root / STORES[0], policy_hash(p))
        self.messages = MessageStore(root / STORES[1], p["scope"])
        self.binding = read(root, "memory/binding.json")
        self.task = TaskLedger(root / STORES[2], self.binding)
        self.rule = FrozenTaskRule(root / "independent-rule.json", {"run_id": p["run_id"],
            "scope": p["scope"], "task_id": p["task_id"], "rule_ref": self.binding["rule_ref"]})
        self.windows = WindowStore(root / "wakeup", p["run_id"], p["reef_boot"])

    def current(self):
        return time.time_ns() < self.policy["retention_until_ns"] and outer_boot_matches(self.host)

    def observe(self):
        starts = list(self.root.glob("visits/*/start.json"))
        stopped = bool(starts)
        for start in starts:
            identity = read(start.parent, start.name)
            release = start.with_name("release.json")
            stopped = stopped and release.is_file() and not process_alive(identity["pid"], identity["process_start"])
        return {"reef_boot": self.policy["reef_boot"], "source_sha256": digest(source_inventory(self.root / "source")),
                "stopped": stopped, "resources_available": True}

    def session(self, role, boot, *, adoption=False):
        p = self.policy
        context = Context(role, p["scope"], boot)
        uid = lambda: p["identities"][role]
        current = lambda *args: self.current()
        if adoption:
            return Session(context, [OpportunityAdapter(context, self.ledger,
                authenticated_uid=uid, authorize=current)], authorize=current)
        endpoint = self.messages.endpoint(authenticated_uid=uid, authorize=current)
        adapters = [MessagingAdapter(context, endpoint)]
        if role == "B":
            adapters.extend([RulesAdapter(context, self.rule), MemoryAdapter(context, self.task),
                             CognitionAdapter(context, None), WakeupAdapter(context, self.windows)])
            return Session(context, adapters, authorize=terminal_authority(self.current))
        return Session(context, adapters, authorize=current)

    def visit(self, number):
        directory = self.root / "visits" / str(number)
        directory.mkdir(parents=True, mode=0o700)
        evidence = Evidence(directory, existing=True)
        boot = str(uuid4())
        handle, transport = start_local_bridge(directory, {"guest_boot": boot})
        try:
            identity = {"guest_boot": boot, "pid": handle.process.pid, "process_start": handle.start,
                        "coordinator_pid": os.getpid(), "ns": time.time_ns(), "monotonic_ns": time.monotonic_ns()}
            evidence.write("start.json", identity)
            with closing(LocalStream(transport, time.time_ns() + 60 * SECOND, 0)) as stream:
                stream.boot = boot
                challenge = uuid4().hex
                require(stream.line("G4 READY ", 5) == "G4 READY " + boot + " fixture", "Guest not ready")
                stream.send("CHALLENGE " + challenge)
                require(stream.line("G4 CHALLENGE ", 5) == f"G4 CHALLENGE {challenge} {boot}",
                        "Original shell challenge failed")
                backend = self.session("B", boot, adoption=number == 1)
                outcome = GuestSession(stream, backend, lambda event: evidence.append("trace.jsonl", event)
                    ).run_controller(self.inventory)
                stream.send("CLOSE " + boot)
                require(stream.line("G4 POWEROFF ", 5) == "G4 POWEROFF " + boot, "Guest close unconfirmed")
            release = {**identity, **handle.wait_release(), "ns": time.time_ns(),
                       "monotonic_ns": time.monotonic_ns(), "outcome": outcome}
            evidence.write("release.json", release)
            return release
        finally:
            handle.close()

    def lookup(self):
        response = self.session("A", str(uuid4())).lookup(self.binding["request_ref"])
        require(response["status"] == "known", "Original sender receipt unavailable")
        return response["result"]["receipt"]

    def inspect_queue(self):
        receipt = self.lookup()
        state = self.ledger.state()
        with closing(self.messages.connect()) as db:
            rows = db.execute("SELECT receipt FROM messages").fetchall()
        require(len(rows) == 1 and json.loads(rows[0][0]) == receipt and self.observe()["stopped"]
                and state["state"] == "queued" and state["adopted"] and state["revocation"] is None
                and state["claim"] is state["launch"] is state["completion"] is None
                and state["queue"]["receipt_sha256"] == digest(receipt), "Wrong coordinator fault boundary")
        snapshot(self.root, "cut")
        self.evidence.write("before-kill.json", {"state": state, "receipt": receipt, "ns": time.time_ns()})
        return {"receipt_id": receipt["receipt_id"], "operation_id": receipt["operation_id"],
                "policy_sha256": self.ledger.expected_policy_hash, "receipt_sha256": digest(receipt),
                "claim": None, "launch": None}

    def receive(self):
        from experiments.task_lifecycle.opportunity_handoff import park_after_queue

        release = self.visit(1)
        require(release["outcome"]["state"] == "resting" and self.observe()["stopped"],
                "B did not adopt the policy and release before delivery")
        p = self.policy
        result = a_worker(self.session("A", str(uuid4())), p["task_id"], p["fixture_sha256"], "request")
        require(result["status"] == "known", "Original message was not durably admitted")
        received = self.ledger.receive(self.messages, result["result"]["receipt"],
                                       authority=self.current, observe=self.observe)
        require(received.status == "known", "Original receipt not associated")
        park_after_queue(self.root, p["reef_boot"])

    def dispatch(self):
        from experiments.task_lifecycle.opportunity_handoff import resume_claim

        receipt = self.lookup()
        checks = {"authority": self.current, "observe": self.observe}
        claim = resume_claim(self.ledger, self.messages, receipt, **checks)
        reservation = None
        if claim.status == "known":
            reservation = self.ledger.reserve_launch(claim.result["claim"]["operation_id"], **checks)
            require(reservation.status == "known", "New claim could not reserve the original launch")
            release = self.visit(2)
            outcome = release["outcome"]["state"]
            require(outcome == "declined", "The woken guest did not decline")
            completion = self.ledger.complete(self.policy["launch_operation"],
                unit=reservation.result["launch"]["unit"], invocation=uuid4().hex,
                guest_boot=release["guest_boot"], normal_release=release["returncode"] == 0,
                process_absent=release["process_absent"])
            require(completion.status == "known", "Original shell release unconfirmed")
        else:
            require(claim.status == "rejected" and claim.reason in ("policy_revoked", "policy_expired"),
                    "Unexpected handoff refusal: " + str(claim.reason))
            outcome = claim.reason
        self.evidence.write("dispatch.json", {"pid": os.getpid(), "ns": time.time_ns(), "receipt": receipt,
            "claim": asdict(claim), "reserve": asdict(reservation) if reservation else None, "outcome": outcome})
        before = self.ledger.state()
        snapshot(self.root, "pre-replay")
        replay_claim = self.ledger.claim(self.messages, self.lookup(), **checks)
        replay_launch = self.ledger.reserve_launch(self.policy["claim_operation"], **checks)
        after = self.ledger.state()
        require(before == after and replay_launch.status != "known" and (
            claim.status == "known" and replay_claim == claim and replay_launch.reason == "launch_already_reserved"
            or claim.status == "rejected" and replay_claim == claim and replay_launch.reason == claim.reason),
            "Replay changed dispatch authority")
        self.evidence.write("replay.json", {"before": before, "after": after, "claim": asdict(replay_claim),
            "launch": asdict(replay_launch), "receipt": self.lookup(), "ns": time.time_ns()})

    def change_while_stopped(self, case):
        start = time.time_ns()
        start_monotonic = time.monotonic_ns()
        require(start < self.policy["expires_ns"], "Policy expired before the stopped interval")
        revocation = None
        if case == "revoked":
            revocation = self.session("B", str(uuid4()), adoption=True).execute("opportunities",
                {"version": 1, "action": "revoke", "operation_id": self.policy["revoke_operation"],
                 "arguments": {"expected_policy_sha256": self.ledger.expected_policy_hash}})
            require(revocation["status"] == "known", "B's policy revocation failed")
        elif case == "expired":
            while time.time_ns() < self.policy["expires_ns"]:
                time.sleep(.05)
        self.evidence.write("offline-interval.json", {"case": case, "start_ns": start, "end_ns": time.time_ns(),
            "start_monotonic_ns": start_monotonic, "end_monotonic_ns": time.monotonic_ns(), "revocation": revocation})


def run_local(out, case):
    from experiments.task_lifecycle.opportunity_handoff import run_handoff

    require(case in CASES, "Unknown opportunity recovery case")
    root = Path(out).absolute()
    p = provision(root, case)
    pin = policy_hash(p)
    witness = LocalProfile(root, pin)
    command = [sys.executable, "-I", "-B", "-c", "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
               "runpy.run_module('experiments.task_lifecycle.task_opportunity_handoff_local',run_name='__main__')",
               str(root / "source"), "--out", str(root), "--expected-policy-sha256", pin]
    run_handoff(command, root, reef_boot=p["reef_boot"], inspect_queue=witness.inspect_queue,
                between=lambda: witness.change_while_stopped(case))
    state = read(root, "dispatch.json")["outcome"]
    starts = len(list(root.glob("visits/*/start.json")))
    expected = {"valid": ("declined", 2), "revoked": ("policy_revoked", 1), "expired": ("policy_expired", 1)}
    require((state, starts) == expected[case], "Result differs from expected handoff case")
    for name in STORES:
        require((root / name).read_bytes() == (root / "pre-replay" / name).read_bytes(),
                "Replay changed a durable store")
    summary = {"case": case, "state": state, "starts": starts}
    witness.evidence.write("summary.json", summary)
    witness.evidence.seal({"format": "reef-opportunity-handoff-local-v1", "case": case,
        "run_id": p["run_id"], "reef_boot": p["reef_boot"], "task_id": p["task_id"],
        "source_sha256": p["source_sha256"], "policy_sha256": policy_hash(p)})
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expected-policy-sha256", help=argparse.SUPPRESS)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--case", choices=CASES)
    action.add_argument("--handoff-phase", choices=("receive", "dispatch"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = args.out.absolute()
    if args.case:
        require(args.expected_policy_sha256 is None, "Local preparation creates its own policy")
        print(json.dumps(run_local(root, args.case), sort_keys=True))
        return
    source = root / "source" / "experiments" / "task_lifecycle" / Path(__file__).name
    require(Path(__file__).resolve() == source.resolve(), "Coordinator is not executing the frozen source")
    if args.handoff_phase == "dispatch":
        from experiments.task_lifecycle.opportunity_handoff import begin_dispatch
        begin_dispatch(root, read(root, "host.json")["reef_boot"])
    profile = LocalProfile(root, args.expected_policy_sha256)
    if args.handoff_phase == "receive":
        profile.receive()
    else:
        profile.dispatch()


if __name__ == "__main__":
    main()
