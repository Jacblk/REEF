"""Native receipt and wake admission across one externally terminated coordinator."""

import argparse
from contextlib import closing
from functools import partial
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

from reef.capabilities import Context
from experiments.task_lifecycle.task_endpoint import IdentityWorker, ScopedMessageEndpoint
from experiments.task_lifecycle.task_evidence import Evidence
from experiments.task_lifecycle.task_live import _backup, _runtime, inspect_native, require, secure_root, sha, wall_budget
from experiments.task_lifecycle.task_live_opportunity import LIMITS, OpportunityLiveAdapter, ScopedOpportunityEndpoint, observe_native_stopped, draft_manifest as opportunity_draft, validate_manifest as opportunity_validate
from experiments.task_lifecycle.task_live_terminal import _execute_run, read_binding
from experiments.task_lifecycle.task_messaging import MessageStore
from experiments.task_lifecycle.task_opportunity import OpportunityLedger, policy_hash, validate_policy
from experiments.task_lifecycle.task_workflow import canonical, digest


CASES = ("valid", "revoked", "expired")
MODULE = "experiments.task_lifecycle.task_live_opportunity_handoff"
EXPIRING_POLICY_NS = 70 * 10**9


def draft_manifest(observed, *, case, **binding):
    require(case in CASES, "Unknown coordinator handoff case")
    row = opportunity_draft(observed, choice="decline", wake_enabled=True, **binding)
    row.update(format="reef-native-opportunity-handoff-run-v1", handoff_case=case)
    row["authorization"]["scope"] = "native-opportunity-handoff"
    if case != "valid":
        row["limits"]["starts"] = 1
    if case == "expired":
        row["wake_policy"]["expires_ns"] = row["not_before_ns"] + EXPIRING_POLICY_NS
    return validate_manifest(row, require_live=False)


def validate_manifest(row, *, require_live=True, now_ns=None):
    case = row.get("handoff_case")
    require(case in CASES and row.get("format") == "reef-native-opportunity-handoff-run-v1"
            and row.get("authorization", {}).get("scope") == "native-opportunity-handoff",
            "Unbound coordinator handoff profile")
    policy = validate_policy(row["wake_policy"])
    expected_expiry = row["not_before_ns"] + EXPIRING_POLICY_NS if case == "expired" else row["expires_ns"]
    require(canonical(row["limits"]) == canonical({**LIMITS, "starts": 2 if case == "valid" else 1})
            and (case != "expired" or expected_expiry < row["expires_ns"])
            and policy["expires_ns"] == expected_expiry and policy["wake_enabled"] is True
            and row["rule_document"]["rule"]["task_choice"] == "decline",
            "Handoff budget, wake policy or task rule differs")
    # Retain all existing source, identity, grant, clock, rule and operation checks.
    base = {key: value for key, value in row.items() if key != "handoff_case"}
    base.update(format="reef-native-opportunity-run-v1", limits=LIMITS,
        authorization={**row["authorization"], "scope": "native-opportunity-loop"},
        wake_policy={**policy, "expires_ns": row["expires_ns"]})
    opportunity_validate(base, require_live=require_live, now_ns=now_ns)
    return row


def run(binding_file, out, state_root, grant_root, runtime):
    manifest = validate_manifest(read_binding(binding_file))
    require(time.time_ns() < manifest["wake_policy"]["expires_ns"], "Wake policy expired before native execution")
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native execution requires Linux root")
    with wall_budget(manifest["limits"]["wall_seconds"]):
        return _execute_run(binding_file, out, state_root, grant_root, runtime, manifest,
            opportunity_policy=manifest["wake_policy"],
            adapter_type=partial(NativeHandoffAdapter, approved_binding=Path(binding_file).resolve()),
            proof_format="reef-native-opportunity-handoff-proof-v1",
            expected_state="declined" if manifest["handoff_case"] == "valid" else "received")


def _result(outcome):
    return {"status": outcome.status, "reason": outcome.reason, "result": outcome.result}


def _clock():
    return {"time_ns": time.time_ns(), "monotonic_ns": time.monotonic_ns()}


def _queue_snapshot(messages, opportunities):
    state = opportunities.state()
    queue = state["queue"]
    with closing(messages.connect()) as db:
        entries = db.execute("SELECT receipt FROM messages WHERE kind='request'").fetchall()
    require(len(entries) == 1 and state["adopted"] and queue is not None, "Original queued request absent")
    receipt = json.loads(entries[0][0])
    require(receipt["receipt_id"] == queue["receipt_id"] and digest(receipt) == queue["receipt_sha256"]
            and receipt["operation_id"] == queue["operation_id"], "Queued receipt association differs")
    return {key: queue[key] for key in ("receipt_id", "operation_id", "policy_sha256", "receipt_sha256")} | {
        "claim": state["claim"], "launch": state["launch"]}


class NativeHandoffAdapter(OpportunityLiveAdapter):
    def __init__(self, *args, approved_binding):
        super().__init__(*args)
        self.approved_binding = approved_binding

    def visit(self, number, claim=None):
        require(number <= self.manifest["limits"]["starts"], "Handoff case exhausted its start budget")
        return super().visit(number, claim)

    def coordinate(self, messages):
        from experiments.task_lifecycle.opportunity_handoff import run_handoff
        require(self.recover_terminal() == "received", "Existing task decision prevents a fresh handoff")
        with closing(messages.connect()) as db:
            require(db.execute("SELECT count(*) FROM messages").fetchone() == (0,), "Original inbox is occupied")
        contexts = {name: Context(name, self.scope, str(uuid4())) for name in ("A", "B")}
        folder = self.evidence.path / "handoff"
        folder.mkdir(mode=0o700)
        case = self.manifest["handoff_case"]
        with ScopedOpportunityEndpoint(self.runtime / "opportunities.sock", self.opportunities, contexts,
                authorize=lambda *args: self.authority(),
                record=lambda row: self.evidence.append("opportunity-transport.jsonl", row)) as endpoint:
            self.opportunity_endpoint = endpoint
            require(self.visit(1) == {"state": "resting", "reason": None, "next_opportunity": None},
                    "The original B guest did not arm its policy")
            require(self.opportunities.state()["adoption"]["guest_boot"] == self.posts[0]["guest_boot"]
                    and self.observe("before-delivery")["stopped"], "Original adopting guest was not released")
            self.evidence.write("handoff/bootstrap-post.json", self.posts[0])
            command = [sys.executable, "-B", "-m", MODULE, "--worker", str(folder),
                "--binding", str(self.approved_binding), "--runtime", str(self.runtime),
                "--state-root", str(messages.path.parent.parent), "--grant-root", str(self.grant_root)]
            def inspect_cut():
                snapshot = _queue_snapshot(messages, self.opportunities)
                for source, target in ((messages.path, "messaging/messages.sqlite"),
                        (self.opportunities.path, "opportunities.sqlite"), (self.database, "memory/task.sqlite")):
                    _backup(source, self.evidence.path / "cut" / target)
                return snapshot
            run_handoff(command, folder, reef_boot=self.manifest["reef_boot"], inspect_queue=inspect_cut,
                between=lambda: self.fault_control(endpoint), timeout_seconds=90)
        request = read_binding(folder / "dispatch.json")
        require(request["case"] == case, "Dispatch is bound to a different case")
        receipt = request["receipt"]
        if request["launch_request"] is not None:
            claim = self.opportunities.state()["claim"]
            require(claim is not None and request["launch_request"] == {"unit": claim["unit"],
                    "claim_operation": claim["operation_id"], "operation_id": claim["launch_id"]}
                    and request["claim"] == {"status": "known", "reason": None,
                    "result": {"claim": claim}}, "Successor did not dispatch the original durable claim")
            outcome = self.visit(2, claim)
            require(outcome == {"state": "declined", "reason": None, "next_opportunity": None},
                    "Woken guest did not decline its original queued request")
            post = self.posts[1]
            completed = self.opportunities.complete(claim["launch_id"], unit=post["start"]["unit"],
                invocation=post["start"]["invocation"], guest_boot=post["guest_boot"],
                normal_release=post["release"]["normal"], process_absent=post["release"]["process_absent"])
            require(completed.status == "known", "Original launch release is unavailable")
        else:
            denial = "policy_revoked" if case == "revoked" else "policy_expired"
            require(case in ("revoked", "expired")
                    and request["claim"] == {"status": "rejected", "reason": denial, "result": None}
                    and self.opportunities.state()["claim"] is None, "Denied dispatch admitted a claim")
            outcome = {"state": "received", "reason": None, "next_opportunity": None}
        self.verify_dispatch_replay(messages, receipt, request["claim"])
        return {**outcome, "starts": self.attempts, "replayed": False}

    def fault_control(self, endpoint):
        state = self.opportunities.state()
        case = self.manifest["handoff_case"]
        before = _clock()
        require(state["claim"] is state["launch"] is None and state["queue"] is not None
                and before["time_ns"] < self.manifest["wake_policy"]["expires_ns"],
                "Fault control is outside its pre-claim cut")
        revoked = None
        if case == "revoked":
            context = Context("B", self.scope, str(uuid4()))
            endpoint.bind_context(context)
            policy = self.manifest["wake_policy"]
            revoked = self.workers["B"].messaging(endpoint.path, context, {"method": "execute",
                "command": {"version": 1, "action": "revoke", "operation_id": policy["revoke_operation"],
                            "arguments": {"expected_policy_sha256": policy_hash(policy)}}})
            require(revoked["status"] == "known" and self.opportunities.state()["revocation"] ==
                    revoked["result"]["receipt"], "Current B identity did not revoke the adopted policy")
        elif case == "expired":
            expires = self.manifest["wake_policy"]["expires_ns"]
            monotonic_expiry = before["monotonic_ns"] + expires - before["time_ns"]
            while time.time_ns() < expires or time.monotonic_ns() < monotonic_expiry:
                require(self.authority(), "Run authority expired during the stopped interval")
                time.sleep(.05)
        require(self.authority(), "Run authority changed across the controlled fault")
        self.evidence.write("handoff/control.json", {"case": case, "before": before,
            "after": _clock(), "state_before": state, "state_after": self.opportunities.state(), "revocation": revoked})

    def verify_dispatch_replay(self, messages, receipt, original):
        started = _clock()
        reopened = OpportunityLedger(self.opportunities.path, policy_hash(self.manifest["wake_policy"]))
        before = reopened.state()
        claim = reopened.claim(messages, receipt, authority=self.authority, observe=lambda: self.observe("replay-claim"))
        require(_result(claim) == original, "Replay lost the original claim or refusal")
        launch = None
        if self.manifest["handoff_case"] == "valid":
            launch = _result(reopened.reserve_launch(before["claim"]["operation_id"], authority=self.authority,
                observe=lambda: self.observe("replay-launch")))
            require(launch["status"] == "unknown" and launch["reason"] == "launch_already_reserved",
                    "Replay authorized a replacement launch")
        after = reopened.state()
        require(before == after, "Replay mutated the original ledger")
        self.evidence.write("handoff/replay.json", {"before": before, "after": after, "claim": _result(claim),
            "launch": launch, "starts": self.attempts, "started_ns": started["time_ns"],
            "started_monotonic_ns": started["monotonic_ns"], "finished_ns": time.time_ns(),
            "finished_monotonic_ns": time.monotonic_ns()})

    def terminal_replay(self, messages):
        if self.manifest["handoff_case"] == "valid":
            return super().terminal_replay(messages)
        context = Context("B", self.scope, str(uuid4()))
        reply = self.session(context).execute("memory", {"version": 1, "action": "read",
            "arguments": {"task_id": self.manifest["task_id"]}})
        require(reply["status"] == "known", "Native B private readback was unavailable")
        task = reply["result"]["task"]
        require(task["state"] == "received" and task["version"] == 0 and not task["history"]
                and self.attempts == 1, "Denied wake produced a decision or start")
        return task


def coordinator_inbox(runtime, messages, contexts, *, phase, authority, evidence):
    return ScopedMessageEndpoint(runtime / "handoff-inbox.sock", messages, contexts,
        authorize=lambda *args: authority(), recover_stale=phase == "dispatch",
        record=lambda row: evidence.append(phase + "-transport.jsonl",
            {"phase": phase, "coordinator_pid": os.getpid(), **row}))


def worker(phase, directory, binding_file, state_root, grant_root, runtime):
    from experiments.task_lifecycle.opportunity_handoff import begin_dispatch, park_after_queue, resume_claim
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native coordinator requires Linux root")
    folder = secure_root(directory)
    manifest = validate_manifest(read_binding(binding_file))
    policy = manifest["wake_policy"]
    run_id = manifest["run_id"]
    boot = manifest["reef_boot"]
    require(runtime.parent == Path("/run") and runtime.name == "reef-task-" + run_id
            and secure_root(runtime, 0o711) == runtime
            and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == boot, "Different native runtime")
    expected_pin = sha(folder.parent / "approved-binding.json")
    require(sha(binding_file) == expected_pin, "Approved handoff binding changed")
    state = secure_root(state_root, 0o711) / run_id
    grant_root = secure_root(grant_root)
    revocation_marker = grant_root / ("revoked-" + manifest["bootstrap"]["grant_id"])
    def authority():
        return (sha(binding_file) == expected_pin and not revocation_marker.exists()
                and manifest["not_before_ns"] <= time.time_ns() < manifest["expires_ns"])
    if phase == "dispatch":
        begin_dispatch(folder, boot)
    evidence = Evidence(folder, existing=True)
    meta = {"phase": phase, "coordinator_pid": os.getpid()}
    one, _ = _runtime()
    accounts = one.cycle.checked_accounts()
    require(all((accounts[role].pw_uid, accounts[role].pw_gid) ==
                (manifest["identities"][role]["uid"], manifest["identities"][role]["gid"])
                for role in ("A", "B", "core")), "Current native accounts differ")
    post = read_binding(folder / "bootstrap-post.json")
    require(post["visit"] == 1 and post["start"]["unit"] == "reef-task-" + run_id + "-bootstrap-b.service"
            and post["release"]["normal"] and post["release"]["unit_absent"], "No original released policy guest")
    def record(event, **values):
        evidence.append(phase + "-observations.jsonl", {**meta, **_clock(), "event": event, **values})
    def observe():
        return observe_native_stopped(manifest=manifest, one=one, accounts=accounts, runtime=runtime,
            posts=[post], attempts=1, record=record, label=phase)
    require(authority() and observe()["stopped"], "Current authority or stopped guest is unconfirmed")
    messages = MessageStore(state / "messages.sqlite", policy["scope"])
    ledger = OpportunityLedger(state / "opportunities.sqlite", policy_hash(policy))
    contexts = {name: Context(name, policy["scope"], str(uuid4())) for name in ("A", "B")}
    sender = IdentityWorker(accounts["A"].pw_uid, accounts["A"].pw_gid,
        record=lambda row: evidence.append(phase + "-workers.jsonl", {**meta, "role": "A", **row}))
    with coordinator_inbox(runtime, messages, contexts, phase=phase, authority=authority, evidence=evidence) as endpoint:
        if phase == "receive":
            delivered = sender.a_worker(endpoint.path, contexts["A"], manifest["task_id"],
                                        manifest["fixture_sha256"], "request")
            require(delivered["status"] == "known", "A did not commit its original message")
        reference = {"principal": "A", "scope": policy["scope"], "version": 1,
                     "capability": "messaging", "operation_id": policy["request_operation"]}
        looked_up = sender.messaging(endpoint.path, contexts["A"], {"method": "lookup", "operation": reference})
        require(looked_up["status"] == "known", "Original A receipt could not be recovered")
        receipt = looked_up["result"]["receipt"]
        common = {"case": manifest["handoff_case"], "pid": os.getpid(), "phase": phase, "receipt": receipt,
                  "lookup": looked_up, "socket_inode": endpoint.socket_inode}
        if phase == "receive":
            require(looked_up == delivered, "Original A reply and retained lookup differ")
            associated = ledger.receive(messages, receipt, authority=authority, observe=observe)
            require(associated.status == "known" and ledger.state()["claim"] is None, "Original queue not established")
            evidence.write("receive.json", {**common, **_clock(), "queue": associated.result["queue"]})
            park_after_queue(folder, boot)
        result = resume_claim(ledger, messages, receipt, authority=authority, observe=observe, timeout_seconds=30)
        launch_request = None
        if result.status == "known":
            claim = result.result["claim"]
            launch_request = {"unit": claim["unit"], "claim_operation": claim["operation_id"],
                              "operation_id": claim["launch_id"]}
        evidence.write("dispatch.json", {**common, **_clock(), "claim": _result(result),
                                          "launch_request": launch_request})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--inspect", action="store_true")
    actions.add_argument("--prepare", type=Path)
    actions.add_argument("--binding", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--handoff-phase", choices=("receive", "dispatch"), help=argparse.SUPPRESS)
    for name in ("run-id", "task-id", "bootstrap-id"):
        parser.add_argument("--" + name)
    for name in ("not-before-ns", "expires-ns", "retain-until-ns"):
        parser.add_argument("--" + name, type=int)
    for name in ("state-root", "grant-root", "runtime"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    prepare = (args.case, args.run_id, args.task_id, args.bootstrap_id, args.not_before_ns, args.expires_ns,
               args.retain_until_ns)
    execute = (args.state_root, args.grant_root, args.runtime)
    if args.worker or args.handoff_phase:
        require(args.worker and args.handoff_phase and args.binding and not args.out and all(execute)
                and not any(prepare), "Invalid native coordinator entry")
        worker(args.handoff_phase, args.worker, args.binding, *execute)
        return 0
    require(args.out is not None, "Explicit output path required")
    if args.inspect:
        require(not any((*prepare, *execute)), "Inspection accepts no effects")
        value = inspect_native()
    elif args.prepare:
        require(all(prepare) and not any(execute), "Preparation requires one explicit case and fresh identities")
        value = draft_manifest(read_binding(args.prepare), case=args.case, run_id=args.run_id, task_id=args.task_id,
            bootstrap_id=args.bootstrap_id, not_before_ns=args.not_before_ns, expires_ns=args.expires_ns,
            retain_until_ns=args.retain_until_ns)
    else:
        require(all(execute) and not any(prepare), "Execution needs an approved original binding")
        value = run(args.binding, args.out, *execute)
        print(json.dumps(value, sort_keys=True))
        return 0 if value["verdict"] == "observations_complete" else 1
    with args.out.open("xb") as stream:
        stream.write(canonical(value) + b"\n")
    print(json.dumps({"output": str(args.out), "starts": 0, "provider_submissions": 0}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
