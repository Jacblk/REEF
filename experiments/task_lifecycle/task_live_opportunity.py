"""A bounded native opportunity loop, with no provider and two original guests.

The first guest adopts a configured policy and exits. An authenticated sender
then queues one request while B is stopped. A separate admission ledger, never
message submission or lookup, supplies the second guest's one launch attempt.
"""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

from reef.capabilities import Context, Session
from experiments.task_lifecycle.task_endpoint import IdentityMessagingAdapter, ScopedMessageEndpoint
from experiments.task_lifecycle.task_evidence import source_inventory
from experiments.task_lifecycle.task_live import LiveAdapter, _normal_worker, inspect_native, require, sha, wall_budget
from experiments.task_lifecycle.task_live_terminal import LIMITS as TERMINAL_LIMITS, TerminalAdapter, _execute_run, draft_manifest as terminal_draft, read_binding, validate_manifest as terminal_validate
from experiments.task_lifecycle.task_opportunity import OpportunityAdapter, OpportunityLedger, build_policy, policy_hash, validate_policy
from experiments.task_lifecycle.task_workflow import canonical, digest, operation_id


LIMITS = {**TERMINAL_LIMITS, "starts": 2, "wall_seconds": 240}
POLICY_OPERATIONS = ("arm", "revoke", "claim", "launch")


def draft_manifest(observed, *, choice, run_id, task_id, bootstrap_id,
                   not_before_ns, expires_ns, retain_until_ns, wake_enabled=False):
    row = terminal_draft(observed, choice=choice, run_id=run_id, task_id=task_id,
        bootstrap_id=bootstrap_id, not_before_ns=not_before_ns, expires_ns=expires_ns,
        retain_until_ns=retain_until_ns)
    row.update(format="reef-native-opportunity-run-v1", limits=dict(LIMITS))
    row["authorization"]["scope"] = "native-opportunity-loop"
    row["wake_policy"] = build_policy(run_id=run_id, reef_boot=row["reef_boot"], task_id=task_id,
        fixture_sha256=row["fixture_sha256"], source_sha256=row["source_sha256"],
        identities={name: row["identities"][name]["uid"] for name in ("A", "B")},
        request_operation=operation_id(task_id, "request"),
        **{name + "_operation": operation_id(task_id, "opportunity:" + name) for name in POLICY_OPERATIONS},
        not_before_ns=not_before_ns, expires_ns=expires_ns, retention_until_ns=retain_until_ns,
        wake_enabled=wake_enabled, delay_seconds=5, width_seconds=180)
    return validate_manifest(row, require_live=False)


def validate_manifest(row, *, require_live=True, now_ns=None):
    terminal_validate(row, require_live=require_live, now_ns=now_ns, _opportunity=True)
    policy = validate_policy(row["wake_policy"])
    expected = {"run_id": row["run_id"], "reef_boot": row["reef_boot"], "task_id": row["task_id"],
        "fixture_sha256": row["fixture_sha256"], "source_sha256": row["source_sha256"],
        "identities": {name: row["identities"][name]["uid"] for name in ("A", "B")},
        "request_operation": operation_id(row["task_id"], "request"),
        "not_before_ns": row["not_before_ns"], "expires_ns": row["expires_ns"],
        "retention_until_ns": row["retain_until_ns"], "delay_seconds": 5, "width_seconds": 180,
        **{name + "_operation": operation_id(row["task_id"], "opportunity:" + name) for name in POLICY_OPERATIONS}}
    require(all(canonical(policy[key]) == canonical(value) for key, value in expected.items()),
            "Wake policy differs from the finite native task binding")
    original_ids = [row["run_id"], row["task_id"], row["bootstrap"]["grant_id"],
        *(policy[name + "_operation"] for name in POLICY_OPERATIONS),
        *(operation_id(row["task_id"], name) for name in (
            "request", "cognition", "result", "acknowledgement", "visit-2", "visit-3"))]
    require(len(set(original_ids)) == len(original_ids), "Bootstrap, task, and wake identities overlap")
    if require_live:
        require(policy["wake_enabled"] is True, "Positive native loop requires an explicitly enabled policy")
    return row


class ScopedOpportunityEndpoint(ScopedMessageEndpoint):
    """Reuse the exact authenticated transport with a separate finite capability."""

    capability = "opportunities"

    def __init__(self, path, ledger, contexts, *, authorize, record=None):
        self.ledger = ledger
        binding = SimpleNamespace(scope=ledger.policy["scope"],
                                  binding={"identities": ledger.policy["identities"]})
        super().__init__(path, binding, contexts, authorize=authorize, record=record)

    def session(self, context, uid):
        adapter = OpportunityAdapter(context, self.ledger, authenticated_uid=lambda: uid,
                                     authorize=self.authorize)
        return Session(context, [adapter], authorize=lambda *args: True)


class IdentityOpportunityAdapter(IdentityMessagingAdapter):
    name = "opportunities"
    version = OpportunityAdapter.version
    commands = OpportunityAdapter.commands
    lookup_fields = OpportunityAdapter.lookup_fields
    lookup_effects = ("original_policy_receipt_read",)


class OpportunityLaunchGrant:
    """Consume once at Habitat.start's actual launch boundary, after preflight."""

    def __init__(self, adapter, guest, claim):
        self.adapter, self.guest, self.claim = adapter, guest, claim

    def consume(self, index):
        adapter = self.adapter
        require(index == 2 and self.guest.unit == self.claim["unit"], "Original event launch differs")
        result = adapter.opportunities.reserve_launch(self.claim["operation_id"],
            authority=adapter.authority, observe=lambda: adapter.observe("launch-boundary"))
        adapter.record("launch-reservation", result={"status": result.status, "reason": result.reason,
                                                   "result": result.result})
        require(result.status == "known" and result.result["launch"]["unit"] == self.guest.unit,
                "Original event launch is denied or already consumed")


def observe_native_stopped(*, manifest, one, accounts, runtime, posts, attempts, record, label):
    watcher = sys.modules["g4_watch"]
    raw = watcher.stopped_processes(accounts["B"].pw_uid,
                                    watcher.inode(one.base.QEMU.stat()))
    units = {post["start"]["unit"]: one.management_read(accounts["core"], post["start"]["unit"])
             for post in posts}
    stopped = (not raw["qemu_matches"] and not raw["b_processes"] and not raw["b_kvm_descriptors"]
        and len(posts) == attempts
        and all(row["properties"]["LoadState"] == "not-found" and not row["cgroup_present"]
                for row in units.values()))
    # During Habitat.start's pre-exec boundary, the prospective attempt is
    # counted but its process does not yet exist. Only the original released
    # guest may be absent from that counter comparison.
    if label == "launch-boundary":
        stopped = (not raw["qemu_matches"] and not raw["b_processes"] and not raw["b_kvm_descriptors"]
            and attempts == 2 and len(posts) == 1
            and all(row["properties"]["LoadState"] == "not-found" and not row["cgroup_present"]
                    for row in units.values()))
    current_source = source_inventory()
    require(current_source == manifest["source_files"]
            and one.check_entry() == manifest["entry_files"]
            and sha(one.B / "head.json") == manifest["head_file_sha256"],
            "Current frozen or enrolled binding changed")
    available = int(re.search(r"^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    disk = shutil.disk_usage(runtime).free
    observation = {"reef_boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "source_sha256": digest(current_source), "stopped": stopped,
        "resources_available": available >= 1536 << 20 and disk >= 100 << 20}
    record("observation", label=label, observation=observation, processes=raw,
                units=units, available_memory_bytes=available, available_disk_bytes=disk)
    return observation


class OpportunityLiveAdapter(TerminalAdapter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.policy_phase = False
        self.opportunity_endpoint = None
        self.opportunities = OpportunityLedger.provision(self.database.parent.parent / "opportunities.sqlite",
                                                         self.manifest["wake_policy"])

    def record(self, event, **values):
        self.evidence.append("opportunity-dispatch.jsonl", {"event": event, "time_ns": time.time_ns(),
            "monotonic_ns": time.monotonic_ns(), "starts": self.attempts, **values})

    def observe(self, label):
        return observe_native_stopped(manifest=self.manifest, one=self.one, accounts=self.accounts,
            runtime=self.runtime, posts=self.posts, attempts=self.attempts, record=self.record, label=label)

    def session(self, context):
        if not self.policy_phase:
            return super().session(context)
        require(self.opportunity_endpoint is not None, "Policy endpoint is unavailable")
        self.opportunity_endpoint.bind_context(context)
        return Session(context, [IdentityOpportunityAdapter(context, self.workers["B"],
            self.opportunity_endpoint.path)], authorize=lambda *args: self.authority())

    def visit(self, number, claim=None):
        require(number in (1, 2) and number == self.attempts + 1,
                "Only the original policy guest and event guest are permitted")
        self.policy_phase = number == 1
        try:
            return LiveAdapter.visit(self, number, claim)
        finally:
            self.policy_phase = False

    def launch_grant(self, guest, number, claim, folder):
        if number == 1:
            return super().launch_grant(guest, number, claim, folder)
        require(claim is not None and claim == self.opportunities.state()["claim"],
                "Native launch differs from the original durable event claim")
        return OpportunityLaunchGrant(self, guest, claim)

    def claim_reference(self, claim):
        return claim["operation_id"]

    def coordinate(self, messages):
        require(self.recover_terminal() == "received", "A prior terminal task cannot be reopened")
        with closing(messages.connect()) as db:
            require(db.execute("SELECT count(*) FROM messages").fetchone()[0] == 0,
                    "A request preceded the policy guest")
        contexts = {name: Context(name, self.scope, str(uuid4())) for name in ("A", "B")}
        with ScopedOpportunityEndpoint(self.runtime / "opportunities.sock", self.opportunities, contexts,
                authorize=lambda *args: self.authority(),
                record=lambda row: self.evidence.append("opportunity-transport.jsonl", row)) as endpoint:
            self.opportunity_endpoint = endpoint
            for role in ("A", "core"):
                for action in ("read_policy", "arm"):
                    command = {"version": 1, "action": action, "arguments": {}}
                    if action == "arm":
                        command.update(operation_id=self.manifest["wake_policy"]["arm_operation"],
                            arguments={"expected_policy_sha256": policy_hash(self.manifest["wake_policy"])})
                    result = self.workers[role].messaging(endpoint.path, contexts["A" if role == "A" else "B"],
                        {"method": "execute", "command": command})
                    require(result["status"] == "rejected" and result["reason"] == "identity_denied"
                        and _normal_worker(self.workers[role].observations[-1],
                        self.accounts[role].pw_uid, self.accounts[role].pw_gid, result),
                        "Foreign policy denial lacks actual identity evidence")
            first = self.visit(1)
            require(first == {"state": "resting", "next_opportunity": None, "reason": None},
                    "First guest did not explicitly adopt its rest policy")
            state = self.opportunities.state()
            require(state["adopted"] and state["adoption"]["guest_boot"] == self.posts[0]["guest_boot"],
                    "Policy adoption is not bound to the original guest")
            require(self.observe("before-delivery")["stopped"], "B is not stopped before receipt")
            sent = self.a_worker("request")
            require(sent["status"] == "known", "Original opportunity delivery is unconfirmed")
            receipt = sent["result"]["receipt"]
            duplicate = self.a_worker("request")
            require(duplicate == sent, "Original sender retry differs")
            context = self.endpoint.contexts["A"]
            queried = self.workers["A"].messaging(self.endpoint.path, context, {"method": "lookup",
                "operation": {"principal": "A", "scope": self.scope, "capability": "messaging",
                              "version": 1, "operation_id": receipt["operation_id"]}})
            require(queried == sent, "Original sender receipt lookup differs")
            require(self.observe("after-delivery")["stopped"] and self.opportunities.state()["claim"] is None,
                    "Submitting or looking up the opportunity caused a start")
            self.record("delivery", receipt=receipt, duplicate=duplicate, lookup=queried)
            received = self.opportunities.receive(messages, receipt, authority=self.authority,
                                                  observe=lambda: self.observe("receipt-association"))
            require(received.status == "known", "Original receipt association is unconfirmed")
            self.record("received", queue=received.result["queue"])
            due = receipt["queued_ns"] + self.manifest["wake_policy"]["delay_seconds"] * 10 ** 9
            queue = received.result["queue"]
            while time.time_ns() < due or time.monotonic_ns() < queue["due_monotonic_ns"]:
                require(self.authority(), "Wake authority expired while waiting")
                require(time.time_ns() < due + self.manifest["wake_policy"]["width_seconds"] * 10 ** 9
                        and time.monotonic_ns() < queue["expires_monotonic_ns"],
                        "Original opportunity expired while waiting")
                time.sleep(.05)
            # A newly opened ledger reconstructs the original receipt/adoption;
            # the sender's delivery code has no access to this launch path.
            self.opportunities = OpportunityLedger(self.opportunities.path,
                                                   policy_hash(self.manifest["wake_policy"]))
            claimed = self.opportunities.claim(messages, receipt, authority=self.authority,
                                               observe=lambda: self.observe("claim-boundary"))
            require(claimed.status == "known", "Original event claim is unavailable")
            claim = claimed.result["claim"]
            self.record("claimed", claim=claim)
            outcome = self.visit(2, claim)
            require(outcome["state"] in ("deferred", "declined") and outcome["reason"] is None,
                    "Woken guest did not record its independent terminal decision")
            post = self.posts[-1]
            completed = self.opportunities.complete(claim["launch_id"], unit=post["start"]["unit"],
                invocation=post["start"]["invocation"], guest_boot=post["guest_boot"],
                normal_release=post["release"]["normal"], process_absent=post["release"]["process_absent"])
            require(completed.status == "known", "Original launch release is unconfirmed")
            self.record("completed", completion=completed.result["completion"])
            self.replay_opportunity(messages, receipt, sent)
            return {**outcome, "starts": self.attempts, "replayed": False}

    def replay_opportunity(self, messages, receipt, sent):
        reopened = OpportunityLedger(self.opportunities.path, policy_hash(self.manifest["wake_policy"]))
        before = reopened.state()
        duplicate = self.a_worker("request")
        require(duplicate == sent, "Completed opportunity sender retry differs")
        claim = reopened.claim(messages, receipt, authority=self.authority,
                               observe=lambda: self.observe("replay-claim"))
        launch = reopened.reserve_launch(self.manifest["wake_policy"]["claim_operation"],
            authority=self.authority, observe=lambda: self.observe("replay-launch"))
        after = reopened.state()
        require(before == after and after["state"] == "completed"
                and claim.status == "known" and claim.result["claim"] == before["claim"]
                and launch.status == "unknown" and launch.reason == "launch_already_reserved",
                "Reconstruction admitted another event launch")
        self.evidence.write("opportunity-replay.json", {"before": before, "after": after,
            "duplicate": duplicate, "claim": {"status": claim.status, "result": claim.result, "reason": claim.reason},
            "launch": {"status": launch.status, "result": launch.result, "reason": launch.reason},
            "starts_before": 2, "starts_after": self.attempts})


def run(binding_file, out, state_root, grant_root, runtime):
    manifest = validate_manifest(read_binding(binding_file))
    require(sys.platform.startswith("linux") and os.geteuid() == 0, "Native execution requires Linux root")
    with wall_budget(LIMITS["wall_seconds"]):
        return _execute_run(binding_file, out, state_root, grant_root, runtime, manifest,
                            opportunity_policy=manifest["wake_policy"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--inspect", action="store_true")
    actions.add_argument("--prepare", type=Path)
    actions.add_argument("--binding", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--choice", choices=("defer", "decline"))
    parser.add_argument("--enable-wake", action="store_true")
    for name in ("run-id", "task-id", "bootstrap-id"):
        parser.add_argument("--" + name)
    for name in ("not-before-ns", "expires-ns", "retain-until-ns"):
        parser.add_argument("--" + name, type=int)
    for name in ("state-root", "grant-root", "runtime"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    prepare = (args.choice, args.run_id, args.task_id, args.bootstrap_id,
               args.not_before_ns, args.expires_ns, args.retain_until_ns)
    execute = (args.state_root, args.grant_root, args.runtime)
    if args.inspect:
        require(not any((*prepare, *execute, args.enable_wake)), "Inspection accepts no effects")
        value = inspect_native()
    elif args.prepare:
        require(all(prepare) and not any(execute), "Preparation requires explicit identities and validity")
        value = draft_manifest(read_binding(args.prepare), choice=args.choice, run_id=args.run_id,
            task_id=args.task_id, bootstrap_id=args.bootstrap_id, not_before_ns=args.not_before_ns,
            expires_ns=args.expires_ns, retain_until_ns=args.retain_until_ns, wake_enabled=args.enable_wake)
    else:
        require(all(execute) and not any((*prepare, args.enable_wake)), "Execution needs the frozen binding only")
        value = run(args.binding, args.out, *execute)
        print(json.dumps(value, sort_keys=True))
        return 0 if value["verdict"] == "observations_complete" else 1
    with args.out.open("xb") as stream:
        stream.write(canonical(value) + b"\n")
    print(json.dumps({"output": str(args.out), "starts": 0, "provider_submissions": 0}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
